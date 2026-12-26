"""Glass names are read back with their catalogue, as set_surface accepts them.

The same name can be in several catalogues (#32): the fake has HF1 in two, and
like CODE V takes the first when no catalogue is given.
"""

import pytest

from codev_mcp import server, snapshots


@pytest.fixture
def eng(make_engine, monkeypatch):
    engine, factory = make_engine()
    monkeypatch.setattr(server, "engine", engine)
    engine.start()
    engine.fake = factory.last
    engine.fake.values["(OAL)"] = 50.0
    return engine


def _glasses():
    r = server.get_surface_table()
    assert r["ok"], r
    return [row["glass"] for row in r["surfaces"]]


def test_the_surface_table_names_the_catalogue(eng):
    assert _glasses() == ["", "NBK7_SCHOTT", "", ""]


def test_set_surface_reports_which_catalogue_a_bare_name_came_from(eng):
    r = server.set_surface(1, glass="HF1")
    assert r["ok"], r
    assert (r["before"]["glass"], r["after"]["glass"]) == ("NBK7_SCHOTT", "HF1_CDGM")
    assert (r["applied"][0]["from"], r["applied"][0]["to"]) == ("NBK7_SCHOTT", "HF1_CDGM")


@pytest.mark.parametrize("glass", ["HF1_NHG", "hf1_nhg", "517642_SCHOTT"])
def test_a_name_read_back_can_be_set_again(eng, glass):
    r = server.set_surface(1, glass=glass)
    assert r["ok"] and r["after"]["glass"] == glass.upper(), r
    assert _glasses()[1] == glass.upper()


def test_a_glass_that_lands_in_another_catalogue_is_a_failure(eng):
    real = eng.fake._enter_glass
    eng.fake._enter_glass = lambda surface, text: real(surface, "HF1_CDGM")
    r = server.set_surface(1, glass="HF1_NHG")
    assert not r["ok"] and "HF1_CDGM" in r["error_detail"]


@pytest.mark.parametrize("asked, reads", [("AIR", ""), ("1.5168:64.17", "1.5168:64.17"), ("'LOCAL'", "'LOCAL'")])
def test_glass_without_a_catalogue_keeps_its_name(eng, asked, reads):
    r = server.set_surface(1, glass=asked)  # LOCAL is a private glass: defined in the lens, in no catalogue
    assert r["ok"] and r["after"]["glass"] == reads, r
    assert _glasses()[1] == reads


def test_snapshots_saved_before_catalogues_were_read_still_verify(eng):
    """Their fingerprints hold the bare name, so the fingerprint must keep it."""
    assert eng.with_ops(snapshots.fingerprint)["surfaces"][1][2] == "NBK7"


def test_a_catalogue_that_cannot_be_read_leaves_the_bare_name(eng):
    """Setting NBK7_SCHOTT must not count as failed because of it."""
    real = eng.fake.EvaluateExpression

    def evaluate(expression):
        if expression.startswith("(GLA CAT"):
            eng.fake._events.OnCodeVError("Error: Invalid data")
            return 0.0
        return real(expression)

    eng.fake.EvaluateExpression = evaluate
    r = server.set_surface(1, glass="NBK7_SCHOTT")
    assert r["ok"] and r["errors"] == [] and r["after"]["glass"] == "NBK7", r


def test_a_glass_that_cannot_be_read_fails_the_table_instead_of_passing_for_air(eng):
    eng.fake.surfaces[1]["gla"] = None  # the fake answers "Invalid data", as CODE V does for a bad item
    r = server.get_surface_table()
    assert r["ok"] is False and "(GLA S1)" in r["error_detail"]
