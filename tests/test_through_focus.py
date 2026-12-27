"""get_mtf_through_focus: best focus, the best compromise over the fields, and the depth above a threshold."""

import json
import math
from pathlib import Path

import pytest

from codev_mcp import focus, server

FOCUS = {(1, 0.0): 0.0, (1, 90.0): 0.0, (2, 0.0): -0.02, (2, 90.0): -0.06, (3, 0.0): 0.01, (3, 90.0): 0.04}
WIDTH = 0.1


def bell(x, best):
    return 0.8 * math.exp(-(((x - best) / WIDTH) ** 2))


@pytest.fixture
def eng(make_engine, monkeypatch):
    engine, factory = make_engine()
    engine.start()
    fake = engine.fake = factory.last
    fake.real_files = True
    fake.surfaces[1]["cir"] = None
    fake.surfaces[-1]["thi"] = -0.01  # the image already has a defocus
    fake.mtf_at = lambda z, f, freq, az, now: bell(now.surfaces[-1]["thi"] + 0.01, FOCUS[f, az])
    monkeypatch.setattr(server, "engine", engine)
    return engine


@pytest.fixture
def finite(eng):
    """The object at 100, where moving it by x moves the best focus by 0.1 x; the image distance is solved for."""
    fake = eng.fake
    fake.surfaces[0]["thi"] = 100.0
    fake.values["(RED Z1)"] = 0.5
    fake.values["(TYP SOL THI S2)"] = "PIM"
    fake.mtf_at = lambda z, f, freq, az, now: bell(0.1 * (now.surfaces[0]["thi"] - 100.0), FOCUS[f, az])
    return eng


def run(**kwargs):
    kwargs.setdefault("focus_range", [-0.2, 0.2])
    r = server.get_mtf_through_focus([20.0], **kwargs)
    assert r["ok"], r
    return r


def curve(r, field, azimuth):
    return next(c for c in r["results"][0]["curves"] if (c["field"], c["azimuth"]) == (field, azimuth))


def test_the_curves_are_get_mtf_at_each_focus_position(eng):
    r = run(steps=5)
    assert r["positions"] == pytest.approx([-0.2, -0.1, 0.0, 0.1, 0.2])
    assert curve(r, 2, 90)["modulation"] == pytest.approx([bell(x, -0.06) for x in r["positions"]])
    assert len(r["results"][0]["curves"]) == 6


def test_best_focus_of_each_curve_and_field(eng):
    r = run()
    for (field, azimuth), best in FOCUS.items():
        c = curve(r, field, int(azimuth))
        assert c["best_focus"] == pytest.approx(best, abs=1e-3) and c["best_modulation"] == pytest.approx(0.8, abs=1e-3)
    # The focus of a field is where the worse of its two azimuths is highest: half way between them.
    fields = {f["field"]: f for f in r["results"][0]["fields"]}
    assert fields[2]["best_focus"] == pytest.approx(-0.04, abs=1e-3)
    assert fields[2]["lowest_modulation"] == pytest.approx(bell(0.02, 0), abs=1e-3)


def test_the_best_compromise_maximizes_the_lowest_modulation_and_is_measured_there(eng):
    r = run()["results"][0]["all_fields"]
    assert r["best_focus"] == pytest.approx(-0.01, abs=1e-3)  # between -0.06 and 0.04
    assert r["lowest_modulation"] == pytest.approx(bell(0.05, 0), abs=1e-4)
    at = {(m["field"], m["azimuth"]): m["modulation"] for m in r["modulation"]}
    assert at[1, 0] == pytest.approx(bell(r["best_focus"], 0.0), rel=1e-9)


def test_depth_above_a_threshold(eng):
    r = run(threshold=0.4)
    half = WIDTH * math.sqrt(math.log(2))
    depth = curve(r, 3, 90)["depth"]
    assert (depth["from"], depth["to"]) == pytest.approx((0.04 - half, 0.04 + half), abs=1e-3)
    assert depth["width"] == pytest.approx(2 * half, abs=2e-3) and "beyond_range" not in depth
    both = r["results"][0]["all_fields"]["depth"]
    assert (both["from"], both["to"]) == pytest.approx((0.04 - half, -0.06 + half), abs=1e-3)


def test_no_depth_where_the_peak_is_below_the_threshold(eng):
    r = run(threshold=0.7)["results"][0]
    assert r["curves"][0]["depth"] is not None and r["all_fields"]["depth"] is None


def test_what_the_range_cuts_off_is_said(eng):
    r = run(threshold=0.4, focus_range=[-0.05, 0.02])
    assert curve(r, 2, 90)["at_range_end"] and "at_range_end" not in curve(r, 1, 0)
    assert curve(r, 1, 0)["depth"]["beyond_range"] == ["from", "to"]


