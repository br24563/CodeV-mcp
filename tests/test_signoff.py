"""Every new commit carries a DCO sign-off by its author (#29).

scripts/check_signoff.py lists the commits a push or pull request adds that
lack a `Signed-off-by` line with the author's own email. Commits up to the
last one made before sign-offs were enforced are exempt.
"""

import importlib.util
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def check():
    spec = importlib.util.spec_from_file_location("check_signoff", ROOT / "scripts" / "check_signoff.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def repo(tmp_path):
    def git(*args):
        return subprocess.run(["git", *args], cwd=tmp_path, check=True, capture_output=True, text=True).stdout.strip()

    git("init", "-q")
    git("config", "user.name", "Ada Author")
    git("config", "user.email", "ada@example.com")
    git("config", "commit.gpgsign", "false")

    def commit(message, signoff=None):
        (tmp_path / "f.txt").write_text(message, encoding="utf-8")
        git("add", "f.txt")
        body = message if signoff is None else f"{message}\n\nSigned-off-by: {signoff}"
        git("commit", "-q", "-m", body)
        return git("rev-parse", "HEAD")

    return tmp_path, commit


def test_signed_commits_pass(check, repo):
    path, commit = repo
    base = commit("start", "Ada Author <ada@example.com>")
    head = commit("work", "Ada Author <ada@example.com>")
    assert check.unsigned(base, head, cwd=path) == []


def test_a_commit_without_a_signoff_is_named(check, repo):
    path, commit = repo
    base = commit("start", "Ada Author <ada@example.com>")
    bad = commit("forgot")
    head = commit("later", "Ada Author <ada@example.com>")
    assert [c["sha"] for c in check.unsigned(base, head, cwd=path)] == [bad]


def test_a_signoff_by_someone_else_does_not_count(check, repo):
    path, commit = repo
    base = commit("start", "Ada Author <ada@example.com>")
    head = commit("work", "Bob Other <bob@example.com>")
    assert [c["sha"] for c in check.unsigned(base, head, cwd=path)] == [head]


def test_email_case_does_not_matter(check, repo):
    path, commit = repo
    base = commit("start", "Ada Author <ada@example.com>")
    head = commit("work", "Ada Author <Ada@Example.COM>")
    assert check.unsigned(base, head, cwd=path) == []


def test_commits_before_enforcement_are_exempt(check, repo):
    path, commit = repo
    old = commit("old, unsigned")
    head = commit("new", "Ada Author <ada@example.com>")
    # No base (a new branch or tag): only commits after the exempt one count.
    assert check.unsigned(None, head, cwd=path, exempt_through=old) == []
    assert [c["sha"] for c in check.unsigned(None, head, cwd=path, exempt_through=None)] == [old]


def test_a_zero_or_unknown_base_falls_back_to_the_exemption(check, repo):
    path, commit = repo
    old = commit("old, unsigned")
    head = commit("new", "Ada Author <ada@example.com>")
    for base in ("0" * 40, "deadbeef" * 5):
        assert check.unsigned(base, head, cwd=path, exempt_through=old) == []


def test_main_history_is_signed_since_enforcement(check):
    assert check.unsigned(None, "HEAD", cwd=ROOT) == []


def test_ci_runs_the_check_on_pushes_and_pull_requests():
    text = (ROOT / ".github" / "workflows" / "signoff.yml").read_text(encoding="utf-8")
    assert "scripts/check_signoff.py" in text and "pull_request" in text and "push" in text
    assert "fetch-depth: 0" in text


def test_ci_unit_tests_see_the_whole_history():
    # In a shallow clone, a pull request's merge commit has no parents, so it looks like an unsigned commit.
    text = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    unit = text.split("\n  unit:")[1].split("\n  package:")[0]
    assert "fetch-depth: 0" in unit
