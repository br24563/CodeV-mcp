"""Thin, thread-safe wrapper around the CODE V COM object.

All COM calls run on one dedicated worker thread, because the MCP server
dispatches tool calls from a thread pool and a COM proxy should stay on the
thread that created it.

Every public method returns a plain dict "envelope":

    {"ok": bool, ..., "errors": [...], "warnings": [...], "plots": [...]}

``errors`` and ``warnings`` are the messages CODE V raised while the call ran
(collected from the COM events), so a caller can tell a command that ran from
a command that ran cleanly. What CODE V says about the lens's glasses every
time it loads the lens goes in ``lens_notices`` instead, once per lens.
Nothing here raises for an engine-side failure.
"""

from __future__ import annotations

import gc
import math
import os
import re
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FuturesTimeout
from contextlib import contextmanager
from typing import Any, Callable, Iterator

from codev_mcp import inputs, orphans, ownership, procs, settings  # noqa: E402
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
NOT_ENDED = ("codev-mcp could not tell for certain which CODE V process is the one it started, so it ended none: a "
             "cvgui.exe without a window that stays in Task Manager holds a licence seat until you end it.")
START_GIVEN_UP = "This start took too long and was given up on."
# After asking a long command to stop: how long to watch it end, and when to
# conclude that CODE V missed the request (see async_stop).
STOP_WAIT_S = 5.0
STOP_DEADLINE_S = 20.0
POLL_EVERY_S = 0.1
# After ending a hung CODE V, how long to let the stuck call fail and return.
UNWIND_S = 30.0

# News about the session, put on the result of whichever call finds it first.
NOTICE_KEYS = ("session_notice", "ended_leftover_codev")
_collecting = threading.local()

# What CODE V says about a lens's glasses whenever it loads the lens or a glass
# is entered: discontinued, availability to be checked, or index data for
# another temperature. Reported once per lens, as `lens_notices`. These are the
# only such messages its sample lenses raise; any other stays a warning.
_LENS_NOTICE = re.compile(r"(Warning: )?(Glass .+ is no longer available from |"
                          r"Please check on the availability of Glass |"
                          r"(Material \S+|\S+ material) indices are measured at )")


def _is_lens_notice(warning: str) -> bool:
    return _LENS_NOTICE.match(" ".join(warning.split())) is not None


@contextmanager
def collect_notices() -> Iterator[dict[str, Any]]:
    """Gather the notices of every engine call this thread makes inside the block.

    A tool that makes several calls builds its own result from them; without
    this, a notice carried by one of the inner results would be lost.
    """
    outer = getattr(_collecting, "found", None)
    _collecting.found = found = {}
    try:
        yield found
    finally:
        _collecting.found = outer


