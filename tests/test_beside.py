"""A second CODE V of the server's own, beside the session, and giving up the session's seat for it."""

import json
import threading
import time

import pytest

from codev_mcp import orphans, snapshots


@pytest.fixture
def ledger(monkeypatch, tmp_path):
    monkeypatch.setenv("CODEV_MCP_DATA", str(tmp_path / "data"))
    yield lambda: [p["pid"] for f in orphans.ledger_dir().glob("*.json") for p in json.loads(f.read_text("utf-8"))["codev"]]
    orphans.clear("session")
    orphans.clear("search")


def test_the_ledger_names_every_codev_of_this_server(ledger):
    orphans.record({11: 1})
    orphans.record({22: 2}, "search")
    assert ledger() == [11, 22]
    orphans.clear("search")
    assert ledger() == [11]  # and the session's is still known to the next server
    orphans.clear()
    assert ledger() == []


def test_a_session_beside_has_a_codev_and_a_lens_of_its_own(make_engine, tmp_path):
    engine, factory = make_engine(idle_seconds=60)
    engine.start()
    other = engine.beside("search", str(tmp_path / "s"))
    other.command("THI S1 9")
    assert len(factory.instances) == 2 and other.idle_seconds is None  # never released while it works
    assert engine.evaluate("(THI S1)")["value"] == 2.0 and other.evaluate("(THI S1)")["value"] == 9.0
    other.end()
    assert engine.running and engine.evaluate("(THI S1)")["value"] == 2.0


def test_end_stops_a_codev_that_is_busy_and_never_starts_another(make_engine, tmp_path):
    engine, factory = make_engine()
    engine._kill_codev = lambda cv, pids: cv.killed.set()
    other = engine.beside("search", str(tmp_path / "s"))
    other.start()
    results = []
    busy = threading.Thread(target=lambda: results.append(other.command("HANG")))
    busy.start()
    time.sleep(0.2)
    began = time.monotonic()
    assert other.end()["ended"] is True
    busy.join(5)
    assert time.monotonic() - began < 3 and results and results[0]["ok"] is False
    r = other.evaluate("(EFL)")
    assert r["ok"] is False and "ended" in r["exception"] and len(factory.instances) == 1


def test_release_gives_up_the_seat_and_the_next_call_brings_the_lens_back(make_engine):
    engine, factory = make_engine()
    engine.on_idle_stop = lambda ops: snapshots.save_in(engine, ops, "auto-idle-1", "", True)["label"]
    engine.on_restart = lambda ops, label: snapshots.restore_in(engine, ops, label)
    engine.start()
    factory.last.real_files = True
    engine.command("THI S1 9")
    r = engine.release()
    assert r["ok"] and r["released"] is True and r["snapshot"] == "auto-idle-1" and not engine.running

    def with_files(handler):
        fake = factory(handler)
        fake.real_files = True
        return fake
    engine._com_factory = with_files
    r = engine.evaluate("(THI S1)")
    assert r["value"] == 9.0 and "as asked" in r["session_notice"]["event"]


def test_release_leaves_a_running_command_and_a_lens_that_cannot_be_saved_alone(make_engine):
    engine, factory = make_engine(async_seconds=30)
    engine.on_idle_stop = lambda ops: None
    engine.start()
    r = engine.release()
    assert r["ok"] is False and r["released"] is False and engine.running
    engine.async_start("AUT; GO")
    r = engine.release()
    assert r["ok"] is False and "running" in r["error_detail"] and engine.running
