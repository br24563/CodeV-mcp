"""Waiting for and stopping a long run whose CODE V ignores Wait's limit, or a stop.

Seen live with TOLMONTE: Wait(1000) returned only when all trials were done,
and after a stop at some moments CODE V answered nothing until they were.
"""

import threading
import time

import pytest

from codev_mcp import engine as engine_module
from codev_mcp import montecarlo, server
from test_montecarlo import _ready


def _eventually(condition, seconds=5.0):
    end = time.monotonic() + seconds
    while not condition() and time.monotonic() < end:
        time.sleep(0.02)
    return condition()


def test_a_poll_returns_when_its_wait_is_over(make_engine):
    eng, _ = make_engine(async_seconds=3)
    eng.async_start("in cv_macro:tolmonte")
    began = time.monotonic()
    assert eng.async_poll(300)["executing"] is True
    assert time.monotonic() - began < 1


def test_a_poll_returns_soon_after_the_run_ends(make_engine):
    eng, _ = make_engine(async_seconds=0.5)
    eng.async_start("aut; go")
    began = time.monotonic()
    r = eng.async_poll(20_000)
    assert r["executing"] is False and r["output"] == "finished: aut; go" and time.monotonic() - began < 1.5


def test_a_poll_is_not_misled_by_codevs_first_answer(make_engine):
    # After a quiet spell the first read says "still running" though the run is over.
    eng, factory = make_engine()
    eng.async_start("aut; go")
    fake = factory.last
    answers = [True]
    kind = type(fake)
    fake.__class__ = type("Late", (kind,), {"IsExecutingCommand": property(
        lambda self: answers.pop() if answers else False)})
    assert eng.async_poll(0)["executing"] is False


def test_a_monte_carlo_run_longer_than_the_call_deadline_finishes(make_engine):
    eng, factory = make_engine(async_seconds=3)
    eng.start()
    _ready(factory)
    ended = []
    eng.call_deadline_s, eng._kill_codev = 1.5, lambda cv, pids: ended.append(cv)
    rep = montecarlo.start(eng, 4, "spot", None, "tan", None, None, None, 20)
    assert rep["ok"] is True and rep["trials"] == 4 and ended == []


def test_a_stop_gets_through_while_another_call_waits(make_engine):
    eng, _ = make_engine(async_seconds=20)
    eng.async_start("in cv_macro:tolmonte")
    polls = []

    def wait():
        while not polls or polls[-1]["executing"]:
            polls.append(eng.async_poll(300))
    waiting = threading.Thread(target=wait)
    waiting.start()
    assert _eventually(lambda: polls)
    began = time.monotonic()
    r = eng.async_stop()
    assert r["ok"] is True and r["stop_requested"] is True and r["stopped"] is True
    waiting.join(3)
    assert not waiting.is_alive() and time.monotonic() - began < 2


def test_a_run_that_takes_its_time_to_stop_is_left_alone(make_engine, monkeypatch):
    monkeypatch.setattr(engine_module, "STOP_WAIT_S", 0.3)
    eng, factory = make_engine(async_seconds=20)
    eng.async_start("aut; go")
    factory.last.StopCommand = lambda: None
    r = eng.async_stop()
    assert r["ok"] is True and r["stopped"] is False and eng.running


@pytest.fixture
def misses_stop(make_engine, monkeypatch):
    """An engine whose CODE V, asked to stop, runs on and answers nothing meanwhile."""
    monkeypatch.setattr(engine_module, "STOP_WAIT_S", 0.2)
    monkeypatch.setattr(engine_module, "STOP_DEADLINE_S", 0.6)
    eng, factory = make_engine(async_seconds=30)
    eng.start()
    fake = _ready(factory)
    eng._kill_codev = lambda cv, pids: cv.killed.set()
    monkeypatch.setattr(server, "engine", eng)

    def silent():
        fake.killed.wait(20)
        raise OSError("(-2147023170, 'The remote procedure call failed.', None, None)")

    def stop():
        fake.on_read = silent
    fake.StopCommand = stop
    return eng, factory


def test_a_codev_that_misses_the_stop_is_ended_soon_and_the_lens_comes_back(misses_stop):
    eng, factory = misses_stop
    assert montecarlo.start(eng, 4, "spot", None, "tan", None, None, None, 0)["executing"] is True
    began = time.monotonic()
    r = server.stop_long_command()
    assert time.monotonic() - began < 3
    assert r["ok"] is False and r["timed_out"] is True and "get_monte_carlo_result" in r["error_detail"]
    rep = server.get_monte_carlo_result(wait_s=5)
    assert rep["ok"] is False and "session ended" in rep["error_detail"] and "put back" in rep["note"]
    assert len(factory.instances) == 2 and "before-monte-carlo" in factory.last.commands[-1]


def test_a_missed_stop_without_monte_carlo_points_to_the_snapshot(misses_stop):
    eng, _ = misses_stop
    eng.async_start("aut; go")
    r = server.stop_long_command()
    assert r["timed_out"] is True and "restore_snapshot" in r["error_detail"]
    assert "get_monte_carlo_result" not in r["error_detail"]


def test_stopping_with_no_session_does_not_start_one(make_engine):
    eng, factory = make_engine()
    r = eng.async_stop()
    assert r["ok"] is True and r["stop_requested"] is False and factory.instances == []
