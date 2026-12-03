"""codev-mcp-doctor decisions, with the registry and folders faked."""

import json

from codev_mcp import doctor


def test_basic_checks_pass_here():
    names = {c.name: c.status for c in doctor.run()}
    assert names["python"] == "PASS" and names["platform"] == "PASS"
    assert names["package: mcp"] == "PASS"


def test_missing_registration_fails_with_a_remedy(monkeypatch):
    monkeypatch.setattr(doctor, "com_registrations", lambda progid: [])
    [check] = doctor.check_com("CodeV.Application")
    assert check.status == "FAIL" and "CODEV_PROGID" in check.remedy


def test_stale_second_registration_warns(monkeypatch):
    regs = [
        {"scope": "per-user", "clsid": "{x}", "server": r"C:\CV1\cvgui.exe", "exists": True},
        {"scope": "machine-wide", "clsid": "{x}", "server": r"C:\CV2\cvgui.exe", "exists": False},
    ]
    monkeypatch.setattr(doctor, "com_registrations", lambda progid: regs)
    active, other = doctor.check_com("CodeV.Application")
    assert active.status == "PASS" and "CV1" in active.detail
    assert other.status == "WARN" and "missing" in other.detail


def test_redirected_folder_fails_and_is_not_created(monkeypatch, tmp_path):
    local = tmp_path / "AppData" / "Local"
    local.mkdir(parents=True)
    monkeypatch.setenv("LOCALAPPDATA", str(local))
    monkeypatch.setenv("CODEV_MCP_DATA", str(local / "codev-mcp"))
    monkeypatch.delenv("CODEV_START_DIR", raising=False)
    monkeypatch.setattr(doctor, "appdata_redirected", lambda: "Some.Package_123")
    checks = {c.name: c for c in doctor.check_folders()}
    assert checks["folder location"].status == "FAIL"
    assert "working folder" not in checks
    assert not (local / "codev-mcp").exists()


def test_redirection_probe_cleans_up(monkeypatch, tmp_path):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    assert doctor.appdata_redirected() is None  # no Packages store in a plain folder
    assert list(tmp_path.iterdir()) == []


def test_main_exit_codes(monkeypatch, capsys):
    monkeypatch.setattr(doctor, "run", lambda engine=False: [doctor.Check("a", "PASS", ""), doctor.Check("b", "WARN", "")])
    assert doctor.main(["--json"]) == 0
    assert json.loads(capsys.readouterr().out)[1]["status"] == "WARN"
    assert doctor.main(["--strict"]) == 1
    monkeypatch.setattr(doctor, "run", lambda engine=False: [doctor.Check("c", "FAIL", "", "fix it")])
    assert doctor.main([]) == 1


def test_engine_check_shows_codevs_own_licence_message(monkeypatch):
    from codev_mcp import engine as engine_mod

    class Engine:
        def __init__(self, **kwargs):
            pass

        def start(self):
            return {"ok": False, "exception": "RuntimeError: not usable",
                    "errors": ["License error: LM Error: [CODE V 2026.07] license server machine cannot be reached."]}

        def shutdown(self):
            pass

        def stop(self):
            pass

    monkeypatch.setattr(engine_mod, "CodeVEngine", Engine)
    check = doctor.check_engine()
    assert check.status == "FAIL" and "2026.07" in check.detail
    assert "licence" in check.remedy.lower() or "license" in check.remedy.lower()
