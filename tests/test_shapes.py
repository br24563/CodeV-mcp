"""Aspheres, conics, decenters and tilts: read in the surface table, edited all or nothing."""

import copy
import math
from pathlib import Path

import pytest

from codev_mcp import server, shape_edits

ASPHERE = {("K", 0): -1.0, ("A", 0): 1.25e-7, ("J", 0): -3e-31}


@pytest.fixture
def eng(make_engine, monkeypatch):
    """The element and image of the fake lens, with a third surface behind it."""
    engine, factory = make_engine()
    monkeypatch.setattr(server, "engine", engine)
    engine.start()
    fake = engine.fake = factory.last
    fake.real_files = fake.writes_lens = True
    fake.surfaces.insert(3, {"rdy": 30.0, "thi": 5.0, "gla": "", "cir": None})
    fake.values["(OAL)"] = 50.0
    return engine


def lens(eng):
    """Everything the fake keeps about its surfaces; what is empty or frozen counts as absent."""
    def tidy(s):
        out = {k: v for k, v in s.items() if v not in ("", None, {}) and (k, v) != ("typ sur", "SPH")}
        if "codes" in out:
            out["codes"] = {k: v for k, v in out["codes"].items() if v != 100}
        return {k: v for k, v in out.items() if v != {}}
    return copy.deepcopy(([tidy(s) for s in eng.fake.surfaces], eng.fake.pickups))


def refused(eng, r, start, *words):
    assert not r["ok"], r
    for word in words:
        assert word in r["error_detail"], r["error_detail"]
    assert lens(eng) == start
    assert not [p for p in Path(eng.start_dir).rglob("before-*")]


def row(surface):
    return server.get_surface_table()["surfaces"][surface]


# -- reading --------------------------------------------------------------------


def test_a_spherical_surface_has_no_shape_or_decenter_in_the_table(eng):
    r = server.get_surface_table()
    assert r["ok"] and r["errors"] == [], r
    assert all("shape" not in s and "decenter" not in s for s in r["surfaces"]) and "shapes_unread" not in r


def test_an_asphere_is_shown_with_each_coefficient_named_by_its_power(eng):
    eng.fake.surfaces[2].update({"typ sur": "ASP", "shape": dict(ASPHERE)})
    assert row(2)["shape"] == {"type": "even_asphere", "codev_type": "ASP", "conic": -1.0,
                               "coefficients": {"r^4": 1.25e-7, "r^20": -3e-31}}


@pytest.mark.parametrize("kind, shape, expected", [
    ("CON", {("K", 0): -0.5}, {"type": "conic", "codev_type": "CON", "conic": -0.5}),
    ("SPS ODD", {("SCO", 1): -2.0, ("SCO", 4): 1e-5, ("SCO", 31): 1e-40},
     {"type": "odd_asphere", "codev_type": "SPS ODD", "conic": -2.0, "coefficients": {"r^3": 1e-5, "r^30": 1e-40}}),
    ("SPS QBF", {("SCO", 1): 7.0, ("SCO", 3): 1e-3},
     {"type": "qbfs", "codev_type": "SPS QBF", "normalization_radius": 7.0, "coefficients": {"Q0": 1e-3}}),
    ("SPS QCN", {("SCO", 1): -1.0, ("SCO", 2): 8.0, ("SCO", 5): 2e-3},
     {"type": "qcon", "codev_type": "SPS QCN", "conic": -1.0, "normalization_radius": 8.0, "coefficients": {"Q1": 2e-3}}),
])
def test_each_kind_of_asphere_is_read(eng, kind, shape, expected):
    eng.fake.surfaces[1].update({"typ sur": kind, "shape": shape})
    assert row(1)["shape"] == expected


def test_another_type_is_shown_with_codevs_own_names(eng):
    eng.fake.values["(TYP SUR S1)"] = "YTO"
    eng.fake.sequence = "\n".join(["SO 0.0 0.1e14", "S 20.0 2.0", "  YTO", "  CUX 0.02", "  K 0.0", "  A 1.0e-7; B 0.0",
                                   "S 1.0 1.0", "S 1.0 1.0", "SI 0.0 0.0", "GO", ""])
    assert row(1)["shape"] == {"type": "other", "codev_type": "YTO", "values": {"CUX": 0.02, "A": 1e-7}}


