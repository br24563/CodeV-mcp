"""Exercise zoom positions against a live engine: set_zoom, the refusals of the other tools, optimize per position.

    .venv\\Scripts\\python.exe scripts\\zoom_test.py [PART ...]
    .venv\\Scripts\\python.exe scripts\\zoom_test.py --sweep [K/N]

Parts, all of them by default:
  build       a zoom made from the Cooke triplet, edited and taken back
  surfaces    every kind of value on a surface zoomed, changed at one position
              and made the same again
  system      the same for fields, wavelengths, aperture, stop, glass and solve
  refusals    no other tool overwrites a zoomed value
  optimize    a focal length for each position, weights, variables at some
  varied      the other kinds of variable at one position
Each takes a CODE V licence seat for about a minute. They can run side by side
if they do not start at the same moment.

--sweep compares what is read of every sample lens that is zoomed with CODE V's
own listing and database, and edits each and takes it back. For the others it
checks that nothing about zoom appears. It takes part K of N.
"""

import json
import math
import re
import shutil
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from codev_mcp import server  # noqa: E402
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


def zoom(changes=None, **given) -> dict:
    return server.set_zoom(changes=changes and [server.ZoomChange(**c) for c in changes], **given)


def vary(changes) -> dict:
    return server.set_variables([server.VariableChange(**c) for c in changes])


def aut(constraints=None, variables=None, thickness_limits=None, **given) -> dict:
    return server.optimize(
        constraints=constraints and [server.Constraint(**c) for c in constraints],
        variables=variables and [server.VariableChange(**v) for v in variables],
        thickness_limits=thickness_limits and server.ThicknessLimits(**thickness_limits), **given)


def triplet(positions: int = 0) -> str:
    server.open_lens("cv_lens:cooke1")
    if positions:
        zoom(positions=positions)
    return written()


def zoomed() -> dict:
    """(parameter, number) -> values, as get_system_data gives them."""
    return {(v["parameter"], v.get("surface", v.get("field", v.get("wavelength", 0)))): v["values"]
            for v in server.get_system_data().get("zoom", {}).get("values", [])}


def close(a, b, rel: float = 1e-9, slack: float = 1e-9) -> bool:
    if isinstance(a, (list, tuple)):
        return len(a) == len(b) and all(close(x, y, rel, slack) for x, y in zip(a, b))
    return math.isclose(a, b, rel_tol=rel, abs_tol=slack) if isinstance(a, float) and isinstance(b, (int, float)) else a == b


# -- a zoom made from a fixed lens ------------------------------------------------


