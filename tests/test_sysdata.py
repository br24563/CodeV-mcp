"""System-data tools against the fake: read, set, read-back, and the two silent traps."""

import pytest

from codev_mcp import sysdata


def _started(make_engine):
    eng, factory = make_engine()
    eng.start()
    return eng, factory.last


def test_get_system_data(make_engine):
    eng, _ = _started(make_engine)
    r = sysdata.get_system_data(eng)
    assert r["ok"] and r["units"] == "mm" and r["object_at_infinity"] is True
    assert r["pupil"]["type"] == "fno" and r["pupil"]["fno"] == 4.5
    assert r["fields"]["type"] == "angle" and [f["y"] for f in r["fields"]["fields"]] == [0.0, 14.0, 20.0]
    assert r["wavelengths"]["reference"] == 2 and r["wavelengths"]["wavelengths"][0]["nm"] == 656.3


def test_set_fields_recomputes_vignetting_by_default(make_engine):
    eng, fake = _started(make_engine)
    r = sysdata.set_fields(eng, "angle", [0, 10, 15, 20], None, [1, 1, 2, 1], "recompute")
    assert r["ok"], r
    assert [f["y"] for f in r["after"]["fields"]] == [0, 10, 15, 20]
    assert [f["weight"] for f in r["after"]["fields"]] == [1, 1, 2, 1]
    assert "SET VIG" in fake.commands
    # CODE V's own "check your vignetting" warning is handled, not passed on.
    assert not any("check your vignetting" in w for w in r["codev_warnings"])


def test_keeping_vignetting_after_a_field_change_warns(make_engine):
    eng, fake = _started(make_engine)
    r = sysdata.set_fields(eng, "angle", [0, 10, 15, 20], None, None, "keep")
    assert r["ok"] and "no longer match" in r["warning"]
    assert "SET VIG" not in fake.commands


def test_clearing_vignetting(make_engine):
    eng, _ = _started(make_engine)
    r = sysdata.set_fields(eng, "angle", [0, 7, 10], None, None, "clear")
    assert all(v == 0 for f in r["after"]["fields"] for v in f["vignetting"].values())


def test_object_heights_refused_for_an_object_at_infinity(make_engine):
    eng, _ = _started(make_engine)
    r = sysdata.set_fields(eng, "object_height", [0, 5], None, None, "recompute")
    assert r["ok"] is False and "infinity" in r["error_detail"]


def test_object_heights_allowed_for_a_finite_object(make_engine):
    eng, fake = _started(make_engine)
    fake.surfaces[0]["thi"] = 100.0
    r = sysdata.set_fields(eng, "object_height", [0, 5, 8], [0, 0, 1], None, "recompute")
    assert r["ok"] and r["after"]["type"] == "object_height" and r["after"]["fields"][2]["x"] == 1


@pytest.mark.parametrize("args, message", [
    (("angle", [], None, None, "recompute"), "1 to 25"),
    (("angle", [0.0] * 26, None, None, "recompute"), "1 to 25"),
    (("angle", [0, 95], None, None, "recompute"), "below 90"),
    (("angle", [0, 10], [0], None, "recompute"), "one value per field"),
    (("angle", [0, 10], None, [1, -1], "recompute"), "negative"),
    (("polar", [0, 10], None, None, "recompute"), "field_type"),
    (("angle", [0, 10], None, None, "maybe"), "vignetting"),
])
def test_set_fields_validation(make_engine, args, message):
    eng, _ = _started(make_engine)
    with pytest.raises(ValueError, match=message):
        sysdata.set_fields(eng, *args)


def test_set_wavelengths(make_engine):
    eng, _ = _started(make_engine)
    r = sysdata.set_wavelengths(eng, [656.3, 587.6, 486.1, 435.8], [1, 2, 1, 1], 2)
    assert r["ok"] and r["after"]["count"] == 4 and r["after"]["reference"] == 2
    assert "note" not in r  # descending, as CODE V recommends
    r = sysdata.set_wavelengths(eng, [486.1, 656.3], None, 1)
    assert r["ok"] and "red to blue" in r["note"]


@pytest.mark.parametrize("args, message", [
    (([],), "1 to 21"),
    (([-5.0],), "positive"),
    (([550.0], [1.5]), "integers"),
    (([550.0, 600.0], [1]), "one value per"),
])
def test_set_wavelengths_validation(make_engine, args, message):
    eng, _ = _started(make_engine)
    full = list(args) + [None] * (3 - len(args))
    with pytest.raises(ValueError, match=message):
        sysdata.set_wavelengths(eng, *full)


