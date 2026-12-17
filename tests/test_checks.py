"""Tests for lib/checks.py's run of one check in its unit, in the kept worktree of one of its project's check slots."""

import fcntl
import json
import os
import shutil
import signal
import subprocess
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import checks  # noqa: E402
import merges  # noqa: E402
from dispatch_case import REPO, GitCase  # noqa: E402
from test_worktree import FULL, HARD_LINK, VANISHED, building, fake_cp  # noqa: E402

# A check's unit as lib/checks.py runs it, without the store: runs check row $3 in a slot under $1 for the main
# checkout $4, writing its log to $5, until the test stops it.
STOPPED_UNIT = """
import json, sys
from pathlib import Path
sys.path.insert(0, %r)
import checks, seeds
checks.WORK, seeds.COPIES = Path(sys.argv[1]), Path(sys.argv[1]) / "seed-copies.log"
checkout = Path(sys.argv[3])
with open(sys.argv[4], "a", encoding="utf-8") as log:
    checks.run_check(json.loads(sys.argv[2]), checkout, checks.read_config(checkout), log)
""" % str(Path(__file__).resolve().parents[1] / "lib")


class CheckRunTest(GitCase):
    """lib/checks.py's run of one check in its unit."""

    def queue(self, head, branch="agent/issue-5"):
        check = self.store.check_queue(REPO, branch, head)
        self.store.check_started(check, checks.log_path(REPO, check))
        return check

    def run_check(self, check):
        with mock.patch("sys.stdout"):
            checks.run_main(self.store, check, str(self.checkout))
        return self.store.check(check)

    def log(self, check):
        return checks.log_path(REPO, check).read_text()

    def worktrees(self):
        return self.git("worktree", "list").count("\n") + 1

    def slot(self, n=1):
        return checks.slot_path(REPO, n)

    def test_a_check_tests_the_head_merged_with_main_with_the_seeds_and_setup(self):
        (self.checkout / "cache").mkdir()
        (self.checkout / "cache" / "seed.txt").write_text("seeded\n")
        self.configure({"test": "grep -q main a.txt && grep -q work b.txt && test -f cache/seed.txt && test -f built",
                        "worktree": {"seeds": ["cache", "missing"], "setup": "touch built"}})
        head = self.commit("agent/issue-5", "b.txt", "work\n")
        self.commit("main", "a.txt", "main\n")
        check = self.queue(head)
        row = self.run_check(check)
        self.assertEqual((row["status"], row["name"]), ("passed", "test"), self.log(check))
        self.assertIsNotNone(row["ended_at"])
        self.assertIn("== Test: grep", self.log(check))
        self.assertIn(f"It runs in check slot 1, in {self.slot()}.\n", self.log(check))
        self.assertFalse(os.path.lexists(checks.work_path(REPO, check)))
        # The slot keeps its worktree, with its seed, for the next check.
        self.assertEqual(self.worktrees(), 2)
        self.assertEqual((self.slot() / "cache" / "seed.txt").read_text(), "seeded\n")
        self.assertFalse(checks.set_up_mark(self.slot()).exists())
        self.assertEqual(self.store.checks(("queued",)), [])
        [copy] = (self.folder / "seed-copies.log").read_text().splitlines()
        self.assertEqual(copy.split("\t")[1], str(self.checkout / "cache"))

    def test_a_seed_copy_copies_again_over_a_build_and_fails_setup_only_for_another_error(self):
        (self.checkout / "target").mkdir()
        (self.checkout / "target" / "app").write_text("built\n")
        self.configure({"test": "test -f target/app && test -f built", "worktree": {"seeds": ["target"],
                                                                                    "setup": "touch built"}})
        fakes = self.folder / "fakes"
        fakes.mkdir()
        path = {"PATH": f"{fakes}:{os.environ['PATH']}"}
        for error, outcome, passes in ((VANISHED, ("passed", "test"), 2), (HARD_LINK, ("passed", "test"), 2),
                                       (FULL, ("failed", "setup"), 1)):
            calls = fake_cp(fakes, 1, error=error)
            calls.unlink(missing_ok=True)
            # A slot without its worktree makes a new one with a fresh copy of the seed.
            shutil.rmtree(self.slot(), ignore_errors=True)
            check = self.queue(self.commit("agent/issue-5", "b.txt", f"{error}\n"))
            with mock.patch.dict(os.environ, path):
                row = self.run_check(check)
            self.assertEqual((row["status"], row["name"]), outcome, self.log(check))
            self.assertEqual(len(calls.read_text().splitlines()), passes)
            self.assertIn("--reflink=auto", calls.read_text())

    def test_a_check_starts_while_a_build_keeps_changing_a_seed(self):
        (self.checkout / "target").mkdir()
        (self.checkout / "target" / "app").write_text("built\n")
        self.configure({"test": "test -f target/app && test -f target/incremental/old-0 && test -f built",
                        "worktree": {"seeds": ["target"], "setup": "touch built"}})
        check = self.queue(self.commit("agent/issue-5", "b.txt", "work\n"))
        with building(self.checkout / "target" / "incremental"):
            row = self.run_check(check)
        self.assertEqual((row["status"], row["name"]), ("passed", "test"), self.log(check))
        self.assertIn("Pass 3 of 3 met files a build in", self.log(check))

    def test_a_merge_conflict_fails_the_check_as_merge_without_testing_or_a_rerun(self):
        self.configure({"test": "touch $HOME/tested"})
        head = self.commit("agent/issue-5", "a.txt", "branch\n")
        self.commit("main", "a.txt", "main\n")
        check = self.queue(head)
        with mock.patch.dict(os.environ, {"HOME": str(self.folder)}):
            row = self.run_check(check)
        self.assertEqual((row["status"], row["name"]), ("failed", "merge"))
        self.assertIn("CONFLICT", self.log(check))
        self.assertFalse((self.folder / "tested").exists())
        self.assertEqual(self.store.checks(("queued",)), [])
        self.assertEqual(self.worktrees(), 2)

    def test_a_check_of_a_review_on_another_base_merges_that_base_from_origin_when_it_has_no_local_branch(self):
        self.configure({"test": "test -f desk.txt && test -f b.txt && test ! -f main.txt"})
        self.commit("local-desk", "desk.txt", "desk\n")
        self.git("branch", "agent/issue-5", "local-desk")
        head = self.commit("agent/issue-5", "b.txt", "work\n")
        self.commit("main", "main.txt", "main\n")
        # The main checkout knows local-desk only as origin's, as agent-desk's own checkout does.
        self.git("update-ref", "refs/remotes/origin/local-desk", "local-desk")
        self.git("branch", "-q", "-D", "local-desk")
        self.store.create(REPO, "review", "Five", branch="agent/issue-5", base="local-desk")
        check = self.queue(head)
        row = self.run_check(check)
        self.assertEqual((row["status"], row["name"]), ("passed", "test"), self.log(check))
        desk = self.git("rev-parse", "origin/local-desk")
        self.assertTrue(self.log(check).startswith(f"Check {check} of agent/issue-5 at {head} merged with local-desk at"
                                                   f" {desk}, attempt 1."))
        self.assertEqual((row["base"], row["base_sha"], row["recheck"]), ("local-desk", desk, 0))
        self.assertIn("== Merge local-desk\n", self.log(check))

    def test_a_re_check_merges_the_commit_of_its_base_it_names_and_records_nothing_newer(self):
        self.configure({"test": "test -f c.txt && test ! -f d.txt"})
        head = self.commit("agent/issue-5", "b.txt", "work\n")
        named = self.commit("main", "c.txt", "main\n")
        self.commit("main", "d.txt", "main\n")
        check = self.store.check_queue(REPO, "agent/issue-5", head, "main", named, recheck=True)
        self.store.check_started(check, checks.log_path(REPO, check))
        row = self.run_check(check)
        self.assertEqual((row["status"], row["base_sha"]), ("passed", named), self.log(check))
        self.assertTrue(self.log(check).startswith(
            f"Check {check} of agent/issue-5 at {head} merged with main at {named}, attempt 1, a re-check after the"
            " base moved."))

    def test_a_branch_without_an_open_review_merges_main(self):
        self.configure({"test": "test -f main.txt"})
        head = self.commit("agent/issue-5", "b.txt", "work\n")
        self.commit("local-desk", "desk.txt", "desk\n")
        self.commit("main", "main.txt", "main\n")
        closed = self.store.create(REPO, "review", "Five", branch="agent/issue-5", base="local-desk")
        self.store.set_state(REPO, closed, "closed")
        check = self.queue(head)
        self.assertEqual(self.run_check(check)["status"], "passed", self.log(check))
        self.assertIn("== Merge main\n", self.log(check))

    def test_a_merge_queue_branch_merges_the_base_of_the_batch_that_made_it(self):
        with mock.patch.object(merges, "STATE", self.folder / "merges"):
            self.assertEqual(checks.base_of(self.store, REPO, "merge-queue/1"), "main")
            path = merges.state_path(REPO)
            path.parent.mkdir(parents=True)
            path.write_text(json.dumps({"queue": [], "batch": {"branch": "merge-queue/1", "base": "local-desk"}}))
            self.assertEqual(checks.base_of(self.store, REPO, "merge-queue/1"), "local-desk")
            self.assertEqual(checks.base_of(self.store, REPO, "merge-queue/2"), "main")

    def test_a_failed_check_runs_again_once_before_it_counts_as_failed(self):
        self.configure({"test": "echo 'FAILED test_widget' && exit 1"})
        head = self.commit("agent/issue-5", "b.txt", "work\n")
        first = self.queue(head)
        self.assertEqual(self.run_check(first)["status"], "failed")
        [second] = self.store.checks(("queued",))
        self.assertEqual((second["head_sha"], second["attempt"], second["name"]), (head, 2, "test"))
        self.store.check_started(second["id"], checks.log_path(REPO, second["id"]))
        self.assertEqual(self.run_check(second["id"])["status"], "failed")
        self.assertEqual(self.store.checks(("queued",)), [])
        ended = [event["payload"] for event in self.store.events_since(0) if event["type"] == "check-ended"]
        self.assertEqual([(one["status"], one["attempt"]) for one in ended], [("failed", 1), ("failed", 2)])

    def test_a_timed_out_check_is_recorded_by_its_exit_handler_and_an_older_scratch_worktree_removed(self):
        head = self.commit("agent/issue-5", "b.txt", "work\n")
        check = self.queue(head)
        work = checks.work_path(REPO, check)
        self.git("worktree", "add", "-q", "--detach", str(work), head)
        checks.stopped(self.store, check, str(self.checkout), {"SERVICE_RESULT": "timeout", "EXIT_CODE": "killed"})
        self.assertEqual(self.store.check(check)["status"], "timed-out")
        self.assertEqual([row["attempt"] for row in self.store.checks(("queued",))], [2])
        self.assertFalse(work.exists())
        self.assertEqual(self.worktrees(), 1)

    def test_a_check_runs_the_teardown_in_its_worktree_after_the_test(self):
        torn = self.folder / "torn"
        self.configure({"test": "true", "worktree": {"setup": "touch built", "teardown": f"ls >{torn}; touch left"}})
        check = self.queue(self.commit("agent/issue-5", "b.txt", "work\n"))
        row = self.run_check(check)
        self.assertEqual(row["status"], "passed", self.log(check))
        self.assertEqual(torn.read_text().split(), ["a.txt", "b.txt", "built"])
        self.assertIn("== Tear down: ls", self.log(check))
        self.assertEqual(self.worktrees(), 2)

    def test_a_failed_teardown_is_logged_and_the_check_stands(self):
        self.configure({"test": "true", "worktree": {"teardown": "echo no database; exit 4"}})
        check = self.queue(self.commit("agent/issue-5", "b.txt", "work\n"))
        self.assertEqual(self.run_check(check)["status"], "passed", self.log(check))
        self.assertIn("no database\nThe worktree teardown failed with status 4.\n", self.log(check))

    def test_a_teardown_past_its_limit_is_stopped_with_what_it_started(self):
        work = self.folder / "work"
        work.mkdir()
        self.configure({"worktree": {"teardown": f"sleep 30 & echo $! >{self.folder}/child; wait"}})
        log = self.folder / "teardown.log"
        with mock.patch.object(checks, "TEARDOWN_SECONDS", 0.5), open(log, "w") as out:
            checks.teardown(self.checkout, work, out)
        self.assertIn("The worktree teardown ran past 0.5s and was stopped.", log.read_text())
        # The killed sleep may stay a zombie for a moment, until the process that adopts it reaps it.
        # It may also be reaped between opening its stat file and reading it, which raises ProcessLookupError.
        stat = Path(f"/proc/{int((self.folder / 'child').read_text())}/stat")
        for _ in range(50):
            try:
                if stat.read_text().rsplit(")", 1)[1].split()[0] == "Z":
                    break
            except (FileNotFoundError, ProcessLookupError):
                break
            time.sleep(0.1)
        else:
            self.fail("the teardown's sleep outlived its limit")

    def test_a_project_without_a_teardown_runs_none(self):
        self.configure({"test": "true"})
        check = self.queue(self.commit("agent/issue-5", "b.txt", "work\n"))
        self.assertEqual(self.run_check(check)["status"], "passed", self.log(check))
        self.assertNotIn("Tear down", self.log(check))

    def test_a_check_after_one_its_unit_stopped_runs_the_teardown_it_missed_first(self):
        torn = self.folder / "torn"
        self.configure({"test": "true", "worktree": {"teardown": f"echo torn down >>{torn}",
                                                     "recover": f"echo recovered >>{torn}; exit 5"}})
        first = self.queue(self.commit("agent/issue-5", "b.txt", "work\n"))
        self.assertEqual(self.run_check(first)["status"], "passed", self.log(first))
        self.assertNotIn("Recover", self.log(first))
        # The unit stopped the next check between its setup and its teardown, holding slot 1.
        stopped = self.queue(self.commit("agent/issue-5", "b.txt", "more\n"))
        checks.set_up_mark(self.slot()).touch()
        checks.work_path(REPO, stopped).symlink_to(self.slot())
        checks.stopped(self.store, stopped, str(self.checkout), {"SERVICE_RESULT": "timeout", "EXIT_CODE": "killed"})
        self.assertEqual(self.store.check(stopped)["status"], "timed-out")
        self.assertFalse(os.path.lexists(checks.work_path(REPO, stopped)))
        self.assertTrue(self.slot().is_dir())
        self.assertEqual(torn.read_text(), "torn down\n")
        [again] = self.store.checks(("queued",))
        self.store.check_started(again["id"], checks.log_path(REPO, again["id"]))
        self.assertEqual(self.run_check(again["id"])["status"], "passed", self.log(again["id"]))
        self.assertIn("The check before in this slot stopped before its teardown, so it runs here first.\n"
                      "\n== Tear down: echo", self.log(again["id"]))
        # A recovery that fails says so, and the check goes on.
        self.assertIn("\nThe recovery failed, so the setup builds on what the stopped check left.\n",
                      self.log(again["id"]))
        self.assertEqual(torn.read_text(), "torn down\ntorn down\nrecovered\ntorn down\n")

    def test_a_check_after_one_stopped_mid_build_recovers_the_seed_and_builds(self):
        # The build leaves half-written incremental data while it runs, and a build that finds such data fails to link,
        # as rustc's did in a slot whose check its unit stopped mid-build.
        ready = self.folder / "building"
        build = ("if [ -e target/incremental/half ]; then echo 'ld.lld: error: undefined hidden symbol'; exit 1; fi; "
                 "mkdir -p target/incremental && touch target/incremental/half && touch ${READY:-/dev/null} && "
                 "sleep ${NAP:-0} && rm target/incremental/half && echo built >>target/incremental/builds")
        self.configure({"test": "test -f target/incremental/builds", "worktree": {
            "seeds": ["target"], "setup": build, "recover": "rm -rf target/incremental"}})
        first = self.queue(self.commit("agent/issue-5", "b.txt", "work\n"))
        self.assertEqual(self.run_check(first)["status"], "passed", self.log(first))
        # The dispatcher stops the next check as superseded while its setup builds, and systemd sends TERM to every
        # process in its unit.
        stopped = self.queue(self.commit("agent/issue-5", "b.txt", "more\n"))
        unit = subprocess.Popen(
            [sys.executable, "-c", STOPPED_UNIT, str(checks.WORK), json.dumps(self.store.check(stopped)),
             str(self.checkout), str(checks.log_path(REPO, stopped))],
            env={**os.environ, "READY": str(ready), "NAP": "60", "XDG_STATE_HOME": str(self.folder / "state"),
                 "XDG_CACHE_HOME": str(self.folder / "cache")}, start_new_session=True)
        self.addCleanup(unit.wait)
        for _ in range(200):
            if ready.exists() or unit.poll() is not None:
                break
            time.sleep(0.05)
        os.killpg(unit.pid, signal.SIGTERM)
        self.assertEqual(unit.wait(), -signal.SIGTERM, self.log(stopped))
        self.assertTrue((self.slot() / "target" / "incremental" / "half").exists())
        self.store.branch_moved(REPO, "agent/issue-5", None, "x")
        checks.stopped(self.store, stopped, str(self.checkout), {"SERVICE_RESULT": "success", "EXIT_CODE": "killed"})
        self.assertEqual(self.store.check(stopped)["status"], "superseded")
        self.assertTrue(checks.set_up_mark(self.slot()).exists())
        # The next check in the slot clears the incremental data before its setup, which builds and links.
        after = self.queue(self.commit("agent/issue-5", "b.txt", "after\n"))
        row = self.run_check(after)
        self.assertEqual((row["status"], row["name"]), ("passed", "test"), self.log(after))
        self.assertIn(f"\n== Recover: rm -rf target/incremental\n\n== Reset the kept worktree to "
                      f"{row['head_sha'][:12]}", self.log(after))
        self.assertIn(", recover ", self.log(after))
        self.assertEqual((self.slot() / "target" / "incremental" / "builds").read_text(), "built\n")
        # A check after one that ended keeps the incremental data, so its build stays incremental.
        last = self.queue(self.commit("agent/issue-5", "b.txt", "last\n"))
        self.assertEqual(self.run_check(last)["status"], "passed", self.log(last))
        self.assertNotIn("Recover", self.log(last))
        self.assertEqual((self.slot() / "target" / "incremental" / "builds").read_text(), "built\n" * 2)

    def test_a_kept_worktree_keeps_its_seed_and_build_and_copies_no_seed_again(self):
        (self.checkout / "target").mkdir()
        (self.checkout / "target" / "app").write_text("seeded\n")
        self.configure({"test": "test -f target/app", "worktree": {
            "seeds": ["target"], "setup": "git rev-parse HEAD >>target/builds"}})
        first = self.queue(self.commit("agent/issue-5", "b.txt", "work\n"))
        self.assertEqual(self.run_check(first)["status"], "passed", self.log(first))
        second = self.queue(self.commit("agent/issue-5", "b.txt", "more\n"))
        self.assertEqual(self.run_check(second)["status"], "passed", self.log(second))
        self.assertIn("== Copy target", self.log(first))
        self.assertNotIn("== Copy target", self.log(second))
        self.assertIn(f"== Reset the kept worktree to {self.store.check(second)['head_sha'][:12]}", self.log(second))
        self.assertEqual(len((self.slot() / "target" / "builds").read_text().splitlines()), 2)
        self.assertEqual(len((self.folder / "seed-copies.log").read_text().splitlines()), 1)

    def test_a_check_after_a_failed_merge_starts_clean(self):
        self.configure({"test": "test -z \"$(git status --porcelain)\" && test ! -e .git/MERGE_HEAD && "
                                "grep -qx main a.txt"})
        conflicting = self.commit("agent/issue-5", "a.txt", "branch\n")
        self.commit("main", "a.txt", "main\n")
        first = self.queue(conflicting)
        self.assertEqual(self.run_check(first)["name"], "merge")
        self.assertIn("<<<<<<<", (self.slot() / "a.txt").read_text())
        second = self.queue(self.commit("agent/issue-6", "b.txt", "work\n"), "agent/issue-6")
        row = self.run_check(second)
        self.assertEqual((row["status"], row["name"]), ("passed", "test"), self.log(second))
        self.assertIn("It runs in check slot 1", self.log(second))

    def test_a_check_after_one_that_left_files_finds_only_its_seeds(self):
        self.commit("main", ".gitignore", "*.log\ntarget/\n")
        (self.checkout / "target").mkdir()
        self.configure({"test": "echo dirty >>a.txt; touch left.txt out.log target/kept; mkdir -p deep; touch deep/f",
                        "worktree": {"seeds": ["target"]}})
        first = self.queue(self.commit("agent/issue-5", "b.txt", "work\n"))
        self.assertEqual(self.run_check(first)["status"], "passed", self.log(first))
        self.configure({"test": "grep -qx base a.txt && test ! -e left.txt && test ! -e out.log && test ! -e deep && "
                                "test -f target/kept", "worktree": {"seeds": ["target"]}})
        second = self.queue(self.commit("agent/issue-5", "b.txt", "more\n"))
        row = self.run_check(second)
        self.assertEqual((row["status"], row["name"]), ("passed", "test"), self.log(second))

    def test_a_missing_or_broken_kept_worktree_is_made_again_from_the_seed(self):
        (self.checkout / "target").mkdir()
        (self.checkout / "target" / "app").write_text("seeded\n")
        self.configure({"test": "test -f target/app && test -f b.txt", "worktree": {"seeds": ["target"]}})
        check = self.queue(self.commit("agent/issue-5", "b.txt", "work\n"))
        self.assertEqual(self.run_check(check)["status"], "passed", self.log(check))
        for breaking in (lambda: shutil.rmtree(self.slot()),
                         lambda: (self.slot() / ".git").write_text("gitdir: /nowhere\n")):
            breaking()
            check = self.queue(self.commit("agent/issue-5", "b.txt", f"{check}\n"))
            row = self.run_check(check)
            self.assertEqual((row["status"], row["name"]), ("passed", "test"), self.log(check))
            self.assertIn("== Make a kept worktree at", self.log(check))
            self.assertIn("== Copy target", self.log(check))
        self.assertEqual(self.worktrees(), 2)

    def test_a_check_takes_the_first_slot_no_other_check_holds(self):
        self.configure({"test": "true"})
        self.slot(1).parent.mkdir(parents=True)
        lock = open(f"{self.slot(1)}.lock", "a")
        self.addCleanup(lock.close)
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        check = self.queue(self.commit("agent/issue-5", "b.txt", "work\n"))
        self.assertEqual(self.run_check(check)["status"], "passed", self.log(check))
        self.assertIn(f"It runs in check slot 2, in {self.slot(2)}.", self.log(check))
        self.assertFalse(self.slot(1).exists())

    def test_the_log_ends_with_each_steps_seconds_and_a_prune_runs_after_the_test(self):
        self.configure({"test": "true", "worktree": {"setup": "true", "prune": "echo pruned; exit 3"}})
        check = self.queue(self.commit("agent/issue-5", "b.txt", "work\n"))
        self.assertEqual(self.run_check(check)["status"], "passed", self.log(check))
        log = self.log(check)
        self.assertIn("== Prune: echo pruned; exit 3\npruned\n", log)
        self.assertRegex(log, r"\nSeconds by step: worktree \d+, merge \d+, setup \d+, test \d+, prune \d+, "
                              r"teardown \d+\.\n\nThe check passed\.\n$")

    def test_the_exit_handler_leaves_a_recorded_end_alone(self):
        check = self.queue(self.commit("agent/issue-5", "b.txt", "work\n"))
        self.store.branch_moved(REPO, "agent/issue-5", None, "x")
        checks.stopped(self.store, check, str(self.checkout), {"SERVICE_RESULT": "success", "EXIT_CODE": "killed"})
        self.assertEqual(self.store.check(check)["status"], "superseded")



