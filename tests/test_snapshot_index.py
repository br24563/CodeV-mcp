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


@pytest.mark.parametrize("failure", ["silent", "error", "crash"])
def test_an_overwrite_that_codev_did_not_write_is_a_failure_and_keeps_the_old_snapshot(eng, failure):
    snapshots.save_snapshot(eng, "one", "first", False)
    file = Path(eng.start_dir) / "snapshots" / "one.len"
    file.write_bytes(b"the first lens")
    command = eng.fake.Command

    def broken(text):
        if not text.startswith("sav "):
            return command(text)
        if failure == "error":
            file.write_bytes(b"half a le")
            eng.fake._events.OnCodeVError("Error: disk full")
        elif failure == "crash":
            raise OSError("the call failed")
        return "Command End:"
    eng.fake.Command = broken
    eng.fake.surfaces[1]["thi"] = 9.0
    r = snapshots.save_snapshot(eng, "one", "second", True)
    assert r["ok"] is False and "label" not in r
    assert file.read_bytes() == b"the first lens" and [p.name for p in file.parent.glob("one*")] == ["one.len"]
    [listed] = snapshots.list_snapshots(eng)["snapshots"]
    assert listed["note"] == "first" and listed["file_present"] is True


def test_an_overwrite_leaves_only_the_new_file(eng):
    snapshots.save_snapshot(eng, "one", "first", False)
    assert snapshots.save_snapshot(eng, "one", "second", True)["ok"]
    assert [p.name for p in (Path(eng.start_dir) / "snapshots").glob("one*")] == ["one.len"]
    assert snapshots.list_snapshots(eng)["snapshots"][0]["note"] == "second"


def _named(engine, *labels):
    engine.start()
    for label in labels:
        assert snapshots.save_snapshot(engine, label, None, False)["ok"]


def test_a_pattern_deletes_every_snapshot_it_names(make_engine):
    engine, _ = make_engine()
    _named(engine, "search-1-01", "search-1-02", "search-10-01", "baseline")
    r = snapshots.delete_snapshot(engine, "search-1-*")
    assert r["ok"] and r["deleted"] == ["search-1-01", "search-1-02"]
    assert [s["label"] for s in snapshots.list_snapshots(engine)["snapshots"]] == ["search-10-01", "baseline"]
    assert snapshots.delete_snapshot(engine, "search-1-*")["ok"] is False


@pytest.mark.parametrize("pattern", ["*", "a*b", "**"])
def test_a_pattern_needs_a_beginning_and_ends_with_its_star(make_engine, pattern):
    engine, _ = make_engine()
    _named(engine, "baseline")
    assert snapshots.delete_snapshot(engine, pattern)["ok"] is False
    assert len(snapshots.list_snapshots(engine)["snapshots"]) == 1


def test_labels_can_be_given_as_a_pattern(make_engine):
    engine, _ = make_engine()
    _named(engine, "s-02", "s-01", "other")
    assert snapshots.expand(engine, ["other", "s-*"]) == ["other", "s-01", "s-02"]
    assert snapshots.expand(engine, ["s-01", "s-*"]) == ["s-01", "s-02"]
    with pytest.raises(ValueError, match="x-"):
        snapshots.expand(engine, ["x-*"])


def test_a_lens_file_from_elsewhere_becomes_a_snapshot(make_engine, tmp_path):
    engine, factory = make_engine()
    engine.start()
    factory.last.real_files = True
    found = tmp_path / "s1.len"
    r = engine.with_ops(lambda ops: {"fp": snapshots.fingerprint(ops), "saved": ops.cmd(f'sav "{found}"')})
    snapshots.adopt(engine, "search-1-01", found, r["fp"], "from a search")
    assert found.is_file()  # copied, not moved
    assert snapshots.restore_snapshot(engine, "search-1-01")["ok"]
