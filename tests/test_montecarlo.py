"""Monte Carlo (TOLMONTE): listing and data-file parsing, statistics, yield, and the run."""

from pathlib import Path

import pytest

from codev_mcp import montecarlo
from test_parsers import _lis

LISTING = """CODE V> out n
Warning: The 'Apertures Used' flag (CA Y|N) recognizes default

       AUTO variables used for compensation
          1      THI S7


                                Field         NOMINAL VALUE OF
                                              Geom. RMS spot dia.
                                  1               0.010000
                                  2               0.050000

                              Monte-Carlo analysis - 4 trials

                                     CUMULATIVE PROBABILITY
                                     Change in Geom. RMS spot dia.
               Field            50.0%       84.1%       97.7%       99.9%
                 1             0.002000    0.004000    0.006000    0.007000
                 2             0.001000    0.009000    0.012000    0.013000

Data for plotting saved in C:\\x\\monte-carlo.dat

Command End:
"""

ZOOM_LISTING = """Warning:  No AUTO variables defined for compensation

                              Monte-Carlo analysis - 2 trials
                                     CUMULATIVE PROBABILITY
     Zoom      Field            50.0%       84.1%       97.7%       99.9%
      1          1             0.000165    0.000372    0.000650    0.000695
                 2             0.009860    0.012323    0.012929    0.013027
      2          1             0.001881    0.003459    0.003610    0.003635
                 2             0.000100    0.000200    0.000300    0.000400
"""


def dat(degradation=1, zooms=1, rows=None):
    rows = rows or [[0.011, 0.052], [0.009, 0.061], [0.014, 0.048], [0.012, 0.055]]
    head = [f"Geom. RMS spot dia.\t5d.6d\t{degradation}\t0.05\t0.01\t{len(rows) // zooms}",
            f"{zooms}\t Zoom" + "".join(f"\t  {z + 1}" for z in range(zooms)),
            "2\tField\t  1\t  2"]
    summaries = [f"0.010000\t0.0015\t0.002\t0.050000\t0.004\t0.005\t0\t1\t0.1\t0.1\t0.1\t0.1\t0\t1\t0.1\t0.1\t0.1\t0.1"
                 for _ in range(zooms)]
    return "\n".join(head + summaries + ["\t".join(str(v) for v in r) for r in rows]) + "\n"


def test_parse_listing():
    out = montecarlo.parse_listing(LISTING)
    assert out["compensators"] == ["THI S7"] and out["trials_reported"] == 4
    assert out["cumulative"][1] == {"zoom": 1, "field": 2, "change": {"50.0%": 0.001, "84.1%": 0.009,
                                                                       "97.7%": 0.012, "99.9%": 0.013}}


def test_every_kind_of_variable_is_listed():
    # Aspheric and grating coefficients, one zoom position, and a coupled pair.
    rows = """
          1      A   S1
          2      HCO S2 C1
          3      THI S3 Z2
          4      CUY S4         CUY S5
"""
    out = montecarlo.parse_listing(LISTING.replace("\n          1      THI S7\n", rows))
    assert out["compensators"] == ["A S1", "HCO S2 C1", "THI S3 Z2", "CUY S4 CUY S5"]
    assert out["trials_reported"] == 4


def test_parse_listing_zoom_and_no_compensators():
    out = montecarlo.parse_listing(ZOOM_LISTING)
    assert out["compensators"] == []
    assert [(c["zoom"], c["field"]) for c in out["cumulative"]] == [(1, 1), (1, 2), (2, 1), (2, 2)]


def test_parse_dat_zoom_major():
    d = montecarlo.parse_dat(dat(zooms=2))
    assert d["trials"] == 2 and d["zooms"] == 2 and d["fields"] == 2
    # Trial t, zoom z is line t * zooms + z.
    assert d["values"][(1, 1)] == [0.011, 0.014] and d["values"][(2, 2)] == [0.061, 0.055]
    assert d["nominal"][(1, 2)] == 0.05 and d["description"] == "Geom. RMS spot dia."


def test_summary_and_yield_when_larger_is_worse():
    s = montecarlo.summarize(montecarlo.parse_dat(dat()), montecarlo.parse_listing(LISTING), threshold=0.0125)
    f1, f2 = s["fields"]
    assert f1["worst"] == 0.014 and f1["best"] == 0.009 and f1["yield"] == 0.75
    assert f2["yield"] == 0.0 and s["yield_all_fields"] == 0.0
    assert s["lowest_yield_field"] == {"zoom": 1, "field": 2, "yield": 0.0}
    assert f1["builds_at_least_this_good"]["50%"] == pytest.approx(0.0115)
    assert f1["codev_change_cumulative"]["97.7%"] == 0.006


