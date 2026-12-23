"""Snapshot names on a case-insensitive disk, and an index file that cannot be read."""

from pathlib import Path

import pytest

from codev_mcp import snapshots


@pytest.fixture
def eng(make_engine):
    engine, factory = make_engine()
    engine.start()
    engine.fake = factory.last
    return engine


def _labels(eng):
    return sorted(s["label"] for s in snapshots.list_snapshots(eng)["snapshots"])


def test_names_that_differ_only_in_case_are_the_same_snapshot(eng):
    assert snapshots.save_snapshot(eng, "Base", None, False)["ok"]
    r = snapshots.save_snapshot(eng, "base", None, False)
    assert r["ok"] is False and "'Base'" in r["error_detail"] and "overwrite" in r["error_detail"]
    assert snapshots.save_snapshot(eng, "base", None, True)["ok"]
    assert _labels(eng) == ["base"]
    assert snapshots.restore_snapshot(eng, "BASE")["label"] == "base"
    assert snapshots.delete_snapshot(eng, "BASE")["deleted"] == "base" and _labels(eng) == []


def test_deleting_one_of_two_old_entries_keeps_their_shared_file(eng):
    snapshots.save_snapshot(eng, "Base", None, False)
    index = snapshots._load_index(eng)
    snapshots._save_index(eng, {**index, "base": {**index["Base"], "file": "base.len"}})  # as 0.4.0 could leave it
    assert snapshots.delete_snapshot(eng, "base")["ok"]
    assert snapshots.list_snapshots(eng)["snapshots"][0]["file_present"] is True


@pytest.mark.parametrize("damage", ["{trunc", "[]", ""])
def test_a_damaged_index_is_rebuilt_from_the_files(eng, damage):
    snapshots.save_snapshot(eng, "one", "my note", False)
    index = Path(eng.start_dir) / "snapshots" / "index.json"
    index.write_text(damage, encoding="utf-8")
    listed = snapshots.list_snapshots(eng)["snapshots"]
    assert [s["label"] for s in listed] == ["one"] and "damaged" in listed[0]["note"] and listed[0]["efl"] is None
    snapshots.save_snapshot(eng, "two", None, False)
    assert _labels(eng) == ["one", "two"]
    r = snapshots.restore_snapshot(eng, "one")
    assert r["ok"] is True and r["verified"] is False and "not be checked" in r["warning"]
    kept = list(index.parent.glob("index-damaged-*.json"))
    assert len(kept) == 1 and kept[0].read_text(encoding="utf-8") == damage


def test_an_index_that_cannot_be_opened_is_never_replaced(eng, monkeypatch):
    snapshots.save_snapshot(eng, "one", None, False)
    read = Path.read_text

    def locked(self, *args, **kwargs):
        if self.name == "index.json":
            raise PermissionError("in use")
        return read(self, *args, **kwargs)
    monkeypatch.setattr(snapshots, "READ_TRIES", 1)
    with monkeypatch.context() as m:
        m.setattr(Path, "read_text", locked)
        assert snapshots.save_snapshot(eng, "two", None, False)["ok"] is False
        for r in (snapshots.list_snapshots(eng), snapshots.delete_snapshot(eng, "one")):
            assert r["ok"] is False and "index" in r["error_detail"]
    assert _labels(eng) == ["one"]
