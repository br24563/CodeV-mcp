"""Edge and centre thickness, and what is hard or impossible to make (#31)."""

import math

import pytest

from codev_mcp import compliance, requirements, server, thickness
from fake_codev import FLAT

AIR = {"gla": "", "cat": "", "cir": None}
GLASS = {"gla": "NBK7", "cat": "SCHOTT", "cir": None}


def sag(r, h):
    return r - math.copysign(math.sqrt(r * r - h * h), r)


def lens(eng, *surfaces):
    """Object, the given surfaces, image."""
    fake = eng.fake
    fake.surfaces = [{**AIR, "rdy": FLAT, "thi": 1e10}, *surfaces, {**AIR, "rdy": FLAT, "thi": 0.0}]
    fake.values["(OAL)"] = 10.0


def biconvex(thi=5.0, h1=10.0, h2=10.0, **more):
    return [{**GLASS, "rdy": 50.0, "thi": thi, "sd": h1, **more}, {**AIR, "rdy": -50.0, "thi": 40.0, "sd": h2}]


@pytest.fixture
def eng(make_engine, monkeypatch):
    engine, factory = make_engine()
    monkeypatch.setattr(server, "engine", engine)
    engine.start()
    engine.fake = factory.last
    engine.fake.real_files = True
    lens(engine, *biconvex())
    return engine


def check(**kwargs):
    r = server.check_manufacturability(**kwargs)
    assert r["ok"], r
    return r


def element(**kwargs):
    (e,) = check(**kwargs)["elements"]
    return e


# -- measuring ------------------------------------------------------------------


def test_edge_thickness_agrees_with_a_hand_calculation(eng):
    e = element()
    assert e["surfaces"] == [1, 2] and e["glass"] == "NBK7_SCHOTT" and e["center_thickness"] == 5.0
    assert e["edge_thickness"] == pytest.approx(5.0 - 2 * sag(50, 10))
    assert e["sag"] == pytest.approx([sag(50, 10), sag(-50, 10)])
    assert (e["diameter"], e["diameter_from"], e["status"]) == (20.0, "ray footprint", "ok")


def test_a_convex_surface_is_carried_to_the_full_diameter(eng):
    """CODE V's ET takes each surface at its own footprint, which is thicker than the edge that is ground."""
    lens(eng, *biconvex(h1=10.0, h2=6.0))
    e = element()
    assert e["edge_thickness"] == pytest.approx(5.0 - 2 * sag(50, 10))
    assert e["codev_edge_thickness"] == pytest.approx(5.0 - sag(50, 10) - sag(50, 6))


def test_a_concave_surface_is_flat_outside_its_clear_aperture(eng):
    """Even where its sphere ends before the element does."""
    lens(eng, {**GLASS, "rdy": FLAT, "thi": 2.0, "sd": 12.0}, {**AIR, "rdy": 9.0, "thi": 40.0, "sd": 8.0})
    e = element()
    assert e["edge_thickness"] == pytest.approx(2.0 + sag(9, 8)) and e["status"] == "ok"


def test_a_user_aperture_or_an_edge_aperture_sets_the_diameter(eng):
    eng.fake.surfaces[1]["cir"] = 12.0
    e = element()
    assert (e["diameter"], e["diameter_from"]) == (24.0, "user aperture")
    eng.fake.surfaces[2]["edg"] = 13.0
    e = element()
    assert (e["diameter"], e["diameter_from"]) == (26.0, "edge aperture")
    assert e["edge_thickness"] == pytest.approx(5.0 - 2 * sag(50, 13))
    assert e["sag"][0] == pytest.approx(sag(50, 12))  # at the clear aperture still


