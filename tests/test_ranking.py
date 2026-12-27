"""Versions of a lens ranked as designed and as built, side by side, with one set of tolerances."""

import pytest

from codev_mcp import ranking, requirements, snapshots
from codev_mcp.engine import CodeVEngine
from fake_search import SearchFactory

ASK = dict(include_current=False, measures=None, lens=None, criterion="rms", frequency=None, azimuth="tan", tolerance_sizes=None,
           tolerances_from=None, release_session=False, wait_s=20, stop=False)


@pytest.fixture
def lab(tmp_path):
    made = []

    def make(versions, **kwargs):
        """An engine with a snapshot per version: {label: {attribute of the stand-in: value}}; the last stays current."""
        factory = SearchFactory(**kwargs)
        engine = CodeVEngine(start_dir=str(tmp_path / "work"), idle_seconds=None, com_factory=factory,
                             kill_codev=lambda cv, pids: cv.killed.set())
        engine.on_idle_stop = lambda ops: snapshots.save_in(engine, ops, "auto-idle-1", "", True).get("label")
        engine.on_restart = lambda ops, label: snapshots.restore_in(engine, ops, label)
        engine.start()
        made.append(engine)
        for label, changes in versions.items():
            for key, value in changes.items():
                setattr(factory.last, key, value)
            assert snapshots.save_snapshot(engine, label, None, False)["ok"]
        return engine, factory

    yield make
    for engine in made:
        ranking.shutdown(engine)
        engine.stop()


def waves(value):
    return {(1, f): value for f in (1, 2, 3)}


# sharp is the best on paper and the worst once built.
VERSIONS = {"sharp": {"rms": waves(0.02), "spread": 0.50}, "calm": {"rms": waves(0.05), "spread": 0.05},
            "middle": {"rms": waves(0.04), "spread": 0.20}}


def rank(engine, *labels, **changes):
    return ranking.rank(engine, list(labels), **{**ASK, **changes})


def by_version(r):
    return {v["version"]: v for v in r["versions"]}


def test_both_ranks_side_by_side_and_the_lens_left_alone(lab):
    engine, factory = lab(VERSIONS)
    before = engine.with_ops(lambda ops: {"fp": snapshots.fingerprint(ops)})["fp"]
    r = rank(engine, "sharp", "calm", "middle")
    assert r["ok"] and r["executing"] is False
    assert [v["version"] for v in r["versions"]] == ["calm", "middle", "sharp"]  # best as built first
    rows = by_version(r)
    assert {k: (v["nominal_rank"], v["as_built_rank"]) for k, v in rows.items()} == {
        "sharp": (1, 3), "middle": (2, 2), "calm": (3, 1)}
    assert rows["calm"]["as_built"]["worst"] == pytest.approx(0.10) and rows["calm"]["as_built"]["nominal"] == pytest.approx(0.05)
    assert rows["sharp"]["nominal"]["measures"][0]["value"] == pytest.approx(0.02)
    assert r["best_nominal"] == "sharp" and r["best_as_built"] == "calm"
    assert engine.with_ops(lambda ops: {"fp": snapshots.fingerprint(ops)})["fp"] == before
    assert not any(c.startswith(("TOR", "DEF TOL")) for c in factory.instances[0].commands) and factory.instances[1].stopped


def test_what_each_version_is(lab):
    engine, _ = lab(VERSIONS)
    row = by_version(rank(engine, "calm", "sharp"))["calm"]
    assert row["elements"] == 1 and row["overall_length"] == 2.0 and row["total_track"] == 50.0
    assert row["manufacturability"]["verdict"] == "fail" and row["manufacturability"]["summary"]


def test_the_tolerances_are_stated_and_the_same_for_all(lab):
    engine, factory = lab(VERSIONS)
    r = rank(engine, "sharp", "calm", tolerance_sizes={"DLT": 0.05})
    t = r["tolerances"]
    assert t["sizes"] == {"DLR": 0.025, "DLT": 0.05, "DSY": 0.025} and t["given"] == {"DLT": 0.05}
    assert t["compensators"] == ["DLZ S3"] and "default" in t["from"]
    assert by_version(r)["calm"]["as_built"]["worst"] == pytest.approx(0.05 + 2 * 0.05)
    assert factory.instances[1].commands.count("DLT S1 0.05") == 2


def test_a_default_that_differs_between_versions_is_made_the_same(lab):
    engine, factory = lab(VERSIONS)
    kinds = iter([0.025, 0.1])

    class Varying(dict):
        def items(self):
            return {"DLT": next(kinds)}.items()
    make = engine._com_factory

    def varying(handler):
        fake = make(handler)
        fake.defaults = Varying()
        return fake
    engine._com_factory = varying
    r = rank(engine, "sharp", "calm")
    assert r["tolerances"]["sizes"] == {"DLT": 0.025} and by_version(r)["calm"]["as_built"]["worst"] == pytest.approx(0.10)


