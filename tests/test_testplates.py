"""Fitting radii to test plates with CODE V's TES: every radius is read back on its plate, or the lens is as it was."""

import copy
from pathlib import Path

import pytest

from codev_mcp import server, testplates
from codev_mcp.engine import CodeVEngine
from fake_plates import PlateCodeV

PLATES = "radius,number\n" + "\n".join(f"{r},P{i}" for i, r in enumerate([10, 15, 19.5, 21, 25, 31, 40, 80, 200])) + "\n"


@pytest.fixture
def eng(tmp_path, monkeypatch):
    """Two elements: surfaces 1-2 and 3-4, and the image."""
    monkeypatch.delenv("CODEV_REFERENCE_TOOLS", raising=False)
    fakes = []

    def factory(handler_cls):
        fakes.append(PlateCodeV(handler_cls))
        return fakes[-1]

    engine = CodeVEngine(start_dir=str(tmp_path / "work"), idle_seconds=None, com_factory=factory)
    monkeypatch.setattr(server, "engine", engine)
    engine.start()
    fake = engine.fake = fakes[-1]
    glass = {"gla": "NBK7", "cat": "SCHOTT", "cir": 5.0}
    fake.surfaces[2:2] = [{"rdy": -20.4, "thi": 5.0, "gla": "", "cir": 5.0}, {"rdy": 30.0, "thi": 2.0, **glass}]
    fake.surfaces[1].update(rdy=20.6, cir=5.0)
    fake.surfaces[4].update(rdy=-79.0, cir=5.0)
    fake.values["(OAL)"] = 50.0
    fake.pupil = ("EPD", 10.0)  # as wide as the aperture on the stop
    engine.plates = tmp_path / "plates.csv"
    engine.plates.write_text(PLATES)
    yield engine
    engine.shutdown()
    engine.stop()


def fit(eng, **given):
    return server.fit_test_plates(str(eng.plates), **given)


def radii(eng):
    return [s["rdy"] for s in eng.fake.surfaces[1:5]]


def state(eng):
    """The lens; frozen values and what TES keeps for itself do not count."""
    held = copy.deepcopy(eng.fake._lens())
    held.pop("records")
    held["codes"] = {k: v for k, v in held["codes"].items() if any(c != 100 for c in v)}
    return held


def unchanged(eng, r, start, *words):
    assert not r["ok"], r
    for word in words:
        assert word in r["error_detail"], r["error_detail"]
    assert state(eng) == start
    assert not [p for p in Path(eng.start_dir).rglob("*") if p.name.startswith(("before-", "plates-"))]


# -- the list ---------------------------------------------------------------------


@pytest.mark.parametrize("text, units, radii_and_labels", [
    ("10.5\n20\n", None, [(10.5, ""), (20.0, "")]),
    ("Radius (mm); Plate no.\n10.5; A-1\n-20; B 2\n", "mm", [(10.5, "A-1"), (20.0, "B 2")]),
    ("number,radius,diameter\nT1,10.5,25\nT2,20,30\n", None, [(10.5, "T1 25"), (20.0, "T2 30")]),
    ("! made up\nPLATES IN \"My plates\"\n1.5 ! no 7\n2.5\nEND\n", "in", [(1.5, "no 7"), (2.5, "")]),
    ("10.5\tA1\n\n10.5\tA2\n", None, [(10.5, "A1 / A2")]),
])
def test_a_list_is_read_in_the_forms_people_keep(text, units, radii_and_labels):
    found = testplates.parse(text)
    assert found.units == units and [(p.radius, p.label) for p in found.plates] == radii_and_labels


@pytest.mark.parametrize("text, words", [
    ("", "no radii"), ("radius,number\n", "no radii"), ("10\nabc\n20\n", "line 2"), ("10\n0\n", "line 2"), ("10\ninf\n", "line 2")])
def test_a_list_that_cannot_be_read_says_where(text, words):
    with pytest.raises(ValueError, match=words):
        testplates.parse(text)


# -- fitting ----------------------------------------------------------------------


