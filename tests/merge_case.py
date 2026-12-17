"""The test base the tests of agent-desk/lib/merges.py share, which ticks the merge queue against temporary git
repositories and a temporary store."""

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))

import fixes  # noqa: E402
import merges  # noqa: E402
import store  # noqa: E402

NOW = 1_800_000_000
REPO = "owner/repo"


def git(where, *args):
    return subprocess.run(["git", "-C", str(where), *args], check=True, capture_output=True, text=True).stdout.strip()


class GitCase(unittest.TestCase):
    """
    A main checkout with a file on main, a temporary store, and a fixes ledger of its own. Each review is a commit on
    an agent branch, in a worktree beside the checkout when the test asks for one.
    """

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        (self.root / "gitconfig").write_text("[user]\n\tname = Tester\n\temail = t@example.com\n"
                                             "[init]\n\tdefaultBranch = main\n[commit]\n\tgpgsign = false\n")
        for patcher in (mock.patch.dict(os.environ, {"GIT_CONFIG_GLOBAL": str(self.root / "gitconfig"),
                                                     "GIT_CONFIG_NOSYSTEM": "1"}),
                        mock.patch.object(fixes, "STATE", self.root / "fixes")):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.main = self.root / "repo"
        subprocess.run(["git", "init", "-q", str(self.main)], check=True)
        self.commit(self.main, {"shared.txt": "one\ntwo\nthree\n"}, "start")
        self.desk = store.Store(self.root / "desk.sqlite")
        self.addCleanup(self.desk.close)
        self.said = []
        self.now = NOW

    def commit(self, where, files, message):
        for name, text in files.items():
            (Path(where) / name).write_text(text)
            git(where, "add", name)
        git(where, "commit", "-q", "-m", message)
        return git(where, "rev-parse", "HEAD")

    def review(self, slug, files, worktree=False, base="main"):
        """A review of agent/<slug>, one commit off <base> that writes `files`, and the branch's folder."""
        branch = f"agent/{slug}"
        if worktree:
            where = self.root / f"repo-{slug}"
            git(self.main, "worktree", "add", "-q", "-b", branch, str(where), base)
        else:
            where = self.root / f"scratch-{slug}"
            git(self.main, "worktree", "add", "-q", "-b", branch, str(where), base)
        self.commit(where, files, f"work on {slug}")
        if not worktree:
            git(self.main, "worktree", "remove", str(where))
        return self.desk.create(REPO, "review", f"Work on {slug}", branch=branch, base=base), where

    def move_main(self, files):
        """A commit on main, made in the main checkout as a person would."""
        return self.commit(self.main, files, "main moves")

    def head(self, branch):
        return git(self.main, "rev-parse", f"refs/heads/{branch}")

    def finish(self, branch, status="passed", head=None, log=None, rerun=False):
        """Ends the check of the branch's head, queuing one first when none waits, with `log` as its log, and returns
        the check's number. With `rerun`, a first attempt queues a second, as lib/checks.py has it."""
        head = head or self.head(branch)
        waiting = [row for row in self.desk.checks(("queued", "running"), REPO, branch) if row["head_sha"] == head]
        number = waiting[-1]["id"] if waiting else self.desk.check_queue(REPO, branch, head)
        path = self.root / f"check-{number}.log"
        if log is not None:
            path.write_text(log)
        self.desk.check_started(number, path)
        self.desk.check_ended(number, status, rerun=rerun)
        return number

    def queue(self, *numbers):
        return {"queue": [{"pr": number, "added": NOW} for number in numbers], "dropped": []}

    def tick(self, state, testing=True, chosen=None):
        self.at = merges.Tick(self.desk, REPO, self.main, self.now, self.said.append, chosen, testing=testing)
        merges.tick(self.at, state)
        return state

    def merged_sha(self, number):
        return self.desk.item(REPO, number)["mergeCommit"]["oid"]