def test_summary_when_smaller_is_worse():
    rows = [[0.70, 0.30], [0.60, 0.25], [0.80, 0.35]]
    s = montecarlo.summarize(montecarlo.parse_dat(dat(-1, rows=rows)), {}, threshold=0.65)
    f1 = s["fields"][0]
    assert s["larger_is_worse"] is False and f1["worst"] == 0.6 and f1["yield"] == pytest.approx(2 / 3, abs=1e-4)
    assert f1["builds_at_least_this_good"]["84.1%"] < f1["builds_at_least_this_good"]["50%"]


@pytest.mark.parametrize("kwargs, message", [
    ({"metric": "zernike"}, "metric"),
    ({"trials": 0}, "trials"),
    ({"metric": "mtf"}, "frequency"),
    ({"metric": "encircled_energy", "percent": 120}, "percent"),
])
def test_build_command_validation(kwargs, message):
    args = {"lens": "x.len", "metric": "spot", "trials": 10, "frequency": None, "azimuth": "tan", "percent": None}
    with pytest.raises(ValueError, match=message):
        montecarlo.build_command(**{**args, **kwargs})


def test_build_command():
    assert montecarlo.build_command("C:\\w\\m.len", "mtf", 50, 30, "tan", None) == \
        'in cv_macro:tolmonte "C:\\w\\m.len" tolmtf tolcomp 50 NNNNNNNYN 30 90 64'
    assert montecarlo.build_command("m.len", "encircled_energy", 5, None, "tan", None).endswith("tolenc tolcomp 5 NNNNNNNYN 80")


def _ready(factory, tolerances=53):
    fake = factory.last
    fake.values["(NUM TOL)"] = float(tolerances)
    fake.outputs["FRZ SA"] = "Command End:"
    fake.outputs["THC S2 0"] = "Command End:"
    fake.async_text = LISTING

    def write_dat(text):
        lens = text.split('"')[1]
        Path(lens).with_suffix(".dat").write_text(dat(), encoding="utf-8")
    fake.on_async = write_dat
    return fake


def test_run_against_the_fake(make_engine):
    eng, factory = make_engine()
    eng.start()
    fake = _ready(factory)
    rep = montecarlo.start(eng, 4, "spot", None, "tan", None, None, 0.0125, 5)
    assert rep["ok"], rep
    assert rep["trials"] == 4 and rep["compensators"] == ["THI S7"] and rep["yield_all_fields"] == 0.0
    # Back focus by default; the session goes back to the saved copy at the end.
    assert "THC S2 0" in fake.commands
    saves = [c for c in fake.commands if c.lower().startswith("sav ")]
    assert fake.commands[-1].lower().startswith("res ") and "before-monte-carlo" in fake.commands[-1]
    assert any("before-monte-carlo" in c for c in saves)
    assert montecarlo.result(eng, 0)["ok"] is False  # nothing pending any more


def test_the_result_says_what_the_metric_was_measured_at(make_engine):
    eng, factory = make_engine()
    eng.start()
    fake = _ready(factory)
    rep = montecarlo.start(eng, 4, "mtf", 30.0, "rad", None, None, 0.0125, 5)
    assert rep["frequency"] == 30.0 and rep["azimuth"] == "rad" and "percent" not in rep, rep


def test_everything_is_frozen_not_only_radii_thicknesses_and_glasses(make_engine):
    # CCY, THC and GLC leave aspheric and zoomed variables free, and CODE V rejects GLC SA on mirrors.
    eng, factory = make_engine()
    eng.start()
    fake = _ready(factory)
    assert _start(eng, None)["ok"]
    assert fake.commands.index("FRZ SA") < fake.commands.index("THC S2 0")


def test_refuses_a_lens_without_tolerances(make_engine):
    eng, factory = make_engine()
    eng.start()
    _ready(factory, tolerances=0)
    rep = montecarlo.start(eng, 4, "spot", None, "tan", None, None, None, 5)
    assert rep["ok"] is False and "set_tolerances" in rep["error_detail"]


def test_bad_compensator(make_engine):
    eng, factory = make_engine()
    eng.start()
    _ready(factory)
    rep = montecarlo.start(eng, 4, "spot", None, "tan", None, [{"surface": 3, "parameter": "thickness"}], None, 5)
    assert rep["ok"] is False and "Compensator" in rep["error_detail"]


def _from_first_poll(eng, fake, on_read):
    """Set the fake's on_read once the run is polled, not while it is being started."""
    poll = eng.async_poll

    def armed(ms):
        fake.on_read = on_read
        return poll(ms)
    eng.async_poll = armed


def _start(eng, compensators):
    return montecarlo.start(eng, 4, "spot", None, "tan", None, compensators, None, 5)


