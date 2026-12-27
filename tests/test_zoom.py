"""Zoom positions: read with the lens, edited all or nothing, never overwritten by the other tools, optimized one by one."""

import copy
from pathlib import Path

import pytest

from codev_mcp import plots, server
from codev_mcp.engine import CodeVEngine
from fake_zoom import ZoomCodeV
from test_parsers import HEADER, _lis_row


FROZEN = {"CCY": "100", "THC": "100"}
LIS = "\n".join([
    "     Synthetic lens", HEADER, _lis_row("> OBJ:", "INFINITY", "INFINITY", "", FROZEN),
    _lis_row("STO:", "20.00000", "2.000000", "TESTBK7_CAT", FROZEN), _lis_row("2:", "-20.00000", "5.000000", "", FROZEN),
    _lis_row("3:", "30.00000", "43.000000", "", FROZEN), _lis_row("IMG:", "INFINITY", "0.000000", "", FROZEN),
    "", "SPECIFICATION DATA", "   FNO        4.50000"])


@pytest.fixture
def eng(tmp_path, monkeypatch):
    fakes = []

    def factory(handler_cls):
        fakes.append(ZoomCodeV(handler_cls))
        return fakes[-1]

    engine = CodeVEngine(start_dir=str(tmp_path / "work"), idle_seconds=None, com_factory=factory)
    monkeypatch.setattr(server, "engine", engine)
    engine.start()
    fake = engine.fake = fakes[-1]
    fake.surfaces.insert(3, {"rdy": 30.0, "thi": 43.0, "gla": "", "cir": None})
    fake.surfaces[2]["thi"] = 5.0
    fake.outputs["LIS"] = LIS
    fake.values["(OAL)"] = 50.0
    yield engine
    engine.shutdown()
    engine.stop()


def change(*changes, **given):
    return server.set_zoom(changes=[server.ZoomChange(**c) for c in changes] or None, **given)


def lens(eng):
    """What the fake holds, but for the order in which things were zoomed."""
    return copy.deepcopy({k: v for k, v in eng.fake._lens().items() if k != "tolerances"})


def values(r=None):
    zoom = (r or server.get_system_data()).get("zoom") or {}
    return {(v["parameter"], v.get("surface", v.get("field", v.get("wavelength", 0)))): v["values"] for v in zoom.get("values", [])}


GAPS = {"parameter": "thickness", "surface": 2, "values": [5.0, 6.0, 7.0]}


@pytest.fixture
def zoomed(eng):
    """Three positions, with a moving group."""
    r = change(GAPS, positions=3)
    assert r["ok"] and r["errors"] == [], r
    return eng


# -- reading --------------------------------------------------------------------


def test_a_lens_without_zoom_says_nothing_about_it_and_is_not_written_out_for_it(eng):
    data = server.get_system_data()
    assert "zoom" not in data and "by_zoom" not in server.get_system_summary()
    assert not any(c.upper().startswith("WRL") for c in eng.fake.commands)
    assert not any("zoomed" in s for s in server.get_surface_table()["surfaces"])


def test_every_zoomed_value_is_read_with_its_name(zoomed):
    zoomed.fake.surfaces[2]["cir"] = 5.0
    r = change({"parameter": "radius", "surface": 1, "values": [20, 25, 0]}, {"parameter": "glass", "surface": 1, "values": ["NBK7_SCHOTT", "HF1_NHG", "AIR"]},
               {"parameter": "clear_aperture", "surface": 2, "values": [5, 6, 7]}, {"parameter": "field_y", "field": 3, "values": [20, 15, 10]},
               {"parameter": "wavelength_weight", "wavelength": 1, "values": [1, 2, 3]}, {"parameter": "reference_wavelength", "values": [1, 2, 3]},
               {"parameter": "fno", "values": [4, 5, 6]}, {"parameter": "stop", "values": [1, 2, 1]})
    assert r["ok"] and r["errors"] == [], r
    assert values() == {
        ("thickness", 2): [5.0, 6.0, 7.0], ("radius", 1): [20.0, 25.0, 1e18], ("glass", 1): ["NBK7_SCHOTT", "HF1_NHG", "AIR"],
        ("clear_aperture", 2): [5.0, 6.0, 7.0], ("field_y", 3): [20.0, 15.0, 10.0], ("wavelength_weight", 1): [1.0, 2.0, 3.0],
        ("reference_wavelength", 0): [1, 2, 3], ("fno", 0): [4.0, 5.0, 6.0], ("stop", 0): [1, 2, 1]}
    rows = server.get_surface_table()["surfaces"]
    assert rows[1]["zoomed"] == {"radius": [20.0, 25.0, 1e18], "glass": ["NBK7_SCHOTT", "HF1_NHG", "AIR"]} and "zoomed" not in rows[0]


