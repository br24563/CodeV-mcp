"""A global search in a CODE V of its own: what it finds is kept, whatever ends it, and the session's lens is left alone."""

import json
import time

import pytest

from codev_mcp import search, snapshots
from codev_mcp.engine import CodeVEngine
from fake_search import SearchFactory, solution

SPEC = dict(minutes=2, keep=10, variables=None, constraints=[{"quantity": "EFL", "equals": 50}], thickness_limits=None,
            field_weights=None, error_function="ray", cycles=25, release_solves=False, zoom_weights=None, release_session=False, wait_s=0)
TWO = [solution(82.0, 21.0), solution(40.0, 33.0)]


@pytest.fixture
def lab(tmp_path, monkeypatch):
    """Engines on one work folder, as a server has before and after a restart."""
    monkeypatch.setattr(search, "POLL_S", 0.02)
    engines = []

    def make(**kwargs):
        factory = SearchFactory(**kwargs)
        engine = CodeVEngine(start_dir=str(tmp_path / "work"), idle_seconds=None, com_factory=factory,
                             kill_codev=lambda cv, pids: cv.killed.set())
        engine.on_idle_stop = lambda ops: snapshots.save_in(engine, ops, "auto-idle-1", "", True).get("label")
        engine.on_restart = lambda ops, label: snapshots.restore_in(engine, ops, label)
        engine.start()
        engines.append(engine)
        return engine, factory

    yield make
    for engine in engines:
        search.shutdown(engine)
        engine.shutdown()
        engine.stop()


def run(engine, wait=10, **changes):
    r = search.start(engine, **{**SPEC, **changes})
    assert r["ok"], r
    return search.result(engine, None, False, wait)


def test_the_solutions_are_snapshots_best_first_and_the_session_is_untouched(lab):
    engine, factory = lab(finds=TWO)
    engine.command("THI S1 3")
    before = engine.with_ops(lambda ops: {"fp": snapshots.fingerprint(ops)})["fp"]
    r = run(engine)
    assert r["ok"] and r["state"] == "finished" and r["search"] == "search-1"
    assert [(s["label"], s["solution"], s["error_function"]) for s in r["solutions"]] == [
        ("search-1-01", 2, 40.0), ("search-1-02", 1, 82.0)]
    assert r["start_error_function"] == 207.0 and "time limit" in r["ended_because"]
    assert engine.with_ops(lambda ops: {"fp": snapshots.fingerprint(ops)})["fp"] == before
    user, own = factory.instances
    assert not user.searched and "GS Yes; TIM 2;" in own.searched[0] and own.searched[0].endswith("EFL = 50; GO")
    assert own.stopped  # its seat is free again
    restored = snapshots.restore_snapshot(engine, "search-1-01")
    assert restored["ok"] and engine.evaluate("(RDY S1)")["value"] == 33.0 and engine.evaluate("(THI S1)")["value"] == 3.0


def test_variables_are_set_on_the_searchs_own_lens(lab):
    engine, factory = lab(finds=TWO)
    user = factory.instances[0]
    user.outputs["CCY S1 0"] = "Command End:"  # goes with the lens
    run(engine, variables=[{"surface": 1, "parameter": "radius", "vary": True}])
    assert "CCY S1 0" not in user.commands and "CCY S1 0" in factory.instances[1].commands


def test_near_duplicates_are_listed_and_not_kept(lab):
    engine, _ = lab(finds=[solution(82.0, 21.0), solution(82.1, 21.01), solution(82.1, -21.0), solution(95.0, 21.01)])
    r = run(engine)
    assert [s["solution"] for s in r["solutions"]] == [1, 3, 4]
    assert r["duplicates"] == [{"solution": 2, "error_function": 82.1, "same_as": "search-1-01"}]


def test_only_so_many_are_kept_and_the_others_are_counted(lab):
    engine, _ = lab(finds=[solution(80.0 + i, 20.0 + 3 * i) for i in range(5)])
    r = run(engine, keep=2)
    assert len(r["solutions"]) == 2 and r["solutions_found"] == 5 and r["not_kept"]["count"] == 3
    assert "keep" in r["not_kept"]["reason"]


def test_a_solution_that_misses_a_constraint_comes_last_and_says_so(lab):
    engine, _ = lab(finds=[solution(10.0, 25.0, efl=48.0), solution(82.0, 21.0)])
    r = run(engine)
    assert [s["solution"] for s in r["solutions"]] == [2, 1]
    assert "constraints_unmet" not in r["solutions"][0]
    assert "off by -2" in r["solutions"][1]["constraints_unmet"][0]


