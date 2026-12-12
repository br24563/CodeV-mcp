"""build_reference_data and diagnose: the tools that replace the terminal steps."""

import pytest

from codev_mcp import build_data, doctor, server
from test_reference import GLASS, ONE_GLASS, PAGE
from test_parsers import BK7


@pytest.fixture
def install(tmp_path, monkeypatch):
    root = tmp_path / "CODEV"
    help_dir = root / "help" / "optimization"
    help_dir.mkdir(parents=True)
    (help_dir / "a.html").write_text(PAGE.format(title="Defining General Constraints",
                                                 body="<p>MXT sets the maximum center thickness of elements during optimization.</p>" * 3))
    (root / "glass").mkdir()
    coeffs = "".join(f"<Coefficient>{c}</Coefficient>" for c in BK7)
    (root / "glass" / "TESTCAT.xml").write_text(GLASS.format(
        glasses=ONE_GLASS.format(name="TESTBK7", avail="0", coeffs=coeffs, replacement="")))
    monkeypatch.setenv("CODEV_MCP_DATA", str(tmp_path / "data"))
    monkeypatch.delenv("CODEV_DIR", raising=False)
    monkeypatch.setenv("CODEV_REFERENCE_TOOLS", "true")  # off by default (#21)
    monkeypatch.setattr(build_data, "background", build_data.BackgroundBuild())
    return root


def test_unbuilt_reference_points_at_the_tool(install):
    r = server.lookup_glass("TESTBK7")
    assert r["ok"] is False and "build_reference_data" in r["error"]


def test_build_runs_in_the_background_and_reports(install):
    r = server.build_reference_data(codev_dir=str(install), wait_seconds=30)
    assert r["ok"] and r["started"] and r["state"] == "done", r
    assert r["report"]["glass"]["glasses"] == 1 and r["report"]["manual"]["pages"] == 1
    assert server.lookup_glass("TESTBK7")["matches"][0]["name"] == "TESTBK7"
    status = server.reference_status()
    assert status["built"] and status["build"]["state"] == "done"

    again = server.build_reference_data(codev_dir=str(install))
    assert again["state"] == "already built" and again["started"] is False

    rebuilt = server.build_reference_data(codev_dir=str(install), rebuild=True, wait_seconds=30)
    assert rebuilt["started"] and rebuilt["state"] == "done", rebuilt


def test_install_folder_from_the_setting(install, monkeypatch):
    monkeypatch.setenv("CODEV_DIR", str(install))
    r = server.build_reference_data(wait_seconds=30)
    assert r["state"] == "done" and r["install_dir"] == str(install)


def test_missing_install_folder_is_refused(install, tmp_path):
    r = server.build_reference_data(codev_dir=str(tmp_path / "nope"))
    assert r["ok"] is False and r["started"] is False and "CODEV_DIR" in r["error"]


def test_failed_build_is_reported(install, monkeypatch):
    def boom(*a, **k):
        raise OSError("disk full")
    monkeypatch.setattr(build_data, "build", boom)
    r = server.build_reference_data(codev_dir=str(install), wait_seconds=30)
    assert r["ok"] is False and r["state"] == "failed" and "disk full" in r["error"]


def test_diagnose_summarises_the_doctor(monkeypatch):
    checks = [doctor.Check("python", "PASS", "3.12"), doctor.Check("settings", "WARN", "x", "fix it"),
              doctor.Check("COM registration", "FAIL", "none", "reinstall")]
    seen = {}
    monkeypatch.setattr(doctor, "run", lambda engine=False: seen.setdefault("engine", engine) or checks)
    r = server.diagnose()
    assert seen["engine"] is False
    assert r["ok"] is False and r["failed"] == ["COM registration"] and r["warned"] == ["settings"]
    assert r["checks"][1]["remedy"] == "fix it"


def test_diagnose_runs_for_real():
    r = server.diagnose()
    assert {"python", "platform"} <= {c["name"] for c in r["checks"]}
