"""Tests for agent-desk/lib/branch_mode.py, which holds a run in Queued while a session or the main checkout has its
branch, and a Branch mode run while its project's one checkout isn't free, through the dispatcher in lib/dispatch.py."""

import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import branch_mode  # noqa: E402
import dispatch  # noqa: E402
import pool_hold  # noqa: E402
from dispatch_case import REPO, GitCase  # noqa: E402


class CheckoutCase(GitCase):
    """A project whose pool holds one worktree, with no branch checked out."""

    def setUp(self):
        super().setUp()
        self.one = self.folder / "game-agent-1"
        self.git("worktree", "add", "-q", "--detach", str(self.one), "main")
        self.pool = self.checkout / ".git" / "agent-desk-pool"
        self.pool.mkdir()

    def in_one(self, *args):
        subprocess.run(["git", "-C", str(self.one), *args], capture_output=True, text=True, check=True)

    def retry(self):
        """Lets the dispatcher's retry of waiting requests come around."""
        self.time += dispatch.RETRY_SECONDS
        self.dispatcher.tick()

    def process(self, **options):
        """A process that lives until the test ends or kills it."""
        live = subprocess.Popen(["sleep", "60"], **options)
        self.addCleanup(live.wait)
        self.addCleanup(live.kill)
        return live


class TakenBranchTest(CheckoutCase):
    def test_a_run_waits_in_both_modes_while_a_session_holds_the_worktree_with_its_branch(self):
        self.in_one("checkout", "-q", "-b", "agent/issue-1")
        review = self.store.create(REPO, "review", "Change", branch="agent/issue-1")
        for mode in ("worktrees", "branch"):
            for kind, target in (("agent", "1"), ("fix", str(review))):
                with self.subTest(mode=mode, kind=kind):
                    self.configure({"worktree": {"mode": mode}})
                    session = self.process()
                    pool_hold.take(self.pool / "1.held", str(session.pid))
                    run = self.request(kind, target)
                    self.dispatcher.tick()
                    self.assertEqual(self.status(run), "requested")
                    gate, reason = self.waits(run)
                    self.assertEqual(gate, "slot")
                    self.assertTrue(reason.startswith(f"an interactive session ({session.pid} sleep 60"), reason)
                    self.assertTrue(reason.endswith(f") that holds {self.one}"), reason)
                    session.kill()
                    session.wait()
                    self.retry()
                    self.assertEqual(self.status(run), "running")
                    self.end(run)
                    self.dispatcher.tick()

    def test_a_session_holds_back_only_the_run_of_its_branch(self):
        self.in_one("checkout", "-q", "-b", "agent/issue-1")
        pool_hold.take(self.pool / "1.held", str(self.process().pid))
        run = self.request("agent", "2")
        self.dispatcher.tick()
        self.assertEqual(self.status(run), "running")

    def test_a_run_waits_while_the_main_checkout_has_its_branch(self):
        for mode in ("worktrees", "branch"):
            with self.subTest(mode=mode):
                self.configure({"worktree": {"mode": mode}})
                self.git("checkout", "-q", "-B", "agent/issue-1")
                run = self.request("agent", "1")
                self.dispatcher.tick()
                self.assertEqual(self.waits(run), ("slot", f"you to switch the main checkout, {self.checkout}, to "
                                                           "another branch: it has agent/issue-1 checked out"))
                self.git("checkout", "-q", "main")
                self.retry()
                self.assertEqual(self.status(run), "running")
                self.end(run)
                self.dispatcher.tick()