def test_a_rejected_compensator_puts_the_lens_back(make_engine):
    eng, factory = make_engine()
    eng.start()
    fake = _ready(factory)
    rep = _start(eng, [{"surface": 2, "parameter": "glass"}])  # the fake rejects GLC S2 0
    assert rep["ok"] is False and "GLC S2 0" in rep["error_detail"] and "put back" in rep["error_detail"] and ".." not in rep["error_detail"]
    assert fake.commands[-1].lower().startswith("res ") and "before-monte-carlo" in fake.commands[-1]
    assert not any("tolmonte" in c for c in fake.commands)
    assert _start(eng, None)["ok"]  # nothing is left pending


def test_a_compensator_error_that_arrives_late_also_puts_the_lens_back(make_engine):
    # CODE V can hand over a command's last event only on the next request.
    eng, factory = make_engine()
    eng.start()
    fake = _ready(factory)
    command, evaluate, held = fake.Command, fake.EvaluateExpression, []

    def late_command(text):
        if text == "THC S2 0":
            held.append("Error: rejected late")
        return command(text)

    def late_evaluate(expression):
        if held:
            fake._events.OnCodeVError(held.pop())
        return evaluate(expression)
    fake.Command, fake.EvaluateExpression = late_command, late_evaluate
    rep = _start(eng, None)
    assert rep["ok"] is False and "rejected late" in rep["error_detail"]
    assert fake.commands[-1].lower().startswith("res ")


def test_a_poll_that_could_not_run_does_not_end_the_wait(make_engine):
    eng, factory = make_engine(async_seconds=0.3)
    eng.start()
    _ready(factory)
    poll, calls = eng.async_poll, []

    def busy_once(ms):
        calls.append(ms)
        return {"ok": False, "not_run": True, "errors": [], "warnings": []} if len(calls) == 1 else poll(ms)
    eng.async_poll = busy_once
    rep = _start(eng, None)
    assert rep["ok"] and rep["trials"] == 4 and len(calls) > 1


def test_a_run_whose_session_died_is_a_failure_and_the_lens_comes_back(make_engine):
    eng, factory = make_engine(async_seconds=30)
    eng.start()
    fake = _ready(factory)
    eng.call_deadline_s, eng._kill_codev = 1.0, lambda cv, pids: cv.killed.set()

    def hang():
        fake.killed.wait(20)
        raise OSError("(-2147023170, 'The remote procedure call failed.', None, None)")
    _from_first_poll(eng, fake, hang)
    rep = montecarlo.start(eng, 4, "spot", None, "tan", None, None, None, 20)
    assert rep["ok"] is False and "session ended" in rep["error_detail"]
    assert len(factory.instances) == 2 and "before-monte-carlo" in factory.last.commands[-1]


def test_a_lens_that_cannot_be_put_back_is_reported_and_its_copy_kept(make_engine):
    eng, factory = make_engine()
    eng.start()
    fake = _ready(factory)
    command = fake.Command

    def failing(text):
        if text.startswith("res "):
            raise OSError("the call failed")
        return command(text)
    fake.Command = failing
    rep = _start(eng, None)
    assert rep["ok"] is False and "could not be put back" in rep["error_detail"]
    assert Path(rep["restore_problem"]["copy"]).is_file() and "put back as it was" not in rep["note"]


def test_a_run_stopped_before_its_first_trial_says_so(make_engine):
    eng, factory = make_engine()
    eng.start()
    fake = _ready(factory)
    header = "\n".join(dat().splitlines()[:4]) + "\n"  # TOLMONTE writes it before the trials

    def write_header(text):
        lens = text.split('"')[1]
        Path(lens).with_suffix(".dat").write_text(header, encoding="utf-8")
    fake.on_async = write_header
    rep = _start(eng, None)
    assert rep["ok"] is False and "first trial" in rep["error_detail"]
    assert "before-monte-carlo" in fake.commands[-1] and "put back" in rep["note"]
    assert not list(montecarlo._folder(eng).iterdir())


def _with_metric(factory):
    fake = _ready(factory)
    fake.values["(POS Z1)"] = 1.0
    fake.metric = {(1, 1): 0.0085748512, (1, 2): 0.046, (1, 3): 0.04}
    return fake


def test_the_sessions_nominal_is_beside_the_refocused_one(make_engine):
    # TOLMONTE refocuses the nominal with AUT, so it is not the session's lens (#30).
    eng, factory = make_engine()
    eng.start()
    fake = _with_metric(factory)
    fake.metric_warning = "Warning: energy at the edge of the grid"
    rep = _start(eng, None)
    assert rep["ok"], rep
    assert [(f["nominal"], f["session_nominal"]) for f in rep["fields"]] == [(0.01, 0.00857485), (0.05, 0.046)]
    # Evaluated with TOLMONTE's own macro, on the lens before anything in it is changed.
    assert fake.commands.index("in cv_macro:tolspot") < fake.commands.index(montecarlo.FREEZE)
    assert "session_nominal" in rep["note"] and "error function" in rep["note"] and "TOR" in rep["note"]
    assert "slightly" not in rep["note"]
    assert not any("edge of the grid" in w for w in rep["warnings"])


