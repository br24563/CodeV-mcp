"""Exercise set_asphere, set_decenter and their values as variables against a live engine.

    .venv\\Scripts\\python.exe scripts\\asphere_test.py
    .venv\\Scripts\\python.exe scripts\\asphere_test.py --sweep [K/N]

Checks the edits by their physics: a parabolic mirror focuses an axial beam to
a point, sags agree with the surface equations worked out here, a fold mirror
leaves the image as it was. Checks that what is undone or refused leaves the
lens identical, as CODE V writes it out, and that an optimization finds the
parabola by itself. Takes a CODE V licence seat for about a minute.

--sweep reads every sample lens, or part K of N (1/2 and 2/2 can run side by
side, each with a seat), and compares each shape and decenter with CODE V's
database at every zoom position and with its own listing.
"""

import json
import math
import re
import shutil
import sys
import tempfile
import time
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from codev_mcp import server, terms  # noqa: E402
from codev_mcp.engine import CodeVEngine  # noqa: E402

failures: list[str] = []
folder = Path()


def check(label: str, condition: bool, detail=None) -> None:
    print(("ok   " if condition else "FAIL ") + label, flush=True)
    if not condition:
        failures.append(label)
        if detail is not None:
            print("     " + json.dumps(detail, default=str)[:1800])


def close(a, b, rel=1e-9, floor=1e-12) -> bool:
    return isinstance(a, (int, float)) and math.isclose(a, b, rel_tol=rel, abs_tol=floor)


def value(expression: str):
    return server.evaluate(expression).get("value")


def written() -> str:
    """The whole lens as CODE V writes it: shapes, variables, solves, pickups, zooms and tolerances included."""
    path = folder / "written.seq"
    r = server.run_command(f'WRL "{path}"')
    text = path.read_text(encoding="utf-8", errors="replace") if r["ok"] else json.dumps(r)
    path.unlink(missing_ok=True)
    return "\n".join(line for line in text.splitlines() if not line.startswith("RDM"))


def spot() -> float:
    return server.get_rms_spot()["results"][0]["rms_spot_diameter"]


# -- the surface equations, by hand ---------------------------------------------


def base(radius: float, conic: float, r: float) -> float:
    c = 1 / radius
    return c * r * r / (1 + math.sqrt(1 - (1 + conic) * c * c * r * r))


def by_hand(shape: str, radius: float, conic: float, coefficients: dict[str, float], norm: float, r: float) -> float:
    if shape in ("even_asphere", "odd_asphere", "conic"):
        return base(radius, conic, r) + sum(a * r ** int(name[2:]) for name, a in coefficients.items())
    x = (r / norm) ** 2
    if shape == "qcon":  # Forbes 2007: u^4 times Q0 = 1, Q1 = -(5 - 6x)
        return base(radius, conic, r) + x * x * (coefficients.get("Q0", 0) - coefficients.get("Q1", 0) * (5 - 6 * x))
    # Qbfs: u^2 (1 - u^2) over the cosine of the sphere's slope, times Q0 = 1, Q1 = (13 - 16x) / sqrt(19)
    total = coefficients.get("Q0", 0) + coefficients.get("Q1", 0) * (13 - 16 * x) / math.sqrt(19)
    return base(radius, 0, r) + x * (1 - x) / math.sqrt(1 - (r / radius) ** 2) * total