class BranchModeWaitTest(CheckoutCase):
    def setUp(self):
        super().setUp()
        self.configure({"worktree": {"mode": "branch"}})

    def test_a_run_waits_while_the_checkout_has_uncommitted_changes_and_starts_once_they_go(self):
        (self.one / "a.txt").write_text("changed\n")
        run = self.request("agent", "1")
        self.dispatcher.tick()
        self.assertEqual(self.status(run), "requested")
        self.assertEqual(self.waits(run), ("slot", f"branch mode: {self.one} has uncommitted changes to a.txt"))
        self.assertIn(f"Run {run} waits: its project is in Branch mode and {self.one} has uncommitted changes to "
                      "a.txt.", self.said)
        self.assertEqual(self.systemd.started, [])
        self.in_one("checkout", "-q", "--", "a.txt")
        self.retry()
        self.assertEqual(self.status(run), "running")

    def test_a_reason_names_three_changed_files_and_counts_the_rest(self):
        for name in ("b.txt", "c.txt", "d.txt", "e.txt"):
            (self.one / name).write_text("new\n")
            self.in_one("add", name)
        (self.one / "a.txt").write_text("changed\n")
        chore = self.request("chore", "audit")
        self.dispatcher.tick()
        self.assertEqual(self.waits(chore),
                         ("slot", f"branch mode: {self.one} has uncommitted changes to a.txt, b.txt, c.txt, and 2 more"))

    def test_a_run_on_the_branch_the_checkout_has_starts_there_with_its_changes(self):
        self.in_one("checkout", "-q", "-b", "agent/issue-1")
        (self.one / "a.txt").write_text("the last run's work\n")
        run, other = self.request("agent", "1"), self.request("agent", "2")
        self.dispatcher.tick()
        self.assertEqual(self.status(run), "running")
        self.end(run)
        self.dispatcher.tick()
        self.assertEqual(self.status(other), "requested")
        self.assertEqual(self.waits(other), ("slot", f"branch mode: {self.one} has uncommitted changes to a.txt"))

    def test_a_run_waits_for_an_interactive_session_and_starts_once_it_ends(self):
        session = self.process()
        pool_hold.take(self.pool / "1.held", str(session.pid))
        fix = self.request("fix", "9")
        self.dispatcher.tick()
        gate, reason = self.waits(fix)
        self.assertEqual(gate, "slot")
        self.assertTrue(reason.startswith(f"branch mode: an interactive session ({session.pid} sleep 60"), reason)
        self.assertTrue(reason.endswith(f") holds {self.one}"), reason)
        session.kill()
        session.wait()
        self.retry()
        self.assertEqual(self.status(fix), "running")

    def test_a_run_starts_when_another_live_process_has_the_pid_of_the_session_that_ended(self):
        hold = self.pool / "1.held"
        pool_hold.take(hold, str(self.process().pid))
        pid, started, boot = hold.read_text().split()
        # The session had the PID before the process that has it now, in this boot or an earlier one.
        for target, stale in (("1", f"{pid} {int(started) - 1} {boot}"), ("2", f"{pid} {started} another-boot"),
                              ("3", pid)):
            with self.subTest(stale=stale):
                hold.write_text(f"{stale}\n")
                run = self.request("agent", target)
                self.dispatcher.tick()
                self.assertEqual(self.status(run), "running")
                self.end(run)
                self.dispatcher.tick()

    def test_a_run_waits_for_a_process_that_holds_the_lock_or_works_in_the_checkout(self):
        lock = self.pool / "1.lock"
        holder = subprocess.Popen([sys.executable, "-c", "import fcntl, sys, time; held = open(sys.argv[1], 'a'); "
                                   "fcntl.flock(held, fcntl.LOCK_EX); print('held', flush=True); time.sleep(60)",
                                   str(lock)], stdout=subprocess.PIPE, text=True)
        self.addCleanup(holder.wait)
        self.addCleanup(holder.kill)
        self.addCleanup(holder.stdout.close)
        self.assertEqual(holder.stdout.readline(), "held\n")
        run = self.request("agent", "1")
        self.dispatcher.tick()
        reason = self.waits(run)[1]
        self.assertTrue(reason.startswith(f"branch mode: {holder.pid} {sys.executable} -c"), reason)
        self.assertTrue(reason.endswith(f" holds {self.one}"), reason)
        holder.kill()
        holder.wait()
        game = self.process(cwd=self.one)
        self.retry()
        reason = self.waits(run)[1]
        self.assertTrue(reason.startswith(f"branch mode: {game.pid} sleep 60"), reason)
        self.assertTrue(reason.endswith(f" works in {self.one}"), reason)
        game.kill()
        game.wait()
        self.retry()
        self.assertEqual(self.status(run), "running")

    def test_a_run_waits_while_the_checkout_has_commits_on_no_branch(self):
        self.in_one("-c", "user.name=Test", "-c", "user.email=test@example.com", "commit", "-q", "--allow-empty",
                    "-m", "lost")
        run = self.request("agent", "1")
        self.dispatcher.tick()
        self.assertEqual(self.waits(run), ("slot", f"branch mode: {self.one} has commits on no branch"))

    def damage_index(self):
        """Overwrites the checkout's index file with zeros, and returns what it held."""
        index = self.checkout / ".git" / "worktrees" / "game-agent-1" / "index"
        held = index.read_bytes()
        index.write_bytes(bytes(200))
        return index, held

    def test_a_run_waits_while_git_cant_read_the_checkouts_changes_and_starts_once_it_can(self):
        (self.one / "a.txt").write_text("changed\n")
        index, held = self.damage_index()
        run = self.request("agent", "1")
        self.dispatcher.tick()
        self.assertEqual(self.status(run), "requested")
        self.assertEqual(self.waits(run), ("slot", f"branch mode: git can't read the changes in {self.one}: fatal: "
                                                   "index file corrupt"))
        self.assertEqual((self.one / "a.txt").read_text(), "changed\n")
        index.write_bytes(held)
        self.in_one("checkout", "-q", "--", "a.txt")
        self.retry()
        self.assertEqual(self.status(run), "running")

    def test_a_run_waits_while_git_cant_check_for_commits_on_no_branch(self):
        real = branch_mode.read

        def read(*args, cwd):
            # git status still works, and only the check for commits on no branch fails.
            if args[0] == "rev-list":
                args = ("rev-list", "-1", "0" * 40)
            return real(*args, cwd=cwd)

        run = self.request("agent", "1")
        with mock.patch.object(branch_mode, "read", read):
            self.dispatcher.tick()
        self.assertEqual(self.waits(run), ("slot", f"branch mode: git can't read the changes in {self.one}: fatal: "
                                                   f"bad object {'0' * 40}"))

    def test_a_merge_in_a_checkout_whose_changes_git_cant_read_holds_a_run_which_couldnt_abort_it(self):
        self.commit("agent/issue-5", "a.txt", "ours\n")
        self.commit("main", "a.txt", "theirs\n")
        self.in_one("checkout", "-q", "agent/issue-5")
        subprocess.run(["git", "-C", str(self.one), "merge", "-q", "main"], capture_output=True)
        self.damage_index()
        run = self.request("agent", "1")
        self.dispatcher.tick()
        self.assertIn(f"git can't read the changes in {self.one}", self.waits(run)[1])

    def test_a_merge_the_last_run_left_doesnt_hold_a_run_which_aborts_it(self):
        self.commit("agent/issue-5", "a.txt", "ours\n")
        self.commit("main", "a.txt", "theirs\n")
        self.in_one("checkout", "-q", "agent/issue-5")
        merged = subprocess.run(["git", "-C", str(self.one), "merge", "-q", "main"], capture_output=True)
        self.assertNotEqual(merged.returncode, 0)
        run = self.request("agent", "1")
        self.dispatcher.tick()
        self.assertEqual(self.status(run), "running")

    def test_a_folder_that_isnt_a_worktree_holds_a_run_and_a_missing_checkout_doesnt(self):
        self.git("worktree", "remove", "--force", str(self.one))
        run = self.request("agent", "1")
        self.dispatcher.tick()
        self.assertEqual(self.status(run), "running")
        self.end(run)
        self.one.mkdir()
        other = self.request("agent", "2")
        self.dispatcher.tick()
        self.assertEqual(self.waits(other), ("slot", f"branch mode: {self.one} isn't a worktree of {self.checkout}"))

    def test_worktrees_mode_starts_a_run_beside_a_checkout_with_uncommitted_changes(self):
        self.configure({"worktree": {"mode": "worktrees"}})
        (self.one / "a.txt").write_text("changed\n")
        run = self.request("agent", "1")
        self.dispatcher.tick()
        self.assertEqual(self.status(run), "running")


if __name__ == "__main__":
    unittest.main()
