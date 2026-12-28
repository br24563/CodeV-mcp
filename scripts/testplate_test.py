"""Exercise fit_test_plates against a live engine, with made-up lists of plates.

    .venv\\Scripts\\python.exe scripts\\testplate_test.py [triplet|gauss|kinds|refused|shipped]

The parts can run side by side, each with a licence seat; without a name all
run. Checks that every radius ends exactly on a plate, that the caller's focal
length holds, which radii are left alone and why, that a lens in inches takes
a list in millimetres, and that a result that is not allowed leaves the lens
identical as CODE V writes it. ``shipped`` needs the CODEV_REFERENCE_TOOLS
setting for its own process only, and prints counts, not plates.
"""

import json
import math
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from codev_mcp import settings  # noqa: E402

# TES names its working file after the second it starts, so parts that run side by side need a folder each.
own_folder = settings.data_dir() / f"plates-test-{os.getpid()}"
os.environ["CODEV_START_DIR"] = str(own_folder)

from codev_mcp import server, testplates, variables  # noqa: E402

failures: list[str] = []
folder = Path(tempfile.mkdtemp(prefix="codev-plates-"))


def check(label: str, condition: bool, detail=None) -> None:
    print(("ok   " if condition else "FAIL ") + label, flush=True)
    if not condition:
        failures.append(label)
        if detail is not None:
            print("     " + json.dumps(detail, default=str)[:2500])


def made_up(step: float, low: float = 5.0, high: float = 3000.0, units: str = "mm") -> Path:
    """Plates a fixed ratio apart."""
    path, r, rows = folder / f"plates-{step}-{units}.csv", low, []
    while r < high:
        rows.append(f"{r:.3f},T{len(rows)}")
        r *= 1 + step
    path.write_text(f"radius ({units}),number\n" + "\n".join(rows))
    return path


def written() -> str:
    """The lens as CODE V writes it."""
    r = server.engine.with_ops(lambda ops: {"text": variables.write(ops, server.engine.start_dir)})
    return "\n".join(line for line in r["text"].splitlines() if not line.lstrip().startswith(("!", "RDM")))


def value(expression: str) -> float:
    return server.evaluate(expression)["value"]


def open_lens(name: str) -> None:
    check(f"{name}: opened", server.open_lens(f"cv_lens:{name}")["ok"])


def vary(*changes: tuple[int, str]) -> None:
    r = server.set_variables([server.VariableChange(surface=s, parameter=p, vary=True) for s, p in changes])
    check("variables set", r["ok"], r)


def optimum(efl: float, *radii: int) -> None:
    """Optimize first, so that fitting does not have to: every radius and air gap."""
    vary(*((s, "radius") for s in radii))
    history = []
    for _ in range(4):
        r = server.optimize(constraints=[server.Constraint(quantity="EFL", equals=efl)], cycles=60, min_improvement=0.002)
        history.append(r["history"]["last"])
    check(f"  optimized to {history}", r["ok"], r)


def fitted_on(r: dict, listed: Path) -> None:
    plates = [p.radius for p in testplates.load(listed).plates]
    for row in r.get("fitted", []):
        now = value(f"(RDY S{row['surface']})")
        near = min(plates, key=lambda p: abs(p - abs(now)))
        check(f"  S{row['surface']}: {row['radius_before']:.5g} -> {now:.6g} ({row['plate']}, {row['change_fringes']} fringes"
              + (", refused by CODE V at first)" if "codev_refused" in row else ")"),
              math.isclose(abs(now), near, rel_tol=1e-9) and now == row["radius"], row)


def show(r: dict, started: float) -> None:
    perf = r.get("performance", {})
    print(f"     {time.time() - started:.0f} s; spots {perf.get('before')} -> {perf.get('after')}; "
          f"growth {perf.get('spot_growth_percent')}%; warnings {r.get('warnings')}")


EFL50 = [server.Constraint(quantity="EFL", equals=50)]