def test_an_element_seen_backwards_after_a_mirror_has_a_positive_thickness(eng):
    lens(eng, {**AIR, "rdy": -200.0, "thi": -50.0, "rmd": "REFL"},
         {**GLASS, "rdy": -50.0, "thi": -5.0, "sd": 10.0}, {**AIR, "rdy": 50.0, "thi": -40.0, "sd": 10.0})
    r = check()
    (e,) = r["elements"]
    assert e["center_thickness"] == 5.0 and e["edge_thickness"] == pytest.approx(5.0 - 2 * sag(50, 10))
    assert [n["surfaces"] for n in r["not_judged"]] == [[1]] and "mirror" in r["not_judged"][0]["reason"]


def test_an_aspheric_element_thinnest_between_centre_and_edge(eng):
    dip = lambda h: -3.0 * math.sin(math.pi * h / 10.0)  # noqa: E731
    lens(eng, {**GLASS, "rdy": FLAT, "thi": 3.5, "sd": 10.0},
         {**AIR, "rdy": FLAT, "thi": 40.0, "sd": 10.0, "sag": dip, "typ sur": "ASP"})
    e = element(min_center=1.0)
    assert e["thinnest"] == pytest.approx(0.5) and e["status"] == "beyond_limit"


def test_air_gaps_are_measured_where_both_surfaces_exist_and_dummies_are_passed_over(eng):
    a, b = biconvex(h2=9.0)
    b["thi"] = 1.0
    lens(eng, a, b, {**AIR, "rdy": FLAT, "thi": 2.0, "sd": 4.0}, *biconvex(h1=6.0))
    r = check()
    (g,) = r["air_gaps"]
    assert g["surfaces"] == [2, 4] and g["axial"] == 3.0
    assert g["edge"] == pytest.approx(3.0 + 2 * sag(50, 6)) and g["at_semi_diameter"] == 6.0


# -- judging --------------------------------------------------------------------


def findings(**kwargs):
    r = check(**kwargs)
    return r, {(f["what"], f["severity"]) for f in r["findings"]}


def test_surfaces_that_cross_at_the_edge_are_impossible(eng):
    lens(eng, *biconvex(thi=1.9))
    r, found = findings()
    assert found == {("edge_thickness", "impossible")} and r["verdict"] == "fail"
    assert r["findings"][0]["value"] < 0 and "cross" in r["findings"][0]["message"]


def test_an_element_exactly_at_its_limit_is_named_with_a_margin_of_zero(eng):
    lens(eng, *biconvex(thi=1.0 + 2 * sag(50, 10)))
    r, found = findings(min_edge=1.0)
    assert found == {("edge_thickness", "near_limit")} and r["verdict"] == "pass"
    f = r["findings"][0]
    assert f["surfaces"] == [1, 2] and f["limit"] == 1.0 and f["margin"] == pytest.approx(0.0, abs=1e-9)
    assert r["elements"][0]["status"] == "near_limit"


def test_too_thin_and_too_thick(eng):
    lens(eng, {**GLASS, "rdy": FLAT, "thi": 0.8, "sd": 15.0}, {**AIR, "rdy": FLAT, "thi": 40.0, "sd": 15.0})
    assert findings()[1] == {("diameter_to_thickness", "beyond_limit")}
    assert findings(max_diameter_to_thickness=50)[1] == set()
    assert ("center_thickness", "beyond_limit") in findings(min_center=1.5)[1]
    eng.fake.surfaces[1]["thi"] = 120.0
    assert findings()[1] == {("thickness_to_diameter", "beyond_limit")}


def test_only_a_limit_the_user_gave_can_fail_a_lens_that_can_be_made(eng):
    lens(eng, *biconvex(thi=0.15 + 2 * sag(50, 10)))
    r, found = findings()
    assert found == {("edge_thickness", "beyond_limit")} and r["verdict"] == "review"
    assert r["findings"][0]["limit_from"] == "rule of thumb" and "rule of thumb" in r["findings"][0]["message"]
    r, _ = findings(min_edge=0.2)
    assert r["verdict"] == "fail" and r["findings"][0]["limit_from"] == "given"


