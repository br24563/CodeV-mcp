"""The support bundle: the server's log and a diagnosis in one zip, sent by hand.

It goes in ``<data folder>\\support``. It holds the log files (tool calls and
CODE V command texts, which can include file paths) and ``diagnose.json``
(versions, settings, the install checks). It never holds lens files,
snapshots, plots or the reference data, and nothing is sent anywhere.
"""

from __future__ import annotations

import json
import time
import zipfile
from pathlib import Path
from typing import Any

from codev_mcp import logs, settings


def export(info: dict[str, Any]) -> tuple[Path, list[str]]:
    """Write the bundle; returns its path and the names inside it."""
    if logs._handler is not None:
        logs._handler.flush()
    out = settings.data_dir() / "support"
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"codev-mcp-support-{time.strftime('%Y%m%d-%H%M%S')}.zip"
    names = []
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for f in sorted(logs.folder().glob(f"{logs.FILE_NAME}*")):
            z.write(f, f"logs/{f.name}")
            names.append(f"logs/{f.name}")
        z.writestr("diagnose.json", json.dumps(info, indent=2, default=str))
        names.append("diagnose.json")
    return path, names