def test_a_session_nominal_that_cannot_be_evaluated_does_not_stop_the_run(make_engine):
    eng, factory = make_engine()
    eng.start()
    fake = _with_metric(factory)
    fake.metric_error = 1.0
    rep = _start(eng, None)
    assert rep["ok"], rep
    assert not any("session_nominal" in f for f in rep["fields"]) and "session_nominal_note" in rep
    assert rep["errors"] == []


def test_the_note_does_not_claim_a_refocus_without_compensators(make_engine):
    eng, factory = make_engine()
    eng.start()
    fake = _with_metric(factory)
    fake.async_text = "Warning:  No AUTO variables defined for compensation\n" + LISTING.split("NOMINAL VALUE OF")[1]
    rep = _start(eng, [])
    assert rep["ok"] and rep["compensators"] == []
    assert "refocuses" not in rep["note"] and "matches session_nominal" in rep["note"]


def _uncompensated(make_engine, thc):
    """The report of a run without compensators, on a lens whose last thickness has this code in the listing."""
    eng, factory = make_engine()
    eng.start()
    fake = _with_metric(factory)
    fake.outputs["LIS"] = _lis().replace("PIM", f"{thc:>3}")
    fake.stop = 2
    fake.async_text = "Warning:  No AUTO variables defined for compensation\n" + LISTING.split("NOMINAL VALUE OF")[1]
    rep = _start(eng, [])
    assert rep["ok"] and rep["compensators"] == [], rep
    return rep


def test_an_image_solve_is_not_called_no_compensation(make_engine):
    # The solves are kept, so PIM moves the image to the paraxial focus of every trial.
    note = _uncompensated(make_engine, "PIM")["compensators_note"]
    assert "No compensation" not in note and "as perturbed" not in note
    assert "PIM" in note and "S2 thickness" in note and "refocus" in note


def test_a_solve_that_is_not_the_image_solve_is_named_without_claiming_a_refocus(make_engine):
    note = _uncompensated(make_engine, "HMY")["compensators_note"]
    assert "No compensation" not in note and "HMY" in note and "refocus" not in note


@pytest.mark.parametrize("code", ["100", "PIK"])  # a pickup ties two values together; it compensates nothing
def test_no_solves_and_no_compensators_is_no_compensation(make_engine, code):
    assert _uncompensated(make_engine, code)["compensators_note"].startswith("No compensation")


def test_solves_that_could_not_be_read_are_not_called_absent(make_engine):
    eng, factory = make_engine()
    eng.start()
    fake = _with_metric(factory)  # the fake's own listing has no surface table
    fake.async_text = "Warning:  No AUTO variables defined for compensation\n" + LISTING.split("NOMINAL VALUE OF")[1]
    note = _start(eng, [])["compensators_note"]
    assert "No compensation" not in note and "could not be read" in note


def _compensated(make_engine, thc):
    """The report of a run with a compensator, on a lens whose last thickness has this code in the listing."""
    eng, factory = make_engine()
    eng.start()
    fake = _with_metric(factory)
    fake.outputs["THC S1 0"] = "Command End:"
    if thc:
        fake.outputs["LIS"] = _lis().replace("PIM", f"{thc:>3}")
        fake.stop = 2
    rep = _start(eng, [{"surface": 1, "parameter": "thickness"}])
    assert rep["ok"] and rep["compensators"], rep
    return rep


def test_an_image_solve_beside_compensators_is_named(make_engine):
    # Only a solve on a compensator is replaced; PIM elsewhere still refocuses every trial.
    note = _compensated(make_engine, "PIM")["compensators_note"]
    assert "No compensat" not in note and "besides the compensators" in note
    assert "PIM on S2 thickness" in note and "refocus" in note


def test_another_solve_beside_compensators_is_named_without_claiming_a_refocus(make_engine):
    note = _compensated(make_engine, "HMY")["compensators_note"]
    assert "HMY on S2 thickness" in note and "refocus" not in note


@pytest.mark.parametrize("code", ["100", "PIK"])
def test_compensators_alone_need_no_note(make_engine, code):
    assert "compensators_note" not in _compensated(make_engine, code)


def test_solves_beside_compensators_that_could_not_be_read_are_not_called_absent(make_engine):
    note = _compensated(make_engine, None)["compensators_note"]  # the fake's own listing has no surface table
    assert "No compensat" not in note and "could not be read" in note


def test_the_metric_macro_takes_the_runs_own_settings():
    assert montecarlo.metric_call("mtf", 30, "rad", None) == ("tolmtf", " 30 0 64")
    assert montecarlo.metric_call("strehl", None, "tan", None) == ("tolstrehl", "")