def triplet() -> None:
    dense, sparse = made_up(0.004), made_up(0.03)
    for listed in (dense, sparse):
        open_lens("cooke1")
        vary((2, "thickness"), (4, "thickness"))
        optimum(50, *range(1, 7))
        first = value("(RDY S1)")
        t0 = time.time()
        r = server.fit_test_plates(str(listed), constraints=EFL50)
        check(f"triplet on {listed.name}: fitted", r["ok"] and len(r["fitted"]) == 6, r)
        fitted_on(r, listed)
        check(f"  focal length {value('(EFL)'):.5f}", r["constraints"][0]["status"] == "met", r.get("constraints"))
        check("  no radius varies any more, the air gaps still do",
              {v["parameter"] for v in server.list_variables()["variables"] if v["surface"] < 7} == {"thickness"})
        show(r, t0)
        check("  the snapshot brings the lens back", server.restore_snapshot(r["snapshot"])["ok"] and math.isclose(value("(RDY S1)"), first, rel_tol=1e-12))
    again = server.open_lens("cv_lens:cooke1")
    check("cooke1 again", again["ok"])
    r = server.fit_test_plates(str(dense), surfaces=[1, 6])
    check("only surfaces 1 and 6", r["ok"] and [f["surface"] for f in r["fitted"]] == [1, 6] and value("(RDY S3)") == -19.1, r)
    # The change in fringes against the surface equation, by hand.
    row, half = r["fitted"][0], 546.074e-6 / 2
    h = row["at_semi_diameter"]
    sag = lambda c: c - math.sqrt(c * c - h * h)  # noqa: E731
    by_hand = (sag(row["radius"]) - sag(row["radius_before"])) / half
    check(f"change of surface 1 by hand: {by_hand:.3f} fringes", math.isclose(by_hand, row["change_fringes"], abs_tol=2e-3), row)


def gauss() -> None:
    listed = made_up(0.01)
    open_lens("dbgauss")
    vary((2, "thickness"), (9, "thickness"))
    optimum(100, 1, 2, 3, 4, 5, 7, 8, 9, 10, 11)
    t0 = time.time()
    r = server.fit_test_plates(str(listed), constraints=[server.Constraint(quantity="EFL", equals=100)])
    check("double Gauss: fitted", r["ok"] and len(r["fitted"]) == 10, r)
    fitted_on(r, listed)
    check(f"  focal length {value('(EFL)'):.5f}", r["ok"] and r["constraints"][0]["status"] == "met", r.get("constraints"))
    show(r, t0)


def kinds() -> None:
    listed = made_up(0.01)
    # An asphere whose base radius varies, a coupled pair, a pickup.
    open_lens("cooke1")
    server.set_asphere(1, conic=0.1)
    vary((1, "radius"), (1, "conic"), (2, "thickness"), (4, "thickness"))
    server.run_command("PIK RDY S6 S3")
    r = server.fit_test_plates(str(listed), constraints=EFL50)
    left = {x["surface"]: x["reason"] for x in r.get("left_alone", [])}
    check("an asphere is left alone and still varies; a pickup follows its plate",
          r["ok"] and set(left) == {1} and "conic" in left[1] and [f["surface"] for f in r["fitted"]] == [2, 3, 4, 5]
          and r["followers"][0]["surface"] == 6 and r["followers"][0]["plate"] is not None, r)
    fitted_on(r, listed)
    now = {(v["surface"], v["parameter"]) for v in server.list_variables()["variables"]}
    check("  the asphere still varies", {(1, "radius"), (1, "K")} <= now, sorted(now))
    print("     surface 1 is now", value("(RDY S1)"), "conic", value("(K S1)"))

    open_lens("cooke1")
    server.run_command("CCY S1 5; CCY S6 -5")
    vary((2, "thickness"), (4, "thickness"))
    r = server.fit_test_plates(str(listed), constraints=EFL50)
    left = {x["surface"]: x["reason"] for x in r.get("left_alone", [])}
    check("coupled radii are left alone, still coupled", r["ok"] and set(left) == {1, 6} and "coupled" in left[1]
          and len(server.list_variables()["coupled"]) == 2, r)
    change = [1 / value(f"(RDY S{s})") - 1 / was for s, was in ((1, 21.48138), (6, -16.7))]
    check(f"  and moved together ({change[0]:.3e}, {change[1]:.3e})", math.isclose(change[0], -change[1], rel_tol=1e-5), change)

    # A zoomed radius.
    open_lens("cooke1")
    r = server.set_zoom(positions=2, changes=[server.ZoomChange(parameter="radius", surface=2, values=[-124.1, -110.0])])
    check("a zoomed radius", r["ok"], r)
    vary((4, "thickness"))
    r = server.fit_test_plates(str(listed), constraints=EFL50)
    check("  is left alone at both positions", r["ok"] and r["left_alone"][0]["surface"] == 2 and "zoomed" in r["left_alone"][0]["reason"]
          and value("(RDY S2 Z1)") == -124.1 and value("(RDY S2 Z2)") == -110.0 and len(r["performance"]["after"]) == 2, r)
    fitted_on(r, listed)

    # A lens in inches with a list in millimetres.
    open_lens("cooke1")
    server.run_command("DIM I")
    optimum(50, *range(1, 7))
    r = server.fit_test_plates(str(made_up(0.01, 100, 9000)), constraints=EFL50)
    plates = [p.radius / 25.4 for p in testplates.load(made_up(0.01, 100, 9000)).plates]
    check("a lens in inches on a list in millimetres", r["ok"] and r["plates"]["units"] == "mm" and all(
        min(abs(abs(value(f"(RDY S{f['surface']})")) - p) for p in plates) < 1e-6 for f in r["fitted"]), r)

    # Mirrors.
    open_lens("threemir")
    r = server.fit_test_plates(str(listed))
    print("     threemir:", r.get("error_detail") or [(f["surface"], f["radius_before"], f["radius"]) for f in r["fitted"]],
          [(x["surface"], x["reason"][:40]) for x in r.get("left_alone", [])])
    check("a mirror system answers without an exception", "Error:" not in str(r.get("error_detail")), r)


