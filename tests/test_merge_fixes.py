"""Tests for how agent-desk/lib/merges.py treats a queued review whose conflict a fix resolves, and one whose checks
reach their time limit."""

import copy
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import fixes  # noqa: E402
import merge_rules  # noqa: E402
import merges  # noqa: E402
from merge_case import REPO, GitCase, git  # noqa: E402

# A check's log as cargo-nextest prints two failed tests, each with libtest's own line about it.
NEXTEST_LOG = """== Test: just test
        PASS [   0.002s] ( 1/9) gpu slots::a_handle_no_slot_ever_had_fails
        FAIL [   3.054s] ( 2/9) gameplay::reload a_session_reads_changed_data_again_and_keeps_the_last_good_data
    test a_session_reads_changed_data_again_and_keeps_the_last_good_data ... FAILED
        FAIL [   3.161s] ( 3/9) gameplay::reload a_watching_session_reloads_by_itself
    test a_watching_session_reloads_by_itself ... FAILED
     Summary [  10.935s] 3/9 tests run: 1 passed, 2 failed
        FAIL [   3.054s] ( 2/9) gameplay::reload a_session_reads_changed_data_again_and_keeps_the_last_good_data
        FAIL [   3.161s] ( 3/9) gameplay::reload a_watching_session_reloads_by_itself
error: test run failed
"""
NAMED = "gameplay::reload a_session_reads_changed_data_again… and 1 more"


class ConflictFixTest(GitCase):
    """A queued review whose check passed, then a main that conflicts with it, and a fix that resolves the conflict."""

    def setUp(self):
        super().setUp()
        self.number, self.folder = self.review("issue-7", {"shared.txt": "one\nTWO\nthree\n"}, worktree=True)
        self.finish("agent/issue-7")
        self.conflicting = self.head("agent/issue-7")
        self.move_main({"shared.txt": "one\n2\nthree\n"})
        self.state = self.tick(self.queue(self.number))
        self.assertEqual(self.state["queue"][0]["note"], f"{merge_rules.CONFLICTS}; auto-fix resolving")
        fixes.note(fixes.ledger_path(REPO), self.now, self.number, self.conflicting, self.head("main"))

    def resolve(self):
        """The fix's agent merges main, keeps the branch's side, and commits; returns the new head."""
        subprocess.run(["git", "-C", str(self.folder), "merge", "-q", "main"], capture_output=True)
        git(self.folder, "checkout", "-q", "--ours", "shared.txt")
        git(self.folder, "add", "shared.txt")
        git(self.folder, "commit", "-q", "--no-edit")
        self.now += 60
        return self.head("agent/issue-7")

    def test_a_fix_whose_head_passes_lands(self):
        fixed = self.resolve()
        self.finish("agent/issue-7")
        main = self.head("main")
        self.assertEqual(self.tick(self.state)["queue"], [])
        self.assertEqual(git(self.main, "log", "-1", "--format=%P", self.head("main")).split(), [main, fixed])

    def test_a_fix_whose_head_fails_holds_the_queue_for_a_second_fix_that_repairs_it(self):
        fixed = self.resolve()
        self.finish("agent/issue-7", "failed", log=NEXTEST_LOG)
        state = self.tick(self.state)
        [item] = state["queue"]
        self.assertEqual(item["note"], f"{merge_rules.BROKE}; auto-fix adapting it to main")
        self.assertEqual((item["brokenHead"], item["passed"]), (fixed, True))
        self.assertEqual(merge_rules.cause(state, self.number), "conflict")
        self.assertEqual(state["dropped"], [])
        # lib/fixes.py starts the fix of what main broke on the conflict fix's head.
        prs = [{"number": self.number, "headRefName": "agent/issue-7", "headRefOid": fixed, "baseRefName": "main",
                "mergeable": "MERGEABLE", "isDraft": False}]
        plan = fixes.plan(prs, set(), fixes.read_ledger(fixes.ledger_path(REPO), self.now),
                          {"main": self.head("main")}, fixes.DEFAULTS, queue=[self.number],
                          broken={self.number: item["brokenHead"]})
        self.assertEqual([verdict for _, verdict in plan], ["start"])

        self.commit(self.folder, {"seven.txt": "adapted\n"}, "adapt to main")
        repaired = self.head("agent/issue-7")
        self.finish("agent/issue-7")
        main = self.head("main")
        self.assertEqual(self.tick(state)["queue"], [])
        self.assertEqual(git(self.main, "log", "-1", "--format=%P", self.head("main")).split(), [main, repaired])

    def test_a_fix_whose_head_fails_leaves_once_the_tries_run_out_naming_the_tests(self):
        fixed = self.resolve()
        check_id = self.finish("agent/issue-7", "failed", log=NEXTEST_LOG)
        state = self.tick(self.state)
        self.assertEqual(state["queue"][0]["brokenHead"], fixed)
        # The fix of what main broke tried this head against this main and committed nothing.
        fixes.note(fixes.ledger_path(REPO), self.now, self.number, fixed, self.head("main"))
        self.now += 60
        state = self.tick(state)
        self.assertEqual(state["queue"], [])
        why = f"{merge_rules.BROKE}; auto-fix couldn't make them pass: {NAMED} (check {check_id})"
        self.assertEqual(state["dropped"][0]["reason"], why)
        self.assertEqual(self.desk.item(REPO, self.number)["comments"][-1]["body"],
                         f"Left the merge queue on {fixed[:7]}: {why}.{merges.DESK_MARK}")

    def test_a_fix_whose_head_fails_after_failing_checks_leaves_naming_the_tests(self):
        # The conflicting head's checks had failed, so the fix's failure isn't main's doing.
        self.state["queue"][0]["passed"] = False
        self.resolve()
        check_id = self.finish("agent/issue-7", "failed", log=NEXTEST_LOG)
        state = self.tick(self.state)
        self.assertEqual(state["queue"], [])
        self.assertEqual(state["dropped"][0]["reason"], f"checks failed: {NAMED} (check {check_id})")


