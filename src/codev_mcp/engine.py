"""Thin, thread-safe wrapper around the CODE V COM object.

All COM calls run on one dedicated worker thread, because the MCP server
dispatches tool calls from a thread pool and a COM proxy should stay on the
thread that created it.

Every public method returns a plain dict "envelope":

    {"ok": bool, ..., "errors": [...], "warnings": [...], "plots": [...]}

``errors`` and ``warnings`` are the messages CODE V raised while the call ran
(collected from the COM events), so a caller can tell a command that ran from
a command that ran cleanly. Nothing here raises for an engine-side failure.
"""

from __future__ import annotations

import gc
import os
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FuturesTimeout
from typing import Any, Callable

from codev_mcp import orphans, procs, settings  # noqa: E402
from codev_mcp.logs import LOGGER, clip  # noqa: E402
from codev_mcp.paths import LEGACY_START_DIR, default_start_dir  # noqa: E402,F401

DEFAULT_PROGID = "CodeV.Application"
MAX_OUTPUT_CHARS = 20_000
# A call that has not answered by then is treated as hung (see _missed_deadline).
# Long runs (optimization, TOR, Monte Carlo) go through async_start/async_poll,
# whose calls each return in seconds, so this is generous for everything else.
DEFAULT_CALL_DEADLINE_S = 300.0
# run_command's own timeout_s plus this, so CODE V's CommandTimeout fires first.
COMMAND_DEADLINE_GRACE_S = 30.0
# After ending a hung CODE V, how long to let the stuck call fail and return.
UNWIND_S = 30.0


