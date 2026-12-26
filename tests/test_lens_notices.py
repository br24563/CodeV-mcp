"""What CODE V says about a lens's glasses each time it loads the lens is reported
once per lens, in `lens_notices` and not in `warnings` (#34). Anything else stays
a warning, every time.
"""

import time

import pytest

from codev_mcp import server

OLD = "Warning: Glass OLD1 is no longer available from SCHOTT\r\n               A replacement glass is NEW1"
CHECK = "Warning: Please check on the availability of Glass ABC9 with MAKER"
WARM = ("Warning: MAKER material indices are measured at 21.00 degrees C; one or more\r\n               surface "
        "temperatures differ from the measurement temperature.")
WARM_ONE = "Warning: Material XY_SPECIAL indices are measured at 21.00 degrees C; one or more"
REAL = "Warning: The image is immersed"


@pytest.fixture
def eng(make_engine, monkeypatch):
    engine, factory = make_engine()
    monkeypatch.setattr(server, "engine", engine)
    engine.start()
    engine.fake = factory.last
    engine.fake.values["(OAL)"] = 50.0
    engine.factory = factory
    return engine


def _opened(eng, *warnings):
    eng.fake.lens_warnings = list(warnings)
    r = server.open_lens("cv_lens:x")
    assert r["ok"], r
    return r


def test_opening_a_lens_separates_notices_from_warnings(eng):
    r = _opened(eng, OLD, CHECK, REAL, WARM, WARM_ONE)
    assert r["lens_notices"] == [OLD, CHECK, WARM, WARM_ONE]
    assert r["warnings"] == [REAL]


def test_restoring_the_same_lens_does_not_repeat_them(eng):
    _opened(eng, OLD, WARM, REAL)
    server.save_snapshot("a")
    for _ in range(2):
        r = server.restore_snapshot("a")
        assert r["ok"] and "lens_notices" not in r
        assert r["warnings"] == [REAL]


def test_a_restore_reports_a_notice_not_seen_before(eng):
    _opened(eng, OLD)
    server.save_snapshot("a")
    eng.fake.lens_warnings = [OLD, WARM]
    assert server.restore_snapshot("a")["lens_notices"] == [WARM]


def test_a_restore_of_another_lens_reports_all_of_its_notices(eng):
    _opened(eng, OLD, WARM)
    server.save_snapshot("a")
    eng.fake.title = "Another lens"
    eng.fake.lens_warnings = [OLD]
    assert server.restore_snapshot("a", )["lens_notices"] == [OLD]


def test_opening_a_lens_again_reports_them_again(eng):
    _opened(eng, OLD)
    assert _opened(eng, OLD)["lens_notices"] == [OLD]


def test_run_command_reports_whatever_codev_says(eng):
    _opened(eng, OLD)
    r = server.run_command("res cv_lens:x")
    assert r["lens_notices"] == [OLD] and r["warnings"] == []


def test_a_glass_edit_reports_a_new_notice_and_always_keeps_codevs_words(eng):
    eng.fake.glass_warnings["OLD1"] = OLD
    first, second = server.set_surface(1, glass="OLD1"), server.set_surface(1, glass="OLD1")
    assert first["lens_notices"] == [OLD] and first["warnings"] == []
    assert "lens_notices" not in second and second["warnings"] == []
    assert second["applied"][0]["codev_warnings"] == [OLD]


def test_a_notice_from_an_inner_call_reaches_the_tools_result(eng):
    """insert_surface makes two engine calls; the second one raises the notice."""
    eng.fake.glass_warnings["OLD1"] = OLD
    real = eng.fake.Command

    def command(text):
        if text == "INS S1":
            eng.fake.surfaces.insert(1, {"rdy": 1e18, "thi": 0.0, "gla": "", "cir": None})
            return ""
        return real(text)

    eng.fake.Command = command
    r = server.insert_surface(1, glass="OLD1")
    assert r["ok"] and r["lens_notices"] == [OLD], r


def test_a_long_run_does_not_repeat_them_but_keeps_its_own_warnings(eng):
    _opened(eng, OLD)

    def run(text):
        for w in (OLD, REAL, OLD, WARM):
            eng.fake._events.OnCodeVWarning(w)

    eng.fake.on_async = run
    r = server.start_long_command("TOR; GO", snapshot=False)
    assert r["warnings"] == [REAL] and r["lens_notices"] == [WARM]


def test_notices_during_a_run_do_not_wait_for_it_or_lose_its_listing(eng):
    """The lens's title cannot be asked for while CODE V is executing."""
    _opened(eng, OLD)
    eng.fake.async_seconds = 0.4
    eng.fake.on_async = lambda text: eng.fake._events.OnCodeVWarning(OLD)
    real = eng.fake.EvaluateExpression

    def evaluate(expression):
        assert time.monotonic() >= eng.fake._executing_until, f"{expression} sent during a long command"
        return real(expression)

    eng.fake.EvaluateExpression = evaluate
    assert "lens_notices" not in server.start_long_command("AUT; GO", snapshot=False)
    r = server.poll_long_command(5)
    assert r["output"] == "finished: AUT; GO"


def test_an_idle_release_does_not_repeat_them(make_engine, monkeypatch):
    engine, factory = make_engine(idle_seconds=3600)
    monkeypatch.setattr(server, "engine", engine)
    engine.on_idle_stop = server._snapshot_before_idle_stop
    engine.on_restart = lambda ops, label: server.snapshots.restore_in(engine, ops, label)
    engine.start()
    engine.fake = factory.last
    _opened(engine, OLD)
    made = factory.__call__

    def restarted(handler):
        fake = made(handler)
        fake.lens_warnings = [OLD, REAL]
        return fake

    engine._com_factory = restarted
    engine._last_activity -= 7200
    engine._pool.submit(engine._idle_stop).result()
    assert not engine.running
    r = server.run_command("THI S1 3")
    assert r["ok"] and "session_notice" in r, r
    assert "lens_notices" not in r and r["warnings"] == [REAL]
