"""Engine behaviour against the fake: envelopes, stale values, start failures, idle timeout."""

import time

import pytest


def test_command_error_makes_envelope_fail(make_engine):
    eng, _ = make_engine()
    r = eng.command("NOTACOMMAND")
    assert r["ok"] is False
    assert r["errors"] == ["Error: Invalid command"]


def test_warning_is_reported_but_call_succeeds(make_engine):
    eng, _ = make_engine()
    r = eng.command("WARN")
    assert r["ok"] is True
    assert r["warnings"] == ["Warning: something to note"]


def test_bad_expression_withholds_the_stale_value(make_engine):
    eng, _ = make_engine()
    assert eng.evaluate("(THI S2)")["value"] == 48.0
    bad = eng.evaluate("(NOTANITEM)")
    assert bad["ok"] is False
    assert "value" not in bad  # the fake returned 48.0 again; it must not leak out


def test_evaluate_many_marks_only_the_failed_names(make_engine):
    eng, _ = make_engine()
    r = eng.evaluate_many({"efl": "(EFL)", "bad": "(NOPE)", "thi": "(THI S1)"})
    assert r["ok"] is False
    assert r["failed"] == ["bad"]
    assert r["values"]["efl"] == 50.0 and r["values"]["thi"] == 2.0


def test_failed_start_reports_and_stops_the_half_started_session(make_engine):
    eng, factory = make_engine(start_error=RuntimeError("folder not visible"))
    r = eng.start()
    assert r["ok"] is False and "folder not visible" in r["exception"]
    assert not eng.running
    assert factory.last.stopped


def test_licence_failure_is_detected_at_start(make_engine):
    eng, factory = make_engine(licence_error=True)
    r = eng.start()
    assert r["ok"] is False
    assert "not usable" in r["exception"]
    assert any("License error" in e for e in r["errors"])
    assert not eng.running and factory.last.stopped


def test_eva_expecting_drops_only_the_known_warning(make_engine):
    eng, _ = make_engine()

    def fn(ops):
        value, undefined = ops.eva_expecting("(CIR S2)", "Aperture has not been defined")
        return {"value": value, "undefined": undefined}

    r = eng.with_ops(fn)
    assert r["ok"] and r["undefined"] is True and r["warnings"] == []


def _wait(predicate, timeout=10.0):
    end = time.time() + timeout
    while time.time() < end:
        if predicate():
            return True
        time.sleep(0.05)
    return predicate()


def test_idle_timeout_releases_and_restores_with_a_notice(make_engine):
    eng, factory = make_engine(idle_seconds=0.6)
    restored = []
    eng.on_idle_stop = lambda ops: "auto-idle-test"
    eng.on_restart = lambda ops, label: restored.append(label) or {"label": label}

    eng.command("THI S2 5")
    assert _wait(lambda: not eng.running)
    assert factory.instances[0].stopped
    assert eng.idle_status()["will_restore_on_next_call"] == "auto-idle-test"

    r = eng.evaluate("(EFL)")
    assert restored == ["auto-idle-test"]
    assert "Restored" in r["session_notice"]["lens"]
    assert "session_notice" not in eng.evaluate("(EFL)")  # shown once


def test_idle_timeout_keeps_the_seat_if_the_snapshot_fails(make_engine):
    eng, _ = make_engine(idle_seconds=0.4)
    eng.on_idle_stop = lambda ops: None
    eng.command("THI S2 5")
    time.sleep(1.5)
    assert eng.running


def test_idle_timeout_never_interrupts_a_long_command(make_engine):
    eng, _ = make_engine(idle_seconds=0.4, async_seconds=2.0)
    eng.on_idle_stop = lambda ops: "auto-idle-test"
    eng.async_start("aut; go")
    time.sleep(1.2)
    assert eng.running


def test_explicit_stop_is_not_undone(make_engine):
    eng, _ = make_engine(idle_seconds=0.4)
    eng.on_idle_stop = lambda ops: "auto-idle-test"
    eng.on_restart = lambda ops, label: {"label": label}
    eng.command("THI S2 5")
    assert _wait(lambda: not eng.running)
    eng.stop()
    assert "session_notice" not in eng.start()


def test_async_poll_returns_output_when_done(make_engine):
    eng, _ = make_engine(async_seconds=0.3)
    assert eng.async_start("aut; go")["ok"]
    assert eng.async_poll(50)["executing"] is True
    assert _wait(lambda: not eng.async_poll(100).get("executing"))
    assert eng.async_poll(10)["output"] == "finished: aut; go"


def test_soft_step_returns_its_errors_without_failing_the_call(make_engine):
    eng, _ = make_engine()

    def fn(ops):
        value, errors, _ = ops.soft(lambda: ops.eva("(NOTANITEM)"))
        return {"value": value, "soft_errors": errors, "efl": ops.eva("(EFL)")}

    r = eng.with_ops(fn)
    assert r["ok"] is True and r["errors"] == []
    assert r["value"] is None and r["soft_errors"] and r["efl"] == 50.0


def test_surface_table_survives_an_unavailable_semi_diameter(make_engine, monkeypatch):
    from codev_mcp import server

    eng, _ = make_engine()
    monkeypatch.setattr(server, "engine", eng)
    r = server.get_surface_table()  # the fake has no (SD ...) item, like a failed ray trace
    assert r["ok"] is True
    assert [row["radius"] for row in r["surfaces"]][1:3] == [20.0, -20.0]
    assert all(row["semi_diameter"] is None for row in r["surfaces"])
    assert set(r["semi_diameter_unavailable"]) == {"0", "1", "2", "3"}


def test_a_held_back_warning_stays_with_its_own_call(make_engine):
    # CODE V delivers a call's last event only on the next request; the engine
    # makes that request before collecting, so the warning is not one call late.
    eng, _ = make_engine()
    first = eng.command("WARNLATE")
    assert first["warnings"] == ["Warning: first", "Warning: held back"]
    assert eng.evaluate("(EFL)")["warnings"] == []


def test_a_finished_listing_survives_later_calls_and_is_replaced_by_the_next(make_engine):
    # Evaluating clears CommandOutput in CODE V; the engine keeps the finished listing.
    eng, factory = make_engine()
    eng.start()
    factory.last.async_text = "first listing"
    eng.async_start("aut; go")
    assert _wait(lambda: not eng.async_poll(100).get("executing"))
    eng.evaluate("(EFL)")
    assert eng.with_cv(lambda cv: {"text": eng.command_output()})["text"] == "first listing"
    factory.last.async_text = "second listing"
    eng.async_start("aut; go")
    assert _wait(lambda: not eng.async_poll(100).get("executing"))
    assert eng.async_poll(10)["output"] == "second listing"


@pytest.mark.parametrize("tool, args", [("get_surface_table", ()), ("get_system_summary", ()),
                                        ("start_long_command", ("aut; go",))])
def test_a_failed_restore_is_reported_by_tools_that_make_several_calls(make_engine, monkeypatch, tool, args):
    from codev_mcp import server

    eng, _ = make_engine(idle_seconds=0.5)
    eng.on_idle_stop = lambda ops: "auto-idle-test"
    eng.on_restart = lambda ops, label: {"ok": False, "error_detail": "file missing"}
    monkeypatch.setattr(server, "engine", eng)
    eng.start()
    assert _wait(lambda: not eng.running)
    r = getattr(server, tool)(*args)
    assert "Could not restore" in r["session_notice"]["lens"]
    assert "session_notice" not in getattr(server, "evaluate")("(EFL)")  # shown once