def aspheres() -> None:
    radius = 21.48138  # surface 1 of the triplet
    for shape, conic, coefficients in (
            ("conic", -2.5, {}),
            ("even_asphere", -0.5, {"r^4": 1.2345678901234e-6, "r^6": -3e-9, "r^12": 2e-14, "r^20": -1e-22}),
            ("odd_asphere", 0.7, {"r^1": 1e-4, "r^2": -1e-5, "r^3": 2e-5, "r^4": -4e-7, "r^15": 1e-16, "r^30": 1e-29}),
            ("qcon", -1.0, {"Q0": 3e-3, "Q1": -2e-4}),
            ("qbfs", 0.0, {"Q0": 2e-3, "Q1": 5e-4})):
        server.open_lens("cv_lens:cooke1")
        start = written()
        q = shape.startswith("q")
        r = server.set_asphere(1, conic=None if shape == "qbfs" else conic, coefficients=coefficients, shape=shape,
                               normalization_radius=7.5 if q else None)
        got = r.get("after", {})
        check(f"{shape} set and read back", r["ok"] and not r["warnings"] and got["type"] == shape
              and got.get("coefficients", {}) == coefficients and got.get("conic", 0.0) == conic, r)
        sags = [(value(f"SAGF(1,1,0,{h})"), by_hand(shape, radius, conic, coefficients, 7.5, h)) for h in (1, 3, 5, 6.9)]
        check(f"... its sag is the one worked out by hand ({sags[-1][0]:.9f} at 6.9)", all(close(a, b, 1e-12) for a, b in sags), sags)
        check("... and so is the one in the result", close(r["sag"]["sag"], by_hand(shape, radius, conic, coefficients, 7.5, 7), 1e-9)
              and close(r["sag"]["without_asphere"], base(radius, 0, 7)), r["sag"])
        row = server.get_surface_table()["surfaces"][1]
        check("... the surface table shows the same", row["shape"] == got and "decenter" not in row, row)
        r = server.set_asphere(1, shape="sphere")
        check("... turning back needs discard", not r["ok"] and "discard" in r["error_detail"], r)
        r = server.set_asphere(1, shape="sphere", discard=True)
        check("... which gives the lens from before, identical", r["ok"] and not r["warnings"] and written() == start, r)

    server.set_asphere(1, conic=-1, coefficients={"r^4": 1e-6})
    server.set_variables([server.VariableChange(surface=1, parameter=p, vary=True) for p in ("radius", "conic", "r^4")])
    even = written()
    r = server.set_asphere(1, shape="odd_asphere")
    names = {v.get("name", v["parameter"]) for v in server.list_variables()["variables"] if v["surface"] == 1}
    check("even to odd keeps values and variables", r["ok"] and r["after"].get("coefficients") == {"r^4": 1e-6}
          and names == {"radius", "conic", "r^4"}, (r, sorted(names)))
    r = server.set_asphere(1, shape="even_asphere")
    check("... and back again is identical", r["ok"] and written() == even, r)
    r = server.set_asphere(1, conic=30)
    check("a conic that ends inside the aperture is a warning", r["ok"] and r["sag"]["sag"] is None
          and any("does not" in w for w in r["warnings"]), r)

    server.open_lens("cv_lens:bindoub")
    start = written()
    r = server.set_asphere(2, conic=-0.3)
    check("a diffractive surface keeps its phase when it becomes a conic", r["ok"]
          and value("(HCO S2 C1)") == server.evaluate("(HCO S2 C1)")["value"] != 0, r)
    server.set_asphere(2, shape="sphere", discard=True)
    check("... and is identical when it is a sphere again", written() == start)