def build() -> None:
    start = triplet()
    check("a lens without zoom says nothing about it", "zoom" not in server.get_system_data()
          and "by_zoom" not in server.get_system_summary() and not any("zoomed" in s for s in server.get_surface_table()["surfaces"]))
    r = zoom(positions=3, titles=["wide", "mid; it's !", "tele"], changes=[
        {"parameter": "thickness", "surface": 2, "values": [5.0, 6.0, 7.0]},
        {"parameter": "thickness", "surface": 4, "values": [4.0, 4.5, 5.25]},
        {"parameter": "paraxial_image_solve", "value": True},
        {"parameter": "field_y", "field": 3, "values": [20.0, 18.0, 16.0]},
        {"parameter": "fno", "values": [4.5, 5.0, 5.6]}], vignetting="recompute")
    check("three positions with moving groups, in one call", r["ok"] and r["zoom_positions"] == {"before": 1, "after": 3}, r)
    check("the focal length of each position is given, and they differ",
          len({f"{x['efl']:.6g}" for x in r["first_order"]["after"]}) == 3 and len(r["first_order"]["before"]) == 1, r["first_order"])
    now = zoomed()
    check("get_system_data gives titles and every value per position", r["zoom"]["titles"] == ["wide", "mid; it's !", "tele"]
          and now[("thickness", 2)] == [5.0, 6.0, 7.0] and now[("paraxial_image_solve", 0)] == [True] * 3
          and close(now[("field_y", 3)], [20.0, 18.0, 16.0]) and now[("fno", 0)] == [4.5, 5.0, 5.6], now)
    check("every position is in focus", all(abs(value(f"(IMD Z{z})") - value(f"(BFL Z{z})")) < 0.1 if value(f"(BFL Z{z})") else True
                                            for z in (1, 2, 3)))
    rows = server.get_surface_table()["surfaces"]
    check("the surface table has them too", rows[2]["zoomed"] == {"thickness": [5.0, 6.0, 7.0]} and "zoomed" not in rows[1], rows[2])
    s = server.get_system_summary()
    check("the summary has the first order at each position", [x["title"] for x in s["by_zoom"]] == ["wide", "mid; it's !", "tele"]
          and close([x["efl"] for x in s["by_zoom"]], [value(f"(EFL Z{z})") for z in (1, 2, 3)]), s.get("by_zoom"))

    lens = written()
    shown = {z: server.plot("layout", zoom=z)[0] for z in (None, 2)}
    check("a layout of every position, or of one, and the lens identical", [len(p["images"]) for p in shown.values()] == [3, 1]
          and [i["zoom"] for i in server.plot("mtf")[0]["images"]] == [1, 2, 3]
          and not server.plot("layout", zoom=4)[0]["ok"] and written() == lens, shown)
    r = zoom(changes=[{"parameter": "thickness", "surface": 2, "value": 6.5, "position": 2}])
    check("one position changes and the others stay", r["ok"] and zoomed()[("thickness", 2)] == [5.0, 6.5, 7.0], r)
    check("the image distance that followed is reported", [x["parameter"] for x in r.get("also_changed", [])] == ["thickness"]
          and r["also_changed"][0]["surface"] == 6, r.get("also_changed"))
    before = written()
    r = zoom(changes=[{"parameter": "thickness", "surface": 4, "value": 9.0, "position": 1},
                                 {"parameter": "glass", "surface": 1, "values": ["NBK7_SCHOTT", "NOSUCHGLASS", "NBK7_SCHOTT"]}])
    check("a change that fails part-way leaves the lens identical", not r["ok"] and written() == before, r)
    for label, args in {
        "a value where a solve holds it": {"changes": [{"parameter": "thickness", "surface": 6, "value": 40.0, "position": 2}]},
        "a position that is not there": {"changes": [{"parameter": "thickness", "surface": 2, "value": 4.0, "position": 4}]},
        "too few values": {"changes": [{"parameter": "thickness", "surface": 2, "values": [4.0, 5.0]}]},
        "one position of another kind of aperture": {"changes": [{"parameter": "epd", "value": 9.0, "position": 2}]},
        "removing every position": {"remove_positions": [1, 2, 3]},
    }.items():
        r = zoom(**args)
        check(f"refused, lens identical: {label}", not r["ok"] and written() == before, r)

    r = zoom(copy_position=1)
    check("a copy of position 1 comes after it", r["ok"] and zoomed()[("thickness", 2)] == [5.0, 5.0, 6.5, 7.0]
          and "also_changed" not in r, r)
    r = zoom(positions=5)
    check("one more repeats the last", r["ok"] and zoomed()[("thickness", 2)] == [5.0, 5.0, 6.5, 7.0, 7.0], r)
    r = zoom(remove_positions=[2, 5])
    lost = {p["position"]: {(v["parameter"], v.get("surface")): v["value"] for v in p["values"]} for p in r["lost"]["positions"]}
    check("removing positions says what is lost", r["ok"] and set(lost) == {2, 5} and lost[2][("thickness", 2)] == 5.0
          and lost[5][("thickness", 2)] == 7.0 and written() == before, r.get("lost"))

    r = zoom(changes=[{"parameter": "thickness", "surface": 4, "value": 4.69}])
    check("one value for all is no longer zoomed, and says what it was", r["ok"] and ("thickness", 4) not in zoomed()
          and r["lost"]["values"] == [{"parameter": "thickness", "surface": 4, "values": [4.0, 4.5, 5.25]}], r.get("lost"))
    r = zoom(positions=1)
    check("back to one position", r["ok"] and r["zoom"] is None and len(r["lost"]["positions"]) == 2
          and "zoom" not in server.get_system_data(), r)
    server.set_surface(2, thickness=5.26)
    server.set_aperture("fno", 4.5)
    server.set_fields([0.0, 14.0000000977, 20.0000001396], vignetting="keep")
    server.run_command("tit 'Cooke Triplet f/4.5'; VUY 0 0 0; VLY 0 0 0; VUX 0 0 0; VLX 0 0 0")
    wanted = [line for line in start.splitlines() if not line.startswith(("VUY", "VLY", "VUX", "VLX", "TITLE", "UID"))]
    now = [line for line in written().splitlines() if not line.startswith(("VUY", "VLY", "VUX", "VLX", "TITLE", "UID"))]
    check("undone, it is the triplet again, as CODE V writes it", now == wanted, sorted(set(now) ^ set(wanted)))