@pytest.mark.parametrize("kind, name", [("DDA", "basic"), ("DAR", "decenter_and_return"), ("BEN", "bend"), ("REV", "reverse")])
def test_a_decenter_is_shown_with_its_kind(eng, kind, name):
    eng.fake.surfaces[2].update({"typ dec": kind, "dec": {("YDE", 0): 1.5, ("ADE", 0): -45.0, ("ZOD", 0): 2.0}})
    assert row(2)["decenter"] == {"kind": name, "codev_kind": kind, "decenter_y": 1.5, "tilt_alpha": -45.0, "offset_z": 2.0}


def test_a_return_names_its_surface(eng):
    eng.fake.surfaces[3].update({"typ dec": "RET", "ret": 1})
    assert row(3)["decenter"] == {"kind": "return", "codev_kind": "RET", "return_to": 1}


def test_a_zoomed_value_is_shown_at_every_position(eng):
    eng.fake.ZoomCount = 2
    eng.fake.surfaces[1].update({"typ sur": "ASP", "shape": {("A", 0): 0.0}, "zoomed": {("A", 0): [0.0, 2e-9]}})
    eng.fake.surfaces[2].update({"typ dec": "DDA", "dec": {("ADE", 0): 1.0}, "zoomed": {("ADE", 0): [1.0, 3.0]}})
    assert row(1)["shape"]["zoomed"] == {"r^4": [0.0, 2e-9]} and row(1)["shape"]["coefficients"] == {"r^4": 0.0}
    assert row(2)["decenter"]["zoomed"] == {"tilt_alpha": [1.0, 3.0]} and row(2)["decenter"]["tilt_alpha"] == 1.0


def test_the_table_says_when_shapes_could_not_be_read(eng):
    eng.fake.writes_lens = False
    r = server.get_surface_table()
    assert r["ok"] and r["errors"] == [] and "aspheric" in r["shapes_unread"]


# -- set_asphere ----------------------------------------------------------------


def test_a_conic_constant_makes_a_sphere_a_conic(eng):
    r = server.set_asphere(1, conic=-1)
    assert r["ok"], r
    assert r["before"] == {"type": "sphere", "codev_type": "SPH"}
    assert r["after"] == {"type": "conic", "codev_type": "CON", "conic": -1.0}
    assert r["first_order"]["before"]["efl"] == 50.0 and r["units"] == "mm"
    assert r["sag"]["semi_diameter"] == 7.0 and r["sag"]["without_asphere"] == pytest.approx(20 - math.sqrt(400 - 49))


def test_coefficients_make_a_sphere_an_even_asphere(eng):
    r = server.set_asphere(1, coefficients={"r^4": 1.2345678901234e-7, "10": -2e-22})
    assert r["ok"] and r["after"]["coefficients"] == {"r^4": 1.2345678901234e-7, "r^10": -2e-22}, r
    assert eng.fake.surfaces[1]["shape"][("A", 0)] == 1.2345678901234e-7 and eng.fake.surfaces[1]["shape"][("D", 0)] == -2e-22


def test_values_not_given_stay_with_their_variables(eng):
    eng.fake.surfaces[1].update({"typ sur": "ASP", "shape": dict(ASPHERE), "codes": {("A", 0): 0}})
    r = server.set_asphere(1, coefficients={"r^6": 1e-9})
    assert r["ok"] and r["after"]["coefficients"] == {"r^4": 1.25e-7, "r^6": 1e-9, "r^20": -3e-31} and r["after"]["conic"] == -1.0
    assert eng.fake.surfaces[1]["codes"][("A", 0)] == 0


def test_a_tiny_coefficient_that_did_not_stick_is_noticed(eng):
    """1e-15 against 2e-15: equal within any absolute tolerance, and a different lens."""
    eng.fake.surfaces[1].update({"typ sur": "ASP", "shape": {("D", 0): 2e-15}})
    start = lens(eng)
    eng.fake.outputs["D S1 1E-15"] = "Command End:"  # accepted, and ignored
    refused(eng, server.set_asphere(1, coefficients={"r^10": 1e-15}), start, "r^10", "2e-15", "as it was")


