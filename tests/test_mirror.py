"""set_surface makes a surface a mirror, or turns it back to refracting, and says what that does to the lens."""

import pytest

from codev_mcp import server
from fake_codev import FLAT


@pytest.fixture
def eng(make_engine, monkeypatch):
    """An element (surfaces 1 and 2), two surfaces in air, and the image."""
    engine, factory = make_engine()
    monkeypatch.setattr(server, "engine", engine)
    engine.start()
    fake = engine.fake = factory.last
    air = {"gla": "", "cat": "", "cir": None}
    fake.surfaces = [{**air, "rdy": FLAT, "thi": 1e10}, {**air, "rdy": 20.0, "thi": 2.0, "gla": "NBK7", "cat": "SCHOTT"},
                     {**air, "rdy": -20.0, "thi": 30.0}, {**air, "rdy": FLAT, "thi": 18.0}, {**air, "rdy": FLAT, "thi": 5.0},
                     {**air, "rdy": FLAT, "thi": 0.0}]
    fake.values["(OAL)"] = 50.0
    return engine


def test_a_surface_becomes_a_mirror_and_is_read_back(eng):
    r = server.set_surface(3, mirror=True)
    assert r["ok"] and r["applied"] == [{"field": "mirror", "from": False, "to": True}], r
    assert r["before"]["mirror"] is False and r["after"]["mirror"] is True
    assert eng.fake.surfaces[3]["rmd"] == "REFL"
    rows = server.get_surface_table()["surfaces"]
    assert rows[3]["mirror"] is True and all("mirror" not in row for k, row in enumerate(rows) if k != 3)


def test_the_thicknesses_with_the_wrong_sign_are_named_and_not_changed(eng):
    r = server.set_surface(3, mirror=True)
    signs = r["thickness_signs"]
    assert signs["after_this_surface"] == "negative" and signs["check_surfaces"] == [3, 4] and "-z" in signs["note"]
    assert [s["thi"] for s in eng.fake.surfaces[3:5]] == [18.0, 5.0]
    # In one call, and with a second mirror, after which they are positive again.
    r = server.set_surface(3, mirror=True, thickness=-18.0)
    assert r["ok"] and r["after"]["thickness"] == -18.0 and r["thickness_signs"]["check_surfaces"] == [4]
    r = server.set_surface(4, mirror=True)
    assert r["thickness_signs"]["after_this_surface"] == "positive" and r["thickness_signs"]["check_surfaces"] == []


def test_a_defocus_on_the_image_is_named_when_the_light_there_turns_round(eng):
    assert "image_defocus" not in server.set_surface(3, mirror=True)["thickness_signs"]  # there is none
    eng.fake.surfaces[5]["thi"] = 0.03
    assert "image_defocus" not in server.set_surface(3, mirror=True)["thickness_signs"]  # it was a mirror already
    signs = server.set_surface(3, mirror=False)["thickness_signs"]
    assert signs["image_defocus"] == 0.03 and "0.03" in signs["note"]


def test_back_to_refracting(eng):
    server.set_surface(3, mirror=True, thickness=-18.0)
    r = server.set_surface(3, mirror=False)
    assert r["ok"] and r["applied"][0] == {"field": "mirror", "from": True, "to": False}
    assert r["thickness_signs"]["after_this_surface"] == "positive" and r["thickness_signs"]["check_surfaces"] == [3]
    assert eng.fake.surfaces[3]["rmd"] == "REFR"


def test_the_glass_that_a_mirror_replaces_is_reported_and_does_not_come_back(eng):
    r = server.set_surface(1, mirror=True)
    assert r["ok"] and {"field": "glass", "from": "NBK7_SCHOTT", "to": "", "because": "mirror"} in r["applied"], r
    r = server.set_surface(1, mirror=False)
    assert r["after"]["glass"] == "" and "glass" in r["glass_note"]
    r = server.set_surface(2, mirror=True)
    assert r["ok"] and "glass_note" not in r
    # Given in the same call, it does.
    server.set_surface(1, mirror=True)
    r = server.set_surface(1, mirror=False, glass="NBK7_SCHOTT")
    assert r["ok"] and r["after"]["glass"] == "NBK7_SCHOTT" and "glass_note" not in r


def test_a_glass_put_on_a_mirror_shows_that_the_mirror_is_gone(eng):
    server.set_surface(3, mirror=True)
    r = server.set_surface(3, glass="NBK7_SCHOTT")
    assert r["ok"] and r["before"]["mirror"] is True and r["after"]["mirror"] is False
    assert any("REFR" in w for w in r["warnings"])


def test_a_mirror_that_codev_does_not_take_is_a_failure(eng):
    """With a glass that follows a pickup, CODE V ignores the command without a word."""
    eng.fake.surfaces[1]["glass_pickup"] = True
    r = server.set_surface(1, mirror=True, thickness=-3.0)
    assert not r["ok"] and r["failed_field"] == "mirror" and "pickup" in r["error_detail"]
    assert r["applied"] == [] and eng.fake.surfaces[1]["thi"] == 2.0


@pytest.mark.parametrize("kwargs, words", [
    ({"surface": 0, "mirror": True}, "object"), ({"surface": 5, "mirror": True}, "image"),
    ({"surface": 3, "mirror": True, "glass": "NBK7_SCHOTT"}, "same medium"),
    ({"surface": 3, "glass": "REFL"}, "mirror"), ({"surface": 3, "mirror": True, "glass": "refl"}, "mirror"),
])
def test_what_makes_no_sense_is_refused(eng, kwargs, words):
    before = [dict(s) for s in eng.fake.surfaces]
    r = server.set_surface(**kwargs)
    assert not r["ok"] and words in r["error_detail"], r
    assert eng.fake.surfaces == before


def test_a_surface_that_reflects_in_some_zoom_positions_only_is_refused(eng):
    eng.fake.ZoomCount, eng.fake.writes_lens = 2, True
    eng.fake.values["(RMD S3 Z2)"] = "REFL"
    r = server.set_surface(3, mirror=True)
    assert not r["ok"] and "zoom" in r["error_detail"] and eng.fake.surfaces[3].get("rmd") is None


def test_setting_what_it_already_is_changes_nothing(eng):
    r = server.set_surface(3, mirror=False)
    assert r["ok"] and r["applied"] == [{"field": "mirror", "from": False, "to": False}] and "glass_note" not in r


def test_total_internal_reflection_is_not_called_a_mirror(eng):
    eng.fake.surfaces[2]["rmd"] = "TIRO"
    assert server.get_surface_table()["surfaces"][2]["mirror"] == "TIRO"
    r = server.set_surface(2, mirror=False)
    assert r["ok"] and r["applied"] == [{"field": "mirror", "from": "TIRO", "to": False}]


def test_the_bend_that_needs_a_mirror_names_the_tool(eng):
    eng.fake.real_files = eng.fake.writes_lens = True
    r = server.set_decenter(3, "bend", tilt_alpha=45)
    assert not r["ok"] and "set_surface" in r["error_detail"]
