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