def test_an_even_asphere_becomes_an_odd_one_with_its_coefficients(eng):
    eng.fake.surfaces[1].update({"typ sur": "ASP", "shape": dict(ASPHERE), "codes": {("K", 0): 0}})
    r = server.set_asphere(1, shape="odd_asphere", coefficients={"r^3": 1e-5})
    assert r["ok"], r
    assert r["after"] == {"type": "odd_asphere", "codev_type": "SPS ODD", "conic": -1.0,
                          "coefficients": {"r^3": 1e-5, "r^4": 1.25e-7, "r^20": -3e-31}}
    assert eng.fake.surfaces[1]["codes"][("SCO", 1)] == 0


@pytest.mark.parametrize("shape", ["qbfs", "qcon"])
def test_q_polynomials_need_a_normalization_radius(eng, shape):
    start = lens(eng)
    refused(eng, server.set_asphere(1, shape=shape, coefficients={"Q0": 1e-3}), start, "normalization_radius", "7")
    r = server.set_asphere(1, shape=shape, coefficients={"q0": 1e-3}, normalization_radius=8)
    assert r["ok"] and r["after"]["normalization_radius"] == 8.0 and r["after"]["coefficients"] == {"Q0": 1e-3}, r


def test_a_normalization_radius_inside_the_clear_aperture_is_a_warning(eng):
    r = server.set_asphere(1, shape="qcon", coefficients={"Q0": 1e-3}, normalization_radius=6)
    assert r["ok"] and any("normalization radius" in w for w in r["warnings"]), r
    assert not server.set_asphere(1, normalization_radius=7)["warnings"]


@pytest.mark.parametrize("shape, held", [("sphere", "conic, r^4, r^20"), ("conic", "r^4, r^20"), ("qcon", "r^4, r^20"),
                                         ("qbfs", "conic, r^4, r^20")])
def test_what_the_new_type_cannot_hold_is_never_dropped_silently(eng, shape, held):
    eng.fake.surfaces[1].update({"typ sur": "ASP", "shape": dict(ASPHERE)})
    start = lens(eng)
    extra = {"normalization_radius": 8.0} if shape.startswith("q") else {}
    refused(eng, server.set_asphere(1, shape=shape, **extra), start, held, "discard")
    r = server.set_asphere(1, shape=shape, discard=True, **extra)
    assert r["ok"] and set(r["discarded"]) == set(held.split(", ")) and r["after"]["type"] == shape, r
    assert r["after"].get("conic") == (None if shape in ("sphere", "qbfs") else -1.0) and not r["after"].get("coefficients")


def test_a_variable_that_would_be_lost_counts_even_at_zero(eng):
    eng.fake.surfaces[1].update({"typ sur": "ASP", "codes": {("B", 0): 0}})
    refused(eng, server.set_asphere(1, shape="sphere"), lens(eng), "r^6")


def test_an_asphere_without_anything_in_it_turns_back_into_a_sphere(eng):
    assert server.set_asphere(1, coefficients={"r^4": 0})["after"]["type"] == "even_asphere"
    r = server.set_asphere(1, shape="sphere")
    assert r["ok"] and r["after"]["type"] == "sphere" and "discarded" not in r


@pytest.mark.parametrize("kwargs, words", [
    ({}, ["Nothing to change"]),
    ({"coefficients": {"A": 1e-7}}, ["'A'", "r^4"]),
    ({"coefficients": {"r^2": 1e-7}}, ["r^2", "odd_asphere"]),
    ({"coefficients": {"r^5": 1e-7}}, ["r^5", "odd_asphere"]),
    ({"coefficients": {"r^22": 1e-7}}, ["r^22", "odd_asphere"]),
    ({"coefficients": {"r^4": 1e-7, "4": 2e-7}}, ["r^4", "twice"]),
    ({"coefficients": {"Q0": 1e-7}}, ["Q0", "qbfs"]),
    ({"coefficients": {"r^4": float("nan")}}, ["finite"]),
    ({"conic": float("inf")}, ["finite"]),
    ({"shape": "odd_asphere", "coefficients": {"r^31": 1e-7}}, ["r^31", "r^30"]),
    ({"shape": "qbfs", "normalization_radius": 8, "conic": -1}, ["conic", "qbfs"]),
    ({"shape": "conic", "coefficients": {"r^4": 1e-7}}, ["r^4", "conic"]),
    ({"normalization_radius": 5}, ["normalization_radius"]),
    ({"shape": "qcon", "normalization_radius": 0}, ["normalization_radius"]),
])
def test_what_would_be_misread_is_refused(eng, kwargs, words):
    refused(eng, server.set_asphere(1, **kwargs), lens(eng), *words)


