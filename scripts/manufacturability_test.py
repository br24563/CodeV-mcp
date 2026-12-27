"""Exercise check_manufacturability and replace_glass against a live engine.

    .venv\\Scripts\\python.exe scripts\\manufacturability_test.py
    .venv\\Scripts\\python.exe scripts\\manufacturability_test.py --sweep [K/N]

Compares edge thicknesses with a hand calculation on spherical elements, with
and without user apertures, and with what AUT's MNE holds; checks the margins,
a diameter that grew since a snapshot, the spec sheet's thicknesses, and glass
swaps that work and that fail. Takes a CODE V licence seat for about a minute,
most of it CODE V starting. --sweep runs the check on every sample lens, or on
part K of N (1/2 and 2/2 can run side by side, each with a seat), and lists
what it finds.
"""

import json
import math
import shutil
import sys
import tempfile
import time
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from codev_mcp import server  # noqa: E402
from codev_mcp.engine import CodeVEngine  # noqa: E402

failures: list[str] = []


def check(label: str, condition: bool, detail=None) -> None:
    print(("ok   " if condition else "FAIL ") + label)
    if not condition:
        failures.append(label)
        if detail is not None:
            print("     " + json.dumps(detail, default=str)[:1800])


def close(a, b, rel=1e-9) -> bool:
    return isinstance(a, (int, float)) and math.isclose(a, b, rel_tol=rel, abs_tol=1e-7)


def sag(radius: float, height: float) -> float:
    """Of a sphere, by hand."""
    return 0.0 if abs(radius) > 1e10 else radius - math.copysign(math.sqrt(radius**2 - height**2), radius)


def by_hand(r1: float, r2: float, thickness: float, h1: float, h2: float) -> float:
    """The edge of the finished element: a convex surface goes on to the full width, a concave one is flat outside."""
    full = max(h1, h2)
    front = sag(r1, full) if r1 > 0 else sag(r1, h1)
    back = sag(r2, full) if r2 < 0 else sag(r2, h2)
    return thickness - front + back


def findings(r: dict) -> set[tuple]:
    return {(f["what"], f["severity"], tuple(f["surfaces"])) for f in r.get("findings", [])}


def lens_as_commands(path: Path) -> str:
    """The whole lens written out by CODE V: variables, solves, apertures and tolerances included."""
    r = server.run_command(f'WRL "{path}"')
    text = path.read_text(encoding="utf-8", errors="replace") if r["ok"] else json.dumps(r)
    path.unlink(missing_ok=True)
    return "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("!"))


def compare_with_hand(name: str) -> dict:
    table = server.get_surface_table()["surfaces"]
    r = server.check_manufacturability()
    check(f"{name}: checked", r["ok"] and r["elements"], r)
    for e in r.get("elements", []):
        a, b = e["surfaces"]
        h1, h2 = e["clear_semi_diameter"]
        edge = by_hand(table[a]["radius"], table[b]["radius"], table[a]["thickness"], h1, h2)
        ok = close(e["edge_thickness"], edge) and e["center_thickness"] == table[a]["thickness"]
        check(f"{name} S{a}-{b}: edge {e['edge_thickness']:.6f} mm as by hand, CODE V's ET {e['codev_edge_thickness']:.6f}",
              ok and close(e["codev_edge_thickness"], server.evaluate(f"(ET S{a})")["value"])
              and close(e["sag"][0], sag(table[a]["radius"], h1)) and close(e["sag"][1], sag(table[b]["radius"], h2)),
              [e, edge])
    return r