def test_every_radius_ends_on_a_plate_with_what_it_was(eng):
    r = fit(eng)
    assert r["ok"], r
    assert radii(eng) == [21.0, -21.0, 31.0, -80.0]
    first = r["fitted"][0]
    assert first["surface"] == 1 and first["radius_before"] == 20.6 and first["radius"] == 21.0 and first["plate"] == "P3"
    # The sags 5 mm from the axis differ by 20.6 - sqrt(20.6^2 - 25) - (21 - sqrt(21^2 - 25)), counted in half waves.
    assert first["change_fringes"] == pytest.approx(-2 * 0.012088 / 546.074e-6, rel=1e-3)
    assert first["at_semi_diameter"] == 5.0
    assert r["left_alone"] == [] and r["plates"]["count"] == 9 and r["plates"]["units"] == "mm"
    assert r["performance"]["before"][0]["rms_spot_diameter"] == [0.01] * 3 and "after" in r["performance"]
    assert all(eng.fake.codes[f"CCY S{s}"] == [100] for s in (1, 2, 3, 4))
    assert not list(Path(eng.start_dir).rglob("plates-*"))
    assert server.restore_snapshot(r["snapshot"])["ok"] and radii(eng) == [20.6, -20.4, 30.0, -79.0]


def test_the_callers_constraints_hold_in_aut_and_in_tes(eng):
    r = fit(eng, constraints=[server.Constraint(quantity="EFL", equals=52.5)], thickness_limits=server.ThicknessLimits(min_center=1),
            cycles=7)
    assert r["ok"], r
    runs = [c for c in eng.fake.commands if c.startswith(("AUT", "TES"))]
    assert runs[0] == "AUT; MXC 7; MNT 1; EFL = 52.5; GO"
    assert runs[1].startswith("TES; MXC 7; MNT 1; EFL = 52.5; IN ") and runs[1].endswith("; GO")
    assert r["constraints"][0]["quantity"] == "EFL" and r["constraints"][0]["value"] == 52.5 and r["constraints"][0]["status"] == "met"


def test_what_else_moved_is_listed_and_a_large_move_is_said(eng):
    eng.fake.codes = {"THC S2": [0]}
    real = eng.fake._fit

    def moving(text):
        eng.fake.surfaces[2]["thi"] = 5.25
        return real(text)

    eng.fake._fit = moving
    r = fit(eng)
    assert r["ok"] and r["also_changed"] == [{"value": "S2 thickness", "before": 5.0, "after": 5.25}], r
    assert not any("far from" in w for w in r["warnings"])
    eng.fake.surfaces[1]["rdy"] = 28.0
    eng.plates.write_text("20\n21\n31\n80\n")
    assert any("far from" in w and "surface 1" in w for w in fit(eng)["warnings"])


def test_radii_that_have_no_plate_of_their_own_are_left_with_a_reason(eng):
    fake = eng.fake
    fake.surfaces[1]["typ sur"] = "CON"
    fake.codes = {"CCY S1": [0], "CCY S3": [0]}
    fake.surfaces[4]["rdy"] = 1e18
    r = fit(eng)
    assert r["ok"], r
    assert [f["surface"] for f in r["fitted"]] == [2, 3]
    reasons = {x["surface"]: x["reason"] for x in r["left_alone"]}
    assert set(reasons) == {1, 4} and "conic" in reasons[1] and "flat" in reasons[4]
    assert "SKI S1" in next(c for c in fake.commands if c.startswith("TES"))
    assert fake.surfaces[1]["rdy"] not in (20.0, 21.0) and fake.codes["CCY S1"] == [0]  # it still varies


def test_zoomed_coupled_and_solved_radii_are_left(eng):
    fake = eng.fake
    fake.Command("ZOO 2")
    fake.Command("ZOO RDY S1 20.6 22")
    fake.codes.update({"CCY S2": [5], "CCY S3": [5]})
    fake.values["(TYP SOL CUY S4)"] = "UMY"
    before = radii(eng)
    r = fit(eng)
    assert not r["ok"], r
    for text in ("zoom", "coupled", "solve"):
        assert text in r["error_detail"]
    assert radii(eng) == before


def test_a_radius_that_follows_another_gets_its_plate_too(eng):
    eng.fake.pickups = [("RDY", 0, 2, "RDY", 0, 1, -1.0)]
    eng.fake.surfaces[2]["rdy"] = -20.6
    r = fit(eng)
    assert r["ok"], r
    assert [f["surface"] for f in r["fitted"]] == [1, 3, 4]
    assert r["followers"] == [{"surface": 2, "radius_before": -20.6, "radius": -21.0, "plate": "P3",
                              "follows": "PIK RDY S2 Z1 RDY S1 Z1 -1.0"}]