# The end of a log whose check reached its time limit under cargo-nextest, where libtest says FAILED inside a test the
# limit stopped.
STOPPED_LOG = """        PASS [   0.359s] (1421/3534) gpu instance::tests::draws
  Cancelling due to signal: 2 tests still running
    test a_group_of_signs_moves ... FAILED
    test result: FAILED. 0 passed; 1 failed; 0 ignored; 0 measured; 1 filtered out; finished in 4.43s
    (test aborted with signal 15: SIGTERM)
     SIGTERM [  24.001s] (1941/3534) mountain::edit_group a_group_of_signs_moves
warning: 1586/3534 tests were not run due to signal
error: test run failed
"""


class AheadOfFixTest(GitCase):
    """A queue whose first review conflicts with main, and whose last review's own check runs."""

    def setUp(self):
        super().setUp()
        self.fixed, _ = self.review("issue-7", {"shared.txt": "one\nTWO\nthree\n"}, worktree=True)
        self.second, _ = self.review("issue-8", {"eight.txt": "8\n"})
        self.third, _ = self.review("issue-9", {"nine.txt": "9\n"})
        self.finish("agent/issue-7")
        self.move_main({"shared.txt": "one\n2\nthree\n"})
        self.check = self.desk.check_queue(REPO, "agent/issue-9", self.head("agent/issue-9"))
        self.desk.check_started(self.check, self.root / "check.log")
        self.state = self.queue(self.fixed, self.second, self.third)
        self.note = f"{merge_rules.CONFLICTS}; auto-fix resolving"

    def run_fix(self, *numbers):
        """Ticks while a run fixes the reviews `numbers`."""
        with mock.patch.object(fixes, "active_reviews", return_value=set(numbers)):
            self.tick(self.state)
        return [item["pr"] for item in self.state["queue"]]

    def test_a_review_whose_checks_run_goes_ahead_of_one_under_a_fix_until_they_end(self):
        main, head = self.head("main"), self.head("agent/issue-9")
        # lib/fixes.py asks for a fix of the first review only, so the review stays first until a run has its fix.
        self.assertEqual(self.run_fix(), [self.fixed, self.second, self.third])
        self.assertEqual(self.run_fix(self.fixed), [self.third, self.fixed, self.second])
        self.assertEqual([(one["pr"], one["state"], one["note"]) for one in merges.shown(self.state)["queue"]],
                         [(self.third, "merging", "checks running"), (self.fixed, "waiting", self.note),
                          (self.second, "waiting", "waiting")])
        self.assertEqual(self.run_fix(self.fixed), [self.third, self.fixed, self.second])
        self.assertEqual((self.desk.check(self.check)["status"], self.head("agent/issue-9")), ("running", head))
        # Its checks passed, yet main stays put for the fix.
        self.desk.check_ended(self.check, "passed")
        self.assertEqual(self.run_fix(self.fixed), [self.fixed, self.third, self.second])
        self.assertEqual((self.state["queue"][0]["note"], self.head("main")), (self.note, main))
        self.assertNotIn("ahead", self.state["queue"][1])

    def test_each_review_whose_checks_run_goes_ahead_of_one_under_a_fix(self):
        second = self.desk.check_queue(REPO, "agent/issue-8", self.head("agent/issue-8"))
        self.desk.check_started(second, self.root / "second.log")
        self.assertEqual(self.run_fix(self.fixed), [self.second, self.third, self.fixed])
        self.desk.check_ended(second, "passed")
        self.assertEqual(self.run_fix(self.fixed), [self.third, self.fixed, self.second])

    def test_a_review_the_person_put_first_stays_first_under_its_fix(self):
        merges.move(self.state, self.second, self.fixed, False)
        merges.move(self.state, self.fixed, self.second, False)
        self.assertEqual(self.run_fix(self.fixed), [self.fixed, self.second, self.third])

    def test_a_move_by_the_person_ends_a_review_s_turn_ahead_of_a_fix(self):
        self.run_fix(self.fixed)
        merges.move(self.state, self.fixed, self.third, False)
        self.assertFalse(any("ahead" in item for item in self.state["queue"]))
        self.assertEqual(self.run_fix(self.fixed), [self.fixed, self.third, self.second])


