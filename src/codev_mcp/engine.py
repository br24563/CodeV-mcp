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
from typing import Any, Callable

from codev_mcp import procs  # noqa: E402
from codev_mcp.paths import LEGACY_START_DIR, default_start_dir  # noqa: E402,F401

DEFAULT_PROGID = "CodeV.Application"
MAX_OUTPUT_CHARS = 20_000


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


DEFAULT_IDLE_MINUTES = 20.0


def _idle_seconds_from_env() -> float | None:
    """CODEV_IDLE_MINUTES (default 20); 0 or less turns the timeout off."""
    raw = os.environ.get("CODEV_IDLE_MINUTES")
    try:
        minutes = float(raw) if raw not in (None, "") else DEFAULT_IDLE_MINUTES
    except ValueError:
        minutes = DEFAULT_IDLE_MINUTES
    return minutes * 60.0 if minutes > 0 else None


class CodeVEngine:
    def __init__(
        self,
        progid: str | None = None,
        start_dir: str | None = None,
        idle_seconds: float | None | str = "env",
        com_factory: Callable[[type], Any] | None = None,
    ) -> None:
        # com_factory replaces win32com in tests: it is called with the event
        # handler class and returns an object that behaves like CodeV.Application.
        self._com_factory = com_factory
        self.progid = progid or os.environ.get("CODEV_PROGID") or DEFAULT_PROGID
        self.start_dir = start_dir or os.environ.get("CODEV_START_DIR") or default_start_dir()
        self._cv: Any = None
        self._events_attached = False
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
        self.last_idle_stop: dict | None = None
        self._watch_stop = threading.Event()
        self._watchdog: threading.Thread | None = None

    # -- worker-thread plumbing -------------------------------------------

    @staticmethod
    def _init_thread() -> None:
        import pythoncom

        pythoncom.CoInitializeEx(pythoncom.COINIT_MULTITHREADED)

    def _run(self, fn: Callable[[], dict]) -> dict:
        """Run ``fn`` on the COM thread and attach the events it produced."""

        def call() -> dict:
            self._log.drain()
            try:
                result = fn()
            except Exception as exc:  # com_error or anything else
                result = {"ok": False, "exception": _describe(exc)}
            events = self._log.drain()
            if events["errors"] or "exception" in result:
                result["ok"] = False
            result.setdefault("ok", True)
            result.update(events)
            if self._notice:
                result["session_notice"] = self._notice
                self._notice = None
            self._last_activity = time.monotonic()
            return result

        return self._pool.submit(call).result()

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
        self._idle_label = label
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
        os.makedirs(self.start_dir, exist_ok=True)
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
        except Exception:
            self._abandon_start(cv, before)
            raise
        self._cv = cv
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
            if self._cv is None:
                return {"stopped": False, "note": "No session was running."}
            try:
                self._cv.StopCodeV()
            finally:
                self._cv = None
            return {"stopped": True}

        return self._run(fn)

    # -- commands and expressions -------------------------------------------

    def command(self, command: str, timeout_s: float | None = None) -> dict:
        def fn() -> dict:
            self._ensure_started()
            if timeout_s:
                self._cv.CommandTimeout = int(timeout_s * 1000)
            output, clipped = _clip(self._cv.Command(command))
            return {"command": command, "output": output, "output_truncated": clipped}

        return self._run(fn)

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
            output, clipped = _clip(self._cv.CommandOutput)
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