def thicknesses(tmp: Path) -> None:
    server.open_lens("cv_lens:cooke1")
    before = lens_as_commands(tmp / "a.seq")
    r = compare_with_hand("Cooke triplet")
    check("the check leaves the lens as it was", before == lens_as_commands(tmp / "a.seq"))
    check("no warnings of the check's own reads", r["warnings"] == [], r["warnings"])
    first = r["elements"][0]
    check("a user aperture sets the first element's diameter", first["diameter"] == 14.0
          and first["diameter_from"] == "user aperture", first)
    r = server.check_manufacturability(min_edge=first["edge_thickness"])
    check("an element exactly at its limit is near_limit, margin 0", ("edge_thickness", "near_limit", (1, 2)) in findings(r)
          and abs(r["elements"][0]["edge_margin"]) < 1e-9, r["findings"])

    server.set_surface(2, clear_aperture=9.0)
    r = compare_with_hand("Cooke triplet, S2 opened to 9 mm")
    check("surfaces that cross inside the user aperture are impossible", r["verdict"] == "fail"
          and ("edge_thickness", "impossible", (1, 2)) in findings(r) and r["elements"][0]["codev_edge_thickness"] > 0.6, r)
    server.run_command("DEL APE S2; CIR EDG S1 8")
    r = server.check_manufacturability()
    check("an edge aperture sets the diameter", r["elements"][0]["diameter"] == 16.0
          and r["elements"][0]["diameter_from"] == "edge aperture", r["elements"][0])

    server.open_lens("cv_lens:cooke1")
    server.save_snapshot("small", None, True)
    server.run_command("DEL APE SA")
    server.set_aperture("fno", 3.6)
    r = server.check_manufacturability(snapshot="small")
    grown = [f for f in r["findings"] if f["what"] == "diameter_growth"]
    check("diameters that grew since a snapshot are named", grown and all(f["percent"] > 10 for f in grown), r["findings"])
    check("the lens is back after looking at the snapshot", close(server.evaluate("(FNO)")["value"], 3.6))
    server.delete_snapshot("small")


def cemented() -> None:
    """The double Gauss has two cemented pairs. One is then taken apart into two surfaces with cement between them."""
    server.open_lens("cv_lens:dbgauss")
    r = compare_with_hand("double Gauss")
    pairs = r["cemented_interfaces"]
    check("its cemented pairs are judged", [i["form"] for i in pairs] == ["one shared surface"] * 2
          and all(i["status"] == "ok" for i in pairs) and not any("cement" in n["reason"] for n in r["not_judged"]), r)
    print("    ", r["verdict"], "-", r["summary"])
    count, s = len(r["elements"]), pairs[0]["surfaces"][0]
    row = server.get_surface_table()["surfaces"][s]
    radius = 0.0 if abs(row["radius"]) > 1e10 else row["radius"]
    server.insert_surface(s, radius=radius, thickness=0.01, glass="1.56:50")
    r = server.check_manufacturability()
    check("a layer of cement is no element", len(r["elements"]) == count and r["cemented_interfaces"][0]["surfaces"] == [s, s + 1]
          and r["cemented_interfaces"][0]["status"] == "ok" and close(r["cemented_interfaces"][0]["thickness"], 0.01), r)
    server.set_surface(s + 1, radius=radius * 1.05 if radius else 900.0)
    r = server.check_manufacturability()
    check("radii that do not match are found", any(what == "cemented_radii" and where == (s, s + 1)
                                                   for what, _, where in findings(r)), r["cemented_interfaces"])


def what_the_optimizer_holds() -> None:
    server.open_lens("cv_lens:cooke1")
    r = server.optimize(
        variables=[server.VariableChange(surface=s, parameter="radius", vary=True) for s in range(1, 7)]
        + [server.VariableChange(surface=s, parameter="thickness", vary=True) for s in (1, 5)],
        constraints=[server.Constraint(quantity="EFL", equals=50)],
        thickness_limits=server.ThicknessLimits(min_edge=1.5, max_center=6), cycles=8)
    held = [e["codev_edge_thickness"] for e in server.check_manufacturability()["elements"]]
    check("codev_edge_thickness is what optimize's min_edge holds", r["ok"] and close(min(held), 1.5, 2e-3), [held, r.get("ok")])


def spec_sheet() -> None:
    server.open_lens("cv_lens:cooke1")
    e = server.check_manufacturability()["elements"]
    r = server.set_requirements([server.Requirement(quantity="edge_thickness", min=0.7),
                                 server.Requirement(quantity="center_thickness", min=1.0)])
    q = {x["id"]: x for x in server.check_requirements().get("requirements", [])}
    check("the spec sheet measures the same thicknesses", r["ok"] and q["edge_thickness"]["status"] == "fail"
          and q["edge_thickness"]["value"] == min(x["edge_thickness"] for x in e)
          and q["center_thickness"]["status"] == "pass"
          and q["center_thickness"]["value"] == min(x["center_thickness"] for x in e), q)