def refused() -> None:
    open_lens("cooke1")
    listed = made_up(0.03)
    vary((2, "thickness"), (4, "thickness"))
    optimum(50, *range(1, 7))
    server.set_tolerances(defaults=server.SurfaceRange(first=1, last=6))
    start = written()
    for label, given, word in (
            ("spots that grow", {"constraints": EFL50, "max_spot_growth_percent": 0}, "grew"),
            ("a surface that does not exist", {"surfaces": [12]}, "12"),
            ("a constraint CODE V does not know", {"constraints": [server.Constraint(quantity="BFL", equals=40)]}, "BFL")):
        r = server.fit_test_plates(str(listed), **given)
        check(f"refused: {label}", not r["ok"] and word in r["error_detail"], r)
        now = written()
        check("  the lens is identical", now == start, [a for a in zip(start.splitlines(), now.splitlines()) if a[0] != a[1]][:5])
    server.run_command("RDY S2 -19.1; RDY S3 -19.1; THI S2 0")
    r = server.fit_test_plates(str(listed))
    check("two cemented surfaces with one radius", not r["ok"] and "PIK RDY S3 S2" in r["error_detail"], r)
    left = [p.name for p in Path(server.engine.start_dir).glob(f"plates-{os.getpid()}-*")]
    check("no files left behind", not left, left)


def shipped() -> None:
    os.environ.pop("CODEV_REFERENCE_TOOLS", None)
    open_lens("cooke1")
    r = server.fit_test_plates("optimax")
    check("a list that ships with CODE V is refused while the setting is off", not r["ok"] and r.get("setting") == "CODEV_REFERENCE_TOOLS")
    os.environ["CODEV_REFERENCE_TOOLS"] = "true"  # this process only
    install = server.reference.find_install_dir()
    counts = []
    for name in testplates.shipped("", install)[1]:
        try:
            counts.append(len(testplates.load(testplates.shipped(name, install)[0]).plates))
        except ValueError:
            counts.append(0)
    check(f"{len(counts)} shipped lists are read, {min(counts)} to {max(counts)} plates", min(counts) > 100)
    vary((2, "thickness"), (4, "thickness"))
    r = server.fit_test_plates("optimax", constraints=EFL50)
    check("fitted to a shipped list", r["ok"] and len(r["fitted"]) == 6 and all(f["plate"] for f in r["fitted"]))


PARTS = {f.__name__: f for f in (triplet, gauss, kinds, refused, shipped)}


def main() -> int:
    try:
        for name in sys.argv[1:] or PARTS:
            PARTS[name]()
    finally:
        server.stop_session()
        for f in folder.glob("*"):
            f.unlink()
        folder.rmdir()
        shutil.rmtree(own_folder, ignore_errors=True)
    print("TEST PLATES", f"FAILED: {failures}" if failures else "PASSED")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