def test_a_value_without_a_name_in_the_tools_has_the_one_of_codev(zoomed):
    zoomed.fake.zoomed["RED"] = ["-0.5", "-0.6", "-0.7"]
    zoomed.fake._enter = lambda base, value, enter=zoomed.fake._enter: None if base == "RED" else enter(base, value)
    zoomed.fake._zoom("PIM", ["YES", "NO", "YES"])
    found = values()
    assert found[("RED", 0)] == [-0.5, -0.6, -0.7] and found[("paraxial_image_solve", 0)] == [True, False, True]


def test_the_summary_has_the_first_order_at_each_position(zoomed):
    change({"parameter": "radius", "surface": 1, "values": [20, 24, 28]}, titles=["wide", "mid", "tele"])
    r = server.get_system_summary()
    assert [(x["zoom"], x["title"], x["efl"]) for x in r["by_zoom"]] == [(1, "wide", 50.0), (2, "mid", 60.0), (3, "tele", 70.0)]
    assert server.get_system_data()["zoom"]["titles"] == ["wide", "mid", "tele"]


def test_positions_that_are_switched_off_are_pointed_out(zoomed):
    zoomed.fake.values["(POS Z2)"] = 0.0
    assert server.get_system_data()["zoom"]["active"] == [True, False, True]


# -- changing values ------------------------------------------------------------


def test_a_value_per_position(eng):
    r = change(GAPS, positions=3)
    assert r["ok"] and r["zoom_positions"] == {"before": 1, "after": 3}
    assert r["changed"] == [{**GAPS, "zoomed": True}] and values(r) == {("thickness", 2): [5.0, 6.0, 7.0]}
    assert len(r["first_order"]["after"]) == 3 and "lost" not in r and "also_changed" not in r


def test_one_position_changes_and_the_others_stay(zoomed):
    r = change({"parameter": "thickness", "surface": 2, "value": 9, "position": 2})
    assert r["ok"] and values() == {("thickness", 2): [5.0, 9.0, 7.0]} and "lost" not in r
    r = change({"parameter": "thickness", "surface": 1, "value": 3, "position": 2})  # not zoomed before
    assert r["ok"] and values()[("thickness", 1)] == [2.0, 3.0, 2.0]
    r = change({"parameter": "thickness", "surface": 1, "values": [None, None, 4]})
    assert r["ok"] and values()[("thickness", 1)] == [2.0, 3.0, 4.0]


def test_the_same_everywhere_again_says_what_it_was(zoomed):
    r = change({"parameter": "thickness", "surface": 2, "value": 6.5})
    assert r["ok"] and r["lost"] == {"values": [GAPS]} and values() == {}
    assert r["changed"][0]["values"] == [6.5] * 3 and r["changed"][0]["zoomed"] is False


def test_values_that_do_not_differ_are_marked(eng):
    r = change({"parameter": "epd", "values": [10, 10]}, positions=2)
    assert r["ok"] and r["zoom"]["values"] == [{"parameter": "epd", "values": [10.0, 10.0], "differs": False}]


def test_coefficients_and_tilts_by_the_names_of_the_other_tools(zoomed):
    server.set_asphere(1, shape="even_asphere", conic=0.0)
    server.set_decenter(2, tilt_alpha=0.0)
    r = change({"parameter": "conic", "surface": 1, "values": [0, -1, -2]}, {"parameter": "r^4", "surface": 1, "values": [0, 1e-9, -2.5e-9]},
               {"parameter": "tilt_alpha", "surface": 2, "values": [0, 1, 2]})
    assert r["ok"], r
    assert values()[("r^4", 1)] == [0.0, 1e-9, -2.5e-9] and values()[("tilt_alpha", 2)] == [0.0, 1.0, 2.0]


