"""The orphan ledger: a dead server's CODE V is ended, a live server's is left alone."""

import json
import os

import pytest

from codev_mcp import doctor, orphans, procs

ME = os.getpid()
# Fake process ids, offset from this process's own so they can never equal it
# (CI once ran the tests as pid 500, the fake CODE V's old id).
CODEV, CODEV_2, OTHER_SERVER, BAD = ME + 500, ME + 501, ME + 900, ME + 123


@pytest.fixture
def world(monkeypatch, tmp_path):
    """Fake processes: pid -> (creation time, exe). Records what gets ended."""
    monkeypatch.setenv("CODEV_MCP_DATA", str(tmp_path))
    running = {ME: (1, "python.exe")}
    ended = []

    def terminate_tree(pid, created):
        assert running[pid][0] == created
        running.pop(pid, None)
        ended.append(pid)
        return [pid]

    monkeypatch.setattr(procs, "creation_time", lambda pid: running.get(pid, (None,))[0])
    monkeypatch.setattr(procs, "exe_name", lambda pid: running.get(pid, (None, None))[1])
    monkeypatch.setattr(procs, "terminate_tree", terminate_tree)
    return running, ended


def write_entry(server_pid, server_created, codev, **proof):
    orphans.ledger_dir().mkdir(parents=True, exist_ok=True)
    entry = {"server": {"pid": server_pid, "created": server_created},
             "codev": [{"pid": pid, "created": created} for pid, created in codev], **(proof or {"proven": True})}
    path = orphans.ledger_dir() / f"{server_pid}.json"
    path.write_text(json.dumps(entry), encoding="utf-8")
    return path


def test_record_and_clear(world):
    running, _ = world
    running[CODEV] = (7, "cvgui.exe")
    orphans.record({CODEV: 7})
    entry = json.loads((orphans.ledger_dir() / f"{ME}.json").read_text(encoding="utf-8"))
    assert entry == {"server": {"pid": ME, "created": 1}, "codev": [{"pid": CODEV, "created": 7}], "proven": True}
    assert [p.name for p in orphans.ledger_dir().iterdir()] == [f"{ME}.json"]
    assert orphans.find() == []  # this server's own entry is never an orphan
    orphans.clear()
    assert not (orphans.ledger_dir() / f"{ME}.json").exists()


def test_dead_server_codev_is_ended(world):
    running, ended = world
    running[CODEV] = (7, "cvgui.exe")
    path = write_entry(OTHER_SERVER, 3, [(CODEV, 7)])  # the other server is not running
    assert [e["running"] for e in orphans.find()] == [[{"pid": CODEV, "created": 7}]]
    assert orphans.reap() == [CODEV]
    assert ended == [CODEV] and not path.exists()


def test_what_an_earlier_version_only_supposed_was_its_own_is_left_alone(world):
    """Up to 0.5.0, a window the user opened while a server started CODE V was noted as that server's."""
    running, ended = world
    running[CODEV] = (7, "cvgui.exe")
    path = write_entry(OTHER_SERVER, 3, [(CODEV, 7)], proven=False)
    assert orphans.reap() == [] == ended and path.exists()
    check = doctor.check_orphans()
    assert check.status == "WARN" and str(CODEV) in check.detail and "may be your own" in check.detail
    del running[CODEV]
    assert orphans.reap() == [] and not path.exists()


def test_live_server_is_left_alone(world):
    running, ended = world
    running[OTHER_SERVER] = (3, "python.exe")
    running[CODEV] = (7, "cvgui.exe")
    path = write_entry(OTHER_SERVER, 3, [(CODEV, 7)])
    assert orphans.find() == [] and orphans.reap() == []
    assert ended == [] and path.exists()


def test_reused_pids_are_not_ended(world):
    running, ended = world
    running[OTHER_SERVER] = (99, "python.exe")   # its pid reused by a new process: the server is gone
    running[CODEV] = (8, "cvgui.exe")     # its CODE V's pid reused by a different CODE V
    running[CODEV_2] = (7, "notepad.exe")   # a pid reused by something else entirely
    path = write_entry(OTHER_SERVER, 3, [(CODEV, 7), (CODEV_2, 7)])
    assert orphans.reap() == []
    assert ended == [] and not path.exists()  # the stale entry is still removed


def test_unreadable_entry_is_removed(world):
    orphans.ledger_dir().mkdir(parents=True)
    bad = orphans.ledger_dir() / f"{BAD}.json"
    bad.write_text("not json", encoding="utf-8")
    assert orphans.reap() == [] and not bad.exists()


def test_doctor_reports_leftovers(world):
    running, _ = world
    assert doctor.check_orphans().status == "PASS"
    running[CODEV] = (7, "cvgui.exe")
    write_entry(OTHER_SERVER, 3, [(CODEV, 7)])
    check = doctor.check_orphans()
    assert check.status == "WARN" and str(CODEV) in check.detail and check.remedy