def test_set_aperture_switches_the_fixed_setting(make_engine):
    eng, _ = _started(make_engine)
    r = sysdata.set_aperture(eng, "epd", 10)
    assert r["ok"] and r["before"]["type"] == "fno" and r["after"]["type"] == "epd" and r["after"]["epd"] == 10
    r = sysdata.set_aperture(eng, "fno", 4)
    assert r["ok"] and r["after"]["fno"] == 4


def test_object_na_refused_for_an_object_at_infinity(make_engine):
    eng, _ = _started(make_engine)
    r = sysdata.set_aperture(eng, "nao", 0.1)
    assert r["ok"] is False and "infinity" in r["error_detail"]


def test_pupil_type_from_the_listing(make_engine):
    eng, fake = _started(make_engine)
    fake.pupil = ("NA", 0.12)
    assert eng.with_ops(lambda ops: {"t": sysdata.pupil_type(ops)})["t"] == "NA"


def test_set_fields_replaces_x_and_weights_that_are_not_given(make_engine):
    # With the same number and type of fields CODE V keeps the old X values and weights.
    eng, factory = make_engine()
    eng.start()
    factory.last.fx, factory.last.fw = [0.0, 3.0, 5.0], [1.0, 5.0, 9.0]
    r = sysdata.set_fields(eng, "angle", [0, 10, 20], None, None, "keep")
    assert r["ok"], r
    assert [(f["x"], f["y"], f["weight"]) for f in r["after"]["fields"]] == [(0, 0, 1), (0, 10, 1), (0, 20, 1)]


def _factors(*values):
    return {k: list(values) for k in ("VUY", "VLY", "VUX", "VLX")}


def test_recomputed_vignetting_that_enlarges_the_beam_warns_and_is_kept(make_engine):
    eng, fake = _started(make_engine)
    fake.surfaces[1]["cir"] = 30.0
    fake.set_vig = _factors(-4.26, -4.39, -4.46)
    r = sysdata.set_fields(eng, "angle", [0, 10, 20], None, None, "recompute")
    assert r["ok"], r
    [warning] = [w for w in r["warnings"] if "negative" in w]
    assert "5.46" in warning and "1, 2, 3" in warning and "'clear'" in warning
    assert r["after"]["fields"][0]["vignetting"]["vuy"] == -4.26  # the default still keeps CODE V's factors


def test_an_enlarged_beam_warns_without_a_field_on_axis(make_engine):
    eng, fake = _started(make_engine)
    fake.surfaces[1]["cir"] = 30.0
    fake.set_vig = _factors(-4.26, -4.39)
    r = sysdata.set_fields(eng, "angle", [5, 10], None, None, "recompute")
    assert any("negative" in w for w in r["warnings"])


def test_an_enlarged_beam_on_axis_warns_without_an_aperture_on_the_stop(make_engine):
    # A decentered system: apertures elsewhere enlarge the beam, also for the field on axis.
    eng, fake = _started(make_engine)
    fake.surfaces[1]["cir"] = None
    fake.set_vig = {"VUY": [0.0] * 3, "VLY": [-1.49] * 3, "VUX": [0.0] * 3, "VLX": [0.0] * 3}
    r = sysdata.set_fields(eng, "angle", [-1, 0, 1], None, None, "recompute")
    assert any("negative" in w and "2.49" in w for w in r["warnings"])


@pytest.mark.parametrize("factors", [_factors(0, 0.1, 0.4), _factors(-0.001, -0.01, 0.16), _factors(0, -0.28, -4.9)])
def test_ordinary_recomputed_vignetting_does_not_warn(make_engine, factors):
    # Pupil aberration makes off-axis factors negative, strongly so in wide-angle lenses:
    # the beam still only fills the stop that the specification sets.
    eng, fake = _started(make_engine)
    fake.surfaces[1]["cir"] = None
    fake.set_vig = factors
    r = sysdata.set_fields(eng, "angle", [0, 10, 20], None, None, "recompute")
    assert not any("negative" in w for w in r["warnings"])


def test_system_data_reports_a_stop_aperture_that_overrides_the_specification(make_engine):
    eng, fake = _started(make_engine)
    fake.surfaces[1]["cir"] = 12.5
    r = sysdata.get_system_data(eng)
    assert r["ok"] and any("surface 1" in w and "12.5" in w for w in r["warnings"])
