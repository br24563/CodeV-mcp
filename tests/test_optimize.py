"""The optimize tool: command building and validation, and a run against the fake."""

import pytest

from codev_mcp import optimize
from test_parsers import HEADER, _lis, _lis_row


def test_build_command_from_structured_settings():
    cmd, cons = optimize.build_command(
        constraints=[{"quantity": "efl", "equals": 50},
                     {"quantity": "OAL", "qualifiers": "S1..6", "min": 10, "max": 20}],
        thickness_limits={"max_center": 6, "min_edge": 1, "min_air_axial": None},
        field_weights=[2, 1, 1],
        error_function="wavefront",
        cycles=10,
    )
    assert cmd == ("AUT; MXC 10; WFR Yes; MXT 6; MNE 1; WTF F1 2; WTF F2 1; WTF F3 1; "
                   "EFL = 50; OAL S1..6 > 10 < 20; GO")
    assert cons[0]["quantity"] == "EFL" and cons[1]["max"] == 20


@pytest.mark.parametrize("bad, message", [
    ({"constraints": [{"quantity": "EFL; DEL S1", "equals": 1}]}, "keyword"),
    ({"constraints": [{"quantity": "EFL", "qualifiers": "S1; GO", "equals": 1}]}, "qualifiers"),
    ({"constraints": [{"quantity": "EFL", "equals": 1, "max": 2}]}, "either"),
    ({"constraints": [{"quantity": "EFL"}]}, "give equals"),
    ({"thickness_limits": {"max_thing": 1}}, "thickness_limits"),
    ({"cycles": 0}, "cycles"),
    ({"error_function": "mtf"}, "error_function"),
    ({"field_weights": ["heavy"]}, "number"),
])
def test_build_command_rejects_bad_input(bad, message):
    args = {"constraints": None, "thickness_limits": None, "field_weights": None, "error_function": "ray", "cycles": 5}
    args.update(bad)
    with pytest.raises(ValueError, match=message):
        optimize.build_command(**args)


LISTING = """CYCLE NUMBER 0:
 ERR. F.  =      350.70746345
CYCLE NUMBER 1:
 ERR. F.  =      264.11166085       (change =      -86.59580260)
CYCLE NUMBER 2:
 ERR. F.  =       83.20000000       (change =     -180.91166085)
"""


def _ready(make_engine, async_seconds=0.0):
    eng, factory = make_engine(async_seconds=async_seconds)
    eng.start()
    fake = factory.last
    fake.outputs["LIS"] = _lis()  # surface 1 radius is variable
    fake.stop = 2
    fake.async_text = LISTING
    fake.values.update({"(AUT.ERF ALL)": 83.2, "(AUT.ERF ABR)": 80.0, "(AUT.ERF CON)": 3.2, "(OPT ERF)": 1.0})
    return eng, fake


def test_run_reports_the_result(make_engine):
    eng, fake = _ready(make_engine)
    r = optimize.run(eng, 5, variables=None,
                     constraints=[{"quantity": "EFL", "equals": 50}, {"quantity": "OAL", "max": 40}],
                     thickness_limits=None, field_weights=None, error_function="ray", cycles=5,
                     release_solves=False)
    assert r["ok"] and r["executing"] is False
    assert r["command"] == "AUT; MXC 5; EFL = 50; OAL < 40; GO"
    assert r["command"] in fake.commands  # sent to CODE V as the long command
    assert r["error_function"] == {"total": 83.2, "aberration": 80.0, "constraint": 3.2, "valid": True}
    assert r["history"] == {"cycles": 2, "first": 350.70746345, "last": 83.2,
                            "values": [350.70746345, 264.11166085, 83.2]}
    assert r["variables"]["S1 radius"] == {"before": 20.0, "after": 20.0}
    efl, oal = r["constraints"]
    assert efl["value"] == 50.0 and efl["status"] == "met"
    assert oal["status"] == "value not readable as a database item"  # the fake has no OAL item
    assert r["snapshot"].startswith("auto-") and "restore_snapshot" in r["note"]