def test_progress_while_it_runs(lab):
    engine, _ = lab(finds=TWO, seconds=30)
    search.start(engine, **SPEC)
    r = search.result(engine, None, False, 0.3)
    assert r["ok"] and r["state"] == "searching" and r["executing"] is True
    assert r["solutions_found"] == 2 and r["best_error_function"] == 40.0 and r["start_error_function"] == 207.0
    assert 1.5 < r["minutes_left"] <= 2 and "solutions" not in r
    assert engine.evaluate("(EFL)")["value"] == 50.0  # the session is free meanwhile
    again = search.start(engine, **SPEC)
    assert again["ok"] is False and "search-1" in again["error_detail"]


def test_stopping_early_ends_its_codev_and_keeps_what_was_found(lab):
    engine, factory = lab(finds=TWO, seconds=60)
    search.start(engine, **SPEC)
    r = search.result(engine, None, True, 10)
    assert r["ok"] and r["state"] == "finished" and "asked" in r["ended_because"]
    assert len(r["solutions"]) == 2
    user, own = factory.instances[:2]
    assert own.killed.is_set() and own.stop_requests == 0 and not user.killed.is_set() and engine.running


def test_a_search_outlives_an_idle_release_and_many_polls(lab):
    engine, _ = lab(finds=TWO, seconds=0.6)
    search.start(engine, **SPEC)
    assert engine.release()["released"]
    for _ in range(40):
        assert search.result(engine, None, False, 0)["ok"]
    r = search.result(engine, None, False, 10)
    assert len(r["solutions"]) == 2 and not engine.running  # polling does not take the session's seat back


def test_solutions_survive_a_codev_that_dies(lab):
    engine, factory = lab(finds=TWO, seconds=60, dies=True)
    search.start(engine, **SPEC)
    r = search.result(engine, None, False, 10)
    assert r["ok"] and len(r["solutions"]) == 2 and "stopped unexpectedly" in r["ended_because"]
    assert any("unexpectedly" in w for w in r["warnings"])


def test_solutions_survive_the_server(lab, tmp_path):
    engine, _ = lab(finds=TWO, seconds=60)
    search.start(engine, **SPEC)
    search.shutdown(engine)  # as when the client disconnects
    assert snapshots.list_snapshots(engine)["snapshots"] == []
    record = tmp_path / "work" / "searches" / "search-1" / "search.json"
    kept = json.loads(record.read_text(encoding="utf-8"))
    record.write_text(json.dumps({**kept, "server": {"pid": 999999, "created": 1}}), encoding="utf-8")
    later, _ = lab()
    r = search.result(later, None, False, 10)
    assert r["ok"] and r["state"] == "finished" and len(r["solutions"]) == 2 and "server" in r["ended_because"]
    assert search.result(later, "search-1", False, 0)["solutions"] == r["solutions"]


def test_solutions_wait_on_disk_while_codev_cannot_start(lab):
    engine, factory = lab(finds=TWO, seconds=60, dies=True)
    factory.instances[0].dies = False
    search.start(engine, **SPEC)
    factory.starts_fail = 1
    r = search.result(engine, None, False, 10)
    assert r["ok"] is False and r["state"] == "not_collected" and r["solutions_found"] == 2
    assert "license server" in r["error_detail"] and "again" in r["error_detail"] and "searches" in r["folder"]
    assert "stop_session" in r["error_detail"] and "release_session" not in r["error_detail"]  # which this tool does not take
    r = search.result(engine, None, False, 10)
    assert r["ok"] and len(r["solutions"]) == 2, r


def test_a_codev_that_dies_while_the_solutions_are_opened_loses_none(lab):
    engine, factory = lab(finds=TWO)
    factory.kwargs["dies_opening"] = "s1.len"
    r = run(engine)
    assert r["ok"] is False and r["state"] == "not_collected" and "stopped unexpectedly" in r["error_detail"]
    factory.kwargs["dies_opening"] = None
    r = search.result(engine, None, False, 10)
    assert [s["solution"] for s in r["solutions"]] == [2, 1] and "unreadable" not in r


def test_an_earlier_copy_stands_in_for_a_file_cut_short(lab):
    engine, _ = lab(finds=[solution(82.0, 21.0, broken="last"), solution(40.0, 33.0, broken=True)])
    r = run(engine)
    assert [s["solution"] for s in r["solutions"]] == [1]
    assert r["unreadable"][0]["solution"] == 2 and "Unable to open" in r["unreadable"][0]["reason"]


