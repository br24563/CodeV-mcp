"""Exercise reverse_system against a live engine.

    .venv\\Scripts\\python.exe scripts\\reverse_test.py
    .venv\\Scripts\\python.exe scripts\\reverse_test.py quality crash     (only these parts)
    .venv\\Scripts\\python.exe scripts\\reverse_test.py --sweep [K/N [LENS ...]]

Reverses lenses twice and compares them with the original, as CODE V writes
them out; checks that lenses at finite distances keep their wavefront error in
reverse, that tolerances and variables follow their surfaces, that a mirrored
or altered lens is refused, and that every refusal leaves the lens identical,
also after CODE V stopped in the middle. Takes a CODE V licence seat for about
two minutes.

--sweep reverses every sample lens twice, or part K of N (1/3, 2/3 and 3/3 can
run side by side, each with a seat), and prints what became of each.
"""

import json
import math
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from codev_mcp import reverse, server  # noqa: E402
from codev_mcp.engine import CodeVEngine  # noqa: E402

failures: list[str] = []
folder = Path()


def check(label: str, condition: bool, detail=None) -> None:
    print(("ok   " if condition else "FAIL ") + label, flush=True)
    if not condition:
        failures.append(label)
        if detail is not None:
            print("     " + json.dumps(detail, default=str)[:1800])


def value(expression: str):
    return server.evaluate(expression).get("value")


def written() -> str:
    path = folder / "written.seq"
    r = server.run_command(f'WRL "{path}"')
    text = path.read_text(encoding="utf-8", errors="replace") if r["ok"] else json.dumps(r)
    path.unlink(missing_ok=True)
    return "\n".join(line for line in text.splitlines() if not line.startswith("RDM"))


def lens(name: str, prep: str = "") -> str:
    server.open_lens(f"cv_lens:{name}")
    if prep:
        server.run_command(prep)
    return written()


def differences(a: str, b: str) -> list[str]:
    """The statements that only one of two lenses has, solves and pickups aside."""
    count = int(value("(NUM S)")) + 1
    one, two = (reverse._statements(t, count, False) for t in (a, b))
    return [k for k in [*(one - two), *(two - one)] if not re.search(r"\b(PIM|RED|PIK|CUY|TEL|WID)\b", k)]


def light_differs(before: dict, after: dict) -> dict:
    """The largest differences of fields, aperture, vignetting and distances between two of the tool's reports."""
    pairs = list(zip(before["fields"]["fields"], after["fields"]["fields"]))
    out = {"type": before["fields"]["type"] != after["fields"]["type"] and [before["fields"]["type"], after["fields"]["type"]],
           "stop": before["stop"] - after["stop"],
           "na": abs(abs(before["pupil"]["na"] or 0) - abs(after["pupil"]["na"] or 0)),
           "vignetting": max(abs((p["vignetting"][k] or 0) - (q["vignetting"][k] or 0)) for p, q in pairs for k in p["vignetting"])}
    if not out["type"]:
        out["field"] = max(abs(p[c] - q[c]) for p, q in pairs for c in "xy")
    return {k: v for k, v in out.items() if v}


def twice() -> None:
    cases = (("cooke1", ""), ("cooke1", "YAN 0 14 20; VUY 0; VLY 0; ASP S2; K S2 -0.3; A S2 1E-6; B S2 -2E-9"),
             ("offner11", ""), ("orasym12", ""), ("cassrc", ""), ("movie", ""))
    for name, prep in cases:
        start = lens(name, prep)
        first = server.reverse_system(discard=True)
        check(f"{name} {prep[:12]}: reversed, its rays go back as they came", first["ok"] and first["verified"]["largest_ray_difference"] < 1e-9, first)
        if not first["ok"]:
            continue
        second = server.reverse_system(discard=True)
        check(f"{name}: twice reversed, every statement is the original's", second["ok"] and not differences(start, written()),
              [second.get("error_detail"), differences(start, written())])
        off = light_differs(first["before"], second["after"])
        check(f"{name}: and its fields, aperture and stop too; vignetting within 0.001",
              off.pop("vignetting", 0) < 1e-3 and off.pop("type", None) in (None, ["image_height", "angle"])
              and off.pop("field", 0) < 1e-5  # CODE V aims its chief rays at the stop to about this
              and all(v < 1e-8 for v in off.values()), off)


def quality() -> None:
    """The same light passes the same surfaces, so the error it picks up is the same, but for how the pupil is sampled at the other end."""
    for name, prep in (("orasym12", ""), ("offner11", ""), ("cooke1", "THI S0 300; YOB 0 5 10; VUY 0; VLY 0")):
        lens(name, prep)
        a = server.get_wavefront_error()
        r = server.reverse_system(discard=True)
        b = server.get_wavefront_error()
        pairs = [(x["rms_waves"], y["rms_waves"]) for x, y in zip(a.get("results", []), b.get("results", []))] if a["ok"] and b["ok"] else []
        check(f"{name}: RMS wavefront error on the axis is the same in reverse, and similar over the field: "
              + ", ".join(f"{x:.4f}/{y:.4f}" for x, y in pairs),
              r["ok"] and bool(pairs) and math.isclose(*pairs[0], rel_tol=0.03, abs_tol=1e-3)
              and all(math.isclose(x, y, rel_tol=0.25, abs_tol=0.02) for x, y in pairs), [r.get("error_detail"), a, b])