def test_a_surface_number_outside_the_lens_is_refused(eng):
    assert not server.set_asphere(9, conic=-1)["ok"]


def test_a_type_the_tool_does_not_know_is_refused(eng):
    eng.fake.values["(TYP SUR S1)"] = "SPS XYP"
    refused(eng, server.set_asphere(1, conic=-1), lens(eng), "SPS XYP", "run_command")


def test_a_zoomed_value_is_not_overwritten(eng):
    eng.fake.ZoomCount = 2
    eng.fake.surfaces[1].update({"typ sur": "ASP", "shape": {("A", 0): 1e-9}, "zoomed": {("A", 0): [1e-9, 2e-9]}})
    start = lens(eng)
    refused(eng, server.set_asphere(1, coefficients={"r^4": 5e-9}), start, "zoomed", "every zoom position")
    refused(eng, server.set_asphere(1, shape="odd_asphere"), start, "zoomed")
    r = server.set_asphere(1, conic=-1)  # beside the zoomed value
    assert r["ok"] and r["after"]["zoomed"] == {"r^4": [1e-9, 2e-9]}, r


def test_a_picked_up_value_is_not_changed(eng):
    eng.fake.surfaces[1].update({"typ sur": "ASP", "shape": {("A", 0): 1e-9}})
    eng.fake.surfaces[2].update({"typ sur": "ASP", "shape": {("A", 0): -1e-9}})
    eng.fake.pickups = [("A", 0, 2, "A", 0, 1, -1.0)]
    start = lens(eng)
    refused(eng, server.set_asphere(2, coefficients={"r^4": 5e-9}), start, "pickup", "PIK A S2")
    refused(eng, server.set_asphere(2, shape="sphere", discard=True), start, "pickup")
    r = server.set_asphere(1, coefficients={"r^4": 5e-9})
    assert r["ok"] and [c["surface"] for c in r["also_changed"]] == [2], r
    assert r["also_changed"][0]["after"]["shape"]["coefficients"] == {"r^4": -5e-9}
    start = lens(eng)
    refused(eng, server.set_asphere(1, shape="conic", discard=True), start, "pickup", "as it was")


def test_a_failure_after_the_type_changed_puts_the_lens_back(eng):
    start = lens(eng)
    eng.fake.outputs["B S1 1E-09"] = "Command End:"  # accepted, and ignored
    refused(eng, server.set_asphere(1, conic=-1, coefficients={"r^4": 1e-7, "r^6": 1e-9}), start, "r^6", "as it was")


def test_a_curvature_solve_must_survive(eng, monkeypatch):
    eng.fake.values["(TYP SOL CUY S1)"] = "UMY"
    real = eng.fake.Command

    def lose_the_solve(text):
        if text.startswith("CON "):
            eng.fake.values["(TYP SOL CUY S1)"] = ""
        return real(text)

    eng.fake.Command = lose_the_solve
    refused(eng, server.set_asphere(1, conic=-1), lens(eng), "solve")


# -- set_decenter ---------------------------------------------------------------


def test_a_tilt_alone_is_a_basic_decenter(eng):
    r = server.set_decenter(2, tilt_alpha=5)
    assert r["ok"] and r["before"] is None, r
    assert r["after"] == {"kind": "basic", "codev_kind": "DDA", "tilt_alpha": 5.0}


@pytest.mark.parametrize("kind, code", [("basic", "DDA"), ("decenter_and_return", "DAR"), ("reverse", "REV"), ("bend", "BEN")])
@pytest.mark.parametrize("start", ["", "DDA", "DAR", "BEN", "REV", "RET"])
def test_every_kind_can_be_set_from_every_other(eng, kind, code, start):
    eng.fake.surfaces[2].update({"typ dec": start, "rmd": "REFL"})
    if start == "RET":
        eng.fake.surfaces[2]["ret"] = 1
    elif start:
        eng.fake.surfaces[2].update({"dec": {("YDE", 0): 2.0}, "codes": {("YDE", 0): 0}})
    r = server.set_decenter(2, kind, tilt_beta=-3)
    assert r["ok"], r
    kept = {"decenter_y": 2.0} if start not in ("", "RET") else {}
    assert r["after"] == {"kind": kind, "codev_kind": code, **kept, "tilt_beta": -3.0}
    assert not kept or eng.fake.surfaces[2]["codes"] == {("YDE", 0): 0}
    assert not eng.fake.tolerances