@pytest.mark.parametrize("changes, message", [
    ({"constraints": [{"quantity": "BFL", "equals": 40}]}, "Invalid constraint BFL"),
    ({"minutes": 0}, "minutes"), ({"minutes": 20000}, "minutes"), ({"keep": 0}, "keep"),
    ({"constraints": [{"quantity": "EFL"}]}, "give equals"),
])
def test_a_search_that_cannot_be_right_is_not_started(lab, tmp_path, changes, message):
    engine, factory = lab(finds=TWO)
    r = search.start(engine, **{**SPEC, **changes})
    assert r["ok"] is False and message in r["error_detail"]
    assert not any(f.searched for f in factory.instances) and not any((tmp_path / "work" / "searches").glob("*"))
    assert all(f.stopped or f.killed.is_set() for f in factory.instances[1:])


def test_nothing_variable(lab):
    engine, factory = lab(finds=TWO)
    from test_parsers import HEADER, _lis_row
    frozen = {"CCY": "100", "THC": "100"}
    lis = "\n".join([HEADER, _lis_row("OBJ:", "INFINITY", "INFINITY", "", frozen), _lis_row("1:", "20.0", "2.0", "X", frozen),
                     _lis_row("> STO:", "-20.0", "48.0", "", frozen), _lis_row("IMG:", "INFINITY", "0.0", "", frozen), ""])
    factory.last.outputs["LIS"] = lis
    r = search.start(engine, **SPEC)
    assert r["ok"] is False and "Nothing is variable" in r["error_detail"]


def test_no_licence_for_global_synthesis_is_said_plainly(lab):
    engine, _ = lab(unlicensed=True)
    r = search.start(engine, **{**SPEC, "wait_s": 10})
    assert r["ok"] is False and "Global Synthesis" in r["error_detail"] and "not licensed" in r["error_detail"]


def test_a_search_without_a_solution(lab):
    engine, _ = lab(finds=[])
    r = run(engine)
    assert r["ok"] is False and "no solution" in r["error_detail"] and r["solutions"] == []


def test_no_second_seat(lab):
    engine, factory = lab(finds=TWO)
    factory.starts_fail = 1
    r = search.start(engine, **SPEC)
    assert r["ok"] is False and "release_session" in r["error_detail"] and "license server" in r["error_detail"]
    assert engine.running


def test_the_sessions_seat_can_be_given_to_the_search(lab):
    engine, factory = lab(finds=TWO)
    engine.command("THI S1 3")
    r = search.start(engine, **{**SPEC, "release_session": True})
    assert r["ok"] and r["session_released"] == "auto-idle-1" and factory.instances[0].stopped
    assert len(search.result(engine, None, False, 10)["solutions"]) == 2
    assert engine.evaluate("(THI S1)")["value"] == 3.0


def test_a_search_that_overruns_is_ended(lab, monkeypatch):
    monkeypatch.setattr(search, "GRACE_S", -1000)
    engine, _ = lab(finds=TWO, seconds=60)
    search.start(engine, **SPEC)
    r = search.result(engine, None, False, 10)
    assert len(r["solutions"]) == 2 and "did not end" in r["ended_because"]


def test_discarding_a_search_removes_its_snapshots_and_files(lab, tmp_path):
    engine, _ = lab(finds=TWO)
    run(engine)
    snapshots.save_snapshot(engine, "mine", None, False)
    r = search.delete_snapshot(engine, "search-1-*")
    assert r["ok"] and r["deleted"] == ["search-1-01", "search-1-02"] and r["search_files_deleted"] is True
    assert not (tmp_path / "work" / "searches" / "search-1").exists()
    assert [s["label"] for s in snapshots.list_snapshots(engine)["snapshots"]] == ["mine"]
    assert run(engine)["search"] == "search-2"  # a label is never used for something else


def test_a_search_keeps_its_files_while_any_of_its_snapshots_is_left(lab, tmp_path):
    engine, _ = lab(finds=TWO)
    run(engine)
    r = search.delete_snapshot(engine, "search-1-01*")
    assert r["deleted"] == ["search-1-01"] and "search_files_deleted" not in r
    assert search.result(engine, None, False, 0)["ok"] and (tmp_path / "work" / "searches" / "search-1").is_dir()


def test_there_is_no_search_yet(lab):
    engine, _ = lab()
    r = search.result(engine, None, False, 0)
    assert r["ok"] is False and "global_search" in r["error_detail"]
    assert search.result(engine, "search-9", False, 0)["ok"] is False


def test_a_constraint_without_a_zoom_position_is_pointed_out(lab):
    assert "position 1 only" in search.zoom_note([{"quantity": "EFL", "qualifiers": ""}], 3)
    assert search.zoom_note([{"quantity": "EFL", "qualifiers": "Z1"}, {"quantity": "EFL", "qualifiers": "Z2"}], 2) is None
    assert search.zoom_note([{"quantity": "EFL", "qualifiers": ""}], 1) is None