# -- every kind of value ----------------------------------------------------------


def every_kind(cases: list) -> None:
    for about, values, single, expression in cases:
        label = " ".join(str(v) for v in about.values())
        start = written()

        def real() -> list:
            return [value(expression.format(z)) for z in (1, 2, 3)]

        old = real()
        want = [o if v is None else 1e18 if about["parameter"] == "radius" and v == 0 else v for o, v in zip(old, values)]
        r = zoom(changes=[{**about, "values": values}])
        got = real()
        ok = r["ok"] and all(close(float(a), float(b), 1e-9, 0.0 if about["parameter"] == "r^4" else 1e-9) for a, b in zip(want, got))
        check(f"{label}: a value for each position", ok, [r, want, got])
        shown = next((v for v in r.get("zoom", {}).get("values", []) if all(v.get(k) == x for k, x in about.items())), {})
        check(f"{label}: read by the same name", close([float(v) for v in shown.get("values", [])], [float(v) for v in got], 1e-12, 1e-15), [shown, got])
        third = want[0] if values[0] is not None else 43.5
        r = zoom(changes=[{**about, "value": third, "position": 3}])
        now = real()
        check(f"{label}: position 3 alone", r["ok"] and close(float(now[2]), float(third)) and now[:2] == got[:2], [r, got, now])
        if single is None:
            zoom(changes=[{**about, "value": now[0]}])
            continue
        r = zoom(changes=[{**about, "value": single}])
        gone = all(not all(v.get(k) == x for k, x in about.items()) for v in r.get("zoom", {}).get("values", []))
        check(f"{label}: the same everywhere", r["ok"] and gone and all(close(float(v), float(single)) for v in real())
              and r["lost"]["values"][0]["parameter"] == about["parameter"], r)
        rest = r["zoom"]["values"] if r["ok"] else None
        check(f"{label}: nothing else stays zoomed", rest == [], [rest, sorted(set(written().splitlines()) ^ set(start.splitlines()))])


def surfaces() -> None:
    triplet(3)
    server.set_asphere(5, shape="even_asphere", conic=0.0)
    server.set_asphere(6, shape="odd_asphere")
    server.set_decenter(3, kind="decenter_and_return", tilt_alpha=0.0)
    every_kind([
        ({"parameter": "radius", "surface": 1}, [21.0, 0.0, 23.0], 22.0, "(RDY S1 Z{})"),
        ({"parameter": "thickness", "surface": 0}, [1000.0, 1e11, 3000.0], 2000.0, "(THI S0 Z{})"),
        ({"parameter": "thickness", "surface": 6}, [None, 41.0, 42.0], None, "(THI S6 Z{})"),
        ({"parameter": "clear_aperture", "surface": 1}, [7.0, 8.0, 9.0], 7.5, "(CIR S1 Z{})"),
        ({"parameter": "conic", "surface": 5}, [-1.0, 0.5, 2.0], -0.25, "(K S5 Z{})"),
        ({"parameter": "r^4", "surface": 5}, [1e-7, 1.2345678901e-15, -2e-9], 3e-8, "(A S5 Z{})"),
        ({"parameter": "r^4", "surface": 6}, [1e-7, 2e-8, -2e-9], 3e-8, "(SCO S6 C5 Z{})"),
        ({"parameter": "tilt_alpha", "surface": 3}, [0.0, 0.1, -0.1], 0.05, "(ADE S3 Z{})"),
    ])


