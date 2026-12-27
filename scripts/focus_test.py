"""Exercise MTF through focus and at object-space frequencies against a live engine.

    .venv\\Scripts\\python.exe scripts\\focus_test.py
    .venv\\Scripts\\python.exe scripts\\focus_test.py --sweep [K/N]

Compares get_mtf_through_focus with get_mtf on a lens whose image or object was
moved by hand, the magnifications with chief rays traced here, the best focus
with its neighbours and the depth with its threshold. Checks the direction of
the focus shift on a mirror, what is refused, the spec sheet, and that the lens
is identical afterwards, as CODE V writes it out. Takes a CODE V licence seat
for about a minute.

--sweep asks for a short curve on every sample lens, or on part K of N (1/2 and
2/2 can run side by side, each with a seat), and compares its middle with get_mtf.
"""

import json
import math
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from codev_mcp import server  # noqa: E402
from codev_mcp.engine import CodeVEngine  # noqa: E402

failures: list[str] = []
folder = Path()
FINITE = "YOB 0 10 20; THI S0 300"  # the Cooke triplet with an object 300 mm away


def check(label: str, condition: bool, detail=None) -> None:
    print(("ok   " if condition else "FAIL ") + label, flush=True)
    if not condition:
        failures.append(label)
        if detail is not None:
            print("     " + json.dumps(detail, default=str)[:1800])


def value(expression: str) -> float:
    return server.evaluate(expression).get("value")


def written() -> str:
    path = folder / "written.seq"
    r = server.run_command(f'WRL "{path}"')
    text = path.read_text(encoding="utf-8", errors="replace") if r["ok"] else json.dumps(r)
    path.unlink(missing_ok=True)
    return "\n".join(line for line in text.splitlines() if not line.startswith("RDM"))


def triplet(prep: str = FINITE) -> str:
    server.open_lens("cv_lens:cooke1")
    if prep:
        server.run_command(prep)
    return written()


def curves(r: dict) -> dict:
    return {(c["field"], c["azimuth"]): c for c in r["results"][0]["curves"]} if r.get("results") else {}


def single(r: dict) -> dict:
    return {(row["field"], a): row[f"azimuth_{a}"]["modulation"] for row in r.get("results", []) for a in (0, 90)}


def largest_difference(r: dict, i: int, moved: dict) -> float:
    a, b = curves(r), single(moved)
    return max((abs(a[k]["modulation"][i] - b[k]) for k in b), default=math.inf)


def object_space() -> None:
    start = triplet()
    r = server.get_mtf([5.0], frequency_space="object")
    check("frequencies in object space are accepted, and the lens is identical", r["ok"] and written() == start, r)
    worst = 0.0
    for row in r["results"]:
        f, y = row["field"], (0.0, 10.0, 20.0)[row["field"] - 1]
        step = 0.05
        server.run_command(f"YOB {y} {y + step} {y - step}; XOB 0 0 0")
        along = abs(value("(Y R1 F2 SI)") - value("(Y R1 F3 SI)")) / (2 * step)
        server.run_command(f"YOB {y} {y} {y}; XOB 0 {step} {-step}")
        across = abs(value("(X R1 F2 SI)") - value("(X R1 F3 SI)")) / (2 * step)
        for azimuth, m in ((0, across), (90, along)):
            cell = row[f"azimuth_{azimuth}"]
            worst = max(worst, abs(cell["magnification"] / m - 1), abs(cell["image_frequency"] * m / 5 - 1))
        triplet()
    check("the magnification at each field and azimuth is that of chief rays traced here", worst < 1e-5, worst)
    cell = r["results"][2]["azimuth_90"]
    direct = server.get_mtf([cell["image_frequency"]], fields=[3])
    check("and the modulation is get_mtf's at that image frequency",
          abs(direct["results"][0]["azimuth_90"]["modulation"] - cell["modulation"]) < 1e-9, direct)
    triplet("")
    r = server.get_mtf([5.0], frequency_space="object")
    check("an object at infinity is refused", not r["ok"] and "infinity" in r["error_detail"], r)


def image_shift() -> None:
    for prep, options in (("", {}), (FINITE, {"frequency_space": "object"})):
        start = triplet(prep)
        r = server.get_mtf_through_focus([10.0], focus_range=[-0.2, 0.2], steps=9, threshold=0.4, **options)
        check(f"through focus {options}: the lens is identical", r["ok"] and written() == start, r)
        defocus, worst = value("(THI SI)"), 0.0
        for i in (0, 3, 8):
            server.run_command(f"THI SI {defocus + r['positions'][i]:.15g}")
            worst = max(worst, largest_difference(r, i, server.get_mtf([10.0], **options)))
        # The magnification at the positions between the ends of the range is interpolated.
        check("its values are get_mtf's with the image surface moved by hand", worst < (1e-5 if options else 1e-9), worst)
        best = r["results"][0]["all_fields"]
        lowest = {}
        for move in (-0.01, 0.0, 0.01):
            server.run_command(f"THI SI {defocus + best['best_focus'] + move:.15g}")
            lowest[move] = min(single(server.get_mtf([10.0], **options)).values())
        check("the best compromise is better than its neighbours, and has the modulation given",
              lowest[0.0] > max(lowest[-0.01], lowest[0.01]) and abs(lowest[0.0] - best["lowest_modulation"]) < 2e-3, [lowest, best])
        for end in ("from", "to"):
            if best["depth"] and end not in best["depth"].get("beyond_range", []):
                server.run_command(f"THI SI {defocus + best['depth'][end]:.15g}")
                at = min(single(server.get_mtf([10.0], **options)).values())
                check(f"the depth ends where the modulation is the threshold ({end})", abs(at - 0.4) < 5e-3, [at, best])


