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
import os
import subprocess
import sys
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


WRITER = """
import sys
from codev_mcp import logs
logs.MAX_BYTES, logs.BACKUPS = 4000, 200
logs.setup()
print("ready", flush=True)
sys.stdin.readline()
for i in range(300):
    logs.LOGGER.info("entry %s-%d", sys.argv[1], i)
logs.close()
"""


def _entries(folder: Path) -> list[str]:
    return [line.split("entry ")[1] for f in folder.glob("codev-mcp.log*")
            for line in f.read_text(encoding="utf-8").splitlines() if "entry " in line]


def test_two_servers_sharing_the_log_lose_nothing_when_it_rotates(tmp_path):
    env = {**os.environ, "CODEV_MCP_DATA": str(tmp_path), "PYTHONPATH": str(Path(logs.__file__).parents[1])}
    writers = [subprocess.Popen([sys.executable, "-c", WRITER, name], env=env, text=True, stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE) for name in "ab"]
    for w in writers:
        assert w.stdout.readline().strip() == "ready"
    for w in writers:
        w.stdin.write("\n")
        w.stdin.flush()
    assert [w.communicate(timeout=60)[1] for w in writers] == ["", ""]
    assert sorted(_entries(tmp_path / "logs")) == sorted(f"{n}-{i}" for n in "ab" for i in range(300))
    assert len(list((tmp_path / "logs").glob("codev-mcp.log.*"))) > 3  # it did rotate


def test_a_log_that_another_program_holds_open_keeps_every_entry(tmp_path, monkeypatch):
    monkeypatch.setenv("CODEV_MCP_DATA", str(tmp_path))
    monkeypatch.setattr(logs, "MAX_BYTES", 1000)
    path = logs.setup()
    try:
        for i in range(60):
            logs.LOGGER.info("entry %d", i)
        older = sorted(p.name for p in path.parent.glob("codev-mcp.log.*"))
        kept = _entries(path.parent)
        with open(path, encoding="utf-8"):  # Windows then refuses to rename it
            for i in range(60, 120):
                logs.LOGGER.info("entry %d", i)
        assert sorted(p.name for p in path.parent.glob("codev-mcp.log.*")) == older
        assert set(_entries(path.parent)) == {*kept, *map(str, range(60, 120))}
        logs.LOGGER.info("entry 120")
        assert path.stat().st_size < 1000  # rotates again once it is free
    finally:
        logs.close()


def test_an_older_log_held_open_loses_no_entry_either(tmp_path, monkeypatch):
    monkeypatch.setenv("CODEV_MCP_DATA", str(tmp_path))
    monkeypatch.setattr(logs, "MAX_BYTES", 1000)
    monkeypatch.setattr(logs, "BACKUPS", 50)
    path = logs.setup()
    try:
        for i in range(30):
            logs.LOGGER.info("entry %d", i)
        with open(f"{path}.1", encoding="utf-8"):
            for i in range(30, 120):
                logs.LOGGER.info("entry %d", i)
        logs.LOGGER.info("entry 120")
        assert sorted(_entries(path.parent), key=int) == [str(i) for i in range(121)]
    finally:
        logs.close()
