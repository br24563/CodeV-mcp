"""The spec sheet: recording requirements, checking a lens against them, and comparing versions."""

import json
import time
from pathlib import Path

import pytest

from codev_mcp import compliance, requirements, server, snapshots
from codev_mcp.engine import CodeVEngine
from fake_codev import Factory
from test_parsers import FIE

DIST = "FIE; PLO NO; GO"


@pytest.fixture
def eng(make_engine):
    engine, factory = make_engine()
    engine.start()
    engine.fake = factory.last
    engine.fake.real_files = True
    engine.fake.outputs[DIST] = FIE
    engine.fake.surfaces[1]["cir"] = None  # no aperture on the stop, so the f/4.5 sets the beam
    return engine


def record(eng, *entries, **kwargs):
    r = requirements.set_requirements(eng, list(entries), **kwargs)
    assert r["ok"], r
    return r


def refused(eng, *entries, **kwargs):
    r = requirements.set_requirements(eng, list(entries), **kwargs)
    assert not r["ok"], r
    return r.get("error_detail") or r["exception"]


def check(eng, *entries, **kwargs):
    if entries:
        record(eng, *entries)
    r = compliance.check(eng, **kwargs)
    assert r["ok"], r
    return r


def only(r):
    assert len(r["requirements"]) == 1
    return r["requirements"][0]


def two_zooms(fake):
    fake.ZoomCount = 2
    fake.values.update({"(EFL Z1)": 35.0, "(EFL Z2)": 70.0})


# -- recording ------------------------------------------------------------------


def test_recorded_requirements_are_read_back(eng):
    r = record(eng, {"quantity": "efl", "target": 50, "tolerance": 0.5, "note": "customer spec 2.1"},
               {"quantity": "mtf", "frequency": 50, "azimuth": "tan", "fields": [3, 1], "min": 0.3})
    assert r["lens"] == "Fake test lens" and r["added"] == ["efl", "mtf 50 tan F1,3"]
    rows = requirements.list_requirements(eng, None)["requirements"]
    assert rows == [
        {"id": "efl", "quantity": "efl", "limit": "50 +/- 0.5 mm", "target": 50.0, "tolerance": 0.5,
         "note": "customer spec 2.1"},
        {"id": "mtf 50 tan F1,3", "quantity": "mtf", "limit": ">= 0.3", "min": 0.3, "frequency": 50.0,
         "azimuth": "tan", "fields": [1, 3]}]


def test_the_same_requirement_again_replaces_it_and_says_so(eng):
    record(eng, {"quantity": "total_track", "max": 60})
    r = record(eng, {"quantity": "total_track", "max": 55})
    assert r["added"] == [] and [x["limit"] for x in r["replaced"]] == ["<= 60 mm"]
    assert [x["limit"] for x in r["requirements"]] == ["<= 55 mm"]


def test_removing_returns_what_was_removed(eng):
    record(eng, {"quantity": "efl", "min": 40}, {"quantity": "fno", "max": 5})
    r = record(eng, remove=["efl"])
    assert [x["id"] for x in r["requirements"]] == ["fno"] and r["removed"][0]["min"] == 40.0
    assert "efl" in refused(eng, remove=["efl"])
    record(eng, remove=["fno"])
    assert requirements.list_requirements(eng, None)["spec_sheets"] == []


@pytest.mark.parametrize("entry, message", [
    ({"quantity": "efl"}, "target"),
    ({"quantity": "efl", "target": 50}, "tolerance"),
    ({"quantity": "efl", "target": 50, "tolerance": 0}, "tolerance"),
    ({"quantity": "efl", "target": 50, "tolerance": 1, "min": 3}, "not both"),
    ({"quantity": "efl", "min": 5, "max": 3}, "above"),
    ({"quantity": "efl", "min": float("nan")}, "finite"),
    ({"quantity": "efl", "min": 40, "fields": [1]}, "field"),
    ({"quantity": "efl", "min": 40, "frequency": 10}, "frequency"),
    ({"quantity": "mtf", "min": 0.3}, "frequency"),
    ({"quantity": "mtf", "min": 30, "frequency": 10}, "0 to 1"),
    ({"quantity": "fno", "min": -4}, "negative"),
    ({"quantity": "mtf", "min": 0.3, "frequency": 10, "fields": [4]}, "1..3"),
    ({"quantity": "mtf", "min": 0.3, "frequency": 10, "fields": []}, "empty"),
    ({"quantity": "efl", "min": 40, "zooms": [2]}, "1..1"),
    ({"quantity": "rms_wavefront", "max": 0.07, "wavelength": 9}, "1..3"),
    ({"quantity": "weight", "max": 3}, "weight"),
])
def test_an_entry_that_cannot_be_judged_is_refused_and_nothing_is_recorded(eng, entry, message):
    assert message in refused(eng, {"quantity": "fno", "max": 5}, entry)
    assert requirements.list_requirements(eng, None)["spec_sheets"] == []


