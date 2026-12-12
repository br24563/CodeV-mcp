"""Every place that pins the release version agrees with pyproject.toml (#11)."""

import json
import re
import tomllib
from pathlib import Path

from codev_mcp import __version__, server

ROOT = Path(__file__).resolve().parents[1]


def version() -> str:
    return tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]


def test_package_and_server_report_it():
    assert __version__ == version()
    assert server.mcp.version == version()


def test_registry_listing():
    doc = json.loads((ROOT / "server.json").read_text(encoding="utf-8"))
    assert doc["version"] == version()
    assert [p["version"] for p in doc["packages"]] == [version()]


def test_plugin_pins_the_release():
    plugin = json.loads((ROOT / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
    assert plugin["version"] == version()
    assert plugin["mcpServers"]["codev"]["args"][-1] == f"codev-mcp=={version()}"


def test_readme_example():
    pins = re.findall(r"uvx codev-mcp==([0-9][^\s`]*)", (ROOT / "README.md").read_text(encoding="utf-8"))
    assert pins and set(pins) == {version()}
