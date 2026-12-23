"""The server's log: what it did, kept on this machine only.

``setup`` starts a rotating log in ``<data folder>\\logs\\codev-mcp.log``
(1 MB, four older files kept). It is called when the server runs, not on
import. The log records each tool call (name, ok, duration and error_detail)
and each CODE V command text, plus session events; it never records lens data
beyond the commands. Nothing is sent anywhere: ``export_support_bundle`` zips
it for the user to send by hand. Never to stdout, which carries MCP messages.

Servers for two clients can share the file; see ``_SharedRotatingHandler``.
"""

from __future__ import annotations

import logging
import logging.handlers
import msvcrt
import os
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from codev_mcp import settings

LOGGER = logging.getLogger("codev_mcp")
FILE_NAME = "codev-mcp.log"
MAX_BYTES = 1_000_000
BACKUPS = 4
MAX_TEXT = 500  # longest command or message written in full
LOCK_WAIT_S = 2.0  # then write without the lock: a late entry beats a stuck server

_handler: logging.Handler | None = None  # the one setup added; close removes only it


class _SharedRotatingHandler(logging.handlers.RotatingFileHandler):
    """A rotating log that several processes can write to.

    Windows does not rename a file that any process has open, so a server
    keeping the log open would make another's rotation fail. The log is
    therefore open only while an entry is written, and a lock file beside it
    lets one process write or rotate at a time.
    """

    _lock_file = None

    def emit(self, record: logging.LogRecord) -> None:
        with self._alone():
            super().emit(record)
            self._close_log()

    def doRollover(self) -> None:  # noqa: N802 (logging's name)
        """Rotate, unless another program (an editor, a backup) holds the log open: then try at the next entry."""
        self._close_log()
        # First, because a rotation that fails later has already dropped the oldest file.
        aside = self.baseFilename + ".0"
        try:
            os.replace(self.baseFilename, aside)
            for i in range(self.backupCount - 1, 0, -1):
                if os.path.exists(f"{self.baseFilename}.{i}"):
                    os.replace(f"{self.baseFilename}.{i}", f"{self.baseFilename}.{i + 1}")
            os.replace(aside, self.baseFilename + ".1")
        except OSError:
            if os.path.exists(aside) and not os.path.exists(self.baseFilename):
                try:
                    os.replace(aside, self.baseFilename)  # an older file is held open: carry on in this one
                except OSError:
                    pass

    def close(self) -> None:
        super().close()
        if self._lock_file is not None:
            self._lock_file.close()
            self._lock_file = None

    def _close_log(self) -> None:
        if self.stream:
            self.stream.close()
            self.stream = None

    @contextmanager
    def _alone(self) -> Iterator[None]:
        locked = False
        try:
            if self._lock_file is None:
                self._lock_file = open(Path(self.baseFilename).with_suffix(".lock"), "ab")
            give_up = time.monotonic() + LOCK_WAIT_S
            while not locked:
                try:
                    self._lock_file.seek(0)
                    msvcrt.locking(self._lock_file.fileno(), msvcrt.LK_NBLCK, 1)
                    locked = True
                except OSError:
                    if time.monotonic() >= give_up:
                        break
                    time.sleep(0.001)
        except OSError:
            pass  # no lock file: write anyway
        try:
            yield
        finally:
            if locked:
                self._lock_file.seek(0)
                msvcrt.locking(self._lock_file.fileno(), msvcrt.LK_UNLCK, 1)


def folder() -> Path:
    return settings.data_dir() / "logs"


def setup() -> Path | None:
    """Start logging to the data folder; returns the log's path, or None if it cannot be written."""
    global _handler
    path = folder() / FILE_NAME
    if isinstance(_handler, logging.handlers.RotatingFileHandler) and Path(_handler.baseFilename) == path:
        return path
    close()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        handler = _SharedRotatingHandler(path, maxBytes=MAX_BYTES, backupCount=BACKUPS, encoding="utf-8", delay=True)
    except OSError:
        return None  # never stop the server for want of a log
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    LOGGER.addHandler(handler)
    _handler = handler
    LOGGER.setLevel(logging.INFO)
    LOGGER.propagate = False
    return path


def close() -> None:
    global _handler
    if _handler is not None:
        LOGGER.removeHandler(_handler)
        _handler.close()
        _handler = None


def clip(text: object) -> str:
    """One line, at most MAX_TEXT characters."""
    flat = " ".join(str(text).split())
    return flat if len(flat) <= MAX_TEXT else flat[:MAX_TEXT] + " [...]"
