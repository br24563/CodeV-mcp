"""The server's log: what it did, kept on this machine only.

``setup`` starts a rotating log in ``<data folder>\\logs\\codev-mcp.log``
(1 MB, four older files kept). It is called when the server runs, not on
import. The log records each tool call (name, ok, duration and error_detail)
and each CODE V command text, plus session events; it never records lens data
beyond the commands. Nothing is sent anywhere: ``export_support_bundle`` zips
it for the user to send by hand. Never to stdout, which carries MCP messages.
"""

from __future__ import annotations

import logging
import logging.handlers
from pathlib import Path

from codev_mcp import settings

LOGGER = logging.getLogger("codev_mcp")
FILE_NAME = "codev-mcp.log"
MAX_BYTES = 1_000_000
BACKUPS = 4
MAX_TEXT = 500  # longest command or message written in full

_handler: logging.Handler | None = None  # the one setup added; close removes only it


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
        handler = logging.handlers.RotatingFileHandler(path, maxBytes=MAX_BYTES, backupCount=BACKUPS,
                                                       encoding="utf-8", delay=True)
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