def _remember_notices(result: dict) -> None:
    found = getattr(_collecting, "found", None)
    if found is not None:
        for key in NOTICE_KEYS:
            if key in result:
                found.setdefault(key, result[key])
        for text in result.get("lens_notices", []):
            if text not in found.setdefault("lens_notices", []):
                found["lens_notices"].append(text)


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

    def take_lens_notices(self) -> list[str]:
        """Remove and return the warnings that are lens notices."""
        with self._lock:
            notices = [w for w in self.warnings if _is_lens_notice(w)]
            self.warnings[:] = [w for w in self.warnings if not _is_lens_notice(w)]
        return notices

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
        kill_codev: Callable[[Any, dict[int, int]], None] | None = None,
        name: str = "session",
    ) -> None:
        self.name = name  # which of this server's sessions it is, for the ledger (orphans.py)
        self._ended = False  # end() was called: never start CODE V again
        # com_factory replaces win32com in tests: it is called with the event
        # handler class and returns an object that behaves like CodeV.Application.
        # locator_factory does the same for attaching to an open window: called
        # with the window's PID UI (0 = first window) and the handler class.
        self._com_factory = com_factory
        self._locator_factory = locator_factory
        # kill_codev(cv, pids) ends a hung background CODE V; tests replace it.
        self.call_deadline_s = call_deadline_s
        self._kill_codev = kill_codev or _end_processes
        # The cvgui.exe this session started, {pid: creation time}; empty if none can be shown to be ours.
        self._codev_pids: dict[int, int] = {}
        self._starting: dict[str, Any] | None = None  # {"cv": ...} while CODE V is being started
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
        self._long = False  # a long command was started in this session
        # Its output, errors and warnings, once an idle release has ended the
        # CODE V that ran it. Kept until the next long command.
        self._long_result: dict[str, Any] | None = None
        self._log = _EventLog()
        self._pool = self._new_pool()
        self._pool_lock = threading.Lock()  # submitting to the pool, and replacing it
        # Raised when a session is given up on (ended after a hang, or a window
        # left while it was stuck): calls made before that must not touch the next one.
        self._generation = 0
        # Changes when the lens of earlier calls is gone; an idle release that
        # brought the lens back keeps it. See session_lost().
        self.session_id = 0
        self._stuck: Any = None  # the call an attached window has not answered
        self._abandoned: list[Any] = []  # windows left while stuck, to disconnect when they answer
        # Idle timeout: release the licence seat when unused, and bring the
        # lens back on the next call. None disables it.
        self.idle_seconds: float | None = _idle_seconds_from_env() if idle_seconds == "env" else idle_seconds
        self.on_idle_stop: Callable[[Ops], str | None] | None = None  # returns a snapshot label
        self.on_restart: Callable[[Ops, str], dict] | None = None  # restores that label
        self._last_activity = time.monotonic()
        self._idle_label: str | None = None
        self._notice: dict | None = None
        self._orphans_ended: list[int] = []  # CODE V pids a dead server left, ended at start
        self._noticed: dict[str | None, set[str]] = {}  # lens title -> its lens notices reported so far
        self._title: str | None = None  # of the lens, when last asked for
        self._restart_notices: list[str] = []  # new ones, from bringing the lens back after an idle release
        self.last_idle_stop: dict | None = None
        self._watch_stop = threading.Event()
        self._watchdog: threading.Thread | None = None

    # -- worker-thread plumbing -------------------------------------------

    def _new_pool(self) -> ThreadPoolExecutor:
        return ThreadPoolExecutor(max_workers=1, thread_name_prefix="codev-com", initializer=self._init_thread)

    def _replace_pool(self) -> None:
        """Leave a stuck thread behind, drop the calls waiting for it, and give later calls a new one."""
        with self._pool_lock:
            old, self._pool = self._pool, self._new_pool()
        old.shutdown(wait=False, cancel_futures=True)

    @staticmethod
    def _init_thread() -> None:
        import pythoncom

        pythoncom.CoInitializeEx(pythoncom.COINIT_MULTITHREADED)

    def _flush_events(self) -> bool:
        """Make CODE V deliver events still queued from the call that just ran.

        CODE V hands over a call's last event only when the next request
        arrives, so without this it would land in the next tool's result. A
        cheap EvaluateExpression is such a request (property reads are not).
        Skipped while a long command runs: it would wait for it.

        Returns False when CODE V turns out to be gone (it crashed or was closed).
        """
        try:
            self._ask("(NUM S)")
        except Exception as exc:
            return not _looks_disconnected(_describe(exc))
        return True

    def _ask(self, expression: str) -> Any:
        """Evaluate something between commands; None while a long command runs, as it would wait for it."""
        cv = self._cv
        if cv is None or cv.IsExecutingCommand:
            return None
        # The request clears CommandOutput, where a finished long command's
        # listing waits to be read; keep it for command_output(). Empty means
        # an earlier flush (or evaluation) cleared it: keep the copy we have.
        output = str(cv.CommandOutput or "")
        if output:
            self._last_output = output
        return cv.EvaluateExpression(expression)

    def _new_lens_notices(self, notices: list[str], report_all: bool = False) -> list[str]:
        """Those not reported for this lens yet, each once (COM thread). ``report_all``: known ones too.

        Lenses are told apart by title. Two with the same title share what was
        reported, but opening a lens reports all of its notices anyway.
        """
        if not notices:
            return []
        try:
            title = self._ask("(TIT)")
            if title is not None:
                self._title = str(title)
        except Exception:
            pass
        known = self._noticed.setdefault(self._title, set())
        new = [n for n in dict.fromkeys(notices) if report_all or n not in known]
        known.update(notices)
        return new

    def command_output(self) -> str:
        """CommandOutput as the last command left it (the full listing of a finished
        long command). Call on the COM thread, inside ``with_ops``/``with_cv``.

        Live output wins: it is newer than any copy. Empty live output means a
        flush cleared it, so the copy taken just before is the answer. After an
        idle release, the output saved then is.
        """
        if self._long_result is not None:
            return self._long_result["output"]
        live = str(self._cv.CommandOutput or "") if self._cv is not None else ""
        return live or self._last_output or ""

    def _run(self, fn: Callable[[], dict], deadline: float | None = None, all_notices: bool = False) -> dict:
        """Run ``fn`` on the COM thread and attach the events it produced.

        ``all_notices`` reports the lens notices it raised even if this lens's
        were reported before.

        If it has not answered within ``deadline`` seconds of starting (default
        ``call_deadline_s``), see ``_missed_deadline``; if it cannot start, see
        ``_in_turn``.
        """

        def call(generation: int) -> dict:
            self._log.drain()
            cv = self._cv
            try:
                result = fn()
            except Exception as exc:  # com_error or anything else
                result = {"ok": False, "exception": _describe(exc)}
            if self._generation != generation:
                # Given up on while it ran: the caller has its answer, and the
                # engine's state now belongs to another session.
                self._disconnect_abandoned(cv)
                return result
            alive = self._flush_events()
            notices = self._new_lens_notices(self._log.take_lens_notices(), all_notices)
            notices = list(dict.fromkeys(self._restart_notices + notices))
            self._restart_notices = []
            events = self._log.drain()
            if events["errors"] or "exception" in result:
                result["ok"] = False
            result.setdefault("ok", True)
            result.update(events)
            if notices:
                result["lens_notices"] = notices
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
            if self.mode == "background" and not alive:
                self._end_session()
                LOGGER.warning("CODE V is gone; the next call starts a new session")
                result["ok"] = False
                result["session_restarted"] = True
                result["error_detail"] = (
                    "CODE V stopped unexpectedly (it crashed or was closed). The lens in that session is lost and the "
                    "next call starts a new session: restore your work with restore_snapshot (list_snapshots shows "
                    "the saved ones) or open_lens.")
            elif self.mode == "attached" and (
                    not alive or "exception" in result and _looks_disconnected(result["exception"])):
                # The user closed the window (or CODE V went away): say so plainly.
                self._cv = None
                self._forget_output()
                result["ok"] = False
                result["error_detail"] = ("The attached CODE V window has closed or stopped responding. "
                                          "Call attach_to_window again, or detach_from_window to go back to a "
                                          "background session.")
            self._last_activity = time.monotonic()
            return result

        result = self._in_turn(call, deadline or self.call_deadline_s)
        _remember_notices(result)
        return result

    def _in_turn(self, call: Callable[[int], dict], deadline: float) -> dict:
        """Run ``call(generation)`` on the COM thread once the calls before it are done.

        The deadline counts from when the call starts: time spent waiting
        behind a healthy long call says nothing about CODE V. A call that
        cannot start within ``call_deadline_s``, or whose session is given up
        on while it waits, is dropped for good. Its caller is told it did not
        happen, so it must not happen later.
        """
        begun = threading.Event()

        def task() -> dict:
            begun.set()
            if self._generation != generation:
                return self._not_run(session_ended=True)
            return call(generation)

        with self._pool_lock:
            generation = self._generation
            future = self._pool.submit(task)
        future.add_done_callback(lambda _: begun.set())  # also when it is cancelled with its pool
        begun.wait(self.call_deadline_s)
        if future.cancel():  # false once it has started
            return self._not_run(session_ended=self._generation != generation)
        try:
            return future.result(timeout=deadline)
        except FuturesTimeout:
            return self._missed_deadline(future, deadline)

    def _not_run(self, session_ended: bool) -> dict:
        if session_ended:
            why = ("The CODE V session ended while this call waited behind another one, so it was not run. Check the "
                   "lens (get_system_summary) before repeating it.")
        elif self.mode == "attached":
            why = ("The attached CODE V window is still busy with an earlier command, so this call was not run and "
                   "will not be. Finish or cancel that command in CODE V and call again, or use detach_from_window "
                   "to end the connection.")
        else:
            why = (f"CODE V was still busy with an earlier call after {self.call_deadline_s:g} s, so this call was not "
                   "run and will not be. The session is intact: call again when the earlier call has finished.")
        return {"ok": False, "not_run": True, "error_detail": why}

    def session_lost(self, session_id: int) -> bool:
        """Whether the lens the engine held when ``session_id`` was read is gone.

        An idle release is not a loss: its snapshot is restored by the next call.
        """
        return session_id != self.session_id or (self._cv is None and not self._idle_label)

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
            self._stuck = future
            return {"ok": False, "timed_out": True, "error_detail": (
                f"The attached CODE V window did not answer within {seconds} s. codev-mcp does not stop your window, so "
                "this command may still finish there: finish or cancel it in CODE V. Until the window answers, other "
                "calls are not run; detach_from_window ends the connection.")}
        starting = self._starting is not None
        left = {} if self._end_session() else {"codev_left_running": NOT_ENDED}
        try:
            future.result(timeout=UNWIND_S)  # the stuck call fails once CODE V is gone
        except Exception:
            pass
        if not future.done():
            self._replace_pool()
        self._last_activity = time.monotonic()
        if starting:
            lens = (f" The lens is still saved in snapshot {self._idle_label!r} and comes back with the next start."
                    if self._idle_label else "")
            return {"ok": False, "timed_out": True, **left, "error_detail": (
                f"CODE V did not finish starting within {seconds} s, so codev-mcp {gave_up(left)}. The next call tries "
                f"to start it again; if that fails too, check the licence server and call diagnose.{lens}")}
        return {"ok": False, "timed_out": True, "session_restarted": True, **left, "error_detail": (
            f"CODE V did not answer within {seconds} s, so codev-mcp {gave_up(left)} to free the server and the licence "
            "seat. The lens in that session is lost and the next call starts a new session: restore your work with "
            "restore_snapshot (list_snapshots shows the saved ones) or open_lens.")}

    def _end_session(self) -> bool:
        """Give up on the background session, or on one still starting, and end its CODE V.

        False if no process can be shown to be its CODE V, so none is ended.
        """
        self._generation += 1  # calls waiting for this session must not run in the next one
        cv, pids = self._cv, dict(self._codev_pids)
        if self._starting is not None:
            cv = self._starting["cv"]  # the idle snapshot is not restored yet: keep its label
        else:
            self._idle_label = None
        self._cv = self._starting = None  # the next call starts a new session
        self._notice = None
        self._forget_output()
        self._codev_pids = {}
        if self._com_factory is None:
            orphans.clear(self.name)
        try:
            self._kill_codev(cv, pids)
        except Exception:
            pass
        return bool(pids) or self._com_factory is not None

    def _forget_output(self) -> None:
        self._last_output = None
        self._long, self._long_result = False, None

    def beside(self, name: str, start_dir: str) -> "CodeVEngine":
        """Another session of this server, with a CODE V and a licence seat of its own, that is never released when idle.

        For long work that must neither block the user's session nor touch its lens. Finish with ``stop`` or ``end``.
        """
        return CodeVEngine(self.progid, start_dir, None, self._com_factory, None, self.call_deadline_s, self._kill_codev, name)

    def end(self) -> dict:
        """End this session for good, at once, even in the middle of a command. Can be called from any thread.

        CODE V does not answer while some long commands run (Global Synthesis), not even to stop them.
        """
        self._ended = True
        if self._cv is None and self._starting is None:
            return {"ok": True, "ended": False}
        known = self._end_session()
        self._replace_pool()  # the call it was busy with fails by itself
        return {"ok": True, "ended": True, **({} if known else {"codev_left_running": NOT_ENDED})}

    def release(self) -> dict:
        """Free this session's licence seat now, as after idle time: the next call brings the lens back."""

        def fn() -> dict:
            if self.mode == "attached":
                return {"ok": False, "released": False, "error_detail": "The attached CODE V window holds its own licence "
                        "seat, which codev-mcp cannot release."}
            if self._cv is None:
                return {"released": True, "snapshot": self._idle_label}
            if self._cv.IsExecutingCommand:
                return {"ok": False, "released": False, "error_detail": "A long command is running in the session, so its "
                        "licence seat was not released."}
            self._idle_stop(asked=True)
            if self._cv is not None:
                return {"ok": False, "released": False, "error_detail": "The session's lens could not be saved, so its "
                        "licence seat was not released."}
            return {"released": True, "snapshot": self._idle_label}

        return self._run(fn)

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
                    r = self._in_turn(lambda _: self._idle_stop() or {}, self.call_deadline_s)
                except Exception:
                    continue  # try again on the next tick
                if r.get("timed_out") and not self._idle_label:
                    self._notice = {
                        "event": "CODE V did not answer while being released after idle time, so codev-mcp "
                                 f"{gave_up(r)}.",
                        "lens": "The lens in that session is lost: list_snapshots shows the saved ones for "
                                "restore_snapshot, or use open_lens.",
                    }

    def _idle_stop(self, asked: bool = False) -> None:
        """Runs on the COM thread, so it cannot overlap a tool call. ``asked``: release now, however short the idle time."""
        if self.mode == "attached":
            return  # the seat belongs to the user's window, not to this server
        idle = time.monotonic() - self._last_activity
        if self._cv is None or not asked and (self.idle_seconds is None or idle < self.idle_seconds):
            return
        try:
            if self._cv.IsExecutingCommand:
                return  # never interrupt an optimization or other long run
        except Exception:
            pass
        self._keep_long_result()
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
            self._codev_pids = {}
            if self._com_factory is None:
                orphans.clear(self.name)
        self._idle_label = label
        LOGGER.info("CODE V stopped after %.1f minutes idle; snapshot %s", idle / 60.0, label)
        self.last_idle_stop = {
            "at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "idle_minutes": round(idle / 60.0, 1),
            "snapshot": label,
            **({"asked": True} if asked else {}),
        }
        self._log.drain()

    def _keep_long_result(self) -> None:
        """Save a finished long command's result before CODE V is stopped, if nobody has collected it yet."""
        self._flush_events()
        events = self._log.drain()
        if self._long and self._long_result is None:
            self._long_result = {"output": self.command_output(), "errors": events["errors"],
                                 "warnings": events["warnings"]}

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
        if self._ended:
            raise RuntimeError("This CODE V session has been ended.")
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
        before = ownership.running() if self._com_factory is None else {}
        cv = None
        pids: dict[int, int] = {}
        generation = self._generation
        self._starting = starting = {"cv": None}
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
            # COM has launched the process by now. Note it before StartCodeV, which
            # can hang: a call that gives up on the start must be able to end it, and
            # so must the next server if this one dies meanwhile.
            if self._com_factory is None:
                pids = ownership.of_connection(cv, before)
            if self._generation != generation:
                raise RuntimeError(START_GIVEN_UP)
            starting["cv"] = cv
            self._codev_pids = pids
            if pids:
                orphans.record(pids, self.name)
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
            if self._com_factory is None:
                noted, pids = pids, ownership.of_session(cv, before, pids)
            if self._generation != generation:
                raise RuntimeError(START_GIVEN_UP)
            if self._com_factory is None and pids != noted:
                self._codev_pids = pids
                orphans.record(pids, self.name)
        except Exception as exc:
            LOGGER.warning("CODE V failed to start: %s", clip(_describe(exc)))
            self._abandon_start(cv, pids)
            if self._generation == generation:  # else these belong to a later start
                self._starting = None
                self._codev_pids = {}
                if self._com_factory is None:
                    orphans.clear(self.name)
            raise
        self._cv, self._starting = cv, None
        LOGGER.info("CODE V started (%s); processes %s", clip(getattr(cv, "CodeVVersion", "?")),
                    sorted(self._codev_pids) or "not tracked")
        if reaped:
            self._orphans_ended = reaped
            LOGGER.info("ended leftover CODE V processes %s", reaped)
        self._start_watchdog()
        same_lens = False
        if self._idle_label and self.on_restart is not None:
            label, self._idle_label = self._idle_label, None
            try:
                restored = self.on_restart(Ops(cv, self._log), label)
                ok = restored.get("ok", True) and "label" in restored
            except Exception as exc:
                restored, ok = {"error": _describe(exc)}, False
            same_lens = ok
            # Not raised by the call that is starting CODE V, even one that reports all of its own.
            self._restart_notices = self._new_lens_notices(self._log.take_lens_notices())
            self._notice = {
                "event": "CODE V was stopped "
                + ("as asked" if (self.last_idle_stop or {}).get("asked") else
                   f"after {self.last_idle_stop['idle_minutes'] if self.last_idle_stop else '?'} minutes idle")
                + " to free the licence seat, and started again for this call.",
                "lens": f"Restored from snapshot {label!r}." if ok else
                f"Could not restore snapshot {label!r}; the lens is not the one you had. "
                "Use restore_snapshot or open_lens.",
                "restore": restored,
            }
        if not same_lens:
            self.session_id += 1

    def _abandon_start(self, cv: Any, pids: dict[int, int]) -> None:
        """Undo a failed start so it leaves no cvgui/codevm running (see procs.py).

        ``pids`` is the cvgui.exe this start launched, if it can be shown to be
        (ownership.py). Any other is left alone.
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
        _end_processes(None, pids)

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
                self._forget_output()
                return {"stopped": False, "note": "No session was running."}
            try:
                self._cv.StopCodeV()
            finally:
                self._cv = None
                self._codev_pids = {}
                self._forget_output()
                if self._com_factory is None:
                    orphans.clear(self.name)
                LOGGER.info("CODE V stopped")
            return {"stopped": True}

        r = self._leave_or_run(fn)
        if r.get("detached"):
            self._idle_label = None
        return r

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
            self._forget_output()
            self.mode = "attached"
            self.attached_window = window
            self.session_id += 1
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
            self._forget_output()
            self._sink = None
            self.mode = "background"
            self.attached_window = None
        return {"detached": True, "window": window, "note": "The CODE V window stays open."}

    def detach(self) -> dict:
        def fn() -> dict:
            if self.mode != "attached":
                return {"detached": False, "note": "Not attached to a CODE V window."}
            return self._detach()

        return self._leave_or_run(fn)

    def _leave_or_run(self, fn: Callable[[], dict]) -> dict:
        """Run ``fn``, which ends the connection, unless the window is stuck: then just leave it."""
        left = self._leave_stuck_window()
        if left is None:
            r = self._run(fn)
            left = self._leave_stuck_window() if r.get("not_run") else None
        return left or r

    def _leave_stuck_window(self) -> dict | None:
        """Give up on an attached window that has not answered a call; None if there is none.

        Runs on the caller's thread: the COM thread is the one that is stuck. It
        disconnects from the window when the window answers (_disconnect_abandoned).
        """
        if self.mode != "attached" or self._stuck is None or self._stuck.done():
            return None
        window = self.attached_window
        self._generation += 1
        self._abandoned.append(self._cv)
        self._stuck = self._cv = self._sink = self.attached_window = None
        self._forget_output()
        self.mode = "background"
        self._replace_pool()
        self._last_activity = time.monotonic()
        LOGGER.info("left an attached window that did not answer")
        return {"ok": True, "detached": True, "window": window, "errors": [], "warnings": [],
                "note": "The CODE V window stays open. It had not answered an earlier command, which may still finish "
                        "there."}

    def _disconnect_abandoned(self, cv: Any) -> None:
        """End the connection to a window that was left while stuck and has now answered (its COM thread)."""
        if any(cv is left for left in self._abandoned):
            self._abandoned = [left for left in self._abandoned if left is not cv]
            try:
                cv.StopCodeV()
            except Exception:
                pass

    # -- commands and expressions -------------------------------------------

    def command(self, command: str, timeout_s: float | None = None) -> dict:
        line, problem = inputs.one_line(command)
        if problem:
            return {"ok": False, "command": command, "error_detail": problem}
        command = line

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
        # The command may load a lens, so report every lens notice it raises.
        return self._run(fn, deadline, all_notices=True)

    def evaluate(self, expression: str) -> dict:
        def fn() -> dict:
            self._ensure_started()
            value = _coerce(self._cv.EvaluateExpression(expression), expression)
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
                    value = _coerce(self._cv.EvaluateExpression(expr), expr)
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

    def with_ops(self, fn: Callable[["Ops"], dict], deadline: float | None = None) -> dict:
        """Run ``fn(ops)`` on the COM thread; see ``Ops`` for the helpers.

        ``deadline`` replaces ``call_deadline_s`` for work that can rightly take longer.
        """

        def call() -> dict:
            self._ensure_started()
            return fn(Ops(self._cv, self._log))

        return self._run(call, deadline)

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

    def start_long(self, cv: Any, command: str) -> None:
        """Start a long command (COM thread). Its result is kept until the next one, also by an idle release."""
        cv.AsyncCommand(command)
        self._long, self._long_result = True, None

    def async_start(self, command: str) -> dict:
        line, problem = inputs.one_line(command)
        if problem:
            return {"ok": False, "command": command, "error_detail": problem}
        command = line

        def fn() -> dict:
            self._ensure_started()
            if self._cv.IsExecutingCommand:
                return {"ok": False, "note": "A command is already executing."}
            LOGGER.info("long command %s", clip(command))
            self.start_long(self._cv, command)
            return {"command": command, "started": True}

        return self._run(fn)

    def async_poll(self, wait_ms: int = 1000) -> dict:
        def fn() -> dict:
            if self.mode == "attached":
                self._ensure_started()  # says so if the window is gone
            if self._cv is not None and self._still_executing(wait_ms / 1000.0):
                return {"executing": True}
            if not self._long and self.mode == "background":
                # Not worth starting CODE V for. (In an attached window, the user may have run one.)
                return {"ok": False, "error_detail": "No long command has run in this CODE V session. If one was "
                        "started earlier, its session has ended and its result is lost."}
            if self._long_result is not None:  # the errors are reported once, as they are by a live session
                for kind in ("errors", "warnings"):
                    for text in self._long_result[kind]:
                        self._log.add(kind, text)
                    self._long_result[kind] = []
            output, clipped = _clip(self.command_output())
            return {"executing": False, "output": output, "output_truncated": clipped}

        return self._run(fn)

    def _still_executing(self, wait_s: float) -> bool:
        """Whether the long command is still running after up to ``wait_s`` seconds (COM thread).

        Asks repeatedly rather than calling CODE V's Wait: while a macro such as
        TOLMONTE runs, Wait ignores its limit and returns only when the macro
        ends, which blocks every other call and can outlast the call deadline.
        Always asks twice, as the first answer after a quiet spell can be out of date.
        """
        until = time.monotonic() + wait_s
        if not self._cv.IsExecutingCommand:
            return False
        while True:
            time.sleep(POLL_EVERY_S)
            if not self._cv.IsExecutingCommand:
                return False
            if time.monotonic() >= until:
                return True

    def async_stop(self) -> dict:
        """Ask the long command to stop, and see whether it did.

        CODE V ignores a stop that lands at the wrong moment of a macro (seen
        with TOLMONTE, just over a second into the run), and then answers
        nothing, not even another stop, until the macro ends by itself. That
        can take hours, so this call has a short deadline of its own.
        """

        def fn() -> dict:
            if self.mode == "background" and self._cv is None:
                return {"stop_requested": False, "note": "No CODE V session is running, so there is nothing to stop."}
            self._ensure_started()
            self._cv.StopCommand()
            return {"stop_requested": True, "stopped": not self._still_executing(STOP_WAIT_S)}

        r = self._run(fn, STOP_DEADLINE_S)
        if r.get("timed_out") and r.get("session_restarted"):
            r["error_detail"] = ("CODE V did not act on the request to stop the run, so codev-mcp "
                                 f"{gave_up(r)}. The run's "
                                 "result and the lens in that session are lost: restore the snapshot taken before the "
                                 "run with restore_snapshot (see list_snapshots), or use open_lens.")
        return r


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

    def cmd(self, text: str, timeout_s: float | None = None) -> dict:
        """Run a command. ``timeout_s`` is CODE V's own limit for this one, in place of the session's."""
        LOGGER.info("command %s", clip(text))
        e0, w0 = len(self._log.errors), len(self._log.warnings)
        previous = self.cv.CommandTimeout if timeout_s else None
        if timeout_s:
            self.cv.CommandTimeout = int(timeout_s * 1000)
        try:
            output = str(self.cv.Command(text) or "")
        finally:
            if timeout_s:
                self.cv.CommandTimeout = previous
        return {
            "output": output,
            "errors": self._log.errors[e0:],
            "warnings": self._log.warnings[w0:],
        }

    def eva(self, expression: str) -> Any:
        """Evaluate, raising CodeVError instead of returning a stale value."""
        e0 = len(self._log.errors)
        value = _coerce(self.cv.EvaluateExpression(expression), expression)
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

    def held_warnings(self) -> list[str]:
        """Warnings CODE V still held back from the step that just ran.

        It hands over a step's last event only on the next request, so without
        this the next step would seem to have caused it. They stay in the
        call's envelope.
        """
        w0 = len(self._log.warnings)
        self.cv.EvaluateExpression("(NUM S)")
        return self._log.warnings[w0:]

    def warn(self, text: str) -> None:
        """Add a warning of our own to the call's envelope, beside CODE V's."""
        self._log.add("warnings", text)

    def eva_expecting(self, expression: str, warning: str) -> tuple[Any, bool]:
        """Evaluate a read that may raise one known, harmless warning.

        The warning is removed from the call's envelope (it was caused by our
        own read-back, not by anything the caller asked for). Returns the value
        and whether the warning occurred.
        """
        w0 = len(self._log.warnings)
        value = self.eva(expression)
        return value, self._log.discard_warnings(w0, warning) > 0


def _end_processes(cv: Any, pids: dict[int, int]) -> None:
    """End the CODE V a background session started, if it is still running (see procs.py)."""
    for pid, created in pids.items():
        procs.terminate_tree(pid, created)


def gave_up(result: dict) -> str:
    """What codev-mcp did with a CODE V that did not answer, from the result that says so."""
    return "gave up on it without ending it (see codev_left_running)" if "codev_left_running" in result else "ended it"


def _looks_disconnected(text: str) -> bool:
    """COM errors that mean the server process is gone (RPC unavailable, call failed)."""
    return any(code in text for code in ("-2147023174", "-2147023170", "-2147417848", "RPC server is unavailable",
                                         "remote procedure call failed", "object invoked has disconnected"))


# Items that are text even when they look like a number: a title "2024", glass code 517642.
_TEXT_ITEM = re.compile(r"\s*\(\s*(TIT|GLA)\b[^()]*\)\s*", re.IGNORECASE)


def _coerce(value: Any, expression: str) -> Any:
    """EvaluateExpression returns text; hand back a number when it is one."""
    text = str(value).strip()
    if _TEXT_ITEM.fullmatch(expression):
        return text
    try:
        number = value if isinstance(value, (int, float)) else float(text)
    except ValueError:
        return text
    return number if math.isfinite(number) else text  # JSON has no infinity or NaN


def _describe(exc: Exception) -> str:
    return f"{type(exc).__name__}: {exc}"


if sys.platform != "win32":  # pragma: no cover
    raise ImportError("codev_mcp.engine needs Windows: CODE V's API is COM-only.")
