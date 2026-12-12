"""Print a release's GitHub notes: its CHANGELOG.md entry and how to install it.

    python scripts/release_notes.py 0.3.0 > notes.md

Fails if CHANGELOG.md has no entry for the version, so a release cannot go
out without one.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPOSITORY = "br24563/CodeV-mcp"


def entry(version: str) -> str:
    text = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    m = re.search(rf"^## \[{re.escape(version)}\][^\n]*\n(.*?)(?=^## \[|\Z)", text, re.M | re.S)
    if not m or not m.group(1).strip():
        raise SystemExit(f"CHANGELOG.md has no entry for {version}; add one before releasing.")
    return m.group(1).strip()


def notes(version: str) -> str:
    return f"""{entry(version)}

## Install

- Claude Code: `/plugin install codev-mcp --marketplace {REPOSITORY}`
- Claude Desktop (Windows): download codev-mcp-{version}.mcpb below and open it
- PyPI: https://pypi.org/project/codev-mcp/{version}/

Unofficial; not affiliated with Keysight or Synopsys. See SECURITY.md for what the agent can change.
"""


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("usage: release_notes.py VERSION")
    sys.stdout.write(notes(sys.argv[1]))