def test_a_basic_decenter_can_be_added_at_zero(eng):
    """To give a tilt something to vary from."""
    r = server.set_decenter(2, "basic")
    assert r["ok"] and r["after"] == {"kind": "basic", "codev_kind": "DDA"} and not eng.fake.tolerances, r


def test_the_kind_stays_when_only_a_value_changes(eng):
    eng.fake.surfaces[2].update({"typ dec": "DAR", "dec": {("ADE", 0): 1.0}})
    assert server.set_decenter(2, tilt_alpha=0, offset_z=4)["after"] == {
        "kind": "decenter_and_return", "codev_kind": "DAR", "offset_z": 4.0}


def test_the_image_can_only_decenter_and_return(eng):
    start = lens(eng)
    refused(eng, server.set_decenter(4, "basic", tilt_alpha=5), start, "image", "decenter_and_return")
    r = server.set_decenter(4, tilt_alpha=5)
    assert r["ok"] and r["after"]["kind"] == "decenter_and_return", r


def test_a_bend_needs_a_reflecting_surface(eng):
    refused(eng, server.set_decenter(2, "bend", tilt_alpha=45), lens(eng), "does not reflect")


def test_a_return_takes_a_surface_before_it(eng):
    start = lens(eng)
    refused(eng, server.set_decenter(3, "return"), start, "return_to")
    refused(eng, server.set_decenter(3, "return", return_to=3), start, "before")
    refused(eng, server.set_decenter(3, "return", return_to=0), start, "infinity")
    refused(eng, server.set_decenter(3, "return", return_to=1, tilt_alpha=1), start, "own")
    refused(eng, server.set_decenter(3, "basic", return_to=1), start, "return_to")
    r = server.set_decenter(3, "return", return_to=1)
    assert r["ok"] and r["after"] == {"kind": "return", "codev_kind": "RET", "return_to": 1}, r


def test_a_tilt_on_a_returning_surface_does_not_silently_end_the_return(eng):
    eng.fake.surfaces[3].update({"typ dec": "RET", "ret": 1})
    refused(eng, server.set_decenter(3, tilt_alpha=1), lens(eng), "returns to surface 1", "kind")


def test_a_return_does_not_silently_drop_the_tilts(eng):
    eng.fake.surfaces[3].update({"typ dec": "DDA", "dec": {("ADE", 0): 5.0}})
    refused(eng, server.set_decenter(3, "return", return_to=1), lens(eng), "tilt_alpha", "discard")
    r = server.set_decenter(3, "return", return_to=1, discard=True)
    assert r["ok"] and r["discarded"] == {"tilt_alpha": 5.0}


@pytest.mark.parametrize("kind", ["ARR", "EAR"])
def test_a_lens_array_is_shown_and_left_alone(eng, kind):
    """CODE V ignores a tilt there, without an error."""
    eng.fake.surfaces[2]["typ dec"] = kind
    start = lens(eng)
    assert row(2)["decenter"] == {"kind": "other", "codev_kind": kind}
    refused(eng, server.set_decenter(2, tilt_alpha=5), start, "lens array")
    refused(eng, server.set_decenter(2, "none"), start, "lens array")
    refused(eng, _vary((2, "tilt_alpha")), start, "lens array")


def test_none_removes_the_decenter(eng):
    refused(eng, server.set_decenter(3, "none"), lens(eng), "no decenter")
    eng.fake.surfaces[3].update({"typ dec": "BEN", "dec": {("ADE", 0): 5.0}})
    r = server.set_decenter(3, "none")
    assert r["ok"] and r["after"] is None and r["discarded"] == {"tilt_alpha": 5.0} and "decenter" not in row(3)


@pytest.mark.parametrize("kwargs, words", [
    ({}, ["Nothing to change"]), ({"tilt_alpha": float("nan")}, ["finite"]), ({"kind": "none", "tilt_alpha": 5}, ["none"])])
def test_decenters_that_make_no_sense_are_refused(eng, kwargs, words):
    refused(eng, server.set_decenter(2, **kwargs), lens(eng), *words)


