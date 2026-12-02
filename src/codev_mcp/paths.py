"""Where codev-mcp keeps its files.

Everything lives under one folder, ``%USERPROFILE%\\codev-mcp`` by default
(override with CODEV_MCP_DATA):

- ``work``          CODE V's starting directory, with ``snapshots`` and ``plots``
- ``reference.db``  the locally built manual and glass database

Not %LOCALAPPDATA%: when the server runs inside a packaged (MSIX) app such as
the Claude desktop app, Windows redirects folders it creates there into the
app's private store. CODE V, which COM starts outside the package, cannot see
them, so StartCodeV fails and SAV/RES miss their files. Not %TEMP% either,
which cleanup tools empty.
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path


def data_dir() -> Path:
    env = os.environ.get("CODEV_MCP_DATA")
    return Path(env) if env else Path.home() / "codev-mcp"


def default_start_dir() -> str:
    return str(data_dir() / "work")


# Earlier defaults, read once for migration or as a fallback.
LEGACY_START_DIR = Path(tempfile.gettempdir()) / "codev-mcp"
LEGACY_DATA_DIR = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "codev-mcp"