def test_two_entries_for_the_same_thing_in_one_call_are_refused(eng):
    assert "one entry" in refused(eng, {"quantity": "efl", "min": 40}, {"quantity": "efl", "max": 60})


@pytest.mark.parametrize("title", ["", "New lens from CVMACRO:cvnewlens.seq"])
def test_a_lens_without_a_title_of_its_own_is_refused(eng, title):
    eng.fake.title = title
    assert "title" in refused(eng, {"quantity": "efl", "min": 40})


# -- judging --------------------------------------------------------------------


@pytest.mark.parametrize("entry, status, value, margin", [
    ({"quantity": "efl", "target": 50.2, "tolerance": 0.5}, "pass", 50.0, 0.3),
    ({"quantity": "efl", "target": 51, "tolerance": 0.5}, "fail", 50.0, -0.5),
    ({"quantity": "fno", "max": 5}, "pass", 4.5, 0.5),
    ({"quantity": "epd", "min": 12}, "fail", 50 / 4.5, 50 / 4.5 - 12),
    ({"quantity": "back_focus", "min": 40, "max": 50}, "pass", 48.0, 2.0),
    ({"quantity": "overall_length", "max": 1.5}, "fail", 2.0, -0.5),
    ({"quantity": "total_track", "max": 60}, "pass", 50.0, 10.0),
    ({"quantity": "lens_diameter", "max": 9}, "fail", 10.0, -1.0),
    ({"quantity": "rms_wavefront", "max": 0.07}, "fail", 0.1, -0.03),
    ({"quantity": "rms_spot_diameter", "max": 0.02}, "pass", 0.01, 0.01),
    ({"quantity": "strehl", "min": 0.5}, "pass", 0.6, 0.1),
    ({"quantity": "mtf", "min": 0.3, "frequency": 50}, "pass", 0.5, 0.2),
    ({"quantity": "distortion", "max": 1}, "fail", 1.25, -0.25),
])
def test_each_quantity_is_measured_and_judged(eng, entry, status, value, margin):
    r = check(eng, entry)
    row = only(r)
    assert (row["status"], row["value"]) == (status, pytest.approx(value)), row
    assert row["margin"] == pytest.approx(margin)
    assert r["verdict"] == status


def test_the_worst_field_and_azimuth_decide(eng):
    eng.fake.mtf.update({(1, 2, 50.0, 90.0): 0.25, (1, 3, 50.0, 0.0): 0.28})
    row = only(check(eng, {"quantity": "mtf", "min": 0.3, "frequency": 50}))
    assert row["value"] == 0.25 and row["worst"] == {"field": 2, "azimuth": "tan"}


def test_only_the_named_fields_and_azimuth_count(eng):
    eng.fake.mtf[1, 2, 50.0, 90.0] = 0.1
    r = check(eng, {"quantity": "mtf", "min": 0.3, "frequency": 50, "fields": [1, 3]},
              {"quantity": "mtf", "min": 0.3, "frequency": 50, "azimuth": "rad"})
    assert [x["status"] for x in r["requirements"]] == ["pass", "pass"]


def test_every_zoom_position_counts_unless_some_are_named(eng):
    two_zooms(eng.fake)
    r = check(eng, {"quantity": "efl", "target": 35, "tolerance": 1}, {"quantity": "efl", "target": 70, "tolerance": 1, "zooms": [2]})
    whole, second = r["requirements"]
    assert whole["status"] == "fail" and whole["worst"] == {"zoom": 2} and whole["value"] == 70.0
    assert second["status"] == "pass"