class TimedOutTest(GitCase):
    """A review whose checks passed until the queue merged main in, whose next checks reach their time limit."""

    def setUp(self):
        super().setUp()
        self.number, _ = self.review("issue-7", {"seven.txt": "7\n"})
        self.finish("agent/issue-7")
        self.move_main({"other.txt": "other\n"})
        self.state = self.tick(self.queue(self.number))
        self.merged = self.head("agent/issue-7")

    def attempts(self, *ends):
        """Ends the waiting check and its second attempt, each as (status, log), and ticks after each."""
        for status, log in ends:
            check_id = self.finish("agent/issue-7", status, log=log, rerun=True)
            self.now += 60
            self.state = self.tick(self.state)
        return check_id

    def fixes_wanted(self):
        [one] = fixes.gather(self.desk, REPO, self.main)[0]
        return one["ownBroke"], one["baseBroke"]

    def test_a_timed_out_pair_leaves_the_queue_saying_so_and_gets_no_fix(self):
        self.attempts(("timed-out", STOPPED_LOG))
        self.assertEqual(self.state["queue"][0]["note"], "ran out of time once; checks starting")
        check_id = self.attempts(("timed-out", STOPPED_LOG))
        self.assertEqual(self.state["queue"], [])
        why = f"checks ran out of time twice, and no test failed (check {check_id})"
        self.assertEqual(self.state["dropped"][0]["reason"], why)
        self.assertEqual(self.desk.item(REPO, self.number)["comments"][-1]["body"],
                         f"Left the merge queue on {self.merged[:7]}: {why}.{merges.DESK_MARK}")
        # Outside the queue, its failed check asks for no fix either.
        self.assertEqual(self.fixes_wanted(), (False, False))

    def test_merge_checks_a_head_that_left_for_its_timeouts_again(self):
        self.attempts(("timed-out", STOPPED_LOG), ("timed-out", STOPPED_LOG))
        state = self.tick(self.queue(self.number))
        self.assertEqual(state["queue"][0]["note"], "ran out of time twice; checks starting")
        self.finish("agent/issue-7")
        self.assertEqual(self.tick(state)["queue"], [])
        self.assertEqual(self.merged_sha(self.number), self.head("main"))

    def test_a_pair_that_failed_a_test_goes_to_a_fix_whichever_attempt_timed_out(self):
        late, failed = ("timed-out", STOPPED_LOG), ("failed", NEXTEST_LOG)
        for ends in ((failed, failed), (late, failed), (failed, late), (late, ("timed-out", NEXTEST_LOG))):
            with self.subTest(ends=[status for status, _ in ends]):
                self.attempts(*ends)
                [item] = self.state["queue"]
                self.assertEqual((item["note"], item["brokenHead"]),
                                 (f"{merge_rules.BROKE}; auto-fix adapting it to main", self.merged))
                # The next pair tests the same head afresh.
                self.desk.check_queue(REPO, "agent/issue-7", self.merged)
                for key in ("brokenHead", "brokenAt"):
                    item.pop(key)

    def test_a_pair_that_failed_a_test_leaves_naming_the_attempt_that_failed_it(self):
        late, failed = ("timed-out", STOPPED_LOG), ("failed", NEXTEST_LOG)
        # Checks that failed before main merged in aren't main's doing, so the review leaves at once.
        self.state["queue"][0]["passed"] = False
        for ends, named in (((failed, late), 0), ((late, failed), 1), ((("timed-out", NEXTEST_LOG), late), 0),
                            ((failed, failed), 1)):
            with self.subTest(ends=[status for status, _ in ends], named=named):
                state = copy.deepcopy(self.state)
                ids = [self.finish("agent/issue-7", status, log=log, rerun=True) for status, log in ends]
                [dropped] = self.tick(state)["dropped"]
                self.assertEqual(dropped["reason"], f"checks failed: {NAMED} (check {ids[named]})")
                # The next pair tests the same head afresh.
                self.desk.check_queue(REPO, "agent/issue-7", self.merged)

    def test_a_re_check_that_timed_out_still_counts_as_passed_before_main_merged_in(self):
        self.finish("agent/issue-7")
        main = self.move_main({"more.txt": "more\n"})
        self.desk.check_queue(REPO, "agent/issue-7", self.merged, "main", main, recheck=True)
        self.finish("agent/issue-7", "timed-out", log=STOPPED_LOG, rerun=True)
        self.finish("agent/issue-7", "timed-out", log=STOPPED_LOG, rerun=True)
        self.state = self.tick(self.state)
        [item] = self.state["queue"]
        self.assertEqual((item["passed"], item["main"]), (True, main))


if __name__ == "__main__":
    unittest.main()