def test_without_a_threshold_no_depth(eng):
    assert "depth" not in run()["results"][0]["all_fields"]


def test_the_default_range_follows_the_f_number_and_frequency(eng):
    r = server.get_mtf_through_focus([20.0])
    cutoff = 1 / (546.1e-6 * 4.5)
    assert r["positions"][-1] == pytest.approx(1.2 * 4.5 / 20 / (1 - 20 / cutoff)) == -r["positions"][0]


def test_the_lens_is_as_it_was(finite):
    before = finite.fake._lens()
    for shift in ("image", "object"):
        run(shift=shift, focus_range=[-1, 1])
        assert finite.fake._lens() == before
    assert not list(Path(finite.start_dir).rglob("*.len"))


def test_after_an_odd_number_of_mirrors_away_from_the_lens_is_negative(eng):
    eng.fake.surfaces[2]["rmd"] = "REFL"
    r = run(steps=5)
    assert curve(r, 3, 90)["modulation"] == pytest.approx([bell(-x, 0.04) for x in r["positions"]])


# -- moving the object ------------------------------------------------------------


def test_moving_the_object_keeps_the_focus(finite):
    sent = finite.fake.commands
    r = run(shift="object", focus_range=[-2.0, 2.0], threshold=0.4)
    assert "PIM No" in sent  # else the image would follow the object
    assert any(c.startswith("EPD ") for c in sent)  # the stop stays as it is, not the cone from the object
    assert curve(r, 3, 90)["best_focus"] == pytest.approx(0.4, abs=1e-2)
    assert "object" in r["sign_convention"] and "without refocusing" in r["note"]


def test_an_object_at_infinity_cannot_be_moved(eng):
    r = server.get_mtf_through_focus([20.0], shift="object")
    assert not r["ok"] and "infinity" in r["error_detail"]


def test_a_thickness_that_follows_the_object_is_refused(finite, monkeypatch):
    fake, command = finite.fake, finite.fake.Command

    def follow(text):
        out = command(text)
        if text.startswith("THI S0"):
            fake.surfaces[2]["thi"] = fake.surfaces[0]["thi"] / 2
        return out

    monkeypatch.setattr(fake, "Command", follow)
    r = server.get_mtf_through_focus([20.0], shift="object", focus_range=[-1, 1])
    assert not r["ok"] and "surface 2" in r["error_detail"]
    assert fake.surfaces[0]["thi"] == 100.0


# -- object space, refusals, failures ----------------------------------------------


def test_object_space_frequencies(finite):
    asked = set()
    finite.fake.mtf_at = lambda z, f, freq, az, now: asked.add(round(freq, 6)) or 0.5
    r = server.get_mtf_through_focus([5.0], frequency_space="object", focus_range=[-0.1, 0.1], steps=5)
    assert r["ok"] and asked == {10.0}
    assert curve(r, 1, 0)["magnification"] == pytest.approx(0.5) and curve(r, 1, 0)["image_frequency"] == pytest.approx(10)
    assert r["frequency_units"] == "cycles/mm in object space"


@pytest.mark.parametrize("kwargs, word", [
    ({"focus_range": [0.1, -0.1]}, "focus_range"),
    ({"focus_range": [0.1]}, "focus_range"),
    ({"steps": 2}, "steps"),
    ({"threshold": 40.0}, "threshold"),
    ({"frequencies": []}, "frequency"),
    ({"frequencies": [0.0]}, "above 0"),
])
def test_bad_arguments(eng, kwargs, word):
    r = server.get_mtf_through_focus(**{"frequencies": [20.0], **kwargs})
    assert not r["ok"] and word in json.dumps(r)


def test_an_afocal_lens_has_no_image_to_move(eng):
    eng.fake.values["(AFC)"] = 1.0
    r = server.get_mtf_through_focus([20.0])
    assert not r["ok"] and "afocal" in r["error_detail"]


def test_a_failed_curve_fails_the_result_and_is_left_out_of_the_compromise(eng):
    good = eng.fake.mtf_at
    eng.fake.mtf_at = lambda z, f, freq, az, now: -1.0 if f == 2 else good(z, f, freq, az, now)
    r = server.get_mtf_through_focus([20.0], focus_range=[-0.2, 0.2])
    assert not r["ok"] and r["failed_rows"] == 2 and "error" in curve(r, 2, 0)
    assert r["results"][0]["all_fields"]["fields_missing"] == [2]


def test_it_stops_by_itself_before_the_deadline_ends_codev(eng, monkeypatch):
    monkeypatch.setattr(focus, "BUDGET_S", -1.0)
    before = eng.fake._lens()
    r = server.get_mtf_through_focus([20.0])
    assert not r["ok"] and "steps" in r["error_detail"] and eng.fake._lens() == before