def system() -> None:
    triplet(3)
    every_kind([
        ({"parameter": "field_x", "field": 3}, [1.0, 2.0, 3.0], 0.0, "(XAN F3 Z{})"),
        ({"parameter": "field_y", "field": 2}, [10.0, 12.0, 14.0], 13.0, "(YAN F2 Z{})"),
        ({"parameter": "field_weight", "field": 2}, [1.0, 0.5, 0.0], 0.75, "(WTF F2 Z{})"),
        ({"parameter": "vuy", "field": 3}, [0.1, 0.2, 0.3], 0.15, "(VUY F3 Z{})"),
        ({"parameter": "wavelength_weight", "wavelength": 1}, [1.0, 0.0, 3.0], 2.0, "(WTW W1 Z{})"),
        ({"parameter": "reference_wavelength"}, [1.0, 2.0, 3.0], 2.0, "(REF Z{})"),
        ({"parameter": "stop"}, [3.0, 4.0, 3.0], 3.0, "(STO Z{})"),
        ({"parameter": "epd"}, [10.0, 9.0, 8.0], 9.5, "(EPD Z{})"),
        ({"parameter": "fno"}, [4.0, 5.0, 6.0], 4.5, "(FNO Z{})"),
    ])
    r = zoom(changes=[{"parameter": "glass", "surface": 1, "values": ["NBK7_SCHOTT", None, "517.642"]}])
    got = [v for v in r.get("zoom", {}).get("values", []) if v["parameter"] == "glass"]
    check("glasses: a value for each position", r["ok"] and got[0]["values"] == ["NBK7_SCHOTT", "SK16_SCHOTT", "517000.642000"], r)
    r = zoom(changes=[{"parameter": "glass", "surface": 1, "value": "SF6_SCHOTT", "position": 3}])
    check("glasses: one position", r["ok"] and [value(f"(GLA S1 Z{z})") for z in (1, 2, 3)] == ["NBK7", "SK16", "SF6"], r)
    r = zoom(changes=[{"parameter": "glass", "surface": 1, "value": "SK16_SCHOTT"}])
    check("glasses: the same everywhere", r["ok"] and r["zoom"]["values"] == [] and value("(GLA S1 Z3)") == "SK16", r)

    r = zoom(changes=[{"parameter": "paraxial_image_solve", "values": [False, True, True]}])
    check("an image solve at some positions", r["ok"] and zoomed()[("paraxial_image_solve", 0)] == [False, True, True], r)
    r = zoom(changes=[{"parameter": "thickness", "surface": 6, "value": 50.0, "position": 1},
                                 {"parameter": "radius", "surface": 1, "values": [21.0, 22.0, 23.0]}])
    check("the free position takes a value, and the others refocus", r["ok"] and value("(THI S6 Z1)") == 50.0
          and value("(THI S6 Z2)") != value("(THI S6 Z3)"), r)
    r = zoom(changes=[{"parameter": "paraxial_image_solve", "value": False}])
    check("no image solve at any", r["ok"] and ("paraxial_image_solve", 0) not in zoomed(), r)
    triplet(2)
    r = zoom(changes=[{"parameter": "radius", "surface": 1, "values": [21.0, 25.0]}])
    check("an image solve that acts at position 1 only is pointed out", r["ok"] and "position 1 only" in r["zoom"].get("solve_note", ""), r)


# -- the other tools --------------------------------------------------------------