def refusals() -> None:
    """What CODE V would accept, or fail half-way: refused, with the lens identical."""
    def refused(label: str, r: dict, *words: str) -> None:
        check(f"refused: {label}", not r["ok"] and all(w in r["error_detail"] for w in words) and written() == start, r)

    server.open_lens("cv_lens:cooke1")
    server.run_command("ASP S1; A S1 1E-7; ASP S6; PIK A S6 S1 -1")
    start = written()
    refused("dropping the source of a pickup, half-way", server.set_asphere(1, shape="conic", discard=True), "PIK", "as it was")
    server.open_lens("cv_lens:cooke1")
    server.run_command("EPD 11.1; DEL PIM; CUY S6 UMY -0.111; ASP S1; K S1 -1; A S1 1E-7; ASP S6; PIK A S6 S1 -1; ADE S4 3; RET S5 S4; "
                       "ZOO 3; ZOO K S1 -1 -2 -3; ZOO ADE S4 1 2 3; DLT S1..5 0.05")
    start = written()
    refused("a zoomed conic", server.set_asphere(1, conic=-1.5), "zoomed")
    refused("a type that would lose the zoom positions", server.set_asphere(1, shape="odd_asphere"), "zoomed")
    refused("a picked-up coefficient", server.set_asphere(6, coefficients={"r^4": 1e-6}), "pickup")
    refused("a type that would lose them, although it has a conic too", server.set_asphere(1, shape="conic", discard=True), "zoomed")
    refused("a zoomed tilt", server.set_decenter(4, tilt_alpha=5), "zoomed")
    refused("a tilt on a returning surface", server.set_decenter(5, tilt_alpha=5), "returns to surface 4")
    refused("a return that drops tilts", server.set_decenter(4, "return", return_to=2), "tilt_alpha")
    refused("a bend that does not reflect", server.set_decenter(3, "bend", tilt_alpha=45), "does not reflect")
    vary = lambda s, p: server.set_variables([server.VariableChange(surface=1, parameter="r^4", vary=True),  # noqa: E731
                                              server.VariableChange(surface=s, parameter=p, vary=True)])
    refused("varying a picked-up coefficient", vary(6, "r^4"), "pickup")
    refused("varying a tilt of a returning surface", vary(5, "tilt_alpha"), "return")
    refused("varying what a sphere does not have", vary(2, "conic"), "set_asphere")
    refused("varying glass in air, half-way", vary(2, "glass"), "as it was")
    r = server.get_surface_table()
    if "shapes_unread" in r:
        return check("the table can be read", False, r)
    check("the table gives every zoom position and the pickup", r["surfaces"][1]["shape"]["zoomed"] == {"conic": [-1.0, -2.0, -3.0]}
          and r["surfaces"][4]["decenter"]["zoomed"] == {"tilt_alpha": [1.0, 2.0, 3.0]}
          and r["surfaces"][6]["shape"]["pickups"] and r["surfaces"][5]["decenter"]["return_to"] == 4, r["surfaces"])
    r = server.set_asphere(1, coefficients={"r^4": 5e-7})
    check("a coefficient beside a zoomed conic can change, and its pickup follows", r["ok"]
          and r["also_changed"][0]["after"]["shape"]["coefficients"] == {"r^4": -5e-7}
          and r["after"]["zoomed"] == {"conic": [-1.0, -2.0, -3.0]}, r)
    r = server.set_asphere(6, conic=-0.2)
    check("a curvature solve survives", r["ok"] and value("(TYP SOL CUY S6)") == "UMY", r)
    r = vary(1, "conic")
    check("a zoomed conic varies at every position", r["ok"] and {"surface": 1, "parameter": "K", "code": "KC S1", "name": "conic",
          "zooms": [1, 2, 3]} in server.list_variables()["variables"], r)