def test_air_gaps_that_cross(eng):
    a, b = {**GLASS, "rdy": FLAT, "thi": 3.0, "sd": 10.0}, {**AIR, "rdy": 50.0, "thi": 0.5, "sd": 10.0}
    lens(eng, a, b, *[{**GLASS, "rdy": FLAT, "thi": 3.0, "sd": 10.0}, {**AIR, "rdy": FLAT, "thi": 9.0, "sd": 10.0}])
    r, found = findings()
    assert found == {("air_gap", "impossible")} and r["findings"][0]["surfaces"] == [2, 3]
    b["thi"] = 1.5
    lens(eng, a, b, *[{**GLASS, "rdy": FLAT, "thi": 3.0, "sd": 10.0}, {**AIR, "rdy": FLAT, "thi": 9.0, "sd": 10.0}])
    assert findings()[1] == set() and findings(min_air_gap=0.6)[1] == {("air_gap", "beyond_limit")}


def test_elements_that_touch_at_the_edge_do_not_cross(eng):
    """Some designs space elements by edge contact, to within the rounding of the prescription."""
    back = {**AIR, "rdy": 50.0, "thi": sag(50, 10) - 0.001, "sd": 10.0}
    lens(eng, {**GLASS, "rdy": FLAT, "thi": 3.0, "sd": 10.0}, back, {**GLASS, "rdy": FLAT, "thi": 3.0, "sd": 10.0},
         {**AIR, "rdy": FLAT, "thi": 9.0, "sd": 10.0})
    r, found = findings()
    assert found == {("air_gap", "near_limit")} and "touch" in r["findings"][0]["message"] and r["verdict"] == "pass"
    assert findings(min_air_gap=0.1)[1] == {("air_gap", "beyond_limit")}


def test_the_default_limits_say_they_are_rules_of_thumb_and_follow_the_units(eng):
    r = check()
    assert "rule of thumb" in r["limits"]["min_edge"]["from"] and "supplier" in r["note"]
    r = check(min_edge=0.7)
    assert r["limits"]["min_edge"] == {"value": 0.7, "from": "given"}
    eng.fake.values["(DIM)"] = "I"
    lens(eng, *biconvex(thi=0.3 / 25.4 + 2 * sag(50, 2), h1=2.0, h2=2.0))  # 101.6 mm across, 0.3 mm at the edge
    assert ("edge_thickness", "beyond_limit") in findings()[1]


@pytest.mark.parametrize("bad", [{"min_edge": -1}, {"min_center": float("nan")}, {"max_diameter_to_thickness": 0}])
def test_a_limit_that_makes_no_sense_is_refused(eng, bad):
    r = server.check_manufacturability(**bad)
    assert not r["ok"] and next(iter(bad)) in r["error_detail"]


# -- what cannot be judged --------------------------------------------------------


@pytest.mark.parametrize("change, reason", [
    ({"typ dec": "DAR"}, "tilted or decentered"), ({"typ sur": "CYL"}, "CYL"), ({"rmd": "REFL"}, "mirror"),
    ({"adx": 1.0, "cir": 5.0}, "off centre"), ({"typ grn": "SLN"}, "gradient"),
    ({"gla": "517000.642000", "cat": ""}, "model glass"), ({"gla": "'LOCAL'", "cat": "PRIVATE"}, "private glass"),
])
def test_what_the_check_cannot_judge_is_never_reported_as_fine(eng, change, reason):
    lens(eng, *biconvex(**change))
    r = check()
    assert not r["verdict"] == "pass" and r["elements"][0]["status"] == "not_judged", r
    assert reason in r["summary"]
    assert any(reason in n["reason"] and 1 in n["surfaces"] for n in r["not_judged"]), r["not_judged"]


def test_a_model_glass_does_not_hide_a_thin_edge(eng):
    lens(eng, *biconvex(thi=1.9, gla="517000.642000", cat=""))
    r, found = findings()
    assert r["verdict"] == "fail" and ("edge_thickness", "impossible") in found and r["not_judged"]


