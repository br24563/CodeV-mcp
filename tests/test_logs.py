"""Local rotating logs, and a support bundle the user sends by hand (#28).

The server writes what it did to a log in the data folder: each tool call
(name, ok, duration, error_detail) and each CODE V command. Nothing leaves the
machine; export_support_bundle zips the logs with the diagnose results so a
user can attach them to an issue. Lens files never go in the bundle.
"""

import asyncio
import json
import logging
import logging.handlers
import zipfile
from pathlib import Path

import pytest

from codev_mcp import logs, server
from test_envelope import call, fake_server  # noqa: F401 (fixture)


@pytest.fixture
def logged(fake_server, tmp_path):  # noqa: F811
    path = logs.setup()
    yield path
    logs.close()


def read(path: Path) -> str:
    for h in logging.getLogger("codev_mcp").handlers:
        h.flush()
    return path.read_text(encoding="utf-8")


def test_log_lives_in_the_data_folder_and_rotates(logged, tmp_path):
    assert logged == tmp_path / "data" / "logs" / "codev-mcp.log"
    [handler] = [h for h in logging.getLogger("codev_mcp").handlers
                 if isinstance(h, logging.handlers.RotatingFileHandler)]
    assert handler.maxBytes > 0 and handler.backupCount > 0


def test_setup_twice_adds_one_handler(logged):
    logs.setup()
    files = [h for h in logging.getLogger("codev_mcp").handlers if isinstance(h, logging.handlers.RotatingFileHandler)]
    assert len(files) == 1


def test_tool_calls_are_logged_with_outcome_and_duration(logged):
    call("session_status")
    call("delete_snapshot", label="nope")
    text = read(logged)
    assert "tool session_status ok=True" in text
    assert "tool delete_snapshot ok=False" in text and "nope" in text
    assert " s" in text.split("tool session_status ok=True", 1)[1].splitlines()[0]


def test_codev_commands_are_logged(logged):
    call("start_session")
    server.run_command("WARN")
    assert "command WARN" in read(logged)


def test_nothing_is_logged_before_setup(fake_server, tmp_path):  # noqa: F811
    call("session_status")
    assert not (tmp_path / "data" / "logs").exists()


def test_support_bundle_holds_logs_and_diagnosis_but_no_lens_files(logged, tmp_path):
    call("start_session")
    call("save_snapshot", label="mine")
    r = call("export_support_bundle")
    assert r["ok"] is True
    bundle = Path(r["file"])
    assert bundle.parent == tmp_path / "data" / "support" and bundle.suffix == ".zip"
    names = zipfile.ZipFile(bundle).namelist()
    assert "logs/codev-mcp.log" in names and "diagnose.json" in names
    assert not [n for n in names if n.lower().endswith((".len", ".seq", ".snap"))]
    info = json.loads(zipfile.ZipFile(bundle).read("diagnose.json"))
    assert info["codev_mcp_version"] and info["checks"] and "settings" in info


def test_support_bundle_is_marked_as_writing_a_file_not_destroying(fake_server):  # noqa: F811
    tools = {t.name: t for t in asyncio.run(server.mcp.list_tools())}
    a = tools["export_support_bundle"].annotations
    assert a.read_only_hint is False and a.destructive_hint is False
