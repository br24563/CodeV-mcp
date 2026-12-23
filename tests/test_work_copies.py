"""Two servers may share a data folder, so the lens copies each makes must not collide."""

import os
import re

from codev_mcp import montecarlo, snapshots, toldata
from test_montecarlo import _ready


def test_copies_are_separate_per_server_and_per_use(tmp_path, monkeypatch):
    first = snapshots.work_copy(tmp_path, "before-x")
    monkeypatch.setattr(os, "getpid", lambda: 99999999)
    other = snapshots.work_copy(tmp_path, "before-x")
    assert first != other and first.suffix == other.suffix == ".len"
    other.write_text("a copy kept because the restore failed")
    assert snapshots.work_copy(tmp_path, "before-x") != other  # never reused while it exists


def test_monte_carlo_and_tolerance_edits_use_their_own_copies(make_engine):
    eng, factory = make_engine()
    eng.start()
    fake = _ready(factory)
    pid = str(os.getpid())
    assert montecarlo.start(eng, 4, "spot", None, "tan", None, None, None, 5)["ok"]
    fake.outputs["TLI SA FUL ALL"] = ""
    fake.values["(NUM CMP)"] = 0.0
    toldata.set_tolerances(eng, {"first": 1, "last": 2}, [], [])
    saved = [c for c in fake.commands if c.lower().startswith("sav ")]
    assert len(saved) == 3 and all(re.search(rf"-{pid}-\d+\.len", c) for c in saved)


def test_a_finished_monte_carlo_leaves_no_files(make_engine):
    eng, factory = make_engine()
    eng.start()
    _ready(factory)
    assert montecarlo.start(eng, 4, "spot", None, "tan", None, None, None, 5)["ok"]
    folder = montecarlo._folder(eng)
    assert list(folder.iterdir()) == []