def test_a_follower_on_no_plate_is_said_so(eng):
    eng.fake.pickups = [("RDY", 0, 2, "RDY", 0, 1, -1.1)]
    r = fit(eng)
    assert r["ok"] and r["followers"][0]["plate"] is None and any("surface 2" in w for w in r["warnings"]), r


def test_naming_a_surface_that_cannot_be_fitted_is_refused(eng):
    eng.fake.surfaces[1]["typ sur"] = "ASP"
    start = state(eng)
    unchanged(eng, fit(eng, surfaces=[1, 2]), start, "surface 1", "aspher")
    unchanged(eng, fit(eng, surfaces=[9]), start, "9")


def test_only_the_named_surfaces_are_fitted_and_others_go_on_varying(eng):
    eng.fake.codes = {"CCY S1": [0], "CCY S2": [0]}
    r = fit(eng, surfaces=[2])
    assert r["ok"] and [f["surface"] for f in r["fitted"]] == [2], r
    assert eng.fake.codes["CCY S1"] == [0] and eng.fake.codes["CCY S2"] == [100]
    assert {x["surface"]: x["reason"] for x in r["left_alone"]}[1] == "not among the surfaces named"


def test_two_touching_surfaces_of_one_radius_must_not_get_two_plates(eng):
    eng.fake.surfaces[2].update(rdy=30.0, thi=0.0)
    unchanged(eng, fit(eng), state(eng), "surfaces 2 and 3", "PIK RDY S3 S2")


def test_a_radius_already_on_a_plate_stays(eng):
    eng.fake.surfaces[3]["rdy"] = 31.0
    eng.fake.codes = {"CCY S3": [0]}
    r = fit(eng)
    assert r["ok"] and radii(eng)[2] == 31.0 and eng.fake.codes["CCY S3"] == [100], r
    assert {"surface": 3, "radius": 31.0, "plate": "P5"} in r["already_on_a_plate"]
    again = fit(eng)
    assert again["ok"] and again["fitted"] == [] and len(again["already_on_a_plate"]) == 4


def test_tes_is_run_again_for_what_it_gave_up(eng):
    eng.fake.costs, eng.fake.refuses_once = {2: 140.0}, True
    r = fit(eng)
    assert r["ok"] and radii(eng)[1] == -21.0 and all("codev_refused" not in f for f in r["fitted"]), r
    assert len(eng.fake.lists_read) == 2


def test_a_plate_that_codev_refuses_every_time_is_taken_and_reported(eng):
    eng.fake.costs = {2: 140.0, 4: 120.0}
    r = fit(eng)
    assert r["ok"] and radii(eng) == [21.0, -21.0, 31.0, -80.0], r
    refused = {f["surface"]: f["codev_refused"] for f in r["fitted"] if "codev_refused" in f}
    assert set(refused) == {2, 4} and refused[4]["error_function"] == {"without": 100.0, "with": 120.0}
    assert any("surface 2" in w or "surfaces 2" in w for w in r["warnings"])


# -- limits, and going back ---------------------------------------------------------


def test_a_lens_worse_than_the_limit_is_put_back(eng):
    eng.fake.spot_after = 0.013
    start = state(eng)
    r = fit(eng, max_spot_growth_percent=20)
    unchanged(eng, r, start, "30%", "20%", "as it was")
    assert r["fitted"] and r["performance"]["spot_growth_percent"] == pytest.approx(30)
    assert fit(eng, max_spot_growth_percent=31)["ok"]


def test_a_requirement_that_no_longer_passes_can_put_the_lens_back(eng):
    eng.fake.title = "Synthetic"
    assert server.set_requirements([server.Requirement(quantity="rms_spot_diameter", max=0.011)])["ok"]
    eng.fake.spot_after = 0.013
    assert server.check_requirements()["verdict"] == "pass", server.check_requirements()["requirements"]
    start = state(eng)
    r = fit(eng, keep_requirements=True)
    unchanged(eng, r, start, "rms_spot_diameter")
    r = fit(eng)
    assert r["ok"] and r["requirements"]["before"]["verdict"] == "pass" and r["requirements"]["after"]["verdict"] == "fail", r
    assert r["requirements"]["no_longer_met"] == ["rms_spot_diameter"]


def test_an_error_of_codevs_puts_the_lens_back(eng):
    start = state(eng)
    real = eng.fake.Command

    def failing(text):
        if text.startswith("TES"):
            eng.fake._set(1, 21.0)
            eng.fake._events.OnCodeVError("Error: something broke")
            return "Command End:"
        return real(text)

    eng.fake.Command = failing
    unchanged(eng, fit(eng), start, "something broke", "as it was")