def test_a_value_that_does_not_come_out_right_leaves_the_lens_as_it_was(zoomed):
    zoomed.fake.sticks = "THI S2"
    start = lens(zoomed)
    r = change({"parameter": "radius", "surface": 1, "values": [20, 30, 40]}, {"parameter": "thickness", "surface": 2, "value": 9, "position": 3})
    assert not r["ok"] and "reads back as 5 / 6 / 7, not 5 / 6 / 9 (zoom position 3)" in r["error_detail"]
    assert lens(zoomed) == start and not list(Path(zoomed.start_dir).rglob("before-*"))


@pytest.mark.parametrize("given, words", [
    ({"parameter": "thickness", "surface": 2, "values": [1, 2]}, "2 values for 3 zoom positions"),
    ({"parameter": "thickness", "surface": 2, "values": [None] * 3}, "every value is null"),
    ({"parameter": "thickness", "surface": 2}, "either values"),
    ({"parameter": "thickness", "surface": 2, "value": 1, "values": [1, 2, 3]}, "either values"),
    ({"parameter": "thickness", "surface": 2, "values": [1, 2, 3], "position": 1}, "position goes with value"),
    ({"parameter": "thickness", "surface": 2, "value": 1, "position": 4}, "no zoom position 4"),
    ({"parameter": "thickness", "surface": 9, "value": 1}, "There is no surface 9"),
    ({"parameter": "thickness", "value": 1}, "needs a surface number"),
    ({"parameter": "thickness", "surface": 2, "field": 1, "value": 1}, "takes no field number"),
    ({"parameter": "thickness", "surface": 2, "value": "thin"}, "must be a number"),
    ({"parameter": "field_y", "field": 4, "value": 1}, "There is no field 4"),
    ({"parameter": "stop", "value": 9, "position": 2}, "from 1 to 3"),
    ({"parameter": "wavelength_weight", "wavelength": 1, "value": 1.5}, "whole numbers"),
    ({"parameter": "clear_aperture", "surface": 2, "value": 4, "position": 1}, "is not set"),
    ({"parameter": "epd", "value": 9, "position": 2}, "values for all positions"),
    ({"parameter": "glass", "surface": 1, "value": "NBK7; DEL S1"}, "glass"),
    ({"parameter": "glass", "surface": 1, "values": ["NBK7", "NOSUCH", "NBK7"]}, "NOSUCH is not in"),
    ({"parameter": "conic", "surface": 1, "value": 1}, "set_asphere first"),
    ({"parameter": "tilt_alpha", "surface": 1, "value": 1}, "set_decenter first"),
    ({"parameter": "wavelength", "surface": 1, "value": 1}, "no parameter of set_zoom"),
])
def test_what_cannot_be_done_is_refused_and_changes_nothing(zoomed, given, words):
    start = lens(zoomed)
    r = change({"parameter": "radius", "surface": 3, "value": 31}, given)
    assert not r["ok"] and words in r["error_detail"], r
    assert lens(zoomed) == start


def test_nothing_or_two_things_at_once_are_refused(zoomed):
    assert "Nothing to change" in server.set_zoom()["error_detail"]
    assert "Give one of" in server.set_zoom(positions=2, copy_position=1)["error_detail"]


# -- the image solve ------------------------------------------------------------


def test_one_image_solve_for_every_position(zoomed):
    r = change({"parameter": "paraxial_image_solve", "value": True})
    assert r["ok"] and values()[("paraxial_image_solve", 0)] == [True] * 3
    assert values()[("thickness", 3)] == [43.0, 42.0, 41.0]
    r = change({"parameter": "thickness", "surface": 2, "value": 16, "position": 3})
    assert r["ok"] and r["also_changed"] == [{"parameter": "thickness", "surface": 3, "before": [43.0, 42.0, 41.0], "after": [43.0, 42.0, 32.0]}]


