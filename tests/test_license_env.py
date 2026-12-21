"""CODE V finds its licence server through environment variables, which an MCP client may trim."""

import os
import sys
import uuid

import pytest

from codev_mcp import settings
from fake_codev import FakeCodeV

SERVER = "27020@licence.example"
windows_only = pytest.mark.skipif(sys.platform != "win32", reason="reads the Windows registry")


@pytest.fixture(autouse=True)
def trimmed_env(monkeypatch):
    for name in settings.LICENSE_VARS:
        # setenv first, so that monkeypatch also removes what the code under test sets.
        monkeypatch.setenv(name, "x")
        monkeypatch.delenv(name)


def stored(monkeypatch, **values):
    monkeypatch.setattr(settings, "_stored_env", values.get)


def test_missing_variable_is_restored_from_windows(monkeypatch):
    stored(monkeypatch, SNPSLMD_LICENSE_FILE=SERVER)
    assert settings.restore_license_env() == ["SNPSLMD_LICENSE_FILE"]
    assert os.environ["SNPSLMD_LICENSE_FILE"] == SERVER
    assert "LM_LICENSE_FILE" not in os.environ


def test_variable_the_client_passed_wins(monkeypatch):
    monkeypatch.setenv("SNPSLMD_LICENSE_FILE", "1@mine")
    stored(monkeypatch, SNPSLMD_LICENSE_FILE=SERVER)
    assert settings.restore_license_env() == []
    assert os.environ["SNPSLMD_LICENSE_FILE"] == "1@mine"


def test_codev_starts_with_the_restored_variable(monkeypatch, make_engine):
    stored(monkeypatch, SNPSLMD_LICENSE_FILE=SERVER)
    seen = []
    created = FakeCodeV.__init__

    def record(self, *args, **kwargs):  # COM starts CODE V's process when the object is created
        seen.append(os.environ.get("SNPSLMD_LICENSE_FILE"))
        created(self, *args, **kwargs)

    monkeypatch.setattr(FakeCodeV, "__init__", record)
    eng, _ = make_engine()
    assert eng.start()["ok"] is True
    assert seen == [SERVER]


@windows_only
def test_stored_value_is_expanded():
    # Windows defines ComSpec machine-wide as %SystemRoot%\system32\cmd.exe.
    value = settings._stored_env("ComSpec")
    assert value.lower().endswith("cmd.exe") and "%" not in value


@windows_only
def test_unset_variable_has_no_stored_value():
    assert settings._stored_env(f"CODEV_MCP_TEST_{uuid.uuid4().hex}") is None


@windows_only
def test_user_variable_wins_over_machine_variable(monkeypatch):
    import winreg

    root = rf"Software\codev-mcp-test-{uuid.uuid4().hex}"
    keys = tuple((winreg.HKEY_CURRENT_USER, rf"{root}\{part}") for part in ("user", "machine"))
    monkeypatch.setattr(settings, "_env_keys", lambda: keys)
    try:
        for (hive, path), value in zip(keys, ("1@user", "2@machine")):
            with winreg.CreateKey(hive, path) as key:
                winreg.SetValueEx(key, "LM_LICENSE_FILE", 0, winreg.REG_SZ, value)
        assert settings._stored_env("LM_LICENSE_FILE") == "1@user"
        winreg.DeleteKey(*keys[0])
        assert settings._stored_env("LM_LICENSE_FILE") == "2@machine"
    finally:
        for path in (keys[0][1], keys[1][1], root):
            try:
                winreg.DeleteKey(winreg.HKEY_CURRENT_USER, path)
            except FileNotFoundError:
                pass
