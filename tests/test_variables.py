"""Which values optimization may move: every kind of variable, not only radii, thicknesses and glasses.

The listing gives the solves; the lens written as commands (WRL) gives every
control code. Both texts are synthetic, in CODE V's formats.
"""

from pathlib import Path

import pytest

from codev_mcp import edits, optimize, server, variables
from test_parsers import HEADER, _lis_row

FROZEN = {"CCY": "100", "THC": "100"}
ASPHERE = ["      ASP:", "      K  :    0.000000   KC :     100", "      AC :       0       BC :       0", ""]
LIS = "\n".join([
    "     Synthetic aspheric lens",
    HEADER,
    _lis_row("> OBJ:", "INFINITY", "INFINITY", "", FROZEN),
    _lis_row("STO:", "20.00000", "2.000000", "TESTBK7_CAT", {"CCY": "0", "THC": "100"}),
    *ASPHERE,
    _lis_row("2:", "-20.00000", "48.000000", "", {"CCY": "0", "THC": "PIM"}),
    _lis_row("IMG:", "INFINITY", "0.000000", "", {"CCY": "100", "THC": "0"}),
    "",
    "SPECIFICATION DATA",
    "   FNO        4.50000",
])


def _seq(first="", second="", image="THC 0", after="GO"):
    """A lens as WRL writes it: codes of 100 (frozen) are mostly left out."""
    return "\n".join([
        "RDM;LEN       \"VERSION: 1\"", "TITLE 'A title; CCY 0'", "DIM   M", "SO    0.0 0.1e14",
        "S     20.0 2.0 TESTBK7_CAT", f"  {first}", "  STO", "S     -20.0 48.0", f"  {second}", "  PIM",
        "SI    0.0 0.0", f"  {image}", "UID   S0 \"3c5a\"", after, ""])


@pytest.fixture
def eng(make_engine, monkeypatch):
    engine, factory = make_engine()
    monkeypatch.setattr(server, "engine", engine)
    engine.start()
    engine.fake = factory.last
    engine.fake.outputs["LIS"] = LIS
    return engine


def _named(entries):
    return {(e.get("surface"), e["parameter"], *([tuple(e["zooms"])] if "zooms" in e else [])) for e in entries}


def test_the_listing_is_read_past_an_aspheric_surface(eng):
    """A blank line follows the aspheric coefficients; the table goes on after it."""
    r = eng.with_ops(lambda ops: {"rows": edits.control_codes(ops)})
    assert [row["surface"] for row in r["rows"]] == [0, 1, 2, 3]
    assert r["rows"][2]["THC"] == "PIM"


def test_an_edit_behind_an_aspheric_surface_is_confirmed(eng):
    eng.fake.outputs["CCY S2 0"] = "Command End:"
    r = server.set_variables([server.VariableChange(surface=2, parameter="radius", vary=True)])
    assert r["ok"] and r["results"][0]["now"] == "variable", r


def test_every_kind_of_variable_is_listed(eng):
    eng.fake.sequence = _seq("CCY 0; KC 0; AC  0; BC 0; CC 100", "CCY 0; ADC 0; BDC 100; HCC C1 0; HCO&\n   C2 -0.6e-11; HCC C2 0")
    r = server.list_variables()
    assert r["ok"] and r["errors"] == [], r
    assert _named(r["variables"]) == {
        (1, "radius"), (1, "K"), (1, "A"), (1, "B"), (2, "radius"), (2, "ADE"), (2, "HCO C1"), (2, "HCO C2"),
        (3, "thickness")}
    assert {"surface": 1, "parameter": "A", "code": "AC S1"} in r["variables"]
    assert {"surface": 2, "parameter": "HCO C2", "code": "HCC S2 C2"} in r["variables"]
    assert {"surface": 1, "parameter": "radius"} in r["variables"]  # as it always was
    assert r["solves"] == [{"surface": 2, "parameter": "thickness", "solve": "PIM"}]
    assert "Everything not listed is frozen" in r["note"]


def test_variables_that_differ_by_zoom_position(eng):
    eng.fake.sequence = _seq("CCY 0; THC 0; AC 0", after="\n".join([
        "ZOO   3", "ZOO   THI S1 2.0 2.1 2.2", "ZOO THC S1 0 100 0", "ZOO CCY S2 100 100 100", "ZOO AC S1 0 2 100", "GO"]))
    r = server.list_variables()
    assert _named(r["variables"]) == {(1, "radius"), (1, "thickness", (1, 3)), (1, "A", (1,)), (3, "thickness")}
    assert r["coupled"] == [{"surface": 1, "parameter": "A", "code": "AC S1", "zooms": [2], "group": 2}]
    assert "zoom" in r["note"]