def followers() -> None:
    """Variables, tolerances and apertures belong to surfaces and spaces, and move with them."""
    lens("cooke1", "PIM NO; DEL APE SA; CIR S5 5; ADX S5 0.3; CIR EDG SI 20; CCY S2 0; THC S3 0; CCY S6 1; CCY S5 1; "
                   "DEL TOL SA; DLT S1 0.03; DLR S2 0.1; DLN S5 0.001; CMP DLT S6 0.5")
    before = server.list_tolerances()
    r = server.reverse_system()
    text = written()
    check("nothing to give up: reversed without discard", r["ok"] and "discarded" not in r, r)
    after = server.list_tolerances()

    def rows(listed: dict) -> list:
        return [(t["type"], t["surface"], t["value"]) for t in [*listed["tolerances"], *listed["compensators"]]]

    check("tolerances and the compensator are on the same elements", rows(before) == [("DLT", 1, 0.03), ("DLR", 2, 0.1), ("DLN", 5, 0.001), ("DLT", 6, 0.5)]
          and rows(after) == [("DLT", 5, 0.03), ("DLR", 5, 0.1), ("DLN", 1, 0.001), ("DLT", 0, 0.5)], [before, after])
    now = server.list_variables()
    check("variables and coupled curvatures too",
          {(v["surface"], v["parameter"]) for v in now["variables"]} == {(0, "thickness"), (3, "thickness"), (5, "radius")}
          and {(v["surface"], v["parameter"]) for v in now["coupled"]} == {(1, "radius"), (2, "radius")}, now)
    check("an aperture off its centre is on its own side, and the image's edge is at the object",
          value("(ADX S2)") == -0.3 and re.search(r"(?m)^SO .*(\n .*)*CIR EDG 20\.0", text) is not None, value("(ADX S2)"))


def refusals() -> None:
    def refused(label: str, name: str, prep: str, *words: str, **options) -> dict:
        start = lens(name, prep)
        r = server.reverse_system(**options)
        check(f"{label}: refused, and the lens is identical", not r["ok"] and all(w in r["error_detail"] for w in words)
              and written() == start, r)
        return r

    r = refused("a solve and a pickup", "cooke1", "PIK RDY S6 S1 -1", "PIM", "RDY S6")
    check("they are listed", len(r.get("needs_discard", [])) == 2, r)
    refused("a non-sequential system", "nsfiber", "", "Non-sequential", discard=True)
    refused("CODE V's perfect lens", "beamex", "", "AFI", discard=True)
    refused("an axial gradient index", "duncan", "", "gradient-index", discard=True)
    refused("skew mirrors, of which the macro makes the mirror image", "fourmir", "YAN 0; XDE S2 3; BDE S2 2", discard=True)


def crash() -> None:
    """CODE V ends while the macro runs: the lens comes back in the next session."""
    start = lens("cooke1", "THC S2 0")
    real, own = reverse._turn, set(server.engine._codev_pids)
    if len(own) != 1:  # another CODE V started at the same moment, and it may be the user's
        print("     skipped: not sure which CODE V process is this script's own", own)
        return

    def dies(ops, mode):
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(own.pop())], capture_output=True)
        return real(ops, mode)

    reverse._turn = dies
    try:
        r = server.reverse_system(discard=True)
    finally:
        reverse._turn = real
    check("CODE V stopped in the middle: said so, and the lens is identical", not r["ok"] and written() == start, r)
    r = server.reverse_system(discard=True)
    check("and it can be reversed then", r["ok"], r)


def sweep(part: str, only: list[str]) -> None:
    k, n = (int(x) for x in part.split("/"))
    names = sorted(p.stem for p in (Path(server.reference.find_install_dir() or "C:/CODEV202503") / "lens").glob("*.len"))[k - 1::n]
    names = [name for name in names if not only or name in only]
    for name in names:
        start, t = lens(name), time.monotonic()
        first = server.reverse_system(discard=True)
        took = time.monotonic() - t
        if not first["ok"]:
            check(f"{name}: refused, identical, {took:.0f} s: {first.get('error_detail', first)[:260]}", written() == start, first)
            continue
        said = f"{name}: reversed, rays within {first['verified']['largest_ray_difference']:.0e}, {took:.0f} s"
        if first.get("rays_failing"):
            said += f"; {len(first['rays_failing'])} edge rays fail"
        turned = written()
        second = server.reverse_system(discard=True)
        if not second["ok"]:
            check(f"{said}; the reverse is not reversed: {second.get('error_detail', second)[:260]}", written() == turned, second)
            continue
        off, light = differences(start, written()), light_differs(first["before"], second["after"])
        check(f"{said}; twice: {light or 'the same light'}", not off, off)


def main() -> int:
    global folder
    folder = Path(tempfile.mkdtemp(prefix="codev-reverse-"))
    server.engine = CodeVEngine(start_dir=str(folder), idle_seconds=None)
    print("testing", Path(server.__file__).parent)
    try:
        if "--sweep" in sys.argv:
            rest = sys.argv[sys.argv.index("--sweep") + 1:]
            sweep(rest[0] if rest else "1/1", rest[1:])
        else:
            wanted = sys.argv[1:]
            for part in (twice, quality, followers, refusals, crash):
                if wanted and part.__name__ not in wanted:
                    continue
                print(f"\n-- {part.__name__}")
                part()
            check("no temporary file is left behind", not list(folder.rglob("before-*")), [str(p) for p in folder.rglob("*")])
    finally:
        server.engine.shutdown()
        server.engine.stop()
        shutil.rmtree(folder, ignore_errors=True)
    print(f"\n{len(failures)} failure(s)" + "".join(f"\n  {f}" for f in failures))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