def test_a_limit_the_optimizer_just_reaches_counts_as_met(eng):
    eng.fake.values["(EFL)"] = 50.0002
    row = only(check(eng, {"quantity": "efl", "max": 50}))
    assert row["status"] == "pass" and row["at_limit"] is True
    eng.fake.values["(EFL)"] = 50.02
    assert only(check(eng))["status"] == "fail"


@pytest.mark.parametrize("item, quantity, value", [("(FNO)", "fno", -2.5), ("(NA)", "na", -0.2), ("(RED)", "magnification", -0.5)])
def test_a_sign_from_mirrors_or_inversion_does_not_decide(eng, item, quantity, value):
    eng.fake.values[item] = value
    eng.fake.surfaces[0]["thi"] = 100.0
    row = only(check(eng, {"quantity": quantity, "max": abs(value) / 2}))
    assert row["status"] == "fail" and row["value"] == abs(value)


# -- not checked ----------------------------------------------------------------


def not_checked(r):
    row = only(r)
    assert row["status"] == "not_checked" and "margin" not in row and "value" not in row, row
    assert r["verdict"] == "incomplete"
    return row["not_checked"][0]["reason"]


def test_an_item_codev_refuses_is_named_with_its_error_once(eng):
    real = eng.fake.EvaluateExpression

    def evaluate(expression):
        if expression == "(OAL Z1)":
            eng.fake._events.OnCodeVError("Error: Invalid Surface qualifier for OAL.")
            return 0.0
        return real(expression)

    eng.fake.EvaluateExpression = evaluate
    reason = not_checked(check(eng, {"quantity": "overall_length", "max": 100}))
    assert "(OAL Z1)" in reason and reason.count("Invalid Surface qualifier") == 1


def test_a_field_that_cannot_be_measured_stops_a_pass(eng):
    eng.fake.rms[1, 3] = -1.0
    r = check(eng, {"quantity": "rms_wavefront", "max": 0.2})
    assert "failed" in not_checked(r) and only(r)["not_checked"][0]["field"] == 3


def test_a_field_that_fails_decides_even_if_another_cannot_be_measured(eng):
    eng.fake.rms.update({(1, 2): 0.3, (1, 3): -1.0})
    r = check(eng, {"quantity": "rms_wavefront", "max": 0.2})
    row = only(r)
    assert r["verdict"] == "fail" and row["worst"] == {"field": 2} and row["not_checked"][0]["field"] == 3


def test_a_failure_elsewhere_outranks_a_requirement_not_checked(eng):
    eng.fake.rms[1, 3] = -1.0
    r = check(eng, {"quantity": "rms_wavefront", "max": 0.2}, {"quantity": "efl", "max": 40})
    assert r["verdict"] == "fail" and r["counts"] == {"pass": 0, "fail": 1, "not_checked": 1}


def test_a_strehl_ratio_flagged_unreliable_is_not_a_pass(eng):
    eng.fake.psf_edge[2] = 30.0
    assert "grid" in not_checked(check(eng, {"quantity": "strehl", "min": 0.5}))


def test_codev_reporting_an_error_makes_the_value_unusable(eng):
    real = eng.fake.EvaluateExpression

    def failing(expression):
        if expression.startswith("RMSSPOT(1,2"):
            eng.fake._events.OnCodeVError("Error: Ray missed surface 3")
            return 0.001
        return real(expression)

    eng.fake.EvaluateExpression = failing
    r = check(eng, {"quantity": "rms_spot_diameter", "max": 0.02})
    assert "Ray missed" in not_checked(r)
    assert r["errors"] == []