def test_the_tolerances_of_one_version_for_all(lab):
    own = {("DLT", 1): 0.1}
    engine, factory = lab({"mine": {"rms": waves(0.05), "spread": 0.05, "sizes": own, "compensators": ["DLZ S3"]},
                           "other": {"spread": 0.02, "sizes": {}, "compensators": []}})
    r = rank(engine, "mine", "other", tolerances_from="mine")
    assert "mine" in r["tolerances"]["from"] and r["tolerances"]["list"] == ["DLT S1 0.1"]
    assert by_version(r)["other"]["as_built"]["worst"] == pytest.approx(0.05 + 4 * 0.02)
    assert not any("DEF TOL" in c for c in factory.instances[1].commands)
    r = rank(engine, "mine", "other", tolerances_from="other")
    assert r["ok"] is False and "no tolerances" in r["error_detail"]


def test_a_version_that_cannot_be_ranked_is_listed_with_the_reason(lab):
    engine, factory = lab({**VERSIONS, "ragged": {"rms": waves(-1.0), "spread": 9.0}})
    (snapshots._dir(engine) / "middle.len").write_bytes(b"broken")
    r = rank(engine, "sharp", "ragged", "middle", "calm")
    rows = by_version(r)
    assert r["ok"] and [v["version"] for v in r["versions"]][:2] == ["calm", "sharp"] and len(r["versions"]) == 4
    assert rows["ragged"]["nominal_rank"] is None and "calculation failed" in rows["ragged"]["not_ranked"]["nominal"]
    assert rows["middle"]["as_built_rank"] is None and "could not be opened" in rows["middle"]["not_ranked"]["as_built"]
    assert (rows["sharp"]["nominal_rank"], rows["calm"]["nominal_rank"]) == (1, 2)


def test_a_failed_tolerance_analysis_leaves_the_nominal_rank(lab):
    engine, _ = lab(VERSIONS)
    make = engine._com_factory

    def failing(handler):
        fake = make(handler)
        fake.tor_error = "Error: Ray failure in tolerance analysis"
        return fake
    engine._com_factory = failing
    r = rank(engine, "sharp", "calm")
    row = by_version(r)["sharp"]
    assert row["nominal_rank"] == 1 and row["as_built_rank"] is None and "Ray failure" in row["not_ranked"]["as_built"]
    assert "as_built" not in row and r["best_as_built"] is None


def test_the_measures_asked_for(lab):
    engine, _ = lab({"a": {"mtf": {(1, 3, 40.0, 90): 0.2}}, "b": {"mtf": {(1, 2, 40.0, 0): 0.4}}})
    r = rank(engine, "a", "b", measures=[{"quantity": "mtf", "frequency": 40}, {"quantity": "rms_wavefront"}])
    a = by_version(r)["a"]
    assert (a["nominal_rank"], by_version(r)["b"]["nominal_rank"]) == (2, 1)
    assert a["nominal"]["measures"][0] == {"measure": "mtf 40", "value": 0.2, "worst": {"field": 3, "azimuth": "tan"}}
    assert a["nominal"]["measures"][1]["measure"] == "rms_wavefront" and "mtf 40" in r["ranked_by"]["nominal"]


def test_the_spec_sheet_is_used_when_there_is_one(lab):
    engine, _ = lab(VERSIONS)
    assert requirements.set_requirements(engine, [{"quantity": "rms_wavefront", "max": 0.045}])["ok"]
    r = rank(engine, "sharp", "calm", "middle")
    rows = by_version(r)
    assert [rows[v]["nominal"]["verdict"] for v in ("sharp", "middle", "calm")] == ["pass", "pass", "fail"]
    assert [rows[v]["nominal_rank"] for v in ("sharp", "middle", "calm")] == [1, 2, 3]
    assert "spec sheet" in r["ranked_by"]["nominal"]
    assert rows["calm"]["nominal"]["failed"] == ["rms_wavefront"]
    r = rank(engine, "sharp", "calm", measures=[{"quantity": "strehl"}])
    assert "verdict" not in by_version(r)["calm"]["nominal"]  # what the caller names comes first


def test_the_current_lens_and_a_pattern(lab):
    engine, factory = lab({"s-01": VERSIONS["sharp"], "s-02": VERSIONS["calm"]})
    factory.last.spread, factory.last.rms = 0.01, waves(0.01)
    r = rank(engine, "s-*", include_current=True)
    assert [v["version"] for v in r["versions"]] == ["(current lens)", "s-02", "s-01"]