def test_run_refuses_when_nothing_is_variable(make_engine):
    eng, fake = _ready(make_engine)
    frozen = {"CCY": "100", "THC": "100"}
    fake.outputs["LIS"] = "\n".join([
        HEADER,
        _lis_row("OBJ:", "INFINITY", "INFINITY", "", frozen),
        _lis_row("1:", "20.00000", "2.000000", "TESTBK7_CAT", {**frozen, "GLC": "100"}),
        _lis_row("> STO:", "-20.00000", "48.000000", "", {"CCY": "100", "THC": "PIM"}),
        _lis_row("IMG:", "INFINITY", "0.000000", "", frozen),
        "",
    ])
    r = optimize.run(eng, 5, variables=None, constraints=None, thickness_limits=None, field_weights=None,
                     error_function="ray", cycles=5, release_solves=False)
    assert r["ok"] is False and "Nothing is variable" in r["error_detail"]


def test_long_run_returns_executing_then_result(make_engine):
    eng, fake = _ready(make_engine, async_seconds=2.5)
    r = optimize.run(eng, 0.5, variables=None, constraints=None, thickness_limits=None, field_weights=None,
                     error_function="ray", cycles=5, release_solves=False)
    assert r["executing"] is True and "get_optimization_result" in r["hint"]
    import time
    time.sleep(2.5)
    done = optimize.result(eng)
    assert done["executing"] is False and done["history"]["last"] == 83.2


def test_unmet_constraint_is_flagged(make_engine):
    eng, fake = _ready(make_engine)
    r = optimize.run(eng, 5, variables=None, constraints=[{"quantity": "EFL", "equals": 55}],
                     thickness_limits=None, field_weights=None, error_function="ray", cycles=5,
                     release_solves=False)
    assert r["constraints"][0]["status"].startswith("off by") and "not met" in r["warning"]


def test_history_counts_each_cycle_once():
    # CODE V prints each cycle's block twice.
    doubled = LISTING + LISTING.split("CYCLE NUMBER 1:")[0]
    assert optimize._history(doubled + LISTING) == [350.70746345, 264.11166085, 83.2]


def test_rejected_constraint_is_named_and_the_run_still_reports(make_engine):
    eng, fake = _ready(make_engine)
    r = optimize.run(eng, 5, variables=None,
                     constraints=[{"quantity": "EFL", "equals": 50}, {"quantity": "BFL", "max": 60}],
                     thickness_limits=None, field_weights=None, error_function="ray", cycles=5,
                     release_solves=False)
    assert r["ok"] is False and "Error: Invalid constraint BFL" in r["errors"]
    assert r["history"]["last"] == 83.2  # the run went ahead and was reported
    efl, bfl = r["constraints"]
    assert efl["status"] == "met" and bfl["status"].startswith("rejected by CODE V")
    assert "BFL" in r["warning"]


AUT_TAIL = """
 Active Constraints -   1:    target        value         diff        cost
 EFL                    =   1.00000E+02   9.99974E+01  -2.568E-03  -3.549E-02
    WARNING - Frozen Thickness Violations:
 Mn ET S1        Mn ET S3        Mn CT S4

CYCLE NUMBER 7:

 ERR. F.  =      314.64896567       (change =       -2.01809005)


    Normal AUTO Completion - System improvement less than IMP
Command End:
"""


def test_stop_reason_and_thickness_violations():
    r = optimize._stop_reason(AUT_TAIL, [400.0, 330.0, 316.67, 314.65], 25)
    assert r["stopped_because"] == "Normal AUTO Completion - System improvement less than IMP"
    assert r["thickness_violations"] == ["Mn ET S1", "Mn ET S3", "Mn CT S4"]
    assert r["last_cycle_gain"] == pytest.approx(0.0064, abs=1e-4) and "hint" not in r  # under 1%: no rerun hint


def test_stop_reason_suggests_a_rerun_while_still_gaining():
    r = optimize._stop_reason(AUT_TAIL, [400.0, 330.0, 320.0], 25)
    assert "min_improvement" in r["hint"]


def test_min_improvement():
    cmd, _ = optimize.build_command(None, None, None, "ray", 40, 0.01)
    assert cmd == "AUT; MXC 40; IMP 0.01; GO"
    with pytest.raises(ValueError, match="min_improvement"):
        optimize.build_command(None, None, None, "ray", 40, 1.5)


SPEC = dict(constraints=None, thickness_limits=None, field_weights=None, error_function="ray", cycles=5)