def test_the_verdict_on_what_was_judged_is_apart_from_what_was_not(eng):
    """One element that cannot be judged does not hide that the others are fine, and is not called fine."""
    lens(eng, *biconvex(), *biconvex(**{"typ sur": "CYL"}))
    r = check()
    assert r["verdict"] == "pass_where_judged"
    assert r["counts"]["judged"] == {"elements": 1, "air_gaps": 0, "cemented_interfaces": 0}
    assert "1 of 2 elements" in r["summary"] and "CYL" in r["summary"] and "not to be taken as fine" in r["summary"]
    lens(eng, *biconvex(**{"typ sur": "CYL"}))
    r = check()
    assert r["verdict"] == "nothing_judged" and "Nothing could be judged" in r["summary"]
    lens(eng, *biconvex())
    r = check()
    assert r["verdict"] == "pass" and r["not_judged"] == [] and "Not judged" not in r["summary"]


def test_a_finding_is_the_verdict_whatever_else_was_not_judged(eng):
    lens(eng, *biconvex(thi=1.9), *biconvex(**{"typ sur": "CYL"}))
    r = check()
    assert r["verdict"] == "fail" and "Not judged" in r["summary"]


# -- cemented elements ------------------------------------------------------------


FLINT = {**GLASS, "gla": "HF1", "cat": "CDGM"}


def doublet(crown=5.0, flint=2.0, r2=-50.0, between=(), **more):
    """A crown and a flint that share a surface, or with ``between`` two, the second of them given there."""
    return [{**GLASS, "rdy": 50.0, "thi": crown, "sd": 10.0}, *between,
            {**FLINT, "rdy": r2, "thi": flint, "sd": 10.0, **more}, {**AIR, "rdy": FLAT, "thi": 40.0, "sd": 10.0}]


def test_a_cemented_doublet_that_can_be_made_passes(eng):
    lens(eng, *doublet())
    r = check()
    assert [e["surfaces"] for e in r["elements"]] == [[1, 2], [2, 3]] and r["air_gaps"] == []
    assert [e["status"] for e in r["elements"]] == ["ok", "ok"]
    assert r["elements"][1]["edge_thickness"] == pytest.approx(2.0 + sag(50, 10))
    (i,) = r["cemented_interfaces"]
    assert (i["surfaces"], i["form"], i["diameters"], i["status"]) == ([2], "one shared surface", [20.0, 20.0], "ok")
    assert r["verdict"] == "pass" and r["not_judged"] == []
    assert "cement" in r["summary"] and "not covered" in r["summary"]  # outside the check, and said each time


def test_an_element_of_a_doublet_is_judged_like_any_other(eng):
    lens(eng, *doublet(crown=1.9))
    r, found = findings()
    assert r["verdict"] == "fail" and found == {("edge_thickness", "impossible")} and r["findings"][0]["surfaces"] == [1, 2]
    lens(eng, *doublet(flint=0.5))
    r, found = findings()
    assert r["verdict"] == "review" and found == {("diameter_to_thickness", "beyond_limit")}


@pytest.mark.parametrize("change, reason", [({"typ dec": "DAR"}, "tilted"), ({"typ sur": "CYL"}, "CYL")])
def test_a_cemented_surface_that_cannot_be_judged_is_named(eng, change, reason):
    lens(eng, *doublet(**change))
    r = check()
    assert r["cemented_interfaces"][0]["status"] == "not_judged" and r["verdict"] == "nothing_judged"
    assert any(n["surfaces"] == [2] and "cemented" in n["reason"] and reason in n["reason"] for n in r["not_judged"]), r


def layer(r=-50.0, thi=0.01, **more):
    """The first surface of a layer of cement entered as a glass."""
    return {**GLASS, "gla": "1.5600:50.0", "cat": "", "rdy": r, "thi": thi, "sd": 10.0, **more}