def glass_swaps(tmp: Path) -> None:
    server.open_lens("cv_lens:dbgauss")
    before = lens_as_commands(tmp / "b.seq")
    r = server.replace_glass("STIM5_OHARA", old="F15_SCHOTT")
    names = [s["glass"] for s in server.get_surface_table()["surfaces"]]
    check("F15 replaced on both its surfaces", r["ok"] and [x["surface"] for x in r["replaced"]] == [4, 7]
          and names[4] == names[7] == "STIM5_OHARA" and "F15_SCHOTT" not in names, r)
    check("the focal length before and after", close(r["first_order"]["before"]["efl"], 100.0, 1e-3)
          and close(r["first_order"]["after"]["efl"], 99.45, 1e-3), r.get("first_order"))
    r = server.replace_glass("F15_SCHOTT", surfaces=[4, 7])
    check("and back, by surface numbers: the lens is the same", r["ok"] and before == lens_as_commands(tmp / "b.seq"), r)
    r = server.replace_glass("NOSUCHGLASS_OHARA", old="F15")
    check("a glass CODE V does not know changes nothing", not r["ok"] and before == lens_as_commands(tmp / "b.seq"), r)

    server.run_command("PIK GLA S10 S1")
    piked = lens_as_commands(tmp / "b.seq")
    r = server.replace_glass("NSK16_SCHOTT", surfaces=[1])
    check("a surface that follows through a pickup is named", r["ok"]
          and [x["surface"] for x in r.get("also_changed", [])] == [10], r)
    check("the pickup was set", "PIK" in piked, piked[-600:])

    server.open_lens("cv_lens:orapho20")
    r = server.replace_glass("NBK7_SCHOTT", surfaces=[1, 3])
    check("on a zoom lens, at every zoom position", r["ok"]
          and all(server.evaluate(f"(GLA S{s} Z{z})")["value"] == "NBK7" for s in (1, 3) for z in (1, 2)), r)


def sweep(part: str) -> None:
    k, n = (int(x) for x in part.split("/"))
    names = sorted(p.stem for p in (server.reference.find_install_dir() / "lens").glob("*.len"))[k - 1::n]
    seen: Counter = Counter()
    reasons: Counter = Counter()
    slowest = (0.0, "")
    for name in names:
        r = server.open_lens(f"cv_lens:{name}")
        started = time.monotonic()
        r = server.check_manufacturability()
        slowest = max(slowest, (time.monotonic() - started, name))
        if not r["ok"] or r["errors"] or r["warnings"]:
            check(f"{name}: no error or stray warning", False, r)
            continue
        never = [e for e in r["elements"] if e["status"] == "ok" and e["edge_thickness"] is None]
        called_fine = r["verdict"] == "pass" and r["not_judged"] or r["not_judged"] and "Not judged" not in r["summary"]
        check(f"{name}: {r['verdict']} {r['counts']}", not never and not called_fine, [never, r["not_judged"]])
        for i in r["cemented_interfaces"]:
            seen[f"cemented: {i['form']} {i['status']}"] += 1
        for f in r["findings"]:
            print(f"       {f['severity']:<13}{f['what']:<23}{f['surfaces']} {f['value']:.4g} (limit {f['limit']:.4g})")
        for what, severity in {(f["what"], f["severity"]) for f in r["findings"]}:
            seen[f"{what} {severity}"] += 1
        seen["any beyond_limit"] += any(f["severity"] == "beyond_limit" for f in r["findings"])
        seen["any finding but near_limit"] += any(f["severity"] != "near_limit" for f in r["findings"])
        seen["any impossible"] += any(f["severity"] == "impossible" for f in r["findings"])
        seen[f"verdict {r['verdict']}"] += 1
        for x in r["not_judged"]:
            reasons["".join("#" if c.isdigit() else c for c in x["reason"])[:110]] += 1
    print(f"\n{len(names)} lenses; lenses with each finding:", json.dumps(dict(seen.most_common()), indent=1))
    print("not judged:", json.dumps(dict(reasons.most_common()), indent=1), "\nslowest check:", slowest)


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="codev-mfg-", dir=str(Path.home() / "codev-mcp")))
    server.engine = CodeVEngine(start_dir=str(tmp))
    try:
        if "--sweep" in sys.argv:
            rest = sys.argv[sys.argv.index("--sweep") + 1:]
            sweep(rest[0] if rest else "1/1")
        else:
            thicknesses(tmp)
            cemented()
            what_the_optimizer_holds()
            spec_sheet()
            glass_swaps(tmp)
    finally:
        server.stop_session()
        for _ in range(20):  # CODE V keeps its starting directory open briefly after stopping
            shutil.rmtree(tmp, ignore_errors=True)
            if not tmp.exists():
                break
            time.sleep(0.5)
    print("\nMANUFACTURABILITY TEST", f"FAILED: {failures}" if failures else "PASSED")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