def test_the_snapshot_is_taken_before_the_variables_are_set(make_engine):
    eng, fake = _ready(make_engine)
    fake.outputs["CCY S1 0"] = "Command End:"
    fake.values["(TYP SOL CUY S1)"] = ""  # no solve on it
    r = optimize.run(eng, 5, variables=[{"surface": 1, "parameter": "radius", "vary": True}], release_solves=True, **SPEC)
    assert r["ok"], r
    saved = next(i for i, c in enumerate(fake.commands) if c.startswith("sav ") and r["snapshot"] in c)
    assert saved < fake.commands.index("CCY S1 0")


def test_the_snapshot_is_named_when_the_variables_cannot_be_set(make_engine):
    eng, _ = _ready(make_engine)  # the fake rejects CCY S1 0
    r = optimize.run(eng, 5, variables=[{"surface": 1, "parameter": "radius", "vary": True}], release_solves=False, **SPEC)
    assert r["ok"] is False and "not started" in r["note"] and r["snapshot"].startswith("auto-")


def test_a_run_whose_session_died_is_a_failure(make_engine):
    eng, fake = _ready(make_engine, async_seconds=30)
    eng.call_deadline_s = 1.0

    def kill(cv, pids):
        cv.killed.set()
    eng._kill_codev = kill

    def hang():
        fake.killed.wait(20)
        raise OSError("(-2147023170, 'The remote procedure call failed.', None, None)")
    poll = eng.async_poll

    def hang_when_polled(ms):
        fake.on_read = hang
        return poll(ms)
    eng.async_poll = hang_when_polled
    r = optimize.run(eng, 20, variables=None, release_solves=False, **SPEC)
    assert r["ok"] is False and "did not finish" in r["error_detail"] and "did not answer" in r["error_detail"]
    assert r["snapshot"].startswith("auto-") and r["snapshot"] in r["error_detail"]
    assert "history" not in r


def test_no_result_is_read_from_another_session(make_engine):
    eng, fake = _ready(make_engine)
    assert optimize.run(eng, 5, variables=None, release_solves=False, **SPEC)["ok"]
    assert optimize.result(eng)["ok"]  # still the same session
    eng.stop()
    r = optimize.result(eng)
    assert r["ok"] is False and "has ended" in r["error_detail"] and "history" not in r
    assert eng.running is False  # and CODE V was not started just to say so
    eng.start()
    assert optimize.result(eng)["ok"] is False


def test_a_result_survives_an_idle_release(make_engine):
    eng, fake = _ready(make_engine)
    eng.on_restart = lambda ops, label: {"label": label}
    optimize.run(eng, 5, variables=None, release_solves=False, **SPEC)
    session = eng.session_id
    eng.on_idle_stop, eng.idle_seconds = (lambda ops: "auto-idle-x"), 0.0
    eng._pool.submit(eng._idle_stop).result()
    assert not eng.running and not eng.session_lost(session)
    eng.idle_seconds = None
    eng.start()
    assert not eng.session_lost(session)  # the same lens is back


def test_a_poll_that_could_not_run_does_not_end_the_optimization(make_engine):
    eng, fake = _ready(make_engine, async_seconds=0.3)
    poll, calls = eng.async_poll, []

    def busy_once(ms):
        calls.append(ms)
        return {"ok": False, "not_run": True, "errors": [], "warnings": []} if len(calls) == 1 else poll(ms)
    eng.async_poll = busy_once
    r = optimize.run(eng, 5, variables=None, release_solves=False, **SPEC)
    assert r["ok"] and r["executing"] is False and r["history"]["last"] == 83.2


@pytest.mark.parametrize("bounds, value, met", [
    ({"max": 20.0}, 20.0004, True), ({"max": 20.0}, 20.01, False),
    ({"min": 20.0}, 19.9996, True), ({"min": 20.0}, 19.99, False),
])
def test_a_limit_is_judged_as_closely_as_a_target(make_engine, bounds, value, met):
    # AUT leaves the same small residual on an active limit as on an equality.
    eng, fake = _ready(make_engine)
    fake.values["(OAL)"] = value
    r = optimize.run(eng, 5, variables=None, release_solves=False,
                     **{**SPEC, "constraints": [{"quantity": "OAL", **bounds}]})
    assert (r["constraints"][0]["status"] == "met") is met and ("warning" in r) is not met