def test_equal_versions_share_a_rank(lab):
    engine, _ = lab({"a": VERSIONS["calm"], "b": {}, "c": VERSIONS["sharp"]})
    rows = by_version(rank(engine, "a", "b", "c"))
    assert (rows["a"]["as_built_rank"], rows["b"]["as_built_rank"], rows["c"]["as_built_rank"]) == (1, 1, 3)


def test_versions_that_are_not_alike_are_pointed_out(lab):
    engine, _ = lab({"a": VERSIONS["calm"], "b": {"fy": [0.0, 7.0, 10.0]}})
    assert any("b" in w and "fields" in w for w in rank(engine, "a", "b")["warnings"])


@pytest.mark.parametrize("changes, message", [
    ({"criterion": "mtf"}, "frequency"),
    ({"tolerance_sizes": {"DLT": -1}}, "DLT"),
    ({"tolerance_sizes": {"DEL S1": 1}}, "DEL S1"),
    ({"tolerance_sizes": {"DLT": 1}, "tolerances_from": "a"}, "not both"),
    ({"tolerances_from": "z"}, "'z'"),
    ({"measures": [{"quantity": "efl"}]}, "efl"),
    ({"measures": [{"quantity": "mtf"}]}, "frequency"),
])
def test_bad_questions(lab, changes, message):
    engine, factory = lab({"a": {}, "b": {}})
    r = rank(engine, "a", "b", **changes)
    assert r["ok"] is False and message in r["error_detail"] and len(factory.instances) == 1


def test_one_version_is_no_ranking(lab):
    engine, _ = lab({"a": {}})
    assert "two" in rank(engine, "a")["error_detail"] and rank(engine, "a", "zz")["ok"] is False


def test_a_long_ranking_is_collected_by_the_same_call(lab, monkeypatch):
    engine, _ = lab(VERSIONS)
    real, gate = ranking.tolerance.run, []

    def slow(*args, **kwargs):
        import time
        while len(gate) < 1:
            time.sleep(0.02)
        return real(*args, **kwargs)
    monkeypatch.setattr(ranking.tolerance, "run", slow)
    r = rank(engine, "sharp", "calm", wait_s=0.3)
    assert r["ok"] and r["executing"] is True and "same arguments" in r["hint"] and r["done"] == 0 and r["of"] == 2
    other = rank(engine, "sharp", "middle", wait_s=0)
    assert other["ok"] is False and "in progress" in other["error_detail"]
    gate.append(1)
    r = rank(engine, "sharp", "calm", wait_s=20)
    assert r["executing"] is False and r["best_as_built"] == "calm"


def test_a_ranking_can_be_stopped_and_keeps_what_it_has(lab, monkeypatch):
    engine, factory = lab(VERSIONS)
    real, calls = ranking.tolerance.run, []

    def hangs_second(own, *args, **kwargs):
        calls.append(1)
        return real(own, *args, **kwargs) if len(calls) == 1 else own.command("HANG")
    monkeypatch.setattr(ranking.tolerance, "run", hangs_second)
    assert rank(engine, "sharp", "calm", "middle", wait_s=0.8)["executing"]
    r = rank(engine, "sharp", "calm", "middle", stop=True)
    rows = by_version(r)
    assert r["executing"] is False and rows["sharp"]["as_built_rank"] == 1
    assert "stopped" in rows["middle"]["not_ranked"]["as_built"] and factory.instances[1].killed.is_set()
    assert engine.evaluate("(EFL)")["value"] == 50.0


def test_a_codev_that_dies_costs_one_version(lab, monkeypatch):
    engine, factory = lab(VERSIONS)
    real, calls = ranking.tolerance.run, []

    def dies_first(own, *args, **kwargs):
        calls.append(1)
        if len(calls) == 1:
            factory.last.EvaluateExpression = factory.last.Command = factory.last._gone
            return own.evaluate("(EFL)")
        return real(own, *args, **kwargs)
    monkeypatch.setattr(ranking.tolerance, "run", dies_first)
    rows = by_version(rank(engine, "sharp", "calm", "middle"))
    assert "stopped unexpectedly" in rows["sharp"]["not_ranked"]["as_built"]
    assert (rows["calm"]["as_built_rank"], rows["middle"]["as_built_rank"]) == (1, 2)


def test_no_second_seat(lab):
    engine, factory = lab(VERSIONS)
    factory.starts_fail = 1
    r = rank(engine, "sharp", "calm")
    assert r["ok"] is False and "release_session" in r["error_detail"]
    r = rank(engine, "sharp", "calm", release_session=True)
    assert r["ok"] and r["session_released"] == "auto-idle-1" and factory.instances[0].stopped
