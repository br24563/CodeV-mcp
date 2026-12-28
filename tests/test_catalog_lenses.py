"""Off-the-shelf lenses from the vendor catalogs that ship with CODE V (#15). Every catalog here is made up."""

import copy
from pathlib import Path

import pytest

from codev_mcp import server
from codev_mcp.engine import CodeVEngine
from fake_catalog import CATALOG, THORLABS, CatalogCodeV


@pytest.fixture
def install(tmp_path, monkeypatch):
    folder = tmp_path / "CODEV"
    (folder / "lens").mkdir(parents=True)
    (folder / "lens" / "eocat.dat").write_text(CATALOG)
    (folder / "lens" / "tlcat.dat").write_text(THORLABS)
    (folder / "lens" / "samples.dat").write_text("not a catalog\n")
    monkeypatch.setenv("CODEV_DIR", str(folder))
    monkeypatch.setenv("CODEV_REFERENCE_TOOLS", "true")
    return folder


@pytest.fixture
def eng(tmp_path, monkeypatch, install):
    """An element (surfaces 1 and 2) and the image, refocused by a solve."""
    fakes = []

    def factory(handler_cls):
        fakes.append(CatalogCodeV(handler_cls))
        return fakes[-1]

    engine = CodeVEngine(start_dir=str(tmp_path / "work"), idle_seconds=None, com_factory=factory)
    monkeypatch.setattr(server, "engine", engine)
    engine.start()
    fake = engine.fake = fakes[-1]
    fake.surfaces[1]["cir"] = 6.0
    fake.values["(OAL)"] = 50.0
    fake.pupil = ("EPD", 12.0)
    fake.Command("PIM")
    yield engine
    engine.shutdown()
    engine.stop()


def find(**given):
    return server.find_catalog_lens(**given)


def insert(*args, **given):
    return server.insert_catalog_lens(*args, **given)


def state(eng):
    return copy.deepcopy(eng.fake._lens())


# -- the gate -----------------------------------------------------------------------


def test_both_tools_are_off_until_the_user_turns_them_on(eng, monkeypatch):
    monkeypatch.delenv("CODEV_REFERENCE_TOOLS")
    start = state(eng)
    for r in (find(part="1001"), find(efl=40), insert("1001", 2)):
        assert not r["ok"] and r["setting"] == "CODEV_REFERENCE_TOOLS" and "4.4" in r["error_detail"], r
        assert "1001" not in str(r) and "Edmund" not in str(r)
    assert state(eng) == start


# -- looking up ---------------------------------------------------------------------


def test_a_part_with_its_prescription_and_its_real_size(install):
    r = find(part="1001")
    assert r["ok"] and len(r["parts"]) == 1, r
    part = r["parts"][0]
    assert (part["part"], part["vendor"], part["vendor_name"]) == ("1001", "EO", "Edmund Optics")
    assert (part["efl"], part["diameter"], part["glasses"], part["form"], part["type"]) == (40.0, 20.0, ["NBK7", "HF1"], "cemented", "ACH")
    assert part["description"] == "Made-up achromat 1001"
    assert part["surfaces"] == [
        {"radius": 25.0, "thickness": 6.0, "glass": "NBK7", "clear_aperture": 9.5, "edge_aperture": 10.0},
        {"radius": -18.0, "thickness": 2.0, "glass": "HF1", "clear_aperture": 9.5},
        {"radius": -60.0, "clear_aperture": 9.5, "edge_aperture": 10.0}]
    assert "out of date" in r["note"] and "availability" in r["note"] and part["catalog"].endswith("01/2020 data")


def test_an_asphere_has_its_coefficients_and_a_flat_side_no_radius(install):
    part = find(part="1002", vendor="Thorlabs")["parts"][0]
    assert part["surfaces"][0]["shape"] == {"type": "ASP", "K": -1.0, "A": 1e-6} and part["form"] == "aspheric"
    assert part["surfaces"][1]["radius"] is None
    assert find(part="1002", vendor="eo")["parts"][0]["form"] == "plano-convex"


def test_a_number_that_two_vendors_use_gives_both(install):
    assert [p["vendor"] for p in find(part="1002")["parts"]] == ["EO", "TL"]


def test_a_number_can_be_written_as_the_vendor_prints_it(install):
    assert find(part="10-01")["parts"][0]["part"] == "1001" and find(part="tx100a")["parts"][0]["part"] == "TX100-A"


def test_a_part_that_is_not_there_gives_near_ones(install):
    r = find(part="1004")
    assert not r["ok"] and "1004" in r["error_detail"] and "1001" in [s["part"] for s in r["similar"]], r
    assert "cube" in r["error_detail"] or "not every" in r["error_detail"]
    assert not find(part="1001", vendor="nobody")["ok"]


def test_a_search_near_a_specification_is_ranked_by_distance(install):
    r = find(efl=100, diameter=25)
    assert [p["part"] for p in r["parts"]] == ["1002", "TX100-A"] and r["parts"][0]["vendor"] == "EO", r
    assert "surfaces" not in r["parts"][0]
    assert [p["part"] for p in find(efl=-100, form="biconcave")["parts"]] == ["1003"]
    assert [p["vendor"] for p in find(efl=100, vendor="TL")["parts"]] == ["TL"]
    assert find(efl=100, limit=1)["found"] == 2 and len(find(efl=100, limit=1)["parts"]) == 1
    none = find(efl=70)
    assert none["ok"] and none["parts"] == [] and "tolerance_percent" in none["hint"]


def test_a_search_needs_something_to_go_by(install):
    assert "part" in find()["error_detail"]