def decenters() -> None:
    def fresh() -> str:
        server.open_lens("cv_lens:cooke1")
        return written()

    start = fresh()
    gap, z4 = value("(THI S4)"), 2.0 + 5.26 + 1.25
    y, a = 1.5, math.radians(10)
    out = z4 + gap * math.cos(a)
    expected = {  # of surface 5, worked out by hand: a tilt by alpha turns +z toward +y
        "basic": (y + gap * math.sin(a), out, 10), "decenter_and_return": (0, z4 + gap, 0),
        "reverse": None}
    for kind, where in expected.items():
        r = server.set_decenter(4, kind, decenter_y=y, tilt_alpha=10)
        after = r.get("next_surface", {}).get("after", {})
        check(f"{kind} set and read back", r["ok"] and r["after"]["kind"] == kind and r["after"]["tilt_alpha"] == 10, r)
        if where:
            check("... the next surface stands where it should", all(close(after[k], v, floor=1e-9) for k, v in zip(("y", "z", "alpha"), where)),
                  (after, where))
    # A basic decenter, undone by the same values in reverse on a dummy at the same place.
    server.open_lens("cv_lens:cooke1")
    server.insert_surface(5)
    server.set_decenter(4, "basic", decenter_y=y, tilt_alpha=10)
    server.run_command("THI S5 (THI S4); THI S4 0")
    server.set_decenter(5, "reverse", decenter_y=y, tilt_alpha=10)
    place = [value(f"({item} S6 G1)") for item in ("YSC", "ZSC", "ASC")]
    check("reverse undoes a basic decenter with the same values", all(close(p, q, floor=1e-9) for p, q in zip(place, (0, z4 + gap, 0))), place)
    fresh()
    for name, axis, sign in (("tilt_alpha", "y", 1), ("tilt_beta", "x", -1)):
        r = server.set_decenter(4, "basic", **{"tilt_alpha": 0, "tilt_beta": 0, name: 10})
        check(f"positive {name} turns the axis toward {'+' if sign > 0 else '-'}{axis}",
              r["ok"] and close(r["next_surface"]["after"][axis], sign * gap * math.sin(a)), r)
    server.set_decenter(4, "basic", tilt_alpha=0, tilt_beta=0, tilt_gamma=90)
    r = server.set_decenter(5, "basic", decenter_x=1)
    check("positive tilt_gamma turns +x toward +y", r["ok"] and close(value("(YSC S5 G1)"), 1.0), value("(YSC S5 G1)"))
    r = server.set_decenter(5, "return", return_to=2, discard=True)
    check("a return stands where the other surface does", r["ok"] and r["discarded"] == {"decenter_x": 1.0}
          and close(value("(ZSC S5 G1)"), 2.0) and close(value("(CSC S5 G1)"), 0.0), r)
    server.set_decenter(5, "basic")
    check("a returning surface can be made basic", value("(TYP DEC S5)") == "DDA")
    server.set_decenter(5, "none")
    r = server.set_decenter(4, "none")
    check("without its decenters the lens is identical, tolerances included", r["ok"] and written() == start, r)
    r = server.set_decenter(7, tilt_alpha=2)
    check("the image is tilted as decenter-and-return", r["ok"] and r["after"]["kind"] == "decenter_and_return", r)
    r = server.set_decenter(0, tilt_beta=2)
    check("... and so is the object", r["ok"] and r["after"]["kind"] == "decenter_and_return", r)
    server.set_decenter(0, "none")
    server.set_decenter(7, "none")
    check("... and both can be undone", written() == start)


def mirrors() -> None:
    server.run_command("LEN NEW; TIT 'Mirror'; DIM M; EPD 50; WL 550; YAN 0; SO 0 1E13; S1 0 100; STO; S2 -400 -200 REFL; SI 0 0")
    sphere = spot()
    r = server.set_asphere(2, conic=-1)
    parabola = spot()
    check(f"a parabolic mirror focuses to a point (RMS {sphere:.3g} mm as a sphere, {parabola:.2g} mm)", r["ok"]
          and sphere > 1e-2 and parabola < 1e-9 and close(r["sag"]["sag"], -25 ** 2 / 800, 1e-6), r)
    parabola_lens = written()

    # The optimizer should find the same constant, and the report must keep its digits.
    server.set_asphere(2, conic=0)
    r = server.optimize(variables=[server.VariableChange(surface=2, parameter="conic", vary=True)], cycles=30,
                        min_improvement=0.0001)
    moved = r.get("variables", {}).get("S2 K", {})
    check(f"optimize finds the parabola ({moved.get('after')})", r["ok"] and moved.get("name") == "conic"
          and moved["before"] == 0.0 and close(moved["after"], -1.0, 1e-4) and moved["after"] == value("(K S2)"), r)
    server.set_asphere(2, coefficients={"r^4": 0, "r^6": 0}, conic=0)
    r = server.optimize(variables=[server.VariableChange(surface=2, parameter="conic", vary=False),
                                   server.VariableChange(surface=2, parameter="r^4", vary=True),
                                   server.VariableChange(surface=2, parameter="r^6", vary=True)], cycles=30, min_improvement=0.0001)
    moved = {v.get("name"): v["after"] for v in r.get("variables", {}).values()}
    # Beside the sphere, a parabola lacks its r^4 / (8 R^3) and r^6 / (16 R^5).
    check(f"... or its first coefficient ({moved})", r["ok"] and close(moved.get("r^4"), 1 / (8 * 400 ** 3), 0.02)
          and moved["r^4"] == value("(A S2)") and moved["r^6"] == value("(B S2)") != 0, r)

    server.run_command("FRZ SA")
    server.set_asphere(2, shape="conic", conic=-1, discard=True)
    server.set_variables([])
    check("the parabola again, identical", written() == parabola_lens)
    server.insert_surface(3)
    server.run_command("THI S2 -120; RMD S3 REFL; THI S3 80")
    r = server.set_decenter(3, "bend", tilt_alpha=45)
    after = r.get("next_surface", {}).get("after", {})
    check("a 45 degree bend folds the axis by 90 degrees", r["ok"] and close(after.get("y"), 80) and close(after.get("z"), -20)
          and close(after.get("alpha"), 90), r)
    check(f"... and leaves the image a point (RMS {spot():.2g} mm)", spot() < 1e-9)
    r = server.optimize(variables=[server.VariableChange(surface=3, parameter="tilt_alpha", vary=True)], cycles=3)
    check("a tilt can vary, and is reported", r.get("variables", {}).get("S3 ADE", {}).get("name") == "tilt_alpha"
          and close(r["variables"]["S3 ADE"]["before"], 45.0), r)