def test_a_value_where_the_solve_acts_is_refused_and_elsewhere_taken(zoomed):
    change({"parameter": "paraxial_image_solve", "values": [False, True, True]})
    r = change({"parameter": "thickness", "surface": 3, "value": 40, "position": 2})
    assert not r["ok"] and "solve" in r["error_detail"] and "paraxial_image_solve" in r["error_detail"]
    # The positions that are solved move with a later change of the same call.
    r = change({"parameter": "thickness", "surface": 3, "value": 40, "position": 1}, {"parameter": "thickness", "surface": 2, "values": [5, 7, 9]})
    assert r["ok"] and values()[("thickness", 3)] == [40.0, 41.0, 39.0]
    assert r["changed"][0]["values"] == [40.0, 41.0, 39.0]


def test_a_solve_at_position_1_only_is_pointed_out(eng):
    eng.fake.image_solve = True
    r = change(GAPS, positions=3)
    assert "position 1 only" in r["zoom"]["solve_note"]
    assert "solve_note" not in change({"parameter": "paraxial_image_solve", "value": True})["zoom"]


# -- positions and titles ---------------------------------------------------------


def test_removing_positions_says_what_is_lost(zoomed):
    server.set_zoom(titles=["wide", "mid", "tele"])
    r = server.set_zoom(remove_positions=[2])
    assert r["ok"] and values() == {("thickness", 2): [5.0, 7.0]}
    assert r["lost"] == {"positions": [{"position": 2, "title": "mid", "values": [{"parameter": "thickness", "surface": 2, "value": 6.0}]}]}
    assert server.get_system_data()["zoom"]["titles"] == ["wide", "tele"]


def test_back_to_one_position(zoomed):
    r = server.set_zoom(positions=1)
    assert r["ok"] and r["zoom"] is None and "zoom" not in server.get_system_data()
    assert [p["values"][0]["value"] for p in r["lost"]["positions"]] == [6.0, 7.0]


def test_a_copy_comes_after_its_original(zoomed):
    r = server.set_zoom(copy_position=1)
    assert r["ok"] and values() == {("thickness", 2): [5.0, 5.0, 6.0, 7.0]} and "lost" not in r and "also_changed" not in r
    assert server.set_zoom(copy_position=4)["ok"] and values() == {("thickness", 2): [5.0, 5.0, 6.0, 7.0, 7.0]}


def test_all_positions_cannot_be_removed(zoomed):
    start = lens(zoomed)
    assert "every zoom position" in server.set_zoom(remove_positions=[1, 2, 3])["error_detail"]
    assert "no zoom position 5" in server.set_zoom(remove_positions=[5])["error_detail"] and lens(zoomed) == start


def test_titles(zoomed):
    r = server.set_zoom(titles=["it's; wide", None, "tele!"])
    assert r["ok"] and r["zoom"]["titles"] == ["it's; wide", "Fake test lens", "tele!"]
    assert any("title of the lens" in w and "set_requirements" in w for w in r["warnings"])
    assert not server.set_zoom(titles=["a", "b"])["ok"] and not server.set_zoom(titles=['a "b"', "b", "c"])["ok"]
    assert "titles" not in server.set_zoom(titles=[])["zoom"]


def test_vignetting_is_recomputed_at_every_position_when_asked(zoomed):
    field = {"parameter": "field_y", "field": 3, "values": [20, 15, 10]}
    assert "do not follow" in change(field)["note"]
    r = change(field, vignetting="recompute")
    assert r["ok"] and "note" not in r and values()[("vuy", 1)] == pytest.approx([0.11, 0.12, 0.13])


# -- the other tools ----------------------------------------------------------------


