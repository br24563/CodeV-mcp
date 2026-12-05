"""Settings as an extension manifest or MCP config passes them."""

from pathlib import Path

import pytest

from codev_mcp import engine as engine_mod
from codev_mcp import server, settings

NAMES = ("CODEV_IDLE_MINUTES", "CODEV_MCP_DATA", "CODEV_DIR", "CODEV_PROGID", "CODEV_START_DIR")


@pytest.fixture(autouse=True)
def clean_env(monkeypatch, tmp_path_factory):
    for name in NAMES:
        monkeypatch.delenv(name, raising=False)
    # pytest's tmp_path sits under %LOCALAPPDATA%\Temp, which would trip the AppData warning.
    appdata = tmp_path_factory.mktemp("appdata")
    monkeypatch.setenv("LOCALAPPDATA", str(appdata / "Local"))
    monkeypatch.setenv("APPDATA", str(appdata / "Roaming"))


@pytest.mark.parametrize("value", ["", "   ", '""', "${user_config.idle_minutes}"])
def test_blank_or_unexpanded_means_default(monkeypatch, value):
    for name in NAMES:
        monkeypatch.setenv(name, value)
    assert settings.idle_minutes() == (settings.DEFAULT_IDLE_MINUTES, None)
    assert settings.data_dir() == Path.home() / "codev-mcp"
    assert settings.start_dir() == Path.home() / "codev-mcp" / "work"
    assert settings.codev_dir() is None
    assert settings.progid() == "CodeV.Application"


def test_idle_minutes(monkeypatch):
    monkeypatch.setenv("CODEV_IDLE_MINUTES", "5")
    assert settings.idle_minutes() == (5.0, None)
    assert engine_mod._idle_seconds_from_env() == 300.0
    monkeypatch.setenv("CODEV_IDLE_MINUTES", "0")
    assert engine_mod._idle_seconds_from_env() is None
    monkeypatch.setenv("CODEV_IDLE_MINUTES", "soon")
    minutes, warning = settings.idle_minutes()
    assert minutes == settings.DEFAULT_IDLE_MINUTES and "soon" in warning
    assert any("soon" in w for w in settings.warnings())


def test_data_folder_moves_the_starting_directory(monkeypatch, tmp_path):
    monkeypatch.setenv("CODEV_MCP_DATA", str(tmp_path))
    assert settings.start_dir() == tmp_path / "work"
    monkeypatch.setenv("CODEV_START_DIR", str(tmp_path / "elsewhere"))
    assert settings.start_dir() == tmp_path / "elsewhere"


def test_folder_under_appdata_warns(monkeypatch, tmp_path):
    local = tmp_path / "AppData" / "Local"
    local.mkdir(parents=True)
    monkeypatch.setenv("LOCALAPPDATA", str(local))
    monkeypatch.setenv("CODEV_MCP_DATA", str(local / "codev-mcp"))
    assert any("data folder" in w and "LOCALAPPDATA" in w for w in settings.warnings())


def test_missing_install_folder_warns(monkeypatch, tmp_path):
    monkeypatch.setenv("CODEV_DIR", str(tmp_path / "nope"))
    assert any("install folder" in w for w in settings.warnings())
    monkeypatch.setenv("CODEV_DIR", str(tmp_path))
    assert settings.warnings() == []


def test_session_status_reports_the_settings(monkeypatch, tmp_path):
    monkeypatch.setenv("CODEV_MCP_DATA", str(tmp_path))
    monkeypatch.setenv("CODEV_DIR", str(tmp_path))
    monkeypatch.setenv("CODEV_IDLE_MINUTES", "7")
    out = server.session_status()
    assert out["settings"] == {
        "idle_timeout_minutes": 7.0,
        "data_folder": str(tmp_path),
        "codev_install_folder": str(tmp_path),
        "codev_install_folder_source": "setting",
    }
    assert out["warnings"] == []
    assert out["running"] is False