@pytest.mark.parametrize("warning, entry", [
    ("Warning: CODE V places the reference sphere at the exit pupil.  However,\r\n   the aberrations of this lens make "
     "the OPD data (and any quantity that\r\n   depends upon OPD data) very sensitive to it.", {"quantity": "rms_wavefront", "max": 0.2}),
    ("Warning: One or more of the reference rays from field 1 is deviated far from\r\n  most of the other rays.",
     {"quantity": "rms_wavefront", "max": 0.2}),
    ("Warning: The maximum field of view for zoom position  1 is greater than or equal\r\n   to 90-degrees, where "
     "rectilinear distortion is undefined.", {"quantity": "distortion", "max": 2}),
])
def test_a_value_codev_itself_doubts_is_not_a_pass(eng, warning, entry):
    """Synthetic wording, but the phrases are those CODE V uses on its own sample lenses."""
    rms, command = eng.fake.RMS_1FLD, eng.fake.Command

    def late_rms(*args):
        eng.fake._held.append(warning)  # as CODE V does: handed over on the next request
        return {"Result": 0.0, "Output": [0.1, 0.0, 0.0, 0.0, 0.67, 546.1]}.__getitem__

    def fie(text):
        if text == DIST:
            eng.fake._events.OnCodeVWarning(warning)
        return command(text)

    eng.fake.RMS_1FLD, eng.fake.Command = late_rms if entry["quantity"] != "distortion" else rms, fie
    r = check(eng, entry)
    assert " ".join(warning.split())[9:40] in not_checked(r) and r["warnings"] == []


def test_codevs_doubt_about_one_field_does_not_touch_the_others(eng):
    """It names the field, but says so again whichever field is evaluated."""
    real = eng.fake.RMS_1FLD

    def rms(*args):
        eng.fake._events.OnCodeVWarning("Warning: One or more of the reference rays from field 3 is deviated far from others.")
        return real(*args)

    eng.fake.RMS_1FLD = rms
    r = check(eng, {"quantity": "rms_wavefront", "max": 0.2}, {"quantity": "rms_wavefront", "max": 0.2, "fields": [1, 2]})
    every, two = r["requirements"]
    assert [m["field"] for m in every["not_checked"]] == [3] and two["status"] == "pass" and r["warnings"] == []


def test_an_object_beyond_any_distance_is_at_infinity(eng):
    eng.fake.surfaces[0]["thi"] = 1e18
    assert "infinity" in not_checked(check(eng, {"quantity": "magnification", "max": 2}))


def test_a_stop_aperture_that_overrides_the_beam_leaves_image_quality_unchecked(eng):
    eng.fake.surfaces[1]["cir"] = 3.0  # the f/4.5 beam needs 5.6
    for entry in ({"quantity": "mtf", "min": 0.3, "frequency": 50}, {"quantity": "fno", "max": 5}):
        assert "aperture" in not_checked(check(eng, entry))
        record(eng, remove=[requirements.list_requirements(eng, None)["requirements"][0]["id"]])


def test_lengths_of_a_folded_lens_are_not_checked(eng):
    eng.fake.surfaces[2]["rmd"] = "REFL"
    eng.fake.surfaces[2]["thi"] = -48.0
    assert "mirror" in not_checked(check(eng, {"quantity": "total_track", "max": 60}))
    record(eng, {"quantity": "back_focus", "min": 40}, remove=["total_track"])
    assert only(check(eng))["value"] == 48.0  # along the light, whichever way it travels


def test_distortion_of_a_decentered_lens_is_not_checked(eng):
    eng.fake.outputs[DIST] = "Warning: System is non-rotationally symmetric. The Field Curves\n" + FIE
    assert "symmetric" in not_checked(check(eng, {"quantity": "distortion", "max": 2}))


def test_afocal_and_infinite_values_are_not_checked(eng):
    assert "infinity" in not_checked(check(eng, {"quantity": "magnification", "max": 2}))
    record(eng, {"quantity": "efl", "min": 40}, remove=["magnification"])
    eng.fake.values["(EFL)"] = 1e18
    assert "finite" in not_checked(check(eng))


def test_a_quantity_from_a_newer_version_is_not_checked(eng):
    path = Path(record(eng, {"quantity": "efl", "min": 40})["file"])
    sheet = json.loads(path.read_text(encoding="utf-8"))
    sheet["requirements"][0]["quantity"] = "weight"
    path.write_text(json.dumps(sheet), encoding="utf-8")
    assert "weight" in not_checked(compliance.check(eng))


# -- which lens -----------------------------------------------------------------


