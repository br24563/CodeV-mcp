"""replace_glass: one glass changed on several surfaces, all or nothing (#36)."""

import pytest

from codev_mcp import server
from fake_codev import FLAT


@pytest.fixture
def eng(make_engine, monkeypatch):
    """Three elements: NBK7 (SCHOTT), HF1 (CDGM) and NBK7 again."""
    engine, factory = make_engine()
    monkeypatch.setattr(server, "engine", engine)
    engine.start()
    fake = engine.fake = factory.last
    fake.real_files = True
    air = {"rdy": -20.0, "thi": 3.0, "gla": "", "cir": None}
    glass = {"rdy": 20.0, "thi": 2.0, "gla": "NBK7", "cat": "SCHOTT", "cir": None}
    fake.surfaces = [{"rdy": FLAT, "thi": 1e10, "gla": "", "cir": None}, {**glass}, {**air},
                     {**glass, "gla": "HF1", "cat": "CDGM"}, {**air}, {**glass}, {**air},
                     {"rdy": FLAT, "thi": 0.0, "gla": "", "cir": None}]
    fake.values["(OAL)"] = 50.0
    return engine


def glasses(eng):
    return [(s["gla"], s.get("cat", "")) for s in eng.fake.surfaces if s["gla"]]


START = [("NBK7", "SCHOTT"), ("HF1", "CDGM"), ("NBK7", "SCHOTT")]


@pytest.mark.parametrize("old", ["NBK7_SCHOTT", "NBK7", "nbk7"])
def test_every_surface_with_the_old_glass_is_changed_and_read_back(eng, old):
    r = server.replace_glass("HF1_NHG", old=old)
    assert r["ok"], r
    assert r["replaced"] == [{"surface": 1, "from": "NBK7_SCHOTT", "to": "HF1_NHG"},
                             {"surface": 5, "from": "NBK7_SCHOTT", "to": "HF1_NHG"}]
    assert glasses(eng) == [("HF1", "NHG"), ("HF1", "CDGM"), ("HF1", "NHG")]
    assert r["first_order"]["before"]["efl"] == 50.0 and "after" in r["first_order"]


def test_the_surfaces_can_be_listed_whatever_glass_they_have(eng):
    r = server.replace_glass("OLD1_SCHOTT", surfaces=[3, 1, 3])
    assert r["ok"] and [x["surface"] for x in r["replaced"]] == [1, 3], r
    assert glasses(eng) == [("OLD1", "SCHOTT"), ("OLD1", "SCHOTT"), ("NBK7", "SCHOTT")]


def test_a_failure_on_one_surface_leaves_the_lens_as_it_was(eng):
    real = eng.fake._enter_glass
    eng.fake._enter_glass = lambda s, text: (
        "Command End:" if s is eng.fake.surfaces[5] else real(s, text))  # accepted, and ignored
    r = server.replace_glass("HF1_NHG", old="NBK7")
    assert not r["ok"] and r["failed_surface"] == 5 and "NBK7_SCHOTT" in r["error_detail"], r
    assert "as it was" in r["error_detail"] and glasses(eng) == START
    assert not list(eng_folder(eng).glob("before-*"))


def eng_folder(eng):
    from pathlib import Path
    return Path(eng.start_dir) / "snapshots"


def test_a_glass_codev_does_not_know_leaves_the_lens_as_it_was(eng):
    r = server.replace_glass("NOSUCH_SCHOTT", old="NBK7")
    assert not r["ok"] and r["failed_surface"] == 1 and glasses(eng) == START
    assert "not in the SCHOTT catalog" in " ".join(r["codev_errors"])


def test_a_lens_that_cannot_be_put_back_is_reported_with_its_copy(eng, monkeypatch):
    monkeypatch.setattr(server.snapshots, "put_back", lambda ops, copy, want: {"differences": ["glass"]})
    r = server.replace_glass("NOSUCH", old="NBK7")
    assert not r["ok"] and "could not be put back" in r["error_detail"]
    from pathlib import Path
    assert Path(r["copy"]).is_file()


@pytest.mark.parametrize("kwargs, message", [
    ({"new": "HF1"}, "surfaces or old"),
    ({"new": "HF1", "old": "NBK7", "surfaces": [1]}, "not both"),
    ({"new": "HF1", "surfaces": []}, "surfaces or old"),
    ({"new": "HF1", "old": "SF6"}, "NBK7_SCHOTT"),  # names what the lens does have
    ({"new": "HF1", "surfaces": [2]}, "no glass"),
    ({"new": "HF1", "surfaces": [99]}, "outside"),
    ({"new": "AIR", "old": "NBK7"}, "AIR"),
    ({"new": "", "old": "NBK7"}, "AIR"),
    ({"new": "HF1; DEL S1", "old": "NBK7"}, "not a glass name"),
    ({"new": "NBK7_SCHOTT", "old": "NBK7_SCHOTT"}, "already"),
])
def test_what_cannot_be_done_is_refused_and_changes_nothing(eng, kwargs, message):
    r = server.replace_glass(**kwargs)
    assert not r["ok"] and message in r["error_detail"], r
    assert glasses(eng) == START and not any(c.upper().startswith("GLA") for c in eng.fake.commands)


def test_surfaces_that_follow_through_a_pickup_are_named(eng):
    real = eng.fake._enter_glass

    def enter(surface, text):
        out = real(surface, text)
        if surface is eng.fake.surfaces[1]:
            real(eng.fake.surfaces[3], text)
        return out

    eng.fake._enter_glass = enter
    r = server.replace_glass("OLD1", surfaces=[1])
    assert r["ok"] and r["also_changed"] == [{"surface": 3, "from": "HF1_CDGM", "to": "OLD1_SCHOTT"}]


def test_a_glass_that_differs_between_zoom_positions_must_change_at_each(eng):
    eng.fake.ZoomCount, eng.fake.writes_lens = 2, True
    eng.fake.values.update({"(GLA S1 Z2)": "SF6", "(GLA CAT S1 Z2)": "SCHOTT"})  # stays, whatever is entered
    r = server.replace_glass("HF1_CDGM", surfaces=[1])
    assert not r["ok"] and "zoom position 2" in r["error_detail"] and glasses(eng) == START


def test_first_order_data_that_cannot_be_read_is_no_failure_of_the_swap(eng):
    del eng.fake.values["(OAL)"]
    r = server.replace_glass("HF1_NHG", old="NBK7")
    assert r["ok"] and r["errors"] == [] and r["first_order"]["after"]["overall_length"] is None
