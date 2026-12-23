"""Calls that wait behind another one: they never end a healthy session, and never run late.

All CODE V calls share one thread, so a call made while another runs waits
its turn. Its deadline starts when it starts, not when it was made. One that
cannot start in time, or whose session ended while it waited, is answered with
``not_run`` and is then never sent to CODE V.
"""

import threading
import time

import pytest

from codev_mcp.engine import CodeVEngine
from fake_codev import Factory
from test_attach import Locator


class Gate:
    """Makes the command GATE wait until ``open`` is set, then succeed."""

    def __init__(self, fake):
        self.open, self.entered = threading.Event(), threading.Event()
        command = fake.Command

        def gated(text):
            if text != "GATE":
                return command(text)
            self.entered.set()
            self.open.wait(20)
            return "Command End:"
        fake.Command = gated


class InBackground:
    """Runs a call on another thread, as a second tool call would."""

    def __init__(self, fn):
        self._thread = threading.Thread(target=lambda: setattr(self, "value", fn()), daemon=True)
        self._thread.start()

    def result(self):
        self._thread.join(20)
        return self.value


@pytest.fixture
def make(tmp_path):
    made = []

    def build(deadline=1.0, idle_seconds=None):
        killed, factory, locator = [], Factory(), Locator()

        def kill(cv, pids):
            killed.append(cv)
            cv.killed.set()
        eng = CodeVEngine(start_dir=str(tmp_path / "work"), idle_seconds=idle_seconds, com_factory=factory,
                          locator_factory=locator, call_deadline_s=deadline, kill_codev=kill)
        made.append((eng, factory, locator))
        return eng, factory, locator, killed

    yield build
    for eng, factory, locator in made:
        for fake in factory.instances + locator.windows:
            fake.killed.set()
        eng.shutdown()
        eng.stop()


def test_a_waiting_call_does_not_end_a_healthy_session(make):
    eng, factory, _, killed = make()
    eng.start()
    gate = Gate(factory.last)
    running = InBackground(lambda: eng.command("GATE", timeout_s=20))
    gate.entered.wait(5)
    waiting = eng.command("THI S2 5")
    assert waiting["ok"] is False and waiting["not_run"] is True and "not run" in waiting["error_detail"]
    assert killed == []
    gate.open.set()
    assert running.result()["ok"] is True
    # The call that gave up is never sent, and the lens is still there.
    assert eng.evaluate("(THI S2)")["value"] == 48.0 and len(factory.instances) == 1


def test_the_deadline_starts_when_the_call_does(make):
    eng, factory, _, killed = make(deadline=2.0)
    eng.start()
    gate = Gate(factory.last)
    running = InBackground(lambda: eng.command("GATE"))
    gate.entered.wait(5)
    waiting = InBackground(lambda: eng.command("SLOW"))  # takes 1.5 s, after waiting 1 s
    time.sleep(1.0)
    gate.open.set()
    assert running.result()["ok"] is True and waiting.result()["ok"] is True
    assert killed == []


def test_a_call_waiting_on_a_session_that_is_ended_does_not_run_in_the_next_one(make):
    eng, factory, _, killed = make()
    eng.start()
    hung = InBackground(lambda: eng.command("HANG"))
    time.sleep(0.4)
    waiting = eng.command("THI S2 5")
    assert hung.result()["timed_out"] is True and len(killed) == 1
    assert waiting["not_run"] is True and "ended" in waiting["error_detail"]
    assert len(factory.instances) == 1  # no new, empty session was started to run it in


def test_an_edit_that_gave_up_on_a_busy_window_is_never_applied(make):
    eng, _, locator, _ = make()
    eng.attach(0)
    window = locator.windows[0]
    gate = Gate(window)
    assert eng.command("GATE")["timed_out"] is True
    edit = eng.command("THI S2 7.5")
    assert edit["not_run"] is True and "window" in edit["error_detail"]
    gate.open.set()
    assert eng.evaluate("(THI S2)")["value"] == 48.0  # the window answers again; the edit did not happen


@pytest.mark.parametrize("leave", ["detach", "stop"])
def test_leaving_a_window_that_does_not_answer(make, leave):
    eng, factory, locator, killed = make()
    eng.attach(0)
    window = locator.windows[0]
    gate = Gate(window)
    assert eng.command("GATE")["timed_out"] is True
    t0 = time.monotonic()
    r = getattr(eng, leave)()
    assert r["ok"] is True and r["detached"] is True and time.monotonic() - t0 < 0.5
    assert eng.mode == "background" and killed == []
    # Later calls use a background session, not the stuck window.
    assert eng.command("THI S2 5")["ok"] is True and factory.last.surfaces[2]["thi"] == 5.0
    gate.open.set()
    for _ in range(100):
        if window.stopped:
            break
        time.sleep(0.02)
    assert window.stopped  # the connection is closed once the window answers
    assert window.surfaces[2]["thi"] == 48.0 and eng.running and eng.evaluate("(THI S2)")["value"] == 5.0


def test_an_idle_release_that_hangs_is_ended_too(make):
    eng, factory, _, killed = make(deadline=1.0, idle_seconds=0.5)
    eng.on_idle_stop = lambda ops: ops.cmd("HANG") and "never"
    eng.start()
    for _ in range(100):
        if killed:
            break
        time.sleep(0.05)
    assert killed == [factory.instances[0]]
    r = eng.evaluate("(EFL)")
    assert r["ok"] is True and "list_snapshots" in r["session_notice"]["lens"]
