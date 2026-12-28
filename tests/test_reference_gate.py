"""The manual and glass tools are off until the user turns them on (#21, EULA §4.4).

Keysight's EULA bars using CODE V's documentation and data as prompt input to
generative AI. These tools send exactly that to Claude, so they stay off
unless the user sets CODEV_REFERENCE_TOOLS. While off they refuse, send
nothing from the manual or the catalogs, and name the setting.
"""

import json
from pathlib import Path

import pytest

from codev_mcp import settings
from test_envelope import call, fake_server, install  # noqa: F401 (fixtures)

ROOT = Path(__file__).resolve().parents[1]

GATED = [
    ("search_manual", {"query": "thickness"}),
    ("read_manual_page", {"page_id": 1}),
    ("lookup_glass", {"name": "TESTBK7"}),
    ("search_glass", {"nd": 1.5168, "vd": 64.17}),
    ("build_reference_data", {"wait_seconds": 0}),
    ("find_catalog_lens", {"part": "1001"}),
    ("insert_catalog_lens", {"part": "1001", "at": 2}),
    ("fit_test_plates", {"plates": "acme"}),
]


@pytest.mark.parametrize("value,on", [(None, False), ("", False), ("${user_config.reference_tools}", False),
                                      ("false", False), ("0", False), ("true", True), ("1", True), ("yes", True)])
def test_reference_tools_setting(monkeypatch, value, on):
    if value is None:
        monkeypatch.delenv("CODEV_REFERENCE_TOOLS", raising=False)
    else:
        monkeypatch.setenv("CODEV_REFERENCE_TOOLS", value)
    assert settings.reference_tools() is on


@pytest.mark.parametrize("tool,args", GATED)
def test_reference_tools_refuse_while_off(fake_server, install, monkeypatch, tool, args):  # noqa: F811
    monkeypatch.delenv("CODEV_REFERENCE_TOOLS", raising=False)
    r = call(tool, **({"codev_dir": str(install)} if tool == "build_reference_data" else {}), **args)
    assert r["ok"] is False
    assert "CODEV_REFERENCE_TOOLS" in r["error_detail"] and "4.4" in r["error_detail"]
    assert set(r) <= {"ok", "errors", "warnings", "error_detail", "error", "setting"}


def test_off_means_no_build_starts(fake_server, install, monkeypatch):  # noqa: F811
    monkeypatch.delenv("CODEV_REFERENCE_TOOLS", raising=False)
    call("build_reference_data", codev_dir=str(install), wait_seconds=5)
    assert call("reference_status").get("built") is not True


def test_status_says_whether_they_are_on(fake_server, monkeypatch):  # noqa: F811
    monkeypatch.delenv("CODEV_REFERENCE_TOOLS", raising=False)
    assert call("reference_status")["reference_tools_enabled"] is False
    monkeypatch.setenv("CODEV_REFERENCE_TOOLS", "true")
    assert call("reference_status")["reference_tools_enabled"] is True


def test_on_means_they_work(fake_server, install, monkeypatch):  # noqa: F811
    monkeypatch.setenv("CODEV_REFERENCE_TOOLS", "true")
    assert call("build_reference_data", codev_dir=str(install), wait_seconds=30)["ok"] is True
    assert call("lookup_glass", name="TESTBK7")["ok"] is True


def test_plugin_offers_the_setting_off_by_default():
    plugin = json.loads((ROOT / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
    option = plugin["userConfig"]["reference_tools"]
    assert option["type"] == "boolean" and option["default"] is False
    assert plugin["mcpServers"]["codev"]["env"]["CODEV_REFERENCE_TOOLS"] == "${user_config.reference_tools}"


def test_registry_listing_names_the_setting():
    listing = json.loads((ROOT / "server.json").read_text(encoding="utf-8"))
    names = {v["name"]: v for p in listing["packages"] for v in p.get("environmentVariables", [])}
    assert names["CODEV_REFERENCE_TOOLS"]["format"] == "boolean"
    assert names["CODEV_REFERENCE_TOOLS"]["default"] == "false"