def test_a_lens_without_requirements_is_never_given_anothers(eng):
    record(eng, {"quantity": "efl", "min": 40})
    eng.fake.title = "Another lens"
    r = compliance.check(eng)
    assert not r["ok"] and "verdict" not in r
    assert "Another lens" in r["error_detail"] and "Fake test lens" in r["error_detail"]


def test_another_lenss_requirements_are_used_only_when_named_and_it_says_so(eng):
    record(eng, {"quantity": "efl", "min": 40})
    eng.fake.title = "Renamed"
    r = check(eng, lens="Fake test lens")
    assert r["verdict"] == "pass" and r["spec_sheet"] == "Fake test lens" and r["lens"]["title"] == "Renamed"
    assert any("Renamed" in w and "Fake test lens" in w for w in r["warnings"])


def test_requirements_can_be_carried_to_a_renamed_lens(eng):
    record(eng, {"quantity": "efl", "min": 40}, {"quantity": "fno", "max": 5})
    eng.fake.title = "Renamed"
    r = record(eng, {"quantity": "fno", "max": 4}, copy_from="Fake test lens")
    assert [(x["id"], x["limit"]) for x in r["requirements"]] == [("efl", ">= 40 mm"), ("fno", "<= 4")]
    assert len(requirements.list_requirements(eng, None)["spec_sheets"]) == 2
    assert "No requirements" in refused(eng, copy_from="Nothing")


def test_a_changed_field_makes_a_requirement_on_it_not_checked(eng):
    record(eng, {"quantity": "mtf", "min": 0.3, "frequency": 50, "fields": [3]},
           {"quantity": "mtf", "min": 0.3, "frequency": 50, "fields": [2]})
    eng.fake.fy = [0.0, 14.0, 25.0]
    r = compliance.check(eng)
    third, second = r["requirements"]
    assert third["status"] == "not_checked" and "field 3" in third["not_checked"][0]["reason"]
    assert second["status"] == "pass"
    assert any("fields" in w for w in r["warnings"])


def test_a_changed_aperture_or_wavelength_is_said_but_still_checked(eng):
    record(eng, {"quantity": "mtf", "min": 0.3, "frequency": 50})
    assert compliance.check(eng)["warnings"] == []
    eng.fake.pupil = ("FNO", 8.0)
    r = compliance.check(eng)
    assert r["verdict"] == "pass" and any("FNO 4.5" in w and "FNO 8" in w for w in r["warnings"])


def test_other_lens_units_make_lengths_not_checked(eng):
    record(eng, {"quantity": "total_track", "max": 60}, {"quantity": "fno", "max": 5})
    eng.fake.values["(DIM)"] = "I"
    r = compliance.check(eng)
    assert [x["status"] for x in r["requirements"]] == ["not_checked", "pass"]
    assert "inch" in r["requirements"][0]["not_checked"][0]["reason"]


# -- storage --------------------------------------------------------------------


def test_requirements_survive_a_new_server_and_listing_starts_nothing(eng):
    record(eng, {"quantity": "efl", "min": 40})
    other = CodeVEngine(start_dir=eng.start_dir, idle_seconds=None, com_factory=Factory())
    r = requirements.list_requirements(other, None)
    assert not other.running and "requirements" not in r
    assert [(s["lens"], s["count"]) for s in r["spec_sheets"]] == [("Fake test lens", 1)]
    assert requirements.list_requirements(other, "Fake test lens")["requirements"][0]["id"] == "efl"
    assert not other.running
    assert compliance.check(other)["verdict"] == "pass"
    other.stop()


def test_a_damaged_file_is_reported_and_never_replaced(eng):
    path = Path(record(eng, {"quantity": "efl", "min": 40})["file"])
    path.write_text("{ not json", encoding="utf-8")
    r = compliance.check(eng)
    assert not r["ok"] and str(path) in r["error_detail"]
    assert str(path) in refused(eng, {"quantity": "fno", "max": 5})
    assert path.read_text(encoding="utf-8") == "{ not json"
    assert requirements.list_requirements(eng, None)["unreadable"] == [str(path)]