def test_a_lens_that_another_session_mixed_in_is_put_back(eng):
    start = state(eng)
    real = eng.fake._fit

    def mixed(text):
        out = real(text)
        eng.fake.surfaces[3]["thi"] = 2.5
        return out

    eng.fake._fit = mixed
    unchanged(eng, fit(eng), start, "S3 thickness", "same folder")


def test_a_trial_whose_rays_fail_is_no_failure_if_the_lens_at_the_end_works(eng):
    """TES tries a plate, optimizes, finds rays missing a surface, and takes the plate back."""
    real = eng.fake._fit

    def stumbling(text):
        eng.fake._events.OnCodeVError("Error: Ray missed surface   4 for zoom position  1")
        return real(text)

    eng.fake._fit = stumbling
    r = fit(eng)
    assert r["ok"] and r["errors"] == [] and any("Ray missed surface" in w for w in r["warnings"]), r


def test_a_lens_that_no_longer_images_is_put_back(eng):
    start, eng.fake.spot_after = state(eng), -1.0  # RMSSPOT's answer when rays fail
    unchanged(eng, fit(eng), start, "spot")


def test_a_plate_that_does_not_stay_puts_the_lens_back(eng):
    start = state(eng)
    real = eng.fake._fit

    def slipping(text):
        out = real(text)
        eng.fake.surfaces[1]["rdy"] = 21.3
        return out

    eng.fake._fit = slipping
    unchanged(eng, fit(eng), start, "surface 1", "21.3")


@pytest.mark.parametrize("given, words", [
    ({"max_spot_growth_percent": -1}, "max_spot_growth_percent"), ({"cycles": 0}, "cycles"),
    ({"constraints": [server.Constraint(quantity="EFL; DEL S1", equals=1)]}, "Constraint")])
def test_bad_arguments_change_nothing(eng, given, words):
    unchanged(eng, fit(eng, **given), state(eng), words)


# -- which list ---------------------------------------------------------------------


def test_the_list_can_be_in_other_units_than_the_lens(eng):
    eng.fake.unit = "I"
    eng.plates.write_text("PLATES MM 'x'\n508\n533.4\n787.4\n2032\nEND\n")
    r = fit(eng)
    assert r["ok"] and radii(eng) == pytest.approx([21.0, -20.0, 31.0, -80.0]), r
    assert eng.fake.lists_read[0].startswith("PLATES MM") and r["plates"]["units"] == "mm"
    unchanged(eng, fit(eng, units="cm"), state(eng), "mm", "cm")


def test_nothing_of_the_users_file_reaches_codev_but_the_radii(eng):
    eng.plates.write_text('10,"x; DEL SA"\n21,y"\n40,END\n')
    r = fit(eng)
    assert r["ok"], r
    assert eng.fake.lists_read[0].splitlines()[1:] == ["10", "21", "40", "END"]


@pytest.fixture
def install(tmp_path, monkeypatch):
    folder = tmp_path / "CODEV"
    (folder / "plate").mkdir(parents=True)
    (folder / "plate" / "acme.seq").write_text("PLATES MM 'Acme'\n21 ! made up\n31\n80\nEND\n")
    monkeypatch.setenv("CODEV_DIR", str(folder))
    return folder


def test_a_list_that_ships_with_codev_needs_the_setting(eng, install, monkeypatch):
    start = state(eng)
    for name in ("acme", str(install / "plate" / "acme.seq"), str(install / "plate" / ".." / "plate" / "acme.seq")):
        r = server.fit_test_plates(name)
        unchanged(eng, r, start, "CODEV_REFERENCE_TOOLS")
        assert r["setting"] == "CODEV_REFERENCE_TOOLS"
    monkeypatch.setenv("CODEV_REFERENCE_TOOLS", "true")
    r = server.fit_test_plates("acme")
    assert r["ok"] and r["plates"]["ships_with_codev"] is True and r["fitted"][0]["plate"] == "made up", r
    r = server.fit_test_plates("nobody")
    assert not r["ok"] and "acme" in r["error_detail"]


def test_a_file_that_is_not_there(eng):
    unchanged(eng, server.fit_test_plates(str(eng.plates) + "x"), state(eng), "plates.csvx")
