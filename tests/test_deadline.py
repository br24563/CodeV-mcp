"""A CODE V call that never returns does not block the server (#26).

Each call has a deadline. When a background session misses it, the server
ends the CODE V it started (which also frees the licence seat), answers with
an error, and the next call starts a fresh session. The user's own attached
window is never ended. CODE V's own CommandTimeout applies only to the call
that set it.
"""

import time

from codev_mcp.engine import CodeVEngine
from fake_codev import Factory
from test_attach import Locator


def _engine(tmp_path, deadline=1.0):
    killed = []

    def kill(cv, pids):
        killed.append(cv)
        cv.killed.set()

    factory, locator = Factory(), Locator()
    eng = CodeVEngine(start_dir=str(tmp_path / "work"), idle_seconds=None, com_factory=factory,
                      locator_factory=locator, call_deadline_s=deadline, kill_codev=kill)
    return eng, factory, locator, killed


def test_a_hung_call_answers_after_the_deadline(tmp_path):
    eng, factory, _, killed = _engine(tmp_path)
    try:
        t0 = time.monotonic()
        r = eng.command("HANG")
        assert time.monotonic() - t0 < 10
        assert r["ok"] is False and r["timed_out"] is True
        assert "did not answer" in r["error_detail"] and "restore_snapshot" in r["error_detail"]
        assert killed == [factory.instances[0]]
        assert eng.running is False
    finally:
        eng.shutdown()
        eng.stop()


def test_the_next_call_starts_a_new_session(tmp_path):
    eng, factory, _, _ = _engine(tmp_path)
    try:
        eng.command("HANG")
        r = eng.command("WARN")
        assert r["ok"] is True and len(factory.instances) == 2
    finally:
        eng.shutdown()
        eng.stop()


def test_a_long_run_command_timeout_extends_the_deadline(tmp_path):
    eng, _, _, killed = _engine(tmp_path, deadline=1.0)
    try:
        assert eng.command("SLOW", timeout_s=5)["ok"] is True  # 1.5 s, inside 5 s
        assert killed == []
    finally:
        eng.shutdown()
        eng.stop()


def test_command_timeout_applies_only_to_its_own_call(tmp_path):
    eng, factory, _, _ = _engine(tmp_path, deadline=30)
    try:
        eng.command("WARN", timeout_s=5)
        eng.command("WARN")
        assert factory.instances[0].timeouts_seen == [5000, 0]
        assert factory.instances[0].CommandTimeout == 0
    finally:
        eng.shutdown()
        eng.stop()


def test_an_attached_window_is_never_ended(tmp_path):
    eng, _, locator, killed = _engine(tmp_path)
    try:
        eng.attach(0)
        r = eng.command("HANG")
        assert r["ok"] is False and r["timed_out"] is True and "window" in r["error_detail"]
        assert killed == []
        assert eng.mode == "attached"
    finally:
        for w in locator.windows:
            w.killed.set()  # let the stuck call finish so the engine can shut down
        eng.shutdown()
        eng.stop()