def test_titles_that_differ_only_in_punctuation_keep_separate_sheets(eng):
    for title, limit in (("Lens: a/b", 10), ("Lens a b", 20)):
        eng.fake.title = title
        record(eng, {"quantity": "efl", "min": limit})
    assert only(check(eng))["limit"] == ">= 20 mm"
    eng.fake.title = "Lens: a/b"
    assert only(check(eng))["limit"] == ">= 10 mm"


# -- comparing versions ---------------------------------------------------------


@pytest.fixture
def versions(eng):
    """Snapshots `wide` (EFL 45) and `long` (EFL 60) of one lens, now at EFL 50, with a requirement on it."""
    record(eng, {"quantity": "efl", "target": 50, "tolerance": 6}, {"quantity": "mtf", "min": 0.3, "frequency": 50})
    for label, efl, mtf in (("wide", 45.0, 0.6), ("long", 60.0, 0.2)):
        eng.fake.values["(EFL)"] = efl
        eng.fake.mtf[1, 3, 50.0, 0.0] = mtf
        assert snapshots.save_snapshot(eng, label, None, False)["ok"]
    del eng.fake.values["(EFL)"]
    eng.fake.mtf.clear()
    return eng


def test_versions_are_compared_side_by_side(versions):
    r = compliance.compare(versions, ["wide", "long"])
    assert r["ok"], r
    assert [(v["version"], v["verdict"]) for v in r["versions"]] == [
        ("(current lens)", "pass"), ("wide", "pass"), ("long", "fail")]
    efl, mtf = r["requirements"]
    assert {k: v["value"] for k, v in efl["results"].items()} == {"(current lens)": 50.0, "wide": 45.0, "long": 60.0}
    assert efl["results"]["long"]["status"] == "fail" and efl["best"] == "(current lens)"
    assert mtf["results"]["long"]["worst"] == {"field": 3, "azimuth": "rad"}


def test_the_session_keeps_its_lens(versions):
    before = versions.fake._lens()
    assert compliance.compare(versions, ["wide", "long"])["ok"]
    assert versions.fake._lens() == before
    assert not list((Path(versions.start_dir)).rglob("*compare*"))


def test_a_lens_that_cannot_be_put_back_is_reported_with_its_copy(versions, monkeypatch):
    real = snapshots._differences
    monkeypatch.setattr(snapshots, "_differences",
                        lambda want, got: ["efl"] if want["efl"] == 50.0 else real(want, got))
    r = compliance.compare(versions, ["wide", "long"])
    assert not r["ok"] and "put back" in r["error_detail"]
    assert Path(r["copy"]).is_file()


def test_a_version_of_another_lens_is_refused(versions):
    versions.fake.title = "Another lens"
    assert snapshots.save_snapshot(versions, "other", None, False)["ok"]
    versions.fake.title = "Fake test lens"
    r = compliance.compare(versions, ["wide", "other"])
    assert not r["ok"] and "Another lens" in r["error_detail"]
    r = compliance.compare(versions, ["wide", "other"], lens="Fake test lens")
    assert r["ok"] and any("other" in w and "Another lens" in w for w in r["warnings"])


def test_snapshots_alone_can_be_compared(versions):
    versions.fake.title = "Another lens"
    r = compliance.compare(versions, ["wide", "long"], include_current=False)
    assert r["ok"] and [v["version"] for v in r["versions"]] == ["wide", "long"]


@pytest.mark.parametrize("labels, current, message", [(["wide"], False, "two"), (["wide", "nope"], True, "nope"),
                                                      (["wide", "WIDE"], True, "twice")])
def test_versions_that_make_no_comparison_are_refused(versions, labels, current, message):
    r = compliance.compare(versions, labels, include_current=current)
    assert not r["ok"] and message in r["error_detail"]


def test_a_snapshot_that_does_not_restore_correctly_is_not_checked(versions):
    index = Path(versions.start_dir) / "snapshots" / "index.json"
    entries = json.loads(index.read_text(encoding="utf-8"))
    entries["wide"]["fingerprint"]["efl"] = 1.0
    index.write_text(json.dumps(entries), encoding="utf-8")
    r = compliance.compare(versions, ["wide"])
    wide = r["versions"][1]
    assert wide["verdict"] == "incomplete" and "fingerprint" in wide["error"]
    assert r["requirements"][0]["results"]["wide"]["status"] == "not_checked"