class ShrinkTest(GitCase):
    """lib/checks.py's shrink, which the sweep runs to delete the check slots above the project's check count."""

    def make_slot(self, n, set_up=False):
        """Check slot `n` as a check leaves it: a kept worktree, its lock file, and a set-up mark when `set_up`."""
        work = checks.slot_path(REPO, n)
        work.parent.mkdir(parents=True, exist_ok=True)
        self.git("worktree", "add", "-q", "--detach", str(work), "main")
        checks.lock_path(REPO, n).touch()
        if set_up:
            checks.set_up_mark(work).touch()
        return work

    def shrink(self, count):
        """Whether the shrink to `count` removed each slot it tried, and what it printed."""
        path = self.folder / "shrink.out"
        with open(path, "w", encoding="utf-8") as out:
            gone = checks.shrink(REPO, self.checkout, count, out)
        return gone, path.read_text()

    def recorded(self):
        """The worktrees git records for the main checkout besides the checkout itself."""
        return [line.split(" ", 1)[1] for line in self.git("worktree", "list", "--porcelain").splitlines()
                if line.startswith("worktree ")][1:]

    def test_a_slot_above_the_count_goes_with_its_files_and_git_record_after_its_missed_teardown(self):
        torn = self.folder / "torn"
        self.configure({"test": "true", "worktree": {"teardown": f"basename $PWD >>{torn}"}})
        kept = self.make_slot(1)
        stopped, idle = self.make_slot(2, set_up=True), self.make_slot(3)

        gone, out = self.shrink(1)
        self.assertTrue(gone)
        self.assertEqual(out, f"\n== Tear down: basename $PWD >>{torn}\n"
                              f"Removed check slot 2 of {REPO}, above the check count of 1.\n"
                              f"Removed check slot 3 of {REPO}, above the check count of 1.\n")
        for work, slot in ((stopped, 2), (idle, 3)):
            self.assertFalse(os.path.lexists(work))
            self.assertFalse(checks.lock_path(REPO, slot).exists())
            self.assertFalse(checks.set_up_mark(work).exists())
        self.assertEqual(self.recorded(), [str(kept)])
        # Only the slot a stopped check left set up runs the teardown it missed.
        self.assertEqual(torn.read_text(), f"{stopped.name}\n")
        self.assertTrue(kept.is_dir())
        self.assertTrue(checks.lock_path(REPO, 1).exists())
        self.assertEqual(checks.slots(REPO), [1])

    def test_a_slot_a_check_holds_stays_for_a_later_sweep(self):
        self.make_slot(1)
        held = self.make_slot(2)
        lock = open(checks.lock_path(REPO, 2), "a")
        self.addCleanup(lock.close)
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)

        self.assertEqual(self.shrink(1), (True, f"Kept check slot 2 of {REPO}, above the check count of 1: a check "
                                                "holds it.\n"))
        self.assertTrue(held.is_dir())
        self.assertEqual(checks.slots(REPO), [1, 2])

        lock.close()
        self.assertEqual(self.shrink(1)[1], f"Removed check slot 2 of {REPO}, above the check count of 1.\n")
        self.assertEqual(checks.slots(REPO), [1])

    def test_slots_within_the_count_stay_and_a_raised_count_makes_a_new_slot_the_usual_way(self):
        self.make_slot(1)
        self.make_slot(2)
        self.assertEqual(self.shrink(2), (True, ""))
        self.assertEqual(checks.slots(REPO), [1, 2])

        self.shrink(1)
        self.assertEqual(checks.slots(REPO), [1])
        # With slot 1 busy, as once the count is 2 again, the next check makes slot 2 anew.
        self.configure({"test": "true"})
        lock = open(checks.lock_path(REPO, 1), "a")
        self.addCleanup(lock.close)
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        check = self.store.check_queue(REPO, "agent/issue-5", self.commit("agent/issue-5", "b.txt", "work\n"))
        self.store.check_started(check, checks.log_path(REPO, check))
        with mock.patch("sys.stdout"):
            checks.run_main(self.store, check, str(self.checkout))
        log = checks.log_path(REPO, check).read_text()
        self.assertEqual(self.store.check(check)["status"], "passed", log)
        self.assertIn(f"It runs in check slot 2, in {checks.slot_path(REPO, 2)}.", log)

    def test_a_lock_file_deleted_while_a_check_took_it_is_opened_again(self):
        path = checks.lock_path(REPO, 2)
        path.parent.mkdir(parents=True)
        path.touch()
        real, calls = fcntl.flock, []

        def flock(handle, flags):
            real(handle, flags)
            calls.append(flags)
            # A shrink deletes the file between this open and lock, as it does once it holds the old file.
            if len(calls) == 1:
                path.unlink()

        with mock.patch.object(checks.fcntl, "flock", flock):
            handle = checks.lock(REPO, 2)
        self.addCleanup(handle.close)
        self.assertEqual(len(calls), 2)
        self.assertEqual(os.fstat(handle.fileno()).st_ino, os.stat(path).st_ino)