def refusals() -> None:
    triplet(3)
    server.set_asphere(5, conic=0.0)
    server.set_decenter(3, kind="decenter_and_return", tilt_alpha=0.0)
    r = zoom(changes=[
        {"parameter": "thickness", "surface": 2, "values": [5.0, 6.0, 7.0]}, {"parameter": "radius", "surface": 1, "values": [21.0, 22.0, 23.0]},
        {"parameter": "glass", "surface": 1, "values": ["SK16_SCHOTT", "NBK7_SCHOTT", "SK16_SCHOTT"]},
        {"parameter": "clear_aperture", "surface": 1, "values": [7.0, 8.0, 9.0]}, {"parameter": "conic", "surface": 5, "values": [0.0, 0.1, 0.2]},
        {"parameter": "tilt_alpha", "surface": 3, "values": [0.0, 0.1, 0.2]}, {"parameter": "field_y", "field": 3, "values": [20.0, 18.0, 16.0]},
        {"parameter": "fno", "values": [4.5, 5.0, 5.6]}, {"parameter": "stop", "values": [3, 4, 3]},
        {"parameter": "wavelength_weight", "wavelength": 1, "values": [1, 2, 3]}])
    check("a lens with every kind of zoomed value", r["ok"], r)
    before = written()
    for label, call in {
        "set_surface thickness": lambda: server.set_surface(2, thickness=5.5),
        "set_surface radius": lambda: server.set_surface(1, radius=20.0),
        "set_surface glass": lambda: server.set_surface(1, glass="NBK7_SCHOTT"),
        "set_surface mirror": lambda: server.set_surface(1, mirror=True),
        "set_surface clear aperture": lambda: server.set_surface(1, clear_aperture=6.0),
        "set_asphere": lambda: server.set_asphere(5, conic=-1.0),
        "set_decenter": lambda: server.set_decenter(3, tilt_alpha=1.0),
        "set_fields": lambda: server.set_fields([0.0, 10.0]),
        "set_aperture": lambda: server.set_aperture("epd", 9.0),
        "set_wavelengths": lambda: server.set_wavelengths([600.0, 500.0]),
        "set_stop": lambda: server.set_stop(4),
        "replace_glass by surface": lambda: server.replace_glass("SF6_SCHOTT", surfaces=[1, 5]),
        "replace_glass by a glass at another position": lambda: server.replace_glass("SF6_SCHOTT", old="NBK7_SCHOTT"),
    }.items():
        r = call()
        check(f"refused, names set_zoom, lens identical: {label}", not r["ok"] and "set_zoom" in r["error_detail"]
              and "zoomed" in r["error_detail"] and written() == before, r)
    r = server.set_surface(4, thickness=5.0)
    check("a value that is not zoomed can still change", r["ok"] and [value(f"(THI S4 Z{z})") for z in (1, 2, 3)] == [5.0] * 3, r)
    r = server.replace_glass("NSK16_SCHOTT", surfaces=[5])
    check("and a glass", r["ok"] and [value(f"(GLA S5 Z{z})") for z in (1, 2, 3)] == ["NSK16"] * 3, r)
    r = server.delete_surface(5)
    check("deleting a surface gives its zoomed values", r["ok"] and r["deleted"]["zoomed"][0]["parameter"] == "conic", r)
    r = zoom(remove_positions=[1])
    check("removing position 1 keeps the others", r["ok"] and zoomed()[("thickness", 2)] == [6.0, 7.0]
          and zoomed()[("stop", 0)] == [4, 3], r)

    server.open_lens("cv_lens:orapho20")  # zoomed vignetting, fields that are not
    for how in ("clear", "recompute"):
        r = server.set_fields([0.0, 5.0], vignetting=how)
        rows = [value(f"(VUY F{f} Z{z})") for f in (1, 2) for z in (1, 2, 3)]
        check(f"fields that are the same everywhere, vignetting {how}", r["ok"] and not r["errors"]
              and (not any(rows) if how == "clear" else any(abs(v) > 1e-6 for v in rows)), [r, rows])


# -- optimization -----------------------------------------------------------------