def manufacturability() -> None:
    server.open_lens("cv_lens:cooke1")
    server.set_asphere(1, shape="odd_asphere", conic=-1, coefficients={"r^3": 1e-4})
    r = server.check_manufacturability()
    e = r["elements"][0]
    h1, h2 = e["clear_semi_diameter"]
    full = max(h1, h2)
    edge = 2.0 - by_hand("odd_asphere", 21.48138, -1, {"r^3": 1e-4}, 1, full) + base(-124.1, 0, full)
    check(f"the edge of an odd asphere is as by hand ({edge:.6f} mm)", close(e["edge_thickness"], edge, 1e-9), e)


# -- every sample lens ----------------------------------------------------------


def listing() -> dict[int, dict[str, str]]:
    """Surface -> item -> the number in CODE V's own listing (LIS), as printed."""
    text = server.run_command("LIS")["output"].split("SPECIFICATION DATA")[0]
    last, stop = int(value("(NUM S)")), int(value("(STO)"))
    out: dict[int, dict[str, str]] = {}
    current: dict[str, str] = {}
    for line in text.splitlines():
        if m := re.match(r"^\s*>?\s*(OBJ|STO|IMG|\d+):", line):
            label = m.group(1)
            current = out.setdefault({"OBJ": 0, "IMG": last, "STO": stop}.get(label) if not label.isdigit() else int(label), {})
        else:
            current.update(re.findall(r"\b([A-Z]{1,3})\s*:\s*(-?[\d.]+(?:E[+-]\d+)?)", line))
    return out