# -- warnings and time ----------------------------------------------------------


def test_what_a_reason_already_says_is_not_also_a_warning(eng):
    eng.fake.psf_edge[2] = 30.0
    eng.fake.outputs[DIST] = "Warning: System is non-rotationally symmetric. The Field Curves\n" + FIE
    real = eng.fake.Command

    def command(text):
        if text == DIST:
            eng.fake._events.OnCodeVWarning("Warning: System is non-rotationally symmetric.")
        return real(text)

    eng.fake.Command = command
    r = check(eng, {"quantity": "strehl", "min": 0.5}, {"quantity": "distortion", "max": 2})
    assert r["counts"]["not_checked"] == 2 and r["warnings"] == []


def test_other_codev_warnings_are_passed_on_once(eng):
    real = eng.fake.MTF_1FLD

    def mtf(*args):
        eng.fake._events.OnCodeVWarning("Warning: This system contains surfaces\r\n     with diffractive properties.")
        return real(*args)

    eng.fake.MTF_1FLD = mtf
    r = check(eng, {"quantity": "mtf", "min": 0.3, "frequency": 50})
    assert r["warnings"] == ["Warning: This system contains surfaces with diffractive properties."]


def test_a_check_that_takes_too_long_stops_by_itself_and_is_not_a_pass(eng, monkeypatch):
    """Otherwise it would reach the call deadline, which ends CODE V and loses the lens."""
    monkeypatch.setattr(compliance, "BUDGET_S", -1.0)
    r = check(eng, {"quantity": "efl", "min": 40})
    assert "time" in not_checked(r)


def test_a_slow_check_is_given_longer_than_the_call_deadline(eng, monkeypatch):
    record(eng, {"quantity": "efl", "min": 40})
    eng.call_deadline_s = 0.3
    real = eng.fake.EvaluateExpression

    def slow(expression):
        if expression == "(EFL Z1)":
            time.sleep(0.6)
        return real(expression)

    eng.fake.EvaluateExpression = slow
    assert compliance.check(eng)["verdict"] == "pass"


# -- frequencies in object space, and depth of focus ------------------------------


@pytest.fixture
def finite(eng):
    fake = eng.fake
    fake.surfaces[0]["thi"] = 100.0
    fake.field_type, fake.fx, fake.fy = "OBJ", [0.0, 0.0, 0.0], [0.0, 10.0, 20.0]
    fake.values["(RED Z1)"] = 0.5
    fake.project = lambda x, y: (-0.5 * x, -0.5 * y)
    return eng


def test_mtf_at_an_object_space_frequency(finite):
    finite.fake.mtf_at = lambda z, f, freq, az, fake: 0.4 if freq == pytest.approx(10) else 0.9
    before = finite.fake._lens()
    r = check(finite, {"quantity": "mtf", "frequency": 5, "frequency_space": "object", "min": 0.3},
              {"quantity": "mtf", "frequency": 5, "min": 0.3})
    assert [(x["id"], x["value"]) for x in r["requirements"]] == [("mtf 5 object", 0.4), ("mtf 5", 0.9)]
    assert r["requirements"][0]["image_frequency"] == pytest.approx(10)
    assert finite.fake._lens() == before
    assert requirements.list_requirements(finite, None)["requirements"][0]["frequency_space"] == "object"


def test_frequency_space_image_is_the_default_and_leaves_the_id_alone(eng):
    assert record(eng, {"quantity": "mtf", "frequency": 5, "frequency_space": "image", "min": 0.3})["added"] == ["mtf 5"]


def test_object_space_frequencies_need_a_finite_object(eng):
    row = only(check(eng, {"quantity": "mtf", "frequency": 5, "frequency_space": "object", "min": 0.3}))
    assert row["status"] == "not_checked" and "infinity" in row["not_checked"][0]["reason"]


def through_focus(widths, best=0.0):
    """Curves over the image position that cross 0.4 at ``widths[field]`` / 2 from their best focus."""
    def at(z, f, freq, az, fake):
        return max(0.8 - 0.4 * abs(fake.surfaces[-1]["thi"] - best) / (widths[f - 1] / 2), 0.01)
    return at