def object_shift() -> None:
    start = triplet()
    r = server.get_mtf_through_focus([10.0], shift="object", steps=9, threshold=0.4)
    check("moving the object: the lens is identical, its solve included", r["ok"] and written() == start and "PIM" in start, r)
    epd, worst = value("(EPD)"), 0.0
    server.run_command(f"PIM NO; EPD {epd:.15g}")
    for i in (0, 3, 8):
        server.run_command(f"THI S0 {300 + r['positions'][i]:.15g}")
        worst = max(worst, largest_difference(r, i, server.get_mtf([10.0])))
    check("its values are get_mtf's with the object moved by hand and nothing refocused", worst < 1e-9, worst)

    triplet()
    i = server.get_mtf_through_focus([10.0], threshold=0.4, fields=[1])
    m2 = value("(RED)") ** 2
    a, b = (x["results"][0]["fields"][0]["depth"]["width"] for x in (r, i))
    check("depth of field is depth of focus over the magnification squared, nearly", abs(a * m2 / b - 1) < 0.03, [a, b, m2])

    triplet("")
    r = server.get_mtf_through_focus([10.0], shift="object")
    check("an object at infinity cannot be moved", not r["ok"] and "infinity" in r["error_detail"], r)
    server.open_lens("cv_lens:optinterconnect")
    start = written()
    r = server.get_mtf_through_focus([10.0], shift="object")
    check("a lens whose image follows the object by a pickup is refused, and is identical",
          not r["ok"] and "follows the object" in r["error_detail"] and written() == start, r)


def direction() -> None:
    """A parabolic mirror focuses an axial beam to a point, on the side the light comes from."""
    server.open_lens("cv_lens:cooke1")
    for _ in range(5):
        server.delete_surface(1)
    server.run_command("STO S1; RDY S1 -200; THI S1 -100; GLA S1 REFL; CON S1; K S1 -1; EPD 20; YAN 0; THI SI 0; DEL APE SA; "
                       "VUX 0; VLX 0; VUY 0; VLY 0")
    for shift, best in ((0.0, 0.0), (-0.03, -0.03), (0.02, 0.02)):  # along +Z, towards the mirror, by this much
        server.run_command(f"THI SI {shift}")
        r = server.get_mtf_through_focus([40.0], focus_range=[-0.15, 0.15])
        got = r["results"][0]["all_fields"]["best_focus"] if r["ok"] else None
        check(f"image {shift:+g} along Z from a mirror's focus: best focus {best:+g}, away from the mirror",
              got is not None and abs(got - best) < 1e-3, r)


def spec_sheet() -> None:
    start = triplet()
    server.set_requirements([
        server.Requirement(quantity="mtf", frequency=5, frequency_space="object", min=0.2),
        server.Requirement(quantity="depth_of_focus", frequency=20, threshold=0.3, min=0.05),
        server.Requirement(quantity="depth_of_focus", frequency=20, threshold=0.3, min=0.05, fields=[1])])
    r = server.check_requirements()
    tool = min(single(server.get_mtf([5.0], frequency_space="object")).values())
    check("the spec sheet's MTF in object space is get_mtf's", r["ok"] and r["requirements"][0].get("value") == tool, [r, tool])
    for row, fields in zip(r["requirements"][1:], (None, [1])):
        t = server.get_mtf_through_focus([20.0], fields=fields, threshold=0.3, focus_range=[-0.5, 0.5], steps=41)
        depth = t["results"][0]["all_fields"]["depth"]
        check(f"the spec sheet's depth of focus is the tool's (fields {fields})",
              abs(row.get("value", math.inf) - (depth["width"] if depth else 0.0)) < 2e-3, [row, depth])
    check("the check leaves the lens identical", written() == start)


def sweep(part: str) -> None:
    k, n = (int(x) for x in part.split("/"))
    names = sorted(p.stem for p in (Path(server.reference.find_install_dir() or "C:/CODEV202503") / "lens").glob("*.len"))[k - 1::n]
    for lens in names:
        server.open_lens(f"cv_lens:{lens}")
        start = written()
        frequency = 2.0
        r = server.get_mtf_through_focus([frequency], fields=[1], steps=3, threshold=0.3)
        same = written() == start
        now = server.get_mtf([frequency], fields=[1])
        if r["ok"]:
            off = largest_difference(r, 1, now)
            check(f"{lens}: as get_mtf {off:.1e}, lens identical", off < 1e-6 and same, r)
        else:
            why = r.get("error_detail") or r.get("exception")
            known = "afocal" in str(why) or not now["ok"] or "could not be calculated" in str(why)
            check(f"{lens}: refused, lens identical: {str(why)[:150]}", same and known, r)
        if server.engine.start_dir and value("(THI S0)") < 1e9:
            r = server.get_mtf_through_focus([frequency], fields=[1], steps=3, shift="object", frequency_space="object")
            check(f"{lens}: finite object, moved: {'done' if r['ok'] else r.get('error_detail', '')[:150]}", written() == start, r)


def main() -> int:
    global folder
    folder = Path(tempfile.mkdtemp(prefix="codev-focus-"))
    server.engine = CodeVEngine(start_dir=str(folder), idle_seconds=None)
    print("testing", Path(server.__file__).parent)
    try:
        if "--sweep" in sys.argv:
            rest = sys.argv[sys.argv.index("--sweep") + 1:]
            sweep(rest[0] if rest else "1/1")
        else:
            for part in (object_space, image_shift, object_shift, direction, spec_sheet):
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