def test_a_variable_of_the_object_surface(eng):
    eng.fake.sequence = _seq(after="ZOO   2\nZOO ADC S0 0 100\nGO")
    found = [e for e in server.list_variables()["variables"] if e.get("surface") == 0]
    assert found == [{"surface": 0, "parameter": "ADE", "code": "ADC SO", "name": "tilt_alpha", "zooms": [1]}]
    assert variables.value_items(found[0]) == {"S0 ADE Z1": "(ADE SO Z1)"}


def test_a_variable_of_a_field_not_a_surface(eng):
    eng.fake.sequence = _seq(after="AFC   YES\nACM   0.6 0.3 0.0\nCCM   0 100 0\nGO")
    found = [e for e in server.list_variables()["variables"] if "field" in e]
    assert found == [{"field": 1, "parameter": "ACM", "code": "CCM F1"}, {"field": 3, "parameter": "ACM", "code": "CCM F3"}]


def test_surfaces_of_a_non_sequential_range_are_counted(eng):
    eng.fake.sequence = _seq("AC 0").replace("S     -20.0 48.0", "N     -20.0 AIR REFR AIR")
    assert _named(server.list_variables()["variables"]) == {(1, "A"), (3, "thickness")}


def test_couplings_of_aspheric_coefficients(eng):
    eng.fake.sequence = _seq("AC 4", "AC -4; CCY 1")
    r = server.list_variables()
    assert [(c["surface"], c["parameter"], c["group"]) for c in r["coupled"]] == [(1, "A", 4), (2, "radius", 1), (2, "A", -4)]


@pytest.mark.parametrize("sequence", [None, "SO    0.0 0.1e14\nS     20.0 2.0\n  CCY 0\nGO\n"])  # WRL failed; surfaces missing
def test_what_could_not_be_read_is_not_called_frozen(eng, sequence):
    eng.fake.sequence = sequence
    r = server.list_variables()
    assert r["ok"] and r["errors"] == [], r
    assert _named(r["variables"]) == {(1, "radius"), (2, "radius"), (3, "thickness")}
    assert "Everything not listed is frozen" not in r["note"] and "may be variable" in r["note"]


def test_the_written_lens_is_deleted_again(eng, tmp_path):
    eng.fake.sequence = _seq("CCY 0")
    server.list_variables()
    path = next(c for c in eng.fake.commands if c.startswith("wrl ")).split('"')[1]
    assert path.endswith(".seq")
    assert not Path(path).exists() and Path(eng.start_dir) in Path(path).parents


def _nothing_varies_in_the_listing(eng):
    eng.fake.outputs["LIS"] = "\n".join([HEADER, *(_lis_row(f"{k}:", "20.0", "2.0", "", FROZEN) for k in range(1, 3)), "",
                                         "SPECIFICATION DATA"])


def _optimize(eng, **kwargs):
    eng.fake.async_text = "CYCLE NUMBER 0:\n ERR. F.  =   2.0\nCYCLE NUMBER 1:\n ERR. F.  =   1.0\n"
    return optimize.run(eng, 5, variables=None, constraints=None, thickness_limits=None, field_weights=None,
                        error_function="ray", cycles=1, release_solves=False, **kwargs)


def test_optimize_reports_every_value_that_may_move(eng):
    eng.fake.sequence = _seq("AC 0; THC 0", "CCY 5; HCC C1 0", image="CCY 5", after="ZOO   2\nZOO THC S1 0 0\nCCM   0 100 100\nGO")
    eng.fake.values.update({"(A S1)": 1e-7, "(HCO S2 C1)": 2e-6, "(THI S1 Z1)": 2.0, "(THI S1 Z2)": 2.5, "(ACM F1)": 0.6})
    r = _optimize(eng)
    assert r["ok"], r
    assert {k: v["after"] for k, v in r["variables"].items()} == {
        "S1 thickness Z1": 2.0, "S1 thickness Z2": 2.5, "S1 A": 1e-7, "S2 HCO C1": 2e-6, "F1 ACM": 0.6,
        "S2 radius": -20.0, "S3 radius": 1e18}


@pytest.mark.parametrize("first", ["AC 0", "CCY 5"])
def test_optimize_runs_when_only_an_aspheric_or_coupled_value_varies(eng, first):
    _nothing_varies_in_the_listing(eng)
    eng.fake.sequence = _seq(first, image="")
    assert _optimize(eng)["ok"]


def test_optimize_refuses_a_lens_without_variables(eng):
    _nothing_varies_in_the_listing(eng)
    eng.fake.sequence = _seq(image="")
    r = _optimize(eng)
    assert r["ok"] is False and "Nothing is variable" in r["error_detail"]


def test_optimize_says_when_it_could_not_read_every_variable(eng):
    r = _optimize(eng)
    assert r["ok"] and "may be variable" in r["variables_note"]
    eng.fake.sequence = _seq("CCY 0")
    assert "variables_note" not in _optimize(eng)
