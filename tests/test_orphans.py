"""The orphan ledger: a dead server's CODE V is ended, a live server's is left alone."""

import json
import os

import pytest

from codev_mcp import doctor, orphans, procs

ME = os.getpid()


@pytest.fixture
def world(monkeypatch, tmp_path):
    """Fake processes: pid -> (creation time, exe). Records what gets ended."""
    monkeypatch.setenv("CODEV_MCP_DATA", str(tmp_path))
    running = {ME: (1, "python.exe")}
    ended = []

    def terminate_tree(pid):
        running.pop(pid, None)
        ended.append(pid)
        return [pid]

    monkeypatch.setattr(procs, "creation_time", lambda pid: running.get(pid, (None,))[0])
    monkeypatch.setattr(procs, "exe_name", lambda pid: running.get(pid, (None, None))[1])
    monkeypatch.setattr(procs, "terminate_tree", terminate_tree)
    return running, ended


def write_entry(server_pid, server_created, codev):
    orphans.ledger_dir().mkdir(parents=True, exist_ok=True)
    entry = {"server": {"pid": server_pid, "created": server_created},
             "codev": [{"pid": pid, "created": created} for pid, created in codev]}
    path = orphans.ledger_dir() / f"{server_pid}.json"
    path.write_text(json.dumps(entry), encoding="utf-8")
    return path


def test_record_and_clear(world):
    running, _ = world
    running[500] = (7, "cvgui.exe")
    orphans.record({500})
    entry = json.loads((orphans.ledger_dir() / f"{ME}.json").read_text(encoding="utf-8"))
    assert entry == {"server": {"pid": ME, "created": 1}, "codev": [{"pid": 500, "created": 7}]}
    assert orphans.find() == []  # this server's own entry is never an orphan
    orphans.clear()
    assert not (orphans.ledger_dir() / f"{ME}.json").exists()


def test_dead_server_codev_is_ended(world):
    running, ended = world
    running[500] = (7, "cvgui.exe")
    path = write_entry(900, 3, [(500, 7)])  # server 900 is not running
    assert [e["running"] for e in orphans.find()] == [[500]]
    assert orphans.reap() == [500]
    assert ended == [500] and not path.exists()


def test_live_server_is_left_alone(world):
    running, ended = world
    running[900] = (3, "python.exe")
    running[500] = (7, "cvgui.exe")
    path = write_entry(900, 3, [(500, 7)])
    assert orphans.find() == [] and orphans.reap() == []
    assert ended == [] and path.exists()


def test_reused_pids_are_not_ended(world):
    running, ended = world
    running[900] = (99, "python.exe")   # pid 900 reused by a new process: the server is gone
    running[500] = (8, "cvgui.exe")     # pid 500 reused by a different CODE V
    running[501] = (7, "notepad.exe")   # pid 501 reused by something else entirely
    path = write_entry(900, 3, [(500, 7), (501, 7)])
    assert orphans.reap() == []
    assert ended == [] and not path.exists()  # the stale entry is still removed


def test_unreadable_entry_is_removed(world):
    orphans.ledger_dir().mkdir(parents=True)
    bad = orphans.ledger_dir() / "123.json"
    bad.write_text("not json", encoding="utf-8")
    assert orphans.reap() == [] and not bad.exists()


def test_doctor_reports_leftovers(world):
    running, _ = world
    assert doctor.check_orphans().status == "PASS"
    running[500] = (7, "cvgui.exe")
    write_entry(900, 3, [(500, 7)])
    check = doctor.check_orphans()
    assert check.status == "WARN" and "500" in check.detail and check.remedy