def test_a_layer_of_cement_is_not_an_element(eng):
    lens(eng, *doublet(between=[layer()]))
    r = check()
    assert [e["surfaces"] for e in r["elements"]] == [[1, 2], [3, 4]] and r["not_judged"] == []
    (i,) = r["cemented_interfaces"]
    assert i["surfaces"] == [2, 3] and i["form"] == "a thin layer between two surfaces" and i["thickness"] == 0.01
    assert r["verdict"] == "pass" and r["findings"] == []
    q = judged(eng, {"quantity": "center_thickness", "min": 1.0})
    assert q["center_thickness"]["status"] == "pass"  # the cement does not count there either


def test_cemented_surfaces_whose_radii_do_not_match(eng):
    lens(eng, *doublet(between=[layer(r=-60.0, thi=0.05)], r2=-61.0))
    r, found = findings()
    assert found == {("cemented_radii", "beyond_limit")} and r["verdict"] == "review", r["findings"]
    f = r["findings"][0]
    assert f["surfaces"] == [2, 3] and f["value"] == pytest.approx(sag(60, 10) - sag(61, 10)) and "match" in f["message"]
    lens(eng, *doublet(between=[layer(r=-50.0, thi=0.01)], r2=-40.0))  # bent more, so they cross
    r, found = findings()
    assert ("cemented_radii", "impossible") in found and r["verdict"] == "fail"


def test_two_surfaces_in_contact_with_the_same_radius_are_cemented(eng):
    contact = {**AIR, "rdy": -50.0, "thi": 0.0, "sd": 10.0}
    lens(eng, *doublet(between=[contact]))
    r = check()
    assert r["air_gaps"] == [] and r["cemented_interfaces"][0]["form"] == "two surfaces in contact" and r["verdict"] == "pass"
    lens(eng, *doublet(between=[contact], r2=-51.0))
    assert findings()[1] == {("cemented_radii", "beyond_limit")}
    lens(eng, *doublet(between=[contact], r2=-49.0))
    assert findings()[1] == {("cemented_radii", "impossible")}
    lens(eng, *doublet(between=[contact], r2=-400.0))  # they touch on the axis only: an air gap
    r = check()
    assert r["cemented_interfaces"] == [] and len(r["air_gaps"]) == 1


def test_a_mirror_on_the_back_of_a_glass_is_not_a_cemented_interface(eng):
    lens(eng, {**GLASS, "rdy": -80.0, "thi": 5.0, "sd": 10.0}, {**GLASS, "rdy": -100.0, "thi": -5.0, "sd": 10.0, "rmd": "REFL"},
         {**AIR, "rdy": -80.0, "thi": -40.0, "sd": 10.0})
    r = check()
    assert r["cemented_interfaces"] == [] and r["verdict"] == "nothing_judged"
    assert all("mirror" in n["reason"] for n in r["not_judged"]) and len(r["not_judged"]) == 2


def test_an_aperture_that_cannot_be_traced_is_not_judged(eng):
    real = eng.fake.EvaluateExpression

    def evaluate(expression):
        if expression.startswith("(MAP S2"):
            eng.fake._events.OnCodeVError("Error: Ray missed surface 2")
            return 0.0
        return real(expression)

    eng.fake.EvaluateExpression = evaluate
    r = check()
    assert r["elements"][0]["status"] == "not_judged" and r["elements"][0]["edge_thickness"] is None
    assert "Ray missed" in r["not_judged"][0]["reason"] and r["errors"] == []


def test_a_convex_surface_that_ends_before_the_diameter_is_not_judged(eng):
    lens(eng, {**GLASS, "rdy": FLAT, "thi": 9.0, "sd": 10.0}, {**AIR, "rdy": -8.0, "thi": 40.0, "sd": 7.0})
    r = check()
    assert r["elements"][0]["status"] == "not_judged" and "surface 2" in r["not_judged"][0]["reason"]


