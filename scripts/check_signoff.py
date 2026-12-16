"""Fail if a push or pull request adds a commit without its author's DCO sign-off.

    python scripts/check_signoff.py BASE HEAD

Checks the commits reachable from HEAD but not from BASE (merges are skipped).
A commit passes when its message has a ``Signed-off-by: Name <email>`` line
whose email is the commit author's (case ignored). Commits up to and
including LAST_EXEMPT, the last one made before sign-offs were enforced, are
never checked: every one of them was written by the maintainer. A BASE that is
empty, all zeros (a new branch or tag) or unknown to this clone checks
everything after LAST_EXEMPT.
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

# "Prepare 0.2.1": every commit after it is signed off.
LAST_EXEMPT = "039a67c598d8f38c05f88eb17fbbffa8e4fd6e99"
_SIGNOFF = re.compile(r"^Signed-off-by:\s*.+?<([^>]+)>\s*$", re.M)
_DEFAULT = object()


def _git(cwd: Path | str, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, encoding="utf-8")


def _known(cwd: Path | str, rev: str | None) -> bool:
    return bool(rev) and set(rev) != {"0"} and _git(cwd, "cat-file", "-e", f"{rev}^{{commit}}").returncode == 0


def unsigned(base: str | None, head: str, cwd: Path | str = ".", exempt_through: object = _DEFAULT) -> list[dict]:
    """The commits in base..head that lack their author's sign-off, oldest first."""
    exempt = LAST_EXEMPT if exempt_through is _DEFAULT else exempt_through
    args = ["rev-list", "--no-merges", "--reverse", head]
    for stop in (base, exempt):
        if _known(cwd, stop):
            args.append(f"^{stop}")
    listed = _git(cwd, *args)
    if listed.returncode != 0:
        raise SystemExit(f"git rev-list failed: {listed.stderr.strip()}")
    missing = []
    for sha in listed.stdout.split():
        shown = _git(cwd, "show", "-s", "--format=%ae%x00%s%x00%B", sha).stdout
        author, subject, body = shown.split("\x00", 2)
        emails = {e.strip().casefold() for e in _SIGNOFF.findall(body)}
        if author.strip().casefold() not in emails:
            missing.append({"sha": sha, "author": author.strip(), "subject": subject.strip()})
    return missing


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("usage: check_signoff.py BASE HEAD", file=sys.stderr)
        return 2
    missing = unsigned(argv[0] or None, argv[1])
    if not missing:
        print("Every new commit is signed off by its author.")
        return 0
    for c in missing:
        print(f"{c['sha'][:7]} {c['subject']} (author {c['author']}): no Signed-off-by with the author's email")
    print("\nSign off with `git commit -s`; to fix existing commits, `git rebase --signoff <base>`. "
          "See CONTRIBUTING.md, 'Sign your commits (DCO)'.")
    return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