def test_without_an_install(install, monkeypatch, tmp_path):
    monkeypatch.setenv("CODEV_DIR", str(tmp_path / "nowhere"))
    assert "CODEV_DIR" in find(part="1001")["error_detail"]


# -- inserting ----------------------------------------------------------------------


def test_a_lens_is_inserted_with_its_apertures_and_read_back(eng):
    r = insert("1001", 3, space_before=5.0)
    assert r["ok"], r
    rows = eng.fake.surfaces
    assert [s["rdy"] for s in rows[1:6]] == [20.0, -20.0, 25.0, -18.0, -60.0] and rows[2]["thi"] == 5.0
    assert [(s["cir"], s.get("edg")) for s in rows[3:6]] == [(9.5, 10.0), (9.5, None), (9.5, 10.0)]
    assert r["surfaces"] == {"first": 3, "last": 5} and r["part"]["part"] == "1001"
    assert r["inserted"][0] == {"surface": 3, "radius": 25.0, "thickness": 6.0, "glass": "NBK7_SCHOTT", "clear_aperture": 9.5,
                                "edge_aperture": 10.0}
    assert r["orientation"]["reversed"] is False and "steeper" in r["orientation"]["faces_object"] and "NBK7" in r["orientation"]["faces_object"]
    assert eng.fake.image_solve and rows[5]["thi"] == pytest.approx(50 - 2 - 5 - 8)  # refocused again
    assert not any("PIM" in w for w in r["warnings"]) and "availability" in r["note"]


def test_reversed_turns_order_signs_and_glasses(eng):
    r = insert("1001", 3, space_before=5.0, reversed=True)
    assert r["ok"], r
    rows = eng.fake.surfaces[3:6]
    assert [s["rdy"] for s in rows] == [60.0, 18.0, -25.0] and [s["gla"] for s in rows] == ["HF1", "NBK7", ""]
    assert r["orientation"]["reversed"] is True and "flatter" in r["orientation"]["faces_object"] and "HF1" in r["orientation"]["faces_object"]


def test_between_two_elements_nothing_else_is_overwritten(eng):
    glass = {"gla": "NBK7", "cat": "SCHOTT", "cir": 6.0}
    eng.fake.surfaces[2]["thi"] = 8.0
    eng.fake.surfaces[3:3] = [{"rdy": 33.0, "thi": 3.0, **glass}, {"rdy": -44.0, "thi": 30.0, "gla": "", "cir": 6.0}]
    r = insert("1001", 3, space_after=2.0)
    assert r["ok"], r
    assert [s["rdy"] for s in eng.fake.surfaces[1:8]] == [20.0, -20.0, 25.0, -18.0, -60.0, 33.0, -44.0]
    assert [s["thi"] for s in eng.fake.surfaces[2:7]] == [8.0, 6.0, 2.0, 2.0, 3.0]


def test_behind_a_zoom_lens_that_is_refocused_at_every_position(eng):
    eng.fake.Command("ZOO 2")
    eng.fake.Command("ZOO THI S1 2.0 3.0")
    eng.fake.Command("ZOO PIM YES YES")
    r = insert("1001", 3, space_before=5.0)
    assert r["ok"], r
    assert eng.fake.surfaces[2]["thi"] == 5.0 and eng.fake.zoomed["PIM"] == ["YES", "YES"]
    assert "THI S2" not in eng.fake.zoomed or set(map(float, eng.fake.zoomed["THI S2"])) == {5.0}


def test_the_space_behind_it_and_the_stop(eng):
    eng.fake.stop = 2
    r = insert("1002", 1, vendor="EO", space_after=3.0)
    assert r["ok"] and eng.fake.surfaces[2]["thi"] == 3.0 and eng.fake.surfaces[3]["rdy"] == 20.0, r
    assert r["stop_surface"] == {"before": 2, "after": 4}


def test_a_lens_in_inches(eng):
    eng.fake.unit = "I"
    r = insert("1001", 3, space_before=0.2)
    assert r["ok"] and r["inserted"][0]["radius"] == pytest.approx(25 / 25.4), r


def test_an_asphere_is_checked_too(eng):
    r = insert("1002", 3, vendor="Thorlabs", space_before=1.0, reversed=True)
    assert r["ok"] and eng.fake.surfaces[4]["shape"][("A", 0)] == -1e-6, r


def refused(eng, start, r, *words):
    assert not r["ok"], r
    for w in words:
        assert w in r["error_detail"], r["error_detail"]
    assert state(eng) == start
    assert not [p for p in Path(eng.start_dir).rglob("before-*")]


def test_what_does_not_read_back_as_the_catalog_has_it_is_undone(eng):
    eng.fake.drops_edges = True
    refused(eng, state(eng), insert("1001", 3, space_before=5.0), "edge", "as it was")


def test_refusals_change_nothing(eng):
    start = state(eng)
    refused(eng, start, insert("1001", 9), "1..3")
    refused(eng, start, insert("1001", 2), "inside")  # between the two surfaces of the element
    refused(eng, start, insert("1001", 3), "space_before")  # the thickness there is the image distance
    refused(eng, start, insert("1002", 3, space_before=1.0), "EO", "TL")  # two vendors
    refused(eng, start, insert("9999", 3, space_before=1.0), "9999")
    refused(eng, start, insert("1003", 3, space_before=1.0), "not found")  # the macro does not know it


def test_a_zoomed_space_is_left_to_set_zoom(eng):
    eng.fake.Command("ZOO 2")
    eng.fake.Command("ZOO THI S2 40 41")
    refused(eng, state(eng), insert("1001", 3, space_before=5.0), "set_zoom")
