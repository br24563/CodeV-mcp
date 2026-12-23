"""CODE V crashing, hanging while it starts, or released before a long result was read."""

import time

import pytest

from codev_mcp import engine as engine_module
from codev_mcp.engine import CodeVEngine
from fake_codev import Factory, FakeCodeV

GONE = "(-2147023174, 'The RPC server is unavailable.', None, None)"


def _crash(fake):
    def dead(*args):
        raise OSError(GONE)
    fake.EvaluateExpression = fake.Command = dead


@pytest.mark.parametrize("call", [
    lambda e: e.command("WARN"),
    lambda e: e.evaluate_many({"efl": "(EFL)"}),  # catches each expression's exception itself
])
def test_a_crashed_session_is_replaced(make_engine, call):
    eng, factory = make_engine()
    ended = []
    eng._kill_codev = lambda cv, pids: ended.append(cv)
    eng.start()
    session = eng.session_id
    _crash(factory.last)
    r = call(eng)
    assert r["ok"] is False and "stopped unexpectedly" in r["error_detail"] and "restore_snapshot" in r["error_detail"]
    assert ended == [factory.instances[0]] and eng.session_lost(session)
    assert eng.evaluate("(EFL)")["value"] == 50.0 and len(factory.instances) == 2


class HangsOnStart(FakeCodeV):
    def StartCodeV(self):
        self.entered_start = True
        self.killed.wait(20)
        if self.dies:
            raise OSError(GONE)
        super().StartCodeV()
    dies = True


def _hanging_engine(tmp_path, kill):
    made = []

    def factory(handler):
        fake = (HangsOnStart if not made else FakeCodeV)(handler)
        made.append(fake)
        return fake
    return CodeVEngine(start_dir=str(tmp_path / "w"), idle_seconds=None, com_factory=factory, call_deadline_s=0.5,
                       kill_codev=kill), made


def test_a_start_that_hangs_is_ended(tmp_path):
    ended = []

    def kill(cv, pids):
        ended.append(cv)
        cv.killed.set()
    eng, made = _hanging_engine(tmp_path, kill)
    eng._idle_label = "auto-idle-x"
    try:
        r = eng.start()
        assert r["timed_out"] is True and "start" in r["error_detail"]
        assert ended == [made[0]] and made[0].stopped
        assert eng._idle_label == "auto-idle-x"  # the lens still comes back with the next session
    finally:
        eng.stop()


def test_a_start_that_finishes_after_it_was_given_up_on_is_stopped(tmp_path, monkeypatch):
    monkeypatch.setattr(engine_module, "UNWIND_S", 0.2)
    eng, made = _hanging_engine(tmp_path, lambda cv, pids: None)  # ending it does not work
    try:
        assert eng.start()["timed_out"] is True
        assert eng.evaluate("(EFL)")["ok"] is True and len(made) == 2
        current = eng._cv
        made[0].dies = False
        made[0].killed.set()
        for _ in range(100):
            if made[0].stopped:
                break
            time.sleep(0.02)
        assert made[0].stopped and eng._cv is current and not made[1].stopped
    finally:
        eng.stop()


def test_real_processes_are_known_before_the_start_finishes(monkeypatch, tmp_path):
    """The cvgui.exe that COM launched is noted before StartCodeV, which is what can hang."""
    seen = {}
    running = [{1}, {1, 77}]
    monkeypatch.setattr(engine_module.procs, "pids", lambda name: running[0] if len(running) == 1 else running.pop(0))
    monkeypatch.setattr(engine_module.orphans, "reap", lambda: [])
    monkeypatch.setattr(engine_module.orphans, "clear", lambda: None)
    monkeypatch.setattr(engine_module.orphans, "record", lambda pids: seen.setdefault("recorded", set(pids)))
    eng = CodeVEngine(start_dir=str(tmp_path / "w"), idle_seconds=None, kill_codev=lambda cv, pids: None)

    class Starting(FakeCodeV):
        def StartCodeV(self):
            seen["at_start"] = set(eng._codev_pids)
            super().StartCodeV()
    import win32com.client
    monkeypatch.setattr(win32com.client, "DispatchWithEvents", lambda progid, handler: Starting(handler))
    try:
        assert eng.start()["ok"]
        assert seen == {"at_start": {77}, "recorded": {77}}
    finally:
        eng.stop()


def _release(eng):
    eng.idle_seconds = 0.0
    eng._pool.submit(eng._idle_stop).result()
    eng.idle_seconds = None


def _long_run(make_engine, **fake):
    eng, factory = make_engine(**fake)
    eng.on_idle_stop, eng.on_restart = (lambda ops: "auto-idle-x"), (lambda ops, label: {"label": label})
    eng.start()
    factory.last.async_text = "THE RESULT"
    eng.async_start("aut; go")
    return eng, factory


def test_a_long_result_survives_an_idle_release(make_engine):
    eng, factory = _long_run(make_engine)
    factory.last._events.OnCodeVError("Error: something in the run")
    _release(eng)
    assert not eng.running
    r = eng.async_poll(10)
    assert r["executing"] is False and r["output"] == "THE RESULT"
    assert r["ok"] is False and r["errors"] == ["Error: something in the run"]
    again = eng.async_poll(10)
    assert again["output"] == "THE RESULT" and again["errors"] == []
    eng.start()
    assert eng.async_poll(10)["output"] == "THE RESULT"  # also once CODE V is back
    # The next long command's output replaces it.
    factory.last.async_text = "NEXT"
    eng.async_start("aut; go")
    assert eng.async_poll(10)["output"] == "NEXT"


def test_polling_without_a_long_command_says_so(make_engine):
    eng, factory = _long_run(make_engine)
    eng.stop()
    r = eng.async_poll(10)
    assert r["ok"] is False and "executing" not in r and "No long command" in r["error_detail"]
    assert len(factory.instances) == 1  # CODE V is not started just to say so
    eng.start()
    assert eng.async_poll(10)["ok"] is False
