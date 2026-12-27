"""get_mtf with frequencies in object space: converted with the real magnification at each field."""

from pathlib import Path

import pytest

from codev_mcp import server, snapshots


@pytest.fixture
def eng(make_engine, monkeypatch):
    engine, factory = make_engine()
    engine.start()
    fake = engine.fake = factory.last
    fake.real_files = True
    fake.surfaces[1]["cir"] = None
    fake.surfaces[0]["thi"] = 100.0
    fake.field_type, fake.fx, fake.fy = "OBJ", [0.0, 0.0, 0.0], [0.0, 10.0, 20.0]
    fake.values["(RED Z1)"] = 0.5
    monkeypatch.setattr(server, "engine", engine)
    return engine


def distorted(x, y):
    """A magnification of -0.5 with third-order distortion of 4% at a height of 20."""
    k = 1 + 1e-4 * (x * x + y * y)
    return -0.5 * x * k, -0.5 * y * k


def test_image_space_stays_the_default_and_is_unchanged(eng):
    asked = []
    eng.fake.mtf_at = lambda z, f, freq, az, fake: asked.append(freq) or 0.5
    r = server.get_mtf([20.0])
    assert r["ok"] and set(asked) == {20.0}
    assert r["results"][0] == {"field": 1, "frequency": 20.0,
                               "azimuth_0": {"modulation": 0.5, "diffraction_limit": 0.9},
                               "azimuth_90": {"modulation": 0.5, "diffraction_limit": 0.9}}
    assert r["frequency_units"] == "cycles/mm at the image"
    assert not any("magnification" in key for key in r)


def test_object_frequencies_are_converted_with_the_local_magnification(eng):
    asked = {}
    eng.fake.project = distorted
    eng.fake.mtf_at = lambda z, f, freq, az, fake: asked.update({(f, az): freq}) or 0.5
    r = server.get_mtf([5.0], frequency_space="object")
    assert r["ok"] and r["frequency_units"] == "cycles/mm in object space"
    assert r["paraxial_magnification"] == 0.5
    # At 20 off axis the image is 4% larger than paraxial, and stretched along the field by three times that.
    for field, azimuth, m in ((1, 0, 0.5), (1, 90, 0.5), (2, 0, 0.505), (2, 90, 0.515), (3, 0, 0.52), (3, 90, 0.56)):
        cell = r["results"][field - 1][f"azimuth_{azimuth}"]
        assert cell["magnification"] == pytest.approx(m, rel=1e-5)
        assert cell["image_frequency"] == pytest.approx(5 / m, rel=1e-5) == asked[field, float(azimuth)]
    assert [row["frequency"] for row in r["results"]] == [5.0] * 3
    assert "real" in r["note"]


def test_the_lens_is_as_it_was_afterwards(eng):
    before = eng.fake._lens()
    assert server.get_mtf([5.0], frequency_space="object")["ok"]
    assert eng.fake._lens() == before
    assert not list(Path(eng.start_dir).rglob("*.len"))


def test_one_field_on_the_axis_has_a_magnification_too(eng):
    eng.fake.fx, eng.fake.fy, eng.fake.fw = [0.0], [0.0], [1.0]
    r = server.get_mtf([5.0], frequency_space="object")
    assert r["ok"] and r["results"][0]["azimuth_0"]["magnification"] == pytest.approx(0.5)


def test_only_the_fields_asked_for(eng):
    r = server.get_mtf([5.0, 10.0], fields=[3], frequency_space="object")
    assert r["ok"] and [(row["field"], row["frequency"]) for row in r["results"]] == [(3, 5.0), (3, 10.0)]


def test_an_object_at_infinity_is_refused(eng):
    eng.fake.surfaces[0]["thi"] = 1e10
    r = server.get_mtf([5.0], frequency_space="object")
    assert not r["ok"] and "infinity" in r["error_detail"] and "image" in r["error_detail"]


def test_an_afocal_system_is_refused(eng):
    eng.fake.values["(AFC)"] = 1.0
    r = server.get_mtf([5.0], frequency_space="object")
    assert not r["ok"] and "afocal" in r["error_detail"]


def test_a_chief_ray_that_fails_is_an_error_and_no_paraxial_guess(eng):
    eng.fake.project = lambda x, y: None if y > 15 else (-0.5 * x, -0.5 * y)
    before = eng.fake._lens()
    r = server.get_mtf([5.0], frequency_space="object")
    assert not r["ok"] and "field 3" in r["error_detail"]
    assert eng.fake._lens() == before


def test_if_the_lens_cannot_be_put_back_the_copy_is_named_and_kept(eng, monkeypatch):
    monkeypatch.setattr(snapshots, "put_back", lambda ops, copy, want: {"differences": ["efl"], "copy": str(copy)})
    r = server.get_mtf([5.0], frequency_space="object")
    assert not r["ok"] and r["copy"] in r["error_detail"] and Path(r["copy"]).is_file()