@pytest.mark.parametrize("given, call", [
    ({"parameter": "thickness", "surface": 2}, lambda: server.set_surface(2, thickness=1.0)),
    ({"parameter": "radius", "surface": 1}, lambda: server.set_surface(1, thickness=1.0, radius=1.0)),
    ({"parameter": "fno"}, lambda: server.set_aperture("epd", 9.0)),
    ({"parameter": "field_y", "field": 2}, lambda: server.set_fields([0.0, 5.0])),
    ({"parameter": "field_weight", "field": 2}, lambda: server.set_fields([0.0, 5.0])),
    ({"parameter": "wavelength_weight", "wavelength": 2}, lambda: server.set_wavelengths([600.0, 500.0])),
    ({"parameter": "reference_wavelength"}, lambda: server.set_wavelengths([600.0, 500.0])),
    ({"parameter": "stop"}, lambda: server.set_stop(2)),
    ({"parameter": "glass", "surface": 1}, lambda: server.set_surface(1, glass="HF1_NHG")),
    ({"parameter": "glass", "surface": 1}, lambda: server.set_surface(1, mirror=True)),  # which takes the glass before it
    ({"parameter": "glass", "surface": 1}, lambda: server.replace_glass("HF1_CDGM", surfaces=[1])),
    ({"parameter": "glass", "surface": 1}, lambda: server.replace_glass("HF1_CDGM", old="OLD1")),  # which it has at position 2 only
])
def test_no_other_tool_overwrites_a_zoomed_value(zoomed, given, call):
    per_position = ["NBK7_SCHOTT", "OLD1_SCHOTT", "NBK7_SCHOTT"] if given["parameter"] == "glass" else [1, 2, 3]
    assert change({**given, "values": per_position})["ok"]
    start, sent = lens(zoomed), len(zoomed.fake.commands)
    r = call()
    assert not r["ok"] and "is zoomed" in r["error_detail"] and "set_zoom" in r["error_detail"], r
    assert lens(zoomed) == start
    assert all(c.upper().startswith(("WRL", "SAV")) for c in zoomed.fake.commands[sent:])


def test_values_beside_a_zoomed_one_still_change(zoomed):
    for r in (server.set_surface(1, thickness=2.5), server.set_aperture("fno", 5.0)):
        assert r["ok"], r
    assert server.set_fields([0.0, 9.0], vignetting="keep")["ok"] and values() == {("thickness", 2): [5.0, 6.0, 7.0]}


def test_new_fields_take_zoomed_vignetting_along(zoomed):
    change(vignetting="recompute")
    r = server.set_fields([0.0, 9.0, 12.0], vignetting="clear")
    assert r["ok"] and r["errors"] == [] and not any(k[0] == "vuy" for k in values())
    r = server.set_fields([0.0, 9.0, 12.0], vignetting="recompute")
    assert r["ok"] and values()[("vuy", 3)] == pytest.approx([0.31, 0.32, 0.33])


def test_a_deleted_surface_gives_its_zoomed_values(zoomed):
    r = server.delete_surface(2)
    assert r["deleted"]["zoomed"] == [GAPS]


def test_a_plot_of_one_position_leaves_the_others_in_use(zoomed, monkeypatch):
    zoomed.fake.values["(POS Z3)"] = 0.0
    for command in ("POS Z1 NO; POS Z2 YES; POS Z3 NO", "POS Z1 YES; POS Z2 YES; POS Z3 NO"):
        zoomed.fake.outputs[command] = "Command End:\r\n"
    r = plots.render(zoomed, "mtf", None, 800, zoom=2)
    assert r["error_detail"] == "CODE V produced no image."  # the fake draws nothing
    sent = [c for c in zoomed.fake.commands if c.startswith(("POS", "MTF"))]
    assert sent == ["POS Z1 NO; POS Z2 YES; POS Z3 NO", "MTF; GO", "POS Z1 YES; POS Z2 YES; POS Z3 NO"]
    assert "no zoom position 4" in plots.render(zoomed, "mtf", None, 800, zoom=4)["error_detail"]


# -- variables and optimization -----------------------------------------------------


def vary(**given):
    return server.set_variables([server.VariableChange(**given)])