@pytest.mark.parametrize("now, shape", [("CON", None), ("CON", "even_asphere"), ("ASP", "conic")])
def test_a_change_of_type_does_not_lose_a_zoomed_conic(eng, now, shape):
    """CODE V keeps only zoom position 1 of a conic when the type changes, without a word."""
    eng.fake.ZoomCount = 2
    eng.fake.surfaces[1].update({"typ sur": now, "shape": {("K", 0): -1.0}, "zoomed": {("K", 0): [-1.0, -2.0]}})
    start = lens(eng)
    refused(eng, server.set_asphere(1, shape=shape, coefficients=None if shape == "conic" else {"r^4": 1e-9}), start,
            "conic", "zoomed", "position 1")


def test_reverse_is_confirmed_although_codev_stores_it_with_rounding(eng):
    """CODE V turns a reverse decenter round and back: a zero reads back as 4e-16. A real difference still counts."""
    r = server.set_decenter(2, "reverse", decenter_y=1.5, tilt_alpha=10)
    assert r["ok"] and r["after"]["kind"] == "reverse" and abs(r["after"].get("decenter_z", 0)) < 1e-15, r
    assert eng.fake.surfaces[2]["dec"][("ZDE", 0)] == 4.440892098500626e-16
    want = shape_edits.Surface(2, "SPH", "REV", values={("YDE", ""): [1.5]})
    got = shape_edits.Surface(2, "SPH", "REV", values={("YDE", ""): [1.5], ("ZDE", ""): [1e-9]})
    with pytest.raises(shape_edits._Refused, match="decenter_z"):
        shape_edits._compare(want, got)


def test_zoomed_and_picked_up_tilts_are_not_overwritten(eng):
    eng.fake.ZoomCount = 2
    eng.fake.surfaces[1].update({"typ dec": "DDA", "dec": {("ADE", 0): 1.0}, "zoomed": {("ADE", 0): [1.0, 2.0]}})
    eng.fake.surfaces[2].update({"typ dec": "DDA", "dec": {("ADE", 0): 1.0}})
    eng.fake.surfaces[3].update({"typ dec": "DDA", "dec": {("ADE", 0): -1.0}})
    eng.fake.pickups = [("ADE", 0, 3, "ADE", 0, 2, -1.0)]
    start = lens(eng)
    refused(eng, server.set_decenter(1, tilt_alpha=3), start, "zoomed")
    refused(eng, server.set_decenter(1, "none"), start, "zoomed", "discard")
    refused(eng, server.set_decenter(3, tilt_alpha=3), start, "pickup")
    refused(eng, server.set_decenter(3, "none"), start, "pickup")
    r = server.set_decenter(1, "reverse", decenter_y=1)
    assert r["ok"] and r["after"]["zoomed"] == {"tilt_alpha": [1.0, 2.0]}, r


def test_a_failed_tilt_leaves_the_lens_as_it_was(eng):
    start = lens(eng)
    eng.fake.outputs["BDE S2 3"] = "Command End:"
    refused(eng, server.set_decenter(2, "reverse", tilt_alpha=1, tilt_beta=3), start, "tilt_beta", "as it was")


def test_a_lens_that_cannot_be_put_back_is_reported_with_its_copy(eng, monkeypatch):
    monkeypatch.setattr(server.snapshots, "put_back", lambda ops, copy, want: {"differences": ["glass"]})
    eng.fake.outputs["BDE S2 3"] = "Command End:"
    r = server.set_decenter(2, tilt_beta=3)
    assert not r["ok"] and "could not be put back" in r["error_detail"] and Path(r["copy"]).is_file()


# -- as variables ---------------------------------------------------------------


def _vary(*pairs, vary=True):
    return server.set_variables([server.VariableChange(surface=s, parameter=p, vary=vary) for s, p in pairs])


@pytest.fixture
def shaped(eng):
    from test_variables import LIS
    eng.fake.outputs["LIS"] = LIS
    eng.fake.surfaces[1].update({"typ sur": "ASP", "shape": dict(ASPHERE)})
    eng.fake.surfaces[2].update({"typ sur": "SPS ODD", "shape": {("SCO", 1): -1.0}, "typ dec": "DAR", "dec": {("ADE", 0): 2.0}})
    return eng