def test_a_lens_without_elements_does_not_pass(eng):
    lens(eng, {**AIR, "rdy": FLAT, "thi": 5.0})
    assert check()["verdict"] == "nothing_judged"


# -- zoom -----------------------------------------------------------------------


def test_the_diameter_covers_every_zoom_position_and_a_gap_is_taken_at_its_smallest(eng):
    a, b = biconvex()
    lens(eng, a, {**b, "thi": 5.0}, *biconvex())
    eng.fake.ZoomCount = 2
    eng.fake.values.update({f"(THI S{s} Z2)": eng.fake.surfaces[s]["thi"] for s in range(1, 5)})
    eng.fake.values.update({f"(MAP S{s} Z2)": 12.0 if s == 1 else 10.0 for s in range(1, 5)})
    eng.fake.values["(THI S2 Z2)"] = 0.5
    r = check()
    assert r["elements"][0]["diameter"] == 24.0
    assert (r["air_gaps"][0]["axial"], r["air_gaps"][0]["zoom"]) == (0.5, 2)


# -- against a snapshot -----------------------------------------------------------


def test_diameters_that_grew_since_a_snapshot(eng):
    server.save_snapshot("before")
    eng.fake.surfaces[1]["sd"] = 11.8
    r, found = findings(snapshot="before")
    assert ("diameter_growth", "beyond_limit") in found
    f = next(f for f in r["findings"] if f["what"] == "diameter_growth")
    assert f["surfaces"] == [1] and (f["before"], f["value"]) == (20.0, pytest.approx(23.6)) and f["percent"] == 18.0
    assert eng.fake.surfaces[1]["sd"] == 11.8  # the lens is back
    assert ("diameter_growth", "beyond_limit") not in findings(snapshot="before", max_growth_percent=20)[1]


def test_a_snapshot_that_cannot_be_compared_is_not_judged(eng):
    server.save_snapshot("before")
    lens(eng, *biconvex(), *biconvex())
    r = check(snapshot="before")
    assert r["verdict"] == "pass_where_judged" and any("before" in n["reason"] for n in r["not_judged"])
    r = server.check_manufacturability(snapshot="nosuch")
    assert not r["ok"] and "nosuch" in r["error_detail"]


# -- the spec sheet ---------------------------------------------------------------


def judged(eng, *entries):
    r = requirements.set_requirements(eng, list(entries))
    assert r["ok"], r
    return {x["quantity"]: x for x in compliance.check(eng)["requirements"]}


def test_thicknesses_as_requirements_use_the_same_measurement(eng):
    e = element()
    q = judged(eng, {"quantity": "edge_thickness", "min": 1.0}, {"quantity": "center_thickness", "min": 2, "max": 4})
    assert q["edge_thickness"]["status"] == "pass" and q["edge_thickness"]["value"] == e["edge_thickness"]
    assert q["center_thickness"]["status"] == "fail" and q["center_thickness"]["worst"] == {"surfaces": [1, 2]}


def test_a_thickness_requirement_with_an_element_that_cannot_be_measured_is_not_a_pass(eng):
    lens(eng, *biconvex(), *biconvex(**{"typ sur": "CYL"}))
    q = judged(eng, {"quantity": "edge_thickness", "min": 1.0})["edge_thickness"]
    assert q["status"] == "not_checked" and "CYL" in q["not_checked"][0]["reason"]
    q = judged(eng, {"quantity": "edge_thickness", "min": 4.0})["edge_thickness"]
    assert q["status"] == "fail" and q["worst"] == {"surfaces": [1, 2]} and q["not_checked"]


def test_the_measurement_leaves_nothing_in_the_warnings(eng):
    assert check()["warnings"] == []
    assert thickness.UNITS_MM == {"M": 1.0, "C": 10.0, "I": 25.4}