DEPTH = {"quantity": "depth_of_focus", "frequency": 20, "threshold": 0.4}


def test_depth_of_focus_is_what_all_fields_share(eng):
    eng.fake.mtf_at = through_focus([0.3, 0.1, 0.2])
    before = eng.fake._lens()
    r = check(eng, {**DEPTH, "min": 0.08}, {**DEPTH, "min": 0.25, "fields": [1]})
    all_fields, first = r["requirements"]
    assert all_fields["id"] == "depth_of_focus 20 at 0.4" and all_fields["value"] == pytest.approx(0.1, rel=0.02)
    assert all_fields["limit"] == ">= 0.08 mm" and all_fields["best_focus"] == pytest.approx(0, abs=1e-3)
    assert first["id"] == "depth_of_focus 20 at 0.4 F1" and first["value"] == pytest.approx(0.3, rel=0.02)
    assert r["verdict"] == "pass" and eng.fake._lens() == before


def test_depth_of_focus_wider_than_the_first_range(eng):
    eng.fake.mtf_at = through_focus([1.0, 1.0, 1.0])  # the range starts at +/- 0.28
    assert only(check(eng, {**DEPTH, "min": 0.5}))["value"] == pytest.approx(1.0, rel=0.02)


def test_depth_of_focus_is_0_where_the_modulation_never_gets_there(eng):
    eng.fake.mtf_at = lambda z, f, freq, az, fake: 0.35 - abs(fake.surfaces[-1]["thi"])
    row = only(check(eng, {**DEPTH, "min": 0.05}))
    assert row["status"] == "fail" and row["value"] == 0.0 and row["lowest_modulation"] == pytest.approx(0.35, abs=0.01)


def test_depth_of_focus_without_an_end_is_not_checked(eng):
    eng.fake.mtf_at = lambda z, f, freq, az, fake: 0.6
    row = only(check(eng, {**DEPTH, "min": 0.05}))
    assert row["status"] == "not_checked" and "range" in row["not_checked"][0]["reason"]


@pytest.mark.parametrize("entry, message", [
    ({"quantity": "depth_of_focus", "frequency": 20, "min": 0.1}, "threshold"),
    ({**DEPTH, "threshold": 40, "min": 0.1}, "0.3"),
    ({"quantity": "depth_of_focus", "threshold": 0.4, "min": 0.1}, "frequency"),
    ({"quantity": "mtf", "frequency": 20, "threshold": 0.4, "min": 0.1}, "threshold"),
    ({"quantity": "efl", "frequency_space": "object", "min": 0.1}, "frequency_space"),
])
def test_options_that_do_not_fit_are_refused(eng, entry, message):
    assert message in refused(eng, entry)


def test_a_lens_that_could_not_be_put_back_stops_the_check(finite, monkeypatch):
    record(finite, {"quantity": "mtf", "frequency": 5, "frequency_space": "object", "min": 0.3}, {"quantity": "efl", "min": 1})
    monkeypatch.setattr(snapshots, "put_back", lambda *a: {"errors": ["no"]})
    r = compliance.check(finite)
    assert not r["ok"] and "could not be put back" in r["error_detail"] and Path(r["copy"]).is_file()


# -- the tools ------------------------------------------------------------------


def test_the_tools_offer_every_quantity_there_is_a_measurement_for():
    offered = server.Requirement.model_json_schema()["properties"]["quantity"]["enum"]
    assert offered == list(requirements.QUANTITIES) == list(compliance.MEASURES)


def test_the_tools_work_together(eng, monkeypatch):
    monkeypatch.setattr(server, "engine", eng)
    r = server.set_requirements([server.Requirement(quantity="efl", target=50, tolerance=1)])
    assert r["ok"] and r["added"] == ["efl"]
    assert server.list_requirements()["requirements"][0]["limit"] == "50 +/- 1 mm"
    assert server.check_requirements()["verdict"] == "pass"
    assert server.save_snapshot("a")["ok"]
    assert [v["verdict"] for v in server.compare_versions(["a"])["versions"]] == ["pass", "pass"]
    assert server.set_requirements(remove=["efl"])["requirements"] == []