def sweep(part: str) -> None:
    k, n = (int(x) for x in part.split("/"))
    names = sorted(p.stem for p in (Path(server.reference.find_install_dir() or "C:/CODEV202503") / "lens").glob("*.len"))[k - 1::n]
    seen: Counter = Counter()
    for lens in names:
        r = server.open_lens(f"cv_lens:{lens}")
        table = server.get_surface_table()
        if not table["ok"] or "shapes_unread" in table:
            check(f"{lens}: shapes read", False, {k: v for k, v in table.items() if k != "surfaces"})
            continue
        rows = table["surfaces"]
        zooms = int(server.engine.counts()["zooms"])

        def types(ops) -> dict:
            last = len(rows) - 1
            return {"types": [[str(ops.eva(f"(TYP {t} {'SO' if s == 0 else 'SI' if s == last else f'S{s}'})")) for t in ("SUR", "DEC")]
                              for s in range(last + 1)]}
        types_ = server.engine.with_ops(types)["types"]
        wrong = [s for s, (sur, dec) in enumerate(types_)
                 if ("shape" in rows[s]) != (sur != "SPH") or rows[s].get("shape", {}).get("codev_type", "SPH") != sur
                 or rows[s].get("decenter", {}).get("codev_kind", "") != dec]
        if wrong:
            check(f"{lens}: types and kinds as in CODE V", False, [(s, types_[s], rows[s]) for s in wrong[:3]])
        shaped = [s for s in rows if "shape" in s or "decenter" in s]
        if not shaped:
            continue
        printed, problems, compared = listing(), [], 0
        for row in shaped:
            s = row["surface"]
            q = "SO" if s == 0 else "SI" if s == len(rows) - 1 else f"S{s}"
            shape, dec = row.get("shape", {}), row.get("decenter", {})
            seen[shape.get("codev_type", "SPH")] += 1
            seen[dec.get("codev_kind", "no decenter")] += 1
            items = {**({} if shape.get("type") == "other" else dict(terms.places(shape.get("codev_type", "SPH")))),
                     **({name: (item, "") for name, item in terms.DECENTERS.items()} if dec else {})}
            said = {**shape, **shape.get("coefficients", {}), **dec}
            zoomed = {**shape.get("zoomed", {}), **dec.get("zoomed", {})}
            wanted = {(name, z): f"({item} {q} {coefficient + ' ' if coefficient else ''}Z{z})"
                      for name, (item, coefficient) in items.items() for z in range(1, zooms + 1)}
            real = server.engine.with_ops(lambda ops: {"v": {key: ops.eva(x) for key, x in wanted.items()}})["v"]
            compared += len(real)
            for name, (item, coefficient) in items.items():
                shown = zoomed.get(name, [said.get(name, 0.0)] * zooms)
                problems += [(s, name, z, shown[z - 1], real[(name, z)]) for z in range(1, zooms + 1)
                             if not close(shown[z - 1], real[(name, z)], 1e-12, 0.0)]
                text = printed.get(s, {}).get(item)
                # Decenters are printed with 6 decimals, coefficients with 6 digits.
                if text is not None and not close(shown[0], float(text), 1e-5, 6e-7 if "E" not in text else 0.0):
                    problems.append((s, name, "listing", shown[0], text))
                seen["values found in the listing"] += text is not None
            if shape.get("type") == "other":
                for name, shown in shape["values"].items():
                    if not close(shown, value(f"({name} {q})"), 1e-12, 0.0):
                        problems.append((s, name, shown, value(f"({name} {q})")))
        check(f"{lens}: {len(shaped)} surfaces, {compared} values as in CODE V's database and listing", not problems, problems[:8])
    print(f"\n{len(names)} lenses:", json.dumps(dict(seen.most_common()), indent=1))


def main() -> int:
    global folder
    folder = Path(tempfile.mkdtemp(prefix="codev-asphere-"))
    server.engine = CodeVEngine(start_dir=str(folder), idle_seconds=None)
    print("testing", Path(server.__file__).parent)
    try:
        if "--sweep" in sys.argv:
            rest = sys.argv[sys.argv.index("--sweep") + 1:]
            sweep(rest[0] if rest else "1/1")
        else:
            for part in (aspheres, refusals, decenters, mirrors, manufacturability):
                print(f"\n-- {part.__name__}")
                part()
            check("no temporary file is left behind", not [p for p in folder.rglob("*") if re.match(r"before-|variables-", p.name)],
                  [str(p) for p in folder.rglob("*")])
    finally:
        server.engine.shutdown()
        server.engine.stop()
        for _ in range(20):  # CODE V keeps its starting directory open briefly after stopping
            shutil.rmtree(folder, ignore_errors=True)
            if not folder.exists():
                break
            time.sleep(0.5)
    print("\nASPHERE TEST", f"FAILED: {failures}" if failures else "PASSED")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