class DocsOnlyTest(GitCase):
    """A check whose tree differs only in docs from the tree the branch's newest passed check tested."""

    def setUp(self):
        super().setUp()
        self.configure({"test": "echo ran >> $HOME/runs"})
        home = mock.patch.dict(os.environ, {"HOME": str(self.folder)})
        home.start()
        self.addCleanup(home.stop)
        self.first = self.check(self.commit("agent/issue-5", "b.txt", "work\n"))

    def commit(self, branch, name, text):
        (self.checkout / name).parent.mkdir(parents=True, exist_ok=True)
        return super().commit(branch, name, text)

    def check(self, head):
        """Runs a check of `head` on agent/issue-5 as its unit does, and returns its row."""
        check = self.store.check_queue(REPO, "agent/issue-5", head)
        self.store.check_started(check, checks.log_path(REPO, check))
        with mock.patch("sys.stdout"):
            checks.run_main(self.store, check, str(self.checkout))
        return self.store.check(check)

    def runs(self):
        return len((self.folder / "runs").read_text().splitlines())

    def log(self, row):
        return checks.log_path(REPO, row["id"]).read_text()

    def test_a_push_of_only_markdown_and_docs_takes_the_last_passed_checks_result(self):
        self.commit("agent/issue-5", "README.md", "readme\n")
        self.commit("agent/issue-5", "docs/guide.txt", "guide\n")
        row = self.check(self.commit("agent/issue-5", "notes/plan.md", "plan\n"))
        self.assertEqual((row["status"], row["name"], row["attempt"]), ("passed", "test", 1))
        self.assertEqual(self.runs(), 1)
        main = self.git("rev-parse", "main")
        self.assertEqual((row["base"], row["base_sha"]), ("main", main))
        self.assertIn(f"It follows check {self.first['id']}, which passed {self.first['head_sha'][:12]} merged with"
                      f" main at {main[:12]}. The two differ only in docs (README.md, docs/guide.txt, notes/plan.md),"
                      " so this check takes that result and doesn't run `echo ran >> $HOME/runs`.", self.log(row))
        self.assertNotIn("== Test", self.log(row))
        # A docs push after a check that followed one still follows, and names the newest passed check.
        again = self.check(self.commit("agent/issue-5", "CHANGES.md", "changes\n"))
        self.assertEqual((again["status"], self.runs()), ("passed", 1))
        self.assertIn(f"It follows check {row['id']}", self.log(again))

    def test_a_push_that_changes_code_or_meets_a_base_that_moved_in_code_runs_the_suite(self):
        self.assertEqual(self.check(self.commit("agent/issue-5", "c.txt", "code\n"))["status"], "passed")
        self.assertEqual(self.runs(), 2)
        self.commit("main", "main.txt", "main\n")
        row = self.check(self.commit("agent/issue-5", "README.md", "readme\n"))
        self.assertEqual((row["status"], self.runs()), ("passed", 3))
        self.assertNotIn("It follows", self.log(row))
        # A base that moved only in docs leaves the tree that passed unchanged but for docs.
        self.commit("main", "docs/main.md", "main docs\n")
        self.assertEqual(self.check(self.commit("agent/issue-5", "x.md", "x\n"))["status"], "passed")
        self.assertEqual(self.runs(), 3)

    def test_a_failed_check_is_not_followed_and_a_project_can_name_more_docs(self):
        self.configure({"test": "echo ran >> $HOME/runs && test ! -f broken.txt"})
        broken = self.check(self.commit("agent/issue-5", "broken.txt", "broken\n"))
        self.assertEqual(broken["status"], "failed")
        self.store.check_ended(self.store.checks(("queued",))[0]["id"], "cancelled")
        self.assertEqual(self.check(self.commit("agent/issue-5", "y.md", "y\n"))["status"], "failed")
        self.configure({"test": "echo ran >> $HOME/runs", "docsPaths": ["*.txt"]})
        self.check(self.commit("agent/issue-5", "fixed.py", "fixed\n"))
        runs = self.runs()
        row = self.check(self.commit("agent/issue-5", "notes.txt", "notes\n"))
        self.assertEqual((row["status"], self.runs()), ("passed", runs))
        self.assertEqual(checks.docs_paths({"docsPaths": ["*.txt", "", 3]}), ["*.md", "docs/", "*.txt"])


if __name__ == "__main__":
    unittest.main()