def optimize() -> None:
    triplet(3)
    r = zoom(changes=[
        {"parameter": "thickness", "surface": 2, "values": [5.0, 6.0, 7.0]}, {"parameter": "thickness", "surface": 4, "values": [4.0, 5.0, 6.0]},
        {"parameter": "paraxial_image_solve", "value": True}, {"parameter": "epd", "values": [8.0, 8.0, 8.0]}], vignetting="keep")
    check("the start", r["ok"], r)
    r = vary([{"surface": 2, "parameter": "thickness", "vary": True, "zooms": [1, 3]}])
    listed = server.list_variables()
    check("a variable at positions 1 and 3 only", r["ok"] and r["results"][0]["now"] == "variable"
          and {"surface": 2, "parameter": "thickness", "zooms": [1, 3]} in listed["variables"], [r, listed])
    check("list_variables gives the positions of the image solve", {"surface": 6, "parameter": "thickness", "solve": "PIM",
          "zooms": [1, 2, 3]} in listed["solves"], listed["solves"])
    r = vary([{"surface": 2, "parameter": "thickness", "vary": False, "zooms": [3]}])
    check("frozen again at position 3", r["ok"] and {"surface": 2, "parameter": "thickness", "zooms": [1]}
          in server.list_variables()["variables"], r)
    before = written()
    r = vary([{"surface": 1, "parameter": "radius", "vary": True, "zooms": [2]}])
    check("one position of a value that is not zoomed is refused", not r["ok"] and "set_zoom" in r["error_detail"] and written() == before, r)
    r = vary([{"surface": 6, "parameter": "thickness", "vary": True, "zooms": [2]}])
    check("a solve at that position is protected", not r["ok"] and r.get("solve_conflicts") and written() == before, r)
    vary([{"surface": 1, "parameter": "radius", "vary": True}])
    vary([{"surface": 1, "parameter": "radius", "vary": False}])

    targets = [48.0, 50.0, 53.0]
    variables = [{"surface": s, "parameter": "radius", "vary": True} for s in (1, 2, 3, 4, 5, 6)] + [
        {"surface": s, "parameter": "thickness", "vary": True} for s in (2, 4)]
    r = aut(
        constraints=[{"quantity": "EFL", "qualifiers": f"Z{z}", "equals": t} for z, t in enumerate(targets, 1)],
        variables=[{**v, "zooms": None} for v in variables], zoom_weights=[1.0, 2.0, 1.0], cycles=15, min_improvement=0.001,
        thickness_limits={"min_air_axial": 0.5, "min_edge": 0.5})
    check("optimized with a focal length for each position", r["ok"] and [c["status"] for c in r["constraints"]] == ["met"] * 3
          and [c["zoom"] for c in r["constraints"]] == [1, 2, 3], r)
    check("each position's focal length is the one asked for", close([value(f"(EFL Z{z})") for z in (1, 2, 3)], targets, 1e-4), r.get("by_zoom"))
    rows = r["by_zoom"]
    spots = [[x["rms_spot_diameter"] for x in server.get_rms_spot(zoom=z)["results"]] for z in (1, 2, 3)]
    check("before and after at each position, as the analyses give it", [x["weight"] for x in rows] == [1.0, 2.0, 1.0]
          and close([x["rms_spot_diameter"]["after"] for x in rows], spots, 1e-6)
          and all(x["efl"]["before"] != x["efl"]["after"] for x in rows), [rows, spots])
    check("the constraints have their value before", close([c["before"] for c in r["constraints"]], [x["efl"]["before"] for x in rows]))
    check("a zoomed variable is given at each position", {"S2 thickness Z1", "S2 thickness Z2", "S2 thickness Z3", "S1 radius"} <= set(r["variables"]),
          list(r["variables"]))
    r = server.set_requirements([server.Requirement(quantity="efl", target=t, tolerance=0.1, zooms=[z]) for z, t in enumerate(targets, 1)])
    sheet = server.check_requirements()
    check("the spec sheet has a focal length for each position", r["ok"] and [x["status"] for x in sheet["requirements"]] == ["pass"] * 3, sheet)

    r = aut(constraints=[{"quantity": "OAL", "max": 1.0 + value("(OAL Z1)")}], cycles=1)
    check("a constraint without a position is said to hold at position 1 only", "OAL" in r.get("zoom_note", ""), r.get("zoom_note"))

    # The weights: what AUT says it used, with the lens's field weights in them.
    server.run_command("WTF 1 0.5 2")
    listing = aut(zoom_weights=[1.0, 3.0, 0.0], cycles=1)
    text = server.engine.with_ops(lambda ops: {"text": server.engine.command_output()})["text"]
    used = [[float(x) for x in m.split()] for m in re.findall(r"WTX F\d+((?:\s+[\d.]+){3})", text)[:3]]
    check("position weights multiply the field weights", listing["ok"] and used == [[1.0, 3.0, 0.0], [0.5, 1.5, 0.0], [2.0, 6.0, 0.0]], used)
    check("they are not left in the lens", ("field_weight", 1) not in zoomed())
    before = written()
    try:
        r = aut(variables=[{"surface": 3, "parameter": "thickness", "vary": True, "zooms": None}], zoom_weights=[1.0])
    except ValueError as exc:
        r = {"ok": False, "error_detail": str(exc)}
    check("a wrong number of weights changes nothing", not r["ok"] and "3" in r["error_detail"] and written() == before, r)