class _EventLog:
    """Collects messages delivered through the ICVApplicationEvents interface."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.errors: list[str] = []
        self.warnings: list[str] = []
        self.plots: list[str] = []

    def add(self, kind: str, text: str) -> None:
        with self._lock:
            getattr(self, kind).append(str(text).strip())

    def discard_warnings(self, start: int, needle: str) -> int:
        """Drop warnings at index >= start that contain ``needle``; return how many."""
        with self._lock:
            kept = [w for w in self.warnings[start:] if needle not in w]
            dropped = len(self.warnings) - start - len(kept)
            self.warnings[start:] = kept
        return dropped

    def take_since(self, e0: int, w0: int) -> tuple[list[str], list[str]]:
        """Remove and return the errors and warnings added after these indices."""
        with self._lock:
            errors, warnings = self.errors[e0:], self.warnings[w0:]
            del self.errors[e0:]
            del self.warnings[w0:]
        return errors, warnings

    def drain(self) -> dict[str, list[str]]:
        with self._lock:
            out = {
                "errors": self.errors,
                "warnings": self.warnings,
                "plots": self.plots,
            }
            self.errors, self.warnings, self.plots = [], [], []
        return out


def _make_handler(log: _EventLog) -> type:
    class Handler:
        def OnLicenseError(self, error):  # noqa: N802 (COM event name)
            log.add("errors", f"License error: {error}")

        def OnCodeVError(self, error):  # noqa: N802
            log.add("errors", error)

        def OnCodeVWarning(self, warning):  # noqa: N802
            log.add("warnings", warning)

        def OnPlotReady(self, filename, plotwindow):  # noqa: N802
            log.add("plots", filename)

    return Handler


def _clip(text: Any) -> tuple[str, bool]:
    text = "" if text is None else str(text)
    if len(text) <= MAX_OUTPUT_CHARS:
        return text, False
    return text[:MAX_OUTPUT_CHARS], True


DEFAULT_IDLE_MINUTES = settings.DEFAULT_IDLE_MINUTES


def _idle_seconds_from_env() -> float | None:
    """CODEV_IDLE_MINUTES (default 20); 0 or less turns the timeout off."""
    minutes, _ = settings.idle_minutes()
    return minutes * 60.0 if minutes > 0 else None


class CodeVEngine:
    def __init__(
        self,
        progid: str | None = None,
        start_dir: str | None = None,
        idle_seconds: float | None | str = "env",
        com_factory: Callable[[type], Any] | None = None,
        locator_factory: Callable[[int, type], Any] | None = None,
        call_deadline_s: float = DEFAULT_CALL_DEADLINE_S,
        kill_codev: Callable[[Any, set[int]], None] | None = None,
    ) -> None:
        # com_factory replaces win32com in tests: it is called with the event
        # handler class and returns an object that behaves like CodeV.Application.
        # locator_factory does the same for attaching to an open window: called
        # with the window's PID UI (0 = first window) and the handler class.
        self._com_factory = com_factory
        self._locator_factory = locator_factory
        # kill_codev(cv, pids) ends a hung background CODE V; tests replace it.
        self.call_deadline_s = call_deadline_s
        self._kill_codev = kill_codev or _end_processes
        self._codev_pids: set[int] = set()  # the cvgui.exe processes this session started
        # "background": a hidden session this server starts and stops.
        # "attached": the user's own CODE V window, reached through CVLocator.
        self.mode = "background"
        self.attached_window: dict | None = None
        self._sink: Any = None
        self.progid = progid or settings.env("CODEV_PROGID") or DEFAULT_PROGID
        self.start_dir = start_dir or str(settings.start_dir())
        self._cv: Any = None
        self._events_attached = False
        self._last_output: str | None = None  # see command_output()
        self._log = _EventLog()
        self._pool = ThreadPoolExecutor(
            max_workers=1, thread_name_prefix="codev-com", initializer=self._init_thread
        )
        # Idle timeout: release the licence seat when unused, and bring the
        # lens back on the next call. None disables it.
        self.idle_seconds: float | None = _idle_seconds_from_env() if idle_seconds == "env" else idle_seconds
        self.on_idle_stop: Callable[[Ops], str | None] | None = None  # returns a snapshot label
        self.on_restart: Callable[[Ops, str], dict] | None = None  # restores that label
        self._last_activity = time.monotonic()
        self._idle_label: str | None = None
        self._notice: dict | None = None
        self._orphans_ended: list[int] = []  # CODE V pids a dead server left, ended at start
        self.last_idle_stop: dict | None = None
        self._watch_stop = threading.Event()
        self._watchdog: threading.Thread | None = None

    # -- worker-thread plumbing -------------------------------------------

    @staticmethod
    def _init_thread() -> None:
        import pythoncom

        pythoncom.CoInitializeEx(pythoncom.COINIT_MULTITHREADED)

    def _flush_events(self) -> None:
        """Make CODE V deliver events still queued from the call that just ran.

        CODE V hands over a call's last event only when the next request
        arrives, so without this it would land in the next tool's result. A
        cheap EvaluateExpression is such a request (property reads are not).
        Skipped while a long command runs: it would wait for it.
        """
        cv = self._cv
        if cv is None:
            return
        try:
            if not cv.IsExecutingCommand:
                # The request clears CommandOutput, where a finished long command's
                # listing waits to be read; keep it for command_output(). Empty means
                # an earlier flush (or evaluation) cleared it: keep the copy we have.
                output = str(cv.CommandOutput or "")
                if output:
                    self._last_output = output
                cv.EvaluateExpression("(NUM S)")
        except Exception:  # the session may be gone; the call's own result says so
            pass

    def command_output(self) -> str:
        """CommandOutput as the last command left it (the full listing of a finished
        long command). Call on the COM thread, inside ``with_ops``/``with_cv``.

        Live output wins: it is newer than any copy. Empty live output means a
        flush cleared it, so the copy taken just before is the answer.
        """
        live = str(self._cv.CommandOutput or "") if self._cv is not None else ""
        return live or self._last_output or ""

    def _run(self, fn: Callable[[], dict], deadline: float | None = None) -> dict:
        """Run ``fn`` on the COM thread and attach the events it produced.

        If it has not answered within ``deadline`` seconds (default
        ``call_deadline_s``), see ``_missed_deadline``.
        """

        def call() -> dict:
            self._log.drain()
            try:
                result = fn()
            except Exception as exc:  # com_error or anything else
                result = {"ok": False, "exception": _describe(exc)}
            self._flush_events()
            events = self._log.drain()
            if events["errors"] or "exception" in result:
                result["ok"] = False
            result.setdefault("ok", True)
            result.update(events)
            if self._notice:
                result["session_notice"] = self._notice
                self._notice = None
            if self._orphans_ended:
                # Whichever call started CODE V says so (see orphans.py).
                result["ended_leftover_codev"] = {
                    "pids": self._orphans_ended,
                    "note": "Before starting CODE V, ended CODE V processes that a codev-mcp server "
                            "which had stopped left running, to free their licence seats.",
                }
                self._orphans_ended = []
            if self.mode == "attached" and "exception" in result and _looks_disconnected(result["exception"]):
                # The user closed the window (or CODE V went away): say so plainly.
                self._cv = None
                self._last_output = None
                result["error_detail"] = ("The attached CODE V window has closed or stopped responding. "
                                          "Call attach_to_window again, or detach_from_window to go back to a "
                                          "background session.")
            self._last_activity = time.monotonic()
            return result

        deadline = deadline or self.call_deadline_s
        future = self._pool.submit(call)
        try:
            return future.result(timeout=deadline)
        except FuturesTimeout:
            return self._missed_deadline(future, deadline)

    def _missed_deadline(self, future: Any, deadline: float) -> dict:
        """A call that has not answered. Runs on the caller's thread, not the COM thread.

        A COM call into CODE V cannot be interrupted from Python. For a
        background session, ending the CODE V processes it started makes the
        call fail and frees the licence seat; the next call starts a new
        session. The user's own attached window is never ended.
        """
        seconds = f"{deadline:g}"
        LOGGER.warning("a call did not answer within %s s (%s session)", seconds, self.mode)
        if self.mode == "attached":
            return {"ok": False, "timed_out": True, "error_detail": (
                f"The attached CODE V window did not answer within {seconds} s. codev-mcp does not stop your window: "
                "finish or cancel the command in CODE V. Later calls wait until it answers; detach_from_window ends "
                "the connection.")}
        cv, pids = self._cv, set(self._codev_pids)
        self._cv = None  # the next call starts a new session
        self._last_output = None
        self._codev_pids = set()
        self._idle_label = None
        if self._com_factory is None:
            orphans.clear()
        try:
            self._kill_codev(cv, pids)
        except Exception:
            pass
        try:
            future.result(timeout=UNWIND_S)  # the stuck call fails once CODE V is gone
        except Exception:
            pass
        if not future.done():
            # Still stuck: leave that thread behind and give later calls a new one.
            self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="codev-com",
                                            initializer=self._init_thread)
        self._last_activity = time.monotonic()
        return {"ok": False, "timed_out": True, "session_restarted": True, "error_detail": (
            f"CODE V did not answer within {seconds} s, so codev-mcp ended it to free the server and the licence "
            "seat. The lens in that session is lost and the next call starts a new session: restore your work with "
            "restore_snapshot (list_snapshots shows the saved ones) or open_lens.")}

    # -- idle timeout ------------------------------------------------------

    def _start_watchdog(self) -> None:
        if self.idle_seconds is None or (self._watchdog and self._watchdog.is_alive()):
            return
        self._watchdog = threading.Thread(target=self._watch, name="codev-idle", daemon=True)
        self._watchdog.start()

    def _watch(self) -> None:
        interval = max(0.5, min(30.0, self.idle_seconds / 4))
        while not self._watch_stop.wait(interval):
            if self._cv is not None and time.monotonic() - self._last_activity >= self.idle_seconds:
                try:
                    self._pool.submit(self._idle_stop).result()
                except Exception:
                    pass  # try again on the next tick

    def _idle_stop(self) -> None:
        """Runs on the COM thread, so it cannot overlap a tool call."""
        if self.mode == "attached":
            return  # the seat belongs to the user's window, not to this server
        idle = time.monotonic() - self._last_activity
        if self._cv is None or self.idle_seconds is None or idle < self.idle_seconds:
            return
        try:
            if self._cv.IsExecutingCommand:
                return  # never interrupt an optimization or other long run
        except Exception:
            pass
        self._log.drain()
        label = None
        if self.on_idle_stop is not None:
            try:
                label = self.on_idle_stop(Ops(self._cv, self._log))
            except Exception:
                label = None
            if not label:
                self._log.drain()
                return  # keep the seat rather than lose the lens
        try:
            self._cv.StopCodeV()
        except Exception:
            pass
        finally:
            self._cv = None
            self._last_output = None
            if self._com_factory is None:
                orphans.clear()
        self._idle_label = label
        LOGGER.info("CODE V stopped after %.1f minutes idle; snapshot %s", idle / 60.0, label)
        self.last_idle_stop = {
            "at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "idle_minutes": round(idle / 60.0, 1),
            "snapshot": label,
        }
        self._log.drain()

    def idle_status(self) -> dict:
        out: dict[str, Any] = {
            "idle_timeout_minutes": None if self.idle_seconds is None else round(self.idle_seconds / 60.0, 2),
            "last_idle_stop": self.last_idle_stop,
        }
        if self._cv is not None and self.idle_seconds is not None:
            idle = time.monotonic() - self._last_activity
            out["idle_minutes"] = round(idle / 60.0, 1)
            out["releases_in_minutes"] = round(max(0.0, self.idle_seconds - idle) / 60.0, 1)
        if self._idle_label:
            out["will_restore_on_next_call"] = self._idle_label
        return out

    def shutdown(self) -> None:
        self._watch_stop.set()

    def _ensure_started(self) -> None:
        """Start CODE V if needed. Call only from the COM thread."""
        if self._cv is not None:
            return
        if self.mode == "attached":
            # Never start a hidden session behind the user's back while they
            # expect their window to be driven.
            raise RuntimeError("The attached CODE V window is no longer connected. Call attach_to_window "
                               "again, or detach_from_window to go back to a background session.")
        os.makedirs(self.start_dir, exist_ok=True)
        restored_vars = settings.restore_license_env()
        if restored_vars:
            # Names only: the values name the user's licence server.
            LOGGER.info("licence variables missing from the environment, taken from Windows: %s",
                        ", ".join(restored_vars))
        reaped = orphans.reap() if self._com_factory is None else []
        before = procs.pids("cvgui.exe") if self._com_factory is None else set()
        cv = None
        try:
            if self._com_factory is not None:
                cv = self._com_factory(_make_handler(self._log))
                self._events_attached = True
            else:
                import win32com.client as wc

                try:
                    cv = wc.DispatchWithEvents(self.progid, _make_handler(self._log))
                    self._events_attached = True
                except Exception:
                    # Events need a generated type-library wrapper; fall back without them.
                    cv = wc.Dispatch(self.progid)
                    self._events_attached = False
            # CODE V checks the folder here, before StartCodeV.
            cv.StartingDirectory = self.start_dir
            # Default is 256 KB; a full LIS of a large lens can exceed it.
            cv.MaxTextBufferSize = 4_000_000
            cv.StartCodeV()
            # StartCodeV returns even when the licence checkout failed, leaving a
            # session that silently ignores commands. Probe it before trusting it.
            try:
                cv.EvaluateExpression("(CVV)")
                healthy = not self._log.errors
            except Exception:
                healthy = False
            if not healthy:
                raise RuntimeError(
                    "CODE V started but is not usable (see errors; usually a licence problem)."
                )
        except Exception as exc:
            LOGGER.warning("CODE V failed to start: %s", clip(_describe(exc)))
            self._abandon_start(cv, before)
            raise
        self._cv = cv
        if self._com_factory is None:
            self._codev_pids = procs.pids("cvgui.exe") - before
            orphans.record(self._codev_pids)
        LOGGER.info("CODE V started (%s); processes %s", clip(getattr(cv, "CodeVVersion", "?")),
                    sorted(self._codev_pids) or "not tracked")
        if reaped:
            self._orphans_ended = reaped
            LOGGER.info("ended leftover CODE V processes %s", reaped)
        self._start_watchdog()
        if self._idle_label and self.on_restart is not None:
            label, self._idle_label = self._idle_label, None
            try:
                restored = self.on_restart(Ops(cv, self._log), label)
                ok = restored.get("ok", True) and "label" in restored
            except Exception as exc:
                restored, ok = {"error": _describe(exc)}, False
            self._notice = {
                "event": "CODE V was stopped after "
                f"{self.last_idle_stop['idle_minutes'] if self.last_idle_stop else '?'} minutes idle "
                "to free the licence seat, and started again for this call.",
                "lens": f"Restored from snapshot {label!r}." if ok else
                f"Could not restore snapshot {label!r}; the lens is not the one you had. "
                "Use restore_snapshot or open_lens.",
                "restore": restored,
            }

    def _abandon_start(self, cv: Any, before: set[int]) -> None:
        """Undo a failed start so it leaves no cvgui/codevm running (see procs.py).

        Only cvgui.exe processes that appeared during this start are ended. A
        CODE V started by another program in the same few seconds would also
        match; that window is short and only matters when a start fails.
        """
        if cv is not None:
            for close in (getattr(cv, "StopCodeV", None), getattr(cv, "close", None)):
                try:
                    if close:
                        close()
                except Exception:
                    pass
            del cv
        if self._com_factory is not None:
            return
        gc.collect()
        time.sleep(1.0)
        for pid in procs.pids("cvgui.exe") - before:
            procs.terminate_tree(pid)

    # -- session -----------------------------------------------------------

    @property
    def running(self) -> bool:
        return self._cv is not None

    def start(self) -> dict:
        def fn() -> dict:
            self._ensure_started()
            return {
                "version": str(self._cv.CodeVVersion),
                "progid": self.progid,
                "starting_directory": self.start_dir,
                "events_attached": self._events_attached,
            }

        return self._run(fn)

    def stop(self) -> dict:
        def fn() -> dict:
            self._idle_label = None  # an explicit stop means "do not bring it back"
            if self.mode == "attached":
                return self._detach()
            if self._cv is None:
                return {"stopped": False, "note": "No session was running."}
            try:
                self._cv.StopCodeV()
            finally:
                self._cv = None
                self._last_output = None
                if self._com_factory is None:
                    orphans.clear()
                LOGGER.info("CODE V stopped")
            return {"stopped": True}

        return self._run(fn)

    # -- attaching to the user's CODE V window -------------------------------

    def attach(self, pid: int = 0) -> dict:
        """Connect to an open CODE V window (PID UI; 0 = the first window).

        All tools then act on that window, so the user sees each command run.
        Ending the connection (detach) leaves the window open: in this mode
        StopCodeV only ends the COM connection, as CODE V's interactive-COM
        examples rely on.
        """

        def fn() -> dict:
            if self.mode == "background" and self._cv is not None:
                return {"ok": False, "error_detail": "A background CODE V session is running. Its lens would be "
                        "lost; save_snapshot if needed, then stop_session, then attach."}
            if self.mode == "attached" and self._cv is not None:
                if pid in (0, (self.attached_window or {}).get("pid")):
                    return {"attached": True, "already": True, "window": self.attached_window}
                self._detach()
            cv = None
            try:
                if self._locator_factory is not None:
                    cv = self._locator_factory(int(pid), _make_handler(self._log))
                else:
                    import win32com.client as wc

                    cv = wc.Dispatch("CVLocator.Locator").GETCVAPI(int(pid))
                if cv is None:
                    return {"ok": False, "error_detail": "No CODE V window found" + (f" with PID UI {pid}" if pid else "")
                            + ". Open CODE V, or check the PID UI with 'eva (pid ui)' in its command window."}
                cv.MaxTextBufferSize = 4_000_000
                cv.StartCodeV()
                if self._locator_factory is None:
                    import win32com.client as wc

                    self._sink = wc.WithEvents(cv, _make_handler(self._log))
                self._events_attached = True
                window = {"pid": int(cv.EvaluateExpression("(PID UI)")), "version": str(cv.EvaluateExpression("(CVV)")),
                          "lens": str(cv.EvaluateExpression("(TIT)"))}
            except Exception:
                if cv is not None:
                    try:
                        cv.StopCodeV()  # ends the connection only; the window stays open
                    except Exception:
                        pass
                self._sink = None
                raise
            self._cv = cv
            self.mode = "attached"
            self.attached_window = window
            return {"attached": True, "window": window,
                    "note": "Tools now act on this CODE V window; detach_from_window ends the connection and leaves "
                    "the window open. The idle timeout does not apply while attached."}

        return self._run(fn)

    def _detach(self) -> dict:
        """End the connection to the attached window (COM thread). The window stays open."""
        window = self.attached_window
        try:
            if self._cv is not None:
                self._cv.StopCodeV()
        except Exception:
            pass
        finally:
            self._cv = None
            self._last_output = None
            self._sink = None
            self.mode = "background"
            self.attached_window = None
        return {"detached": True, "window": window, "note": "The CODE V window stays open."}

    def detach(self) -> dict:
        def fn() -> dict:
            if self.mode != "attached":
                return {"detached": False, "note": "Not attached to a CODE V window."}
            return self._detach()

        return self._run(fn)

    # -- commands and expressions -------------------------------------------

    def command(self, command: str, timeout_s: float | None = None) -> dict:
        def fn() -> dict:
            self._ensure_started()
            cv = self._cv
            previous = cv.CommandTimeout
            if timeout_s:
                cv.CommandTimeout = int(timeout_s * 1000)
            LOGGER.info("command %s", clip(command))
            try:
                output, clipped = _clip(cv.Command(command))
            finally:
                if timeout_s:
                    cv.CommandTimeout = previous  # CODE V keeps it for later calls otherwise
            return {"command": command, "output": output, "output_truncated": clipped}

        deadline = max(self.call_deadline_s, timeout_s + COMMAND_DEADLINE_GRACE_S) if timeout_s else None
        return self._run(fn, deadline)

    def evaluate(self, expression: str) -> dict:
        def fn() -> dict:
            self._ensure_started()
            value = _coerce(self._cv.EvaluateExpression(expression))
            if self._log.errors:  # stale value from a failed evaluation
                return {"expression": expression}
            return {"expression": expression, "value": value}

        return self._run(fn)

    def evaluate_many(self, expressions: dict[str, str]) -> dict:
        """Evaluate several named expressions in one round trip to the COM thread."""

        def fn() -> dict:
            self._ensure_started()
            values: dict[str, Any] = {}
            failed: list[str] = []
            for name, expr in expressions.items():
                seen = len(self._log.errors)
                try:
                    value = _coerce(self._cv.EvaluateExpression(expr))
                except Exception as exc:
                    values[name] = {"error": _describe(exc)}
                    failed.append(name)
                    continue
                # A bad database item does not raise: CODE V reports an error
                # event and hands back a stale value. Never pass that value on.
                new_errors = self._log.errors[seen:]
                if new_errors:
                    values[name] = {"error": "; ".join(new_errors), "expression": expr}
                    failed.append(name)
                else:
                    values[name] = value
            result: dict[str, Any] = {"values": values}
            if failed:
                result["ok"] = False
                result["failed"] = failed
            return result

        return self._run(fn)

    def counts(self) -> dict:
        def fn() -> dict:
            self._ensure_started()
            cv = self._cv
            return {
                "surfaces": int(cv.SurfaceCount),
                "fields": int(cv.FieldCount),
                "wavelengths": int(cv.WavelengthCount),
                "zooms": int(cv.ZoomCount),
                "stop_surface": int(cv.StopSurface),
            }

        return self._run(fn)

    def with_ops(self, fn: Callable[["Ops"], dict]) -> dict:
        """Run ``fn(ops)`` on the COM thread; see ``Ops`` for the helpers."""

        def call() -> dict:
            self._ensure_started()
            return fn(Ops(self._cv, self._log))

        return self._run(call)

    def with_cv(self, fn: Callable[[Any], dict]) -> dict:
        """Run ``fn(cv)`` on the COM thread with the live COM object.

        For typed API calls (MTF_1FLD and friends). ``fn`` returns the body of
        the envelope; events raised while it ran are attached as usual.
        """

        def call() -> dict:
            self._ensure_started()
            return fn(self._cv)

        return self._run(call)

    # -- long-running commands ---------------------------------------------

    def async_start(self, command: str) -> dict:
        def fn() -> dict:
            self._ensure_started()
            if self._cv.IsExecutingCommand:
                return {"ok": False, "note": "A command is already executing."}
            LOGGER.info("long command %s", clip(command))
            self._cv.AsyncCommand(command)
            return {"command": command, "started": True}

        return self._run(fn)

    def async_poll(self, wait_ms: int = 1000) -> dict:
        def fn() -> dict:
            self._ensure_started()
            if self._cv.IsExecutingCommand:
                self._cv.Wait(int(wait_ms))
            if self._cv.IsExecutingCommand:
                return {"executing": True}
            output, clipped = _clip(self.command_output())
            return {"executing": False, "output": output, "output_truncated": clipped}

        return self._run(fn)

    def async_stop(self) -> dict:
        def fn() -> dict:
            self._ensure_started()
            self._cv.StopCommand()
            return {"stop_requested": True}

        return self._run(fn)


class CodeVError(Exception):
    """CODE V reported an error while evaluating something."""


class Ops:
    """Helpers for multi-step work on the COM thread.

    Each call reports only the errors and warnings it caused, so a caller can
    attribute a failure to the step that produced it.
    """

    def __init__(self, cv: Any, log: _EventLog) -> None:
        self.cv = cv
        self._log = log

    def cmd(self, text: str) -> dict:
        LOGGER.info("command %s", clip(text))
        e0, w0 = len(self._log.errors), len(self._log.warnings)
        output = str(self.cv.Command(text) or "")
        return {
            "output": output,
            "errors": self._log.errors[e0:],
            "warnings": self._log.warnings[w0:],
        }

    def eva(self, expression: str) -> Any:
        """Evaluate, raising CodeVError instead of returning a stale value."""
        e0 = len(self._log.errors)
        value = _coerce(self.cv.EvaluateExpression(expression))
        new = self._log.errors[e0:]
        if new:
            raise CodeVError(f"{expression}: {'; '.join(new)}")
        return value

    def soft(self, fn: Callable[[], Any]) -> tuple[Any, list[str], list[str]]:
        """Run an optional step; its CODE V errors and warnings are returned, not
        added to the call's envelope. For values that may legitimately be
        unavailable (a semi-diameter that needs a ray trace, a PSF on a system
        it does not support) without failing a result that is otherwise valid.
        Returns (result or None if it raised, errors, warnings).
        """
        e0, w0 = len(self._log.errors), len(self._log.warnings)
        try:
            result = fn()
        except Exception as exc:
            result = None
            self._log.add("errors", _describe(exc))
        errors, warnings = self._log.take_since(e0, w0)
        return result, errors, warnings

    def eva_expecting(self, expression: str, warning: str) -> tuple[Any, bool]:
        """Evaluate a read that may raise one known, harmless warning.

        The warning is removed from the call's envelope (it was caused by our
        own read-back, not by anything the caller asked for). Returns the value
        and whether the warning occurred.
        """
        w0 = len(self._log.warnings)
        value = self.eva(expression)
        return value, self._log.discard_warnings(w0, warning) > 0


def _end_processes(cv: Any, pids: set[int]) -> None:
    """End the CODE V processes a background session started (see procs.py)."""
    for pid in pids:
        procs.terminate_tree(pid)


def _looks_disconnected(text: str) -> bool:
    """COM errors that mean the server process is gone (RPC unavailable, call failed)."""
    return any(code in text for code in ("-2147023174", "-2147023170", "-2147417848", "RPC server is unavailable",
                                         "remote procedure call failed", "object invoked has disconnected"))


def _coerce(value: Any) -> Any:
    """EvaluateExpression returns text; hand back a number when it is one."""
    if isinstance(value, (int, float)):
        return value
    text = str(value).strip()
    try:
        return float(text)
    except ValueError:
        return text


def _describe(exc: Exception) -> str:
    return f"{type(exc).__name__}: {exc}"


if sys.platform != "win32":  # pragma: no cover
    raise ImportError("codev_mcp.engine needs Windows: CODE V's API is COM-only.")
