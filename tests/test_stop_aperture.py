"""Analyses warn when a user aperture on the stop, not the EPD/FNO/NA, sets the beam.

The fake's aperture is F/4.5 at a focal length of 50, a beam semi-diameter of 5.556 at the stop (surface 1).
"""

import pytest

from codev_mcp import analyses

BEAM = 50 / 4.5 / 2
ANALYSES = {
    "rms_spot": lambda eng: analyses.rms_spot(eng, 1, None),
    "mtf": lambda eng: analyses.mtf(eng, [20.0], 1, None, True, 0),
    "wavefront_error": lambda eng: analyses.wavefront_error(eng, 1, 0, 0, False, None),
}


def _run(make_engine, name, aperture, **values):
    eng, factory = make_engine()
    eng.start()
    factory.last.surfaces[1]["cir"] = aperture
    factory.last.values.update(values)
    result = ANALYSES[name](eng)
    assert result["ok"] and result["errors"] == [], result
    return result["warnings"]


@pytest.mark.parametrize("name", ANALYSES)
def test_a_larger_aperture_on_the_stop_warns(make_engine, name):
    [warning] = _run(make_engine, name, 12.5)
    assert "surface 1" in warning and "12.5" in warning and "5.55556" in warning and "larger" in warning
    assert "dummy surface" in warning


@pytest.mark.parametrize("name", ANALYSES)
def test_a_smaller_aperture_on_the_stop_warns(make_engine, name):
    [warning] = _run(make_engine, name, 2.0)
    assert "smaller" in warning


@pytest.mark.parametrize("shape", [{"rex": 12.5, "rey": 8.0}, {"elx": 12.5, "ely": 8.0}])
def test_a_rectangle_or_ellipse_on_the_stop_warns(make_engine, shape):
    eng, factory = make_engine()
    eng.start()
    factory.last.surfaces[1].update(cir=None, **shape)
    [warning] = analyses.rms_spot(eng, 1, None)["warnings"]
    assert "12.5 x 8" in warning and "larger" in warning


def test_no_warning_when_the_lens_ignores_user_apertures(make_engine):
    assert _run(make_engine, "rms_spot", 12.5, **{"(CA)": 0.0}) == []


# Sample lenses have stop apertures up to 5.2% off the beam, which CODE V does not remark on either.
@pytest.mark.parametrize("aperture", [None, BEAM, BEAM * 1.05, BEAM * 0.948])
@pytest.mark.parametrize("name", ANALYSES)
def test_no_warning_without_an_aperture_or_when_it_matches(make_engine, name, aperture):
    assert _run(make_engine, name, aperture) == []


def test_a_beam_that_cannot_be_read_does_not_fail_the_analysis(make_engine):
    eng, factory = make_engine()
    eng.start()
    factory.last.surfaces[1]["cir"] = 12.5
    factory.last.values["(HMY S1 Z1)"] = 0.0
    result = analyses.rms_spot(eng, 1, None)
    assert result["ok"] and result["warnings"] == [] and result["errors"] == []
