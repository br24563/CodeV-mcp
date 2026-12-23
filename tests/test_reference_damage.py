"""A reference database that cannot be read is reported, not raised."""

import sqlite3

import pytest

from codev_mcp import doctor, reference, server


@pytest.fixture(params=["garbage", "empty", "truncated"])
def damaged(request, tmp_path, monkeypatch):
    monkeypatch.setenv("CODEV_MCP_DATA", str(tmp_path))
    path = tmp_path / "reference.db"
    if request.param == "truncated":
        con = sqlite3.connect(path)
        con.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT)")
        con.executemany("INSERT INTO meta VALUES (?, ?)", [(str(i), "x" * 500) for i in range(200)])
        con.commit()
        con.close()
        path.write_bytes(path.read_bytes()[:6000])
    else:
        path.write_bytes(b"not a database, whatever its name says " * 200 if request.param == "garbage" else b"")
    return path


def test_status_reports_the_damage(damaged):
    st = reference.status()
    assert st["ok"] is False and st["built"] is False and st["damaged"] is True
    assert str(damaged) in st["error_detail"] and "build_reference_data" in st["error_detail"]
    damaged.unlink()  # no connection is left holding the file


def test_diagnose_reports_it_with_a_remedy(damaged):
    check = doctor.check_reference()
    assert check.status == doctor.WARN and "damaged" in check.detail and "build_reference_data" in check.remedy
    r = server.diagnose()
    assert "reference data" in r["warned"]


@pytest.mark.parametrize("lookup", [lambda: reference.search_manual("stop", None, 5),
                                    lambda: reference.lookup_glass("NBK7", None)])
def test_lookups_fail_with_a_message(damaged, lookup):
    r = lookup()
    assert r["ok"] is False and "build_reference_data" in (r.get("error_detail") or r["error"])