def test_shape_and_tilt_values_can_vary_and_freeze(shaped):
    wanted = [(1, "conic"), (1, "r^4"), (2, "conic"), (2, "r^3"), (2, "tilt_alpha"), (2, "decenter_y")]
    r = _vary(*wanted)
    assert r["ok"] and [x["now"] for x in r["results"]] == ["variable"] * 6, r
    assert [x["command"] for x in r["results"]] == ["KC S1 0", "AC S1 0", "SCC S2 C1 0", "SCC S2 C4 0", "ADC S2 0", "YDC S2 0"]
    listed = server.list_variables()["variables"]
    assert {(v["surface"], v.get("name")) for v in listed if "code" in v} == set(wanted)
    assert {"surface": 1, "parameter": "A", "code": "AC S1", "name": "r^4"} in listed
    r = _vary(*wanted, vary=False)
    assert r["ok"] and [x["now"] for x in r["results"]] == ["frozen"] * 6, r


def test_the_names_list_variables_gives_are_accepted_too(shaped):
    r = _vary((1, "A"), (2, "SCO C4"), (2, "ADE"))
    assert r["ok"] and [x["command"] for x in r["results"]] == ["AC S1 0", "SCC S2 C4 0", "ADC S2 0"], r


@pytest.mark.parametrize("surface, parameter, words", [
    (3, "conic", ["set_asphere"]), (3, "r^4", ["set_asphere"]), (1, "r^5", ["r^5"]), (3, "tilt_alpha", ["set_decenter"]),
    (1, "nonsense", ["nonsense"])])
def test_varying_what_the_surface_does_not_have_changes_nothing(shaped, surface, parameter, words):
    start = lens(shaped)
    r = _vary((1, "r^4"), (surface, parameter))
    refused(shaped, r, start, *words)


def test_varying_never_ends_a_return_or_a_pickup(shaped):
    shaped.fake.surfaces[3].update({"typ dec": "RET", "ret": 1, "typ sur": "ASP", "shape": {("A", 0): 1.25e-7}})
    shaped.fake.pickups = [("A", 0, 3, "A", 0, 1, 1.0)]
    start = lens(shaped)
    refused(shaped, _vary((3, "tilt_alpha")), start, "return")
    refused(shaped, _vary((3, "r^4")), start, "pickup")


def test_a_change_that_fails_takes_the_whole_request_back(shaped):
    start = lens(shaped)
    shaped.fake.outputs["BC S1 0"] = "Command End:"  # accepted, and ignored
    r = _vary((1, "r^4"), (1, "r^6"))
    refused(shaped, r, start, "as it was")
    assert r["failed_rows"] == 1 and r["results"][1]["now"] == "frozen"


def test_optimize_takes_them_and_reports_each_before_and_after(shaped):
    from codev_mcp import optimize
    fake = shaped.fake
    fake.async_text = "CYCLE NUMBER 0:\n ERR. F.  =   2.0\nCYCLE NUMBER 1:\n ERR. F.  =   1.0\n"
    fake.values.update({"(A S1)": 1.25e-7, "(SCO S2 C1)": -1.0, "(ADE S2)": 2.0})
    fake.on_async = lambda text: fake.values.update({"(A S1)": 1.2500000001e-7, "(ADE S2)": 2.5})
    r = optimize.run(shaped, 5, variables=[{"surface": 1, "parameter": "r^4", "vary": True},
                                           {"surface": 2, "parameter": "conic", "vary": True},
                                           {"surface": 2, "parameter": "tilt_alpha", "vary": True}],
                     constraints=None, thickness_limits=None, field_weights=None, error_function="ray", cycles=1,
                     release_solves=False)
    assert r["ok"], r
    assert r["variables"]["S1 A"] == {"before": 1.25e-7, "after": 1.2500000001e-7, "name": "r^4"}
    assert r["variables"]["S2 SCO K"] == {"before": -1.0, "after": -1.0, "name": "conic"}
    assert r["variables"]["S2 ADE"] == {"before": 2.0, "after": 2.5, "name": "tilt_alpha"}


# -- manufacturability ----------------------------------------------------------


@pytest.mark.parametrize("kind", ["SPS ODD", "SPS QBF", "SPS QCN"])
def test_rotational_aspheres_are_judged_from_their_sag(eng, kind):
    eng.fake.surfaces[1].update({"typ sur": kind, "sag": lambda h: 0.004 * h * h})
    element = server.check_manufacturability()["elements"][0]
    back = 20 - math.sqrt(400 - 49)  # the second surface, out to the full diameter
    assert element["edge_thickness"] == pytest.approx(2.0 - 0.004 * 49 - back)
