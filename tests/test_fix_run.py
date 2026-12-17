"""Tests for lib/fix.sh: each runs against a temporary store, a main checkout in a temporary folder whose origin is out
of reach, since the fix reads and moves only local branches, and a stand-in for claude that can act as the agent. A
failing head's checks are rows in the store with their logs."""

import json
import os
import signal
import subprocess
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_work_scripts import LIB, REPO, SIGNED, UNIT, Desk, damage_index, git  # noqa: E402

BRANCH = "agent/chore-tidy-20261111-1200"
LOG = f" (log: `journalctl --user -u {UNIT}`)"
# A failed local check's log, as lib/checks.py writes it.
FAILED_LOG = "== Run test\nFAILED test_parse - AssertionError: 1 != 2\nThe check failed.\n"
# The agent resolves the conflicts in its own favor, as a stand-in for reading both sides, and commits the merge.
RESOLVE = "git checkout -q --ours . && git add -A && git commit -q --no-edit"


class FixTest(Desk):
    def setUp(self):
        super().setUp()
        (self.main / ".agent-desk.json").write_text(json.dumps({"resources": {
            "needGB": {"fix": 0}, "reserveGB": 0, "maxMemoryPressure": 100}}))
        self.dest = self.worktree(BRANCH.removeprefix("agent/"))

    def commit(self, text, message):
        (self.main / "notes.txt").write_text(text)
        git("add", "notes.txt", cwd=self.main)
        git("commit", "-q", "-m", message, cwd=self.main)

    def review_of(self, conflicting=True, branch=BRANCH):
        """A review of a local branch that changed notes.txt, and a local main that changed it too, or another file, with
        origin out of reach."""
        self.commit("first\n", "notes")
        git("checkout", "-q", "-b", branch, cwd=self.main)
        self.commit("from the branch\n", "branch side")
        git("checkout", "-q", "main", cwd=self.main)
        if conflicting:
            self.commit("from main\n", "main side")
        else:
            (self.main / "other.txt").write_text("more\n")
            git("add", "other.txt", cwd=self.main)
            git("commit", "-q", "-m", "elsewhere", cwd=self.main)
        self.lose_origin()
        return self.store.create(REPO, "review", "Tidy", branch=branch)

    def fix(self, review, agent=None):
        return self.run_lib("fix.sh", str(review), **({"FAKE_AGENT": agent} if agent else {}))

    def prompt(self):
        args = self.claude_args()
        return "\n".join(args[2:args.index("--permission-mode")])

    def test_a_conflicting_review_gets_an_agent_that_resolves_it(self):
        review = self.review_of()
        result = self.fix(review, RESOLVE)
        self.assertEqual(result.returncode, 0, result.stderr)
        prompt, opener = self.prompt(), self.unattended("review", review)
        self.assertTrue(prompt.startswith(f"{opener}\n\nReview #{review}, of the branch {BRANCH} "
                                          "checked out in this directory, conflicts with its base, main."), prompt)
        self.assertIn("with conflicts in:\n\n- notes.txt\n", prompt)
        self.assertIn("A merge of main into it is in progress here", prompt)
        self.assertIn("the commits on main that touch each conflicted file", prompt)
        self.assertIn("so the commit reaches the review without a push", prompt)
        self.assertNotIn("origin", prompt)
        self.assertIn(f"`agent-desk review view {review}`", prompt)
        self.assertEqual(prompt.count("agent-desk review comment"), 1)
        self.assertNotIn("gh", prompt.split())
        self.assertNotIn("<!-- agent-desk -->", prompt)
        session = self.claude_args()[self.claude_args().index("--session-id") + 1]
        self.assertEqual(self.notes(review), [
            ("desk", f"An agent started resolving the conflicts with main on `{BRANCH}`{LOG}. To take over, run "
                     f"`claude --resume {session}` in `{self.dest}`.{SIGNED}"),
            ("desk", f"The agent resolved the conflicts with main on `{BRANCH}`{LOG}.{SIGNED}"),
        ])
        git("merge-base", "--is-ancestor", "main", BRANCH, cwd=self.main)
        self.assertEqual(self.gh_log.read_text().strip(), "")

    def test_a_conflicting_review_uses_codex_to_finish_the_merge(self):
        review = self.review_of()
        env = self.codex_fake()
        result = self.run_lib("fix.sh", str(review), FAKE_AGENT=RESOLVE, AGENT_DESK_ISSUE_RUNNER="codex", **env)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("A merge of main into it is in progress here", self.codex_log.read_text())
        self.assertIn("Codex session ID is in the run log", self.notes(review)[0][1])
        git("merge-base", "--is-ancestor", "main", BRANCH, cwd=self.main)
        self.assertEqual(self.claude_args(), [])

    def test_a_fix_bills_its_account(self):
        for account in ("subscription", "api"):
            with self.subTest(account):
                review = self.review_of(branch=f"{BRANCH}-{account}")
                result = self.run_lib("fix.sh", str(review), **self.billing(account, RESOLVE))
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assert_billed(account, result)
                git("checkout", "-q", "main", cwd=self.main)

    def test_a_conflict_beside_a_folder_both_sides_changed_gets_an_agent(self):
        # git 2.56's `merge-tree --write-tree --quiet` exits 0 on this pair, though the full merge conflicts in notes.txt.
        (self.main / "t").mkdir()
        for name in ("x.txt", "y.txt"):
            (self.main / "t" / name).write_text(f"{name}\n")
        git("add", "t", cwd=self.main)
        git("commit", "-q", "-m", "folder", cwd=self.main)
        self.commit("first\n", "notes")
        git("checkout", "-q", "-b", BRANCH, cwd=self.main)
        (self.main / "t" / "y.txt").write_text("from the branch\n")
        git("add", "t", cwd=self.main)
        self.commit("from the branch\n", "branch side")
        git("checkout", "-q", "main", cwd=self.main)
        (self.main / "t" / "x.txt").write_text("from main\n")
        git("add", "t", cwd=self.main)
        self.commit("from main\n", "main side")
        self.lose_origin()
        review = self.store.create(REPO, "review", "Tidy", branch=BRANCH)
        result = self.fix(review, RESOLVE)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("with conflicts in:\n\n- notes.txt\n", self.prompt())
        git("merge-base", "--is-ancestor", "main", BRANCH, cwd=self.main)

    def test_an_agent_that_leaves_the_conflicts_fails_and_the_merge_is_aborted(self):
        review = self.review_of()
        result = self.fix(review)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(self.notes(review)[-1],
                         ("desk", f"The agent couldn't resolve the conflicts with main on `{BRANCH}`{LOG}.{SIGNED}"))
        self.assertEqual(git("status", "--porcelain", cwd=self.dest), "")

    def test_an_agent_that_resolves_the_conflicts_and_stops_early_says_so_and_exits_stopped(self):
        review = self.review_of()
        result = self.run_lib("fix.sh", str(review), FAKE_AGENT=RESOLVE, **self.stopped_early("just test"))
        self.assertEqual(result.returncode, 75, result.stderr)
        self.assertEqual(self.notes(review)[-1], (
            "desk", f"The agent resolving the conflicts with main on `{BRANCH}` stopped early: it ended its turn while "
                    f"`just test` still ran, so the run stopped it{LOG}. Any commit it made is on `{BRANCH}`.{SIGNED}"))
        git("merge-base", "--is-ancestor", "main", BRANCH, cwd=self.main)

    def test_an_agent_that_stops_early_before_resolving_says_stopped_rather_than_failed(self):
        review = self.review_of()
        head = git("rev-parse", BRANCH, cwd=self.main)
        result = self.run_lib("fix.sh", str(review), **self.stopped_early("just test"))
        self.assertEqual(result.returncode, 75, result.stderr)
        self.assertTrue(self.notes(review)[-1][1].startswith(
            f"The agent resolving the conflicts with main on `{BRANCH}` stopped early: it ended its turn while "
            f"`just test` still ran"))
        # The merge the agent left unfinished is aborted, and the branch stays where it was.
        self.assertEqual(git("status", "--porcelain", cwd=self.dest), "")
        self.assertEqual(git("rev-parse", BRANCH, cwd=self.main), head)

    def test_a_review_that_merges_cleanly_with_passing_checks_needs_no_fix(self):
        review = self.review_of(conflicting=False)
        result = self.fix(review)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f"Review #{review} no longer conflicts with main, and no check fails on its head.",
                      result.stdout)
        self.assertEqual(self.notes(review), [])
        self.assertEqual(self.claude_args(), [])
        self.assertFalse(self.dest.exists())

    def failed_check(self, head, recheck=False):
        """A failed check of `head` with its log, a re-check after main moved when `recheck` is set."""
        log = self.root / "check.log"
        log.write_text(FAILED_LOG)
        if recheck:
            self.store.check_ended(self.store.check_queue(REPO, BRANCH, head), "passed")
        check = self.store.check_queue(REPO, BRANCH, head, "main", git("rev-parse", "main", cwd=self.main),
                                       recheck=recheck)
        self.store.check_started(check, log)
        self.store.check_ended(check, "failed")
        return log

    def test_a_review_whose_checks_fail_gets_an_agent_with_their_errors(self):
        review = self.review_of(conflicting=False)
        head = git("rev-parse", BRANCH, cwd=self.main)
        self.store.review_update(REPO, review, head_sha=head)
        log = self.failed_check(head, recheck=True)
        agent = "echo fixed >notes.txt && git commit -q -am adapt"
        result = self.fix(review, agent)
        self.assertEqual(result.returncode, 0, result.stderr)
        prompt = self.prompt()
        self.assertTrue(prompt.startswith(f"{self.unattended('review', review)}\n\nReview #{review}, "), prompt)
        self.assertIn(f"test failed: {log}\n\nFAILED test_parse - AssertionError: 1 != 2\n", prompt)
        self.assertNotIn("The check failed.", prompt)
        self.assertNotIn("view", self.gh_log.read_text())
        self.assertIn(f"`agent-desk review view {review}`", prompt)
        self.assertNotIn("origin", prompt)
        self.assertEqual(git("log", "-1", "--format=%s", BRANCH, cwd=self.main), "adapt")
        self.assertEqual(self.notes(review)[-1],
                         ("desk", f"The agent adapted `{BRANCH}` to main and committed, which runs its checks again"
                                  f"{LOG}.{SIGNED}"))
        self.assertIn("passed its checks until its base, main, merged into it", prompt)

    def test_a_review_whose_own_check_failed_gets_an_agent_that_fixes_its_change(self):
        review = self.review_of(conflicting=False)
        head = git("rev-parse", BRANCH, cwd=self.main)
        log = self.failed_check(head)
        result = self.fix(review, "echo fixed >notes.txt && git commit -q -am mend")
        self.assertEqual(result.returncode, 0, result.stderr)
        prompt, opener = self.prompt(), self.unattended("review", review)
        self.assertTrue(prompt.startswith(f"{opener}\n\nReview #{review}, of the branch {BRANCH} "
                                          "checked out in this directory, fails its checks: the desk checked its head "
                                          "merged with its base, main."), prompt)
        self.assertIn(f"test failed: {log}\n\nFAILED test_parse - AssertionError: 1 != 2\n", prompt)
        self.assertIn("Fix the review's change so the checks pass.", prompt)
        self.assertNotIn("Adapt the review's change", prompt)
        self.assertEqual(git("log", "-1", "--format=%s", BRANCH, cwd=self.main), "mend")
        self.assertIn(("desk", f"An agent started fixing the checks that fail on `{BRANCH}`{LOG}."),
                      [(who, text.split(" To take over")[0]) for who, text in self.notes(review)])
        self.assertEqual(self.notes(review)[-1],
                         ("desk", f"The agent fixed `{BRANCH}` and committed, which runs its checks again{LOG}."
                                  f"{SIGNED}"))

    def test_an_agent_that_leaves_its_own_failed_checks_unfixed_fails(self):
        review = self.review_of(conflicting=False)
        self.failed_check(git("rev-parse", BRANCH, cwd=self.main))
        result = self.fix(review, "true")
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertEqual(self.notes(review)[-1][1].split(";")[0],
                         f"The agent couldn't make `{BRANCH}`'s checks pass{LOG}")

    def test_checks_that_fail_after_a_conflict_fix_tell_the_agent_the_conflict_is_resolved(self):
        review = self.review_of(conflicting=False)
        head = git("rev-parse", BRANCH, cwd=self.main)
        log = self.root / "check.log"
        log.write_text(FAILED_LOG)
        check = self.store.check_queue(REPO, BRANCH, head)
        self.store.check_started(check, log)
        self.store.check_ended(check, "failed")
        # The merge queue holds the review for a fix of what main broke, after a fix resolved its conflicts.
        queue = self.root / "state" / "agent-desk" / "merges" / f"{REPO.replace('/', '__')}.json"
        queue.parent.mkdir(parents=True, exist_ok=True)
        queue.write_text(json.dumps({"queue": [{"pr": review, "brokenHead": head, "passed": True, "conflicted": True}],
                                     "dropped": []}))
        result = self.fix(review, "echo fixed >notes.txt && git commit -q -am adapt")
        self.assertEqual(result.returncode, 0, result.stderr)
        prompt = self.prompt()
        self.assertIn("an earlier fix resolved the conflicts by merging main into it.\nThe conflict is resolved, and "
                      "the branch's checks, which passed before, fail since", prompt)
        self.assertIn(f"test failed: {log}\n\nFAILED test_parse - AssertionError: 1 != 2\n", prompt)
        self.assertNotIn("passed its checks until", prompt)

    def checked_out(self):
        """The review's worktree, made before the fix runs, as a work run leaves it."""
        git("worktree", "add", "-q", str(self.dest), BRANCH, cwd=self.main)
        return self.dest

    def test_a_worktree_with_only_untracked_screenshots_gets_its_fix(self):
        review = self.review_of(conflicting=False)
        self.failed_check(git("rev-parse", BRANCH, cwd=self.main))
        shots = self.checked_out() / ".shots"
        shots.mkdir()
        (shots / "board.png").write_bytes(b"png")
        result = self.fix(review, "echo fixed >notes.txt && git commit -q -am mend")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Stage the files you changed by name, never with git add -A", self.prompt())
        self.assertEqual(git("log", "-1", "--format=%s", BRANCH, cwd=self.main), "mend")
        self.assertNotIn(".shots/board.png", git("ls-tree", "-r", "--name-only", BRANCH, cwd=self.main))
        self.assertTrue((shots / "board.png").exists())
        self.assertEqual(self.notes(review)[-1],
                         ("desk", f"The agent fixed `{BRANCH}` and committed, which runs its checks again{LOG}."
                                  f"{SIGNED}"))

    def test_a_conflicting_review_whose_worktree_holds_untracked_files_gets_its_fix(self):
        review = self.review_of()
        (self.checked_out() / "shot.png").write_bytes(b"png")
        result = self.fix(review, "git checkout -q --ours . && git add notes.txt && git commit -q --no-edit")
        self.assertEqual(result.returncode, 0, result.stderr)
        git("merge-base", "--is-ancestor", "main", BRANCH, cwd=self.main)
        self.assertEqual(git("status", "--porcelain", cwd=self.dest), "?? shot.png")

    def test_a_worktree_with_changes_to_tracked_files_stops_the_fix_with_a_note(self):
        review = self.review_of(conflicting=False)
        self.failed_check(git("rev-parse", BRANCH, cwd=self.main))
        dest = self.checked_out()
        (dest / "notes.txt").write_text("half done\n")
        (dest / "shot.png").write_bytes(b"png")
        result = self.fix(review, "git commit -q -am sweep")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.claude_args(), [])
        self.assertEqual(self.notes(review), [
            ("desk", f"The fix didn't start: `{dest}` has uncommitted changes to `notes.txt`. Commit or drop them, then "
                     f"press Fix.{LOG}{SIGNED}")])
        self.assertEqual(git("log", "-1", "--format=%s", BRANCH, cwd=self.main), "branch side")

    def test_a_worktree_whose_changes_git_cant_read_stops_the_fix_with_a_note(self):
        review = self.review_of(conflicting=False)
        self.failed_check(git("rev-parse", BRANCH, cwd=self.main))
        dest = self.checked_out()
        damage_index(dest)
        result = self.fix(review, "git commit -q -am sweep")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("fatal: index file corrupt", result.stderr)
        self.assertEqual(self.claude_args(), [])
        self.assertEqual(self.notes(review), [
            ("desk", f"The fix didn't start: git can't read the changes in `{dest}`. Repair it there, then press Fix."
                     f"{LOG}{SIGNED}")])

    def test_a_worktree_with_many_changed_files_names_the_first_three(self):
        review = self.review_of(conflicting=False)
        self.failed_check(git("rev-parse", BRANCH, cwd=self.main))
        dest = self.checked_out()
        for name in ("a.txt", "b.txt", "c.txt", "d.txt", "e.txt"):
            (dest / name).write_text("new\n")
        git("add", ".", cwd=dest)
        self.assertEqual(self.fix(review).returncode, 0)
        self.assertIn(f"`{dest}` has uncommitted changes to `a.txt`, `b.txt`, `c.txt` and 2 more.",
                      self.notes(review)[-1][1])

    def test_a_merge_in_progress_stops_the_fix_with_a_note(self):
        review = self.review_of()
        dest = self.checked_out()
        subprocess.run(["git", "merge", "-q", "main"], cwd=dest, capture_output=True)
        result = self.fix(review, RESOLVE)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.claude_args(), [])
        self.assertEqual(self.notes(review), [
            ("desk", f"The fix didn't start: a merge is in progress in `{dest}`. Finish it or run `git merge --abort` "
                     f"there, then press Fix.{LOG}{SIGNED}")])
        git("rev-parse", "-q", "--verify", "MERGE_HEAD", cwd=dest)

    def test_a_process_in_the_worktree_stops_the_fix_with_a_note(self):
        review = self.review_of()
        dest = self.checked_out()
        holder = subprocess.Popen(["sleep", "60"], cwd=dest)
        self.addCleanup(holder.wait)
        self.addCleanup(holder.kill)
        result = self.fix(review, RESOLVE)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.claude_args(), [])
        note = self.notes(review)[-1][1]
        self.assertTrue(note.startswith(f"The fix didn't start: a process works in `{dest}`: {holder.pid} sleep 60"),
                        note)
        self.assertIn(f"Press Fix once it ends.{LOG}", note)

    def test_a_fix_stopped_mid_merge_leaves_no_merge_in_the_worktree(self):
        review = self.review_of()
        head = git("rev-parse", BRANCH, cwd=self.main)
        # systemd stops a cancelled or timed-out unit with SIGTERM to each of its processes.
        run = subprocess.Popen(["bash", str(LIB / "fix.sh"), str(review)], cwd=self.main,
                               env={**self.env, "FAKE_AGENT": "sleep 60"}, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, start_new_session=True)
        self.addCleanup(lambda: run.poll() is None and os.killpg(run.pid, signal.SIGKILL))
        deadline = time.monotonic() + 30
        while not self.claude_args() and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertTrue(self.claude_args(), "the agent never started")
        self.assertEqual(git("status", "--porcelain", cwd=self.dest), "UU notes.txt")
        os.killpg(run.pid, signal.SIGTERM)
        self.assertNotEqual(run.wait(timeout=30), 0)
        merging = subprocess.run(["git", "rev-parse", "-q", "--verify", "MERGE_HEAD"], cwd=self.dest)
        self.assertNotEqual(merging.returncode, 0)
        self.assertEqual(git("status", "--porcelain", cwd=self.dest), "")
        self.assertEqual(git("rev-parse", BRANCH, cwd=self.main), head)

    def test_a_merged_review_needs_no_fix(self):
        review = self.review_of()
        self.store.merge(REPO, review, git("rev-parse", "HEAD", cwd=self.main))
        result = self.fix(review)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f"Review #{review} is merged.", result.stdout)
        self.assertEqual(self.claude_args(), [])

    def test_a_branch_outside_agent_is_refused(self):
        review = self.review_of(branch="feature/tidy")
        result = self.fix(review)
        self.assertEqual(result.returncode, 2)
        self.assertIn(f"Review #{review} is from feature/tidy", result.stderr)

    def test_a_review_the_store_lacks_stops_the_fix(self):
        result = self.fix(40)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("has no review #40", result.stderr)
        self.assertEqual(self.claude_args(), [])


if __name__ == "__main__":
    unittest.main()