def varied() -> None:
    """Every other kind of variable at one position, and a finite object with its NA."""
    triplet(3)
    server.set_asphere(5, shape="even_asphere", conic=0.0)
    server.set_asphere(6, shape="odd_asphere")
    server.set_decenter(3, kind="decenter_and_return", tilt_alpha=0.0)
    kinds = [("conic", 5), ("r^6", 5), ("r^4", 6), ("tilt_alpha", 3), ("radius", 1)]
    r = zoom(changes=[{"parameter": p, "surface": s, "values": [21.0, 22.0, 23.0] if p == "radius" else [0.0, 0.0, 0.0]} for p, s in kinds]
             + [{"parameter": "glass", "surface": 1, "values": ["SK16_SCHOTT", "NBK7_SCHOTT", "SK16_SCHOTT"]}])
    check("asphere, tilt, radius and glass zoomed", r["ok"], r)
    for parameter, surface in [*kinds, ("glass", 1)]:
        r = vary([{"surface": surface, "parameter": parameter, "vary": True, "zooms": [2]}])
        found = [v for v in server.list_variables()["variables"] if v.get("surface") == surface
                 and parameter in (v.get("name"), v["parameter"])]
        check(f"{parameter} varies at position 2 only", r["ok"] and [v.get("zooms") for v in found] == [[2]], [r, found])
    r = vary([{"surface": 1, "parameter": "glass", "vary": False, "zooms": [2]}])
    check("a glass frozen again there", r["ok"], r)
    before = {k: v[:] for k, v in zoomed().items()}
    r = aut(constraints=[{"quantity": "EFL", "qualifiers": "Z2", "equals": 55}], cycles=3)
    now = zoomed()
    check("only position 2 of each moves", r["ok"] and all(
        now[k][1] != before[k][1] and now[k][::2] == before[k][::2] for k in [("conic", 5), ("r^6", 5), ("r^4", 6), ("radius", 1)]),
        [r.get("error_detail"), before, now])

    server.open_lens("cv_lens:movie")
    server.set_zoom(positions=1)
    server.set_surface(0, thickness=500.0)
    server.set_aperture("nao", 0.005)
    r = zoom(positions=2, changes=[{"parameter": "nao", "values": [0.005, 0.004]}])
    check("a numerical aperture at the object for each position", r["ok"] and zoomed()[("nao", 0)] == [0.005, 0.004], r)


# -- every sample lens ------------------------------------------------------------

LISTED = {"RDY": ("radius", "surface"), "THI": ("thickness", "surface"), "CIR": ("clear_aperture", "surface"), "ADE": ("tilt_alpha", "surface"),
          "YDE": ("decenter_y", "surface"), "YAN": ("field_y", "field"), "YOB": ("field_y", "field"), "WTW": ("wavelength_weight", "wavelength"),
          "WTF": ("field_weight", "field"), "VUY": ("vuy", "field"), "VLY": ("vly", "field"), "FNO": ("fno", ""), "REF": ("reference_wavelength", ""),
          "PIM": ("paraxial_image_solve", ""), "GRO": ("GRO", "surface"), "RED": ("RED", ""), "AFC": ("AFC", ""), "FOC": ("FOC", "")}