def test_a_value_varies_at_the_positions_named(zoomed):
    r = vary(surface=2, parameter="thickness", vary=True, zooms=[1, 3])
    [row] = r["results"]
    assert r["ok"] and row["zooms"] == [1, 3] and row["now"] == "variable" and row["command"] == "THC S2 Z1 0; THC S2 Z3 0"
    assert server.list_variables()["variables"] == [{"surface": 2, "parameter": "thickness", "zooms": [1, 3]}]
    assert vary(surface=2, parameter="thickness", vary=False, zooms=[1])["ok"]
    assert server.list_variables()["variables"] == [{"surface": 2, "parameter": "thickness", "zooms": [3]}]


def test_a_value_that_is_not_zoomed_cannot_vary_at_one_position(zoomed):
    r = vary(surface=1, parameter="radius", vary=True, zooms=[2])
    assert not r["ok"] and "set_zoom" in r["error_detail"] and zoomed.fake.codes == {}
    assert "no zoom position 4" in vary(surface=2, parameter="thickness", vary=True, zooms=[4])["error_detail"]


def test_a_solve_is_protected_at_the_position_where_it_acts(zoomed):
    change({"parameter": "paraxial_image_solve", "values": [False, True, True]})
    r = vary(surface=3, parameter="thickness", vary=True, zooms=[2])
    assert not r["ok"] and [(c["solve"], c["zooms"]) for c in r["solve_conflicts"]] == [("PIM", [2])]
    r = vary(surface=3, parameter="thickness", vary=True)
    assert "zooms" not in r["solve_conflicts"][0]
    assert vary(surface=3, parameter="thickness", vary=True, zooms=[1])["ok"]
    assert {"surface": 3, "parameter": "thickness", "solve": "PIM", "zooms": [2, 3]} in server.list_variables()["solves"]


def test_optimize_reports_each_position(zoomed):
    def run(text):
        zoomed.fake._zoom("RDY S1", ["20", "24", "28"])

    zoomed.fake.on_async = run
    zoomed.fake.fw = [1.0, 0.5, 1.0]
    zoomed.fake.codes["CCY S1"] = [0]
    c = server.Constraint
    r = server.optimize(constraints=[c(quantity="EFL", qualifiers="Z1", equals=50), c(quantity="EFL", qualifiers="Z2", equals=60),
                                     c(quantity="EFL", qualifiers="Z3", equals=71)], zoom_weights=[1, 2, 0])
    assert r["ok"], r
    assert [(x["zoom"], x["before"], x["value"], x["status"][:3]) for x in r["constraints"]] == [
        (1, 50.0, 50.0, "met"), (2, 50.0, 60.0, "met"), (3, 50.0, 70.0, "off")]
    assert [(x["weight"], x["efl"]) for x in r["by_zoom"]] == [
        (1.0, {"before": 50.0, "after": 50.0}), (2.0, {"before": 50.0, "after": 60.0}), (0.0, {"before": 50.0, "after": 70.0})]
    assert r["by_zoom"][1]["rms_spot_diameter"]["after"] == pytest.approx([0.021, 0.022, 0.023]) and "zoom_note" not in r
    assert "WTF F2 Z2 1; " in r["command"] and "WTF F2 Z1 0.5; " in r["command"] and "WTF F1 Z3 0; " in r["command"]


def test_a_constraint_without_a_position_is_said_to_hold_at_the_first(zoomed):
    zoomed.fake.codes["CCY S1"] = [0]
    r = server.optimize(constraints=[server.Constraint(quantity="EFL", equals=50)])
    assert "held EFL at zoom position 1 only" in r["zoom_note"] and r["constraints"][0]["zoom"] == 1


def test_the_wrong_number_of_weights_changes_nothing(zoomed):
    start = lens(zoomed)
    r = server.optimize(variables=[server.VariableChange(surface=1, parameter="radius", vary=True)], zoom_weights=[1, 2])
    assert not r["ok"] and "(3), not 2" in r["error_detail"] and lens(zoomed) == start


def test_optimize_without_zoom_returns_what_it_did(eng):
    eng.fake.codes["CCY S1"] = [0]
    r = server.optimize(constraints=[server.Constraint(quantity="EFL", equals=50)])
    assert r["ok"] and not {"by_zoom", "zoom_note"} & set(r) and not {"zoom", "before"} & set(r["constraints"][0])