def listing(positions: int) -> dict[tuple, list[str]]:
    """The ZOOM DATA section of CODE V's own listing: (parameter, number) -> as printed."""
    text = server.run_command("LIS")["output"].split("ZOOM DATA", 1)[1]
    text = re.split(r"\n\s*(?:IN)?FINITE CONJUGATES|\n\s*AFOCAL|\n\s*POS +\d+ +POS +\d+[^\n]*\n(?=[^\n]*CONJ)", text)[0]
    out: dict[tuple, list[str]] = {}
    for line in text.splitlines():
        words = line.split()
        if len(words) < positions + 1 or words[0] not in LISTED:
            continue
        head, values = words[:-positions], words[-positions:]
        number = next((int(w[1:]) for w in head[1:] if re.fullmatch(r"[SFW]\d+", w)), 0)
        out.setdefault((LISTED[words[0]][0], number), []).extend(values)
    return out


def sweep(part: str) -> None:
    k, n = (int(x) for x in part.split("/"))
    names = sorted(p.stem for p in (Path(server.reference.find_install_dir() or "C:/CODEV202503") / "lens").glob("*.len"))[k - 1::n]
    plain = 0
    for lens in names:
        server.open_lens(f"cv_lens:{lens}")
        positions = int(server.engine.counts()["zooms"])
        if positions < 2:
            data = server.get_system_data()
            plain += 1
            if "zoom" in data:
                check(f"{lens}: nothing about zoom", False, data["zoom"])
            continue
        about = server.get_system_data()["zoom"]
        got = zoomed()
        printed, wrong, compared = listing(positions), [], 0
        for key, words in printed.items():
            values = got.get(key)
            if values is None:
                wrong.append((key, "not read", words))
                continue
            for a, b in zip(values, words):
                compared += 1
                b = {"YES": True, "NO": False}.get(b, b) if key[0] == "paraxial_image_solve" else b
                a = a[1:] if isinstance(a, str) and re.fullmatch(r"S\d+", a) else a  # FOC S14, listed as 14
                same = a == b if isinstance(a, (bool, str)) else math.isclose(float(a), float(b), rel_tol=2e-5, abs_tol=6e-6)
                if not same and not (abs(float(a)) > 1e9 and b == "INFINITY"):
                    wrong.append((key, a, b))
        extra = [key for key in got if key not in printed and any(v != got[key][0] for v in got[key])]
        check(f"{lens}: {positions} positions, {len(got)} zoomed, {compared} values as in CODE V's listing", not wrong and not extra and compared,
              [wrong[:6], extra])
        check(f"{lens}: positions as counted", about["positions"] == positions)
        start = written()
        r = zoom(copy_position=1)
        check(f"{lens}: a position added", r["ok"], r)
        r = zoom(remove_positions=[2])
        now = written()
        check(f"{lens}: and removed, identical", r["ok"] and now == start, [r.get("error_detail"), sorted(set(now.splitlines()) ^ set(start.splitlines()))[:8]])
    check(f"{plain} lenses without zoom say nothing about it", True)


def main() -> int:
    global folder
    folder = Path(tempfile.mkdtemp(prefix="codev-zoom-"))
    server.engine = CodeVEngine(start_dir=str(folder), idle_seconds=None)
    print("testing", Path(server.__file__).parent)
    started = time.time()
    try:
        if "--sweep" in sys.argv:
            rest = sys.argv[sys.argv.index("--sweep") + 1:]
            sweep(rest[0] if rest else "1/1")
        else:
            parts = {f.__name__: f for f in (build, surfaces, system, refusals, optimize, varied)}
            for name in sys.argv[1:] or parts:
                print(f"\n-- {name}")
                parts[name]()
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
    print(f"\nZOOM TEST {f'FAILED: {failures}' if failures else 'PASSED'} ({time.time() - started:.0f} s)")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
