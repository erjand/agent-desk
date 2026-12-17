"""Tests for agent-desk/lib/merge_rules.py, which decides the merge queue's next step, on plain values."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))

import fixes  # noqa: E402
import merge_rules  # noqa: E402
import store  # noqa: E402

NOW = 1_800_000_000
MAIN = "m1"


def pr(state="OPEN", mergeable="MERGEABLE", draft=False, branch="agent/issue-7", head="h1", base="main"):
    return {"state": state, "isDraft": draft, "mergeable": mergeable, "headRefOid": head, "baseRefName": base,
            "headRefName": branch, "title": "Add the thing"}


def check(status="passed", name="test", attempt=1):
    return {"name": name, "status": status, "attempt": attempt}


def decide(one=None, found=(check(),), has_main=True, item=None, testing=True):
    return merge_rules.decide(one or pr(), list(found), has_main, MAIN, item or {}, testing)


def fix_step(one=None, starts=(), active=(), item=None, chosen=None, cause=merge_rules.CONFLICTS):
    return merge_rules.fix_step(one or pr(mergeable="CONFLICTING"), 1, list(starts), set(active), MAIN,
                                {} if item is None else item, NOW, chosen or fixes.DEFAULTS, cause)


class DecideTest(unittest.TestCase):
    def test_a_review_holding_main_merges_once_its_check_passes(self):
        self.assertEqual(decide(), ("merge", None))

    def test_a_review_behind_main_takes_main_first(self):
        self.assertEqual(decide(has_main=False), ("update", None))

    def test_a_review_waits_for_its_check(self):
        self.assertEqual(decide(found=[check("queued")]), ("wait", "checks starting"))
        self.assertEqual(decide(found=[check("running")]), ("wait", "checks running"))

    def test_a_head_without_a_check_gets_one_or_merges_in_a_project_without_tests(self):
        self.assertEqual(decide(found=[]), ("check", None))
        self.assertEqual(decide(found=[], testing=False), ("merge", None))

    def test_a_failed_check_drops_the_review(self):
        for status in store.CHECK_FAILURES:
            self.assertEqual(decide(found=[check(status, attempt=2)]), ("drop", "checks failed"))

    def test_merged_closed_draft_and_gone_reviews_leave(self):
        self.assertEqual(decide(pr(state="MERGED")), ("drop", None))
        self.assertEqual(decide(pr(state="CLOSED")), ("drop", "closed"))
        self.assertEqual(decide(pr(draft=True)), ("drop", "converted to draft"))
        self.assertEqual(decide(pr(head=None)), ("drop", "its branch agent/issue-7 is gone"))
        self.assertEqual(decide({"state": "GONE"}), ("drop", "it's no longer in the store"))
        self.assertEqual(merge_rules.decide(pr(base="local-desk"), [], False, None, {}),
                         ("drop", "the main checkout has no local-desk branch"))

    def test_a_conflicting_review_goes_to_a_fix(self):
        self.assertEqual(decide(pr(mergeable="CONFLICTING"), has_main=False), ("fix", merge_rules.CONFLICTS))
        self.assertEqual(decide(pr(mergeable="UNKNOWN"), has_main=False), ("wait", "git couldn't try the merge"))

    def test_main_that_merged_in_but_did_not_take_drops_the_review(self):
        self.assertEqual(decide(has_main=False, item={"main": MAIN}), ("drop", "main merge didn't land"))


class MainBrokeTest(unittest.TestCase):
    def test_checks_that_main_broke_go_to_a_fix(self):
        self.assertEqual(decide(found=[check("failed", attempt=2)], item={"passed": True}), ("fix", merge_rules.BROKE))

    def test_a_failed_re_check_after_main_moved_goes_to_the_fix_without_merging_main_in(self):
        rechecked = {**check("failed", attempt=2), "recheck": True}
        self.assertEqual(decide(found=[rechecked], has_main=False), ("fix", merge_rules.BROKE))
        # A re-check still running leaves the review to its usual steps.
        self.assertEqual(decide(found=[{**check("running"), "recheck": True}], has_main=False), ("update", None))

    def test_checks_that_failed_before_main_merged_in_drop_the_review(self):
        self.assertEqual(decide(found=[check("failed")], item={"passed": False}), ("drop", "checks failed"))

    def test_a_head_under_fix_waits_for_it_even_when_main_moves(self):
        self.assertEqual(decide(has_main=False, item={"passed": True, "brokenHead": "h1"}), ("fix", merge_rules.BROKE))

    def test_a_fixed_head_that_fails_too_drops_the_review(self):
        item = {"passed": True, "brokenHead": "h0"}
        self.assertEqual(decide(found=[check("failed")], item=item),
                         ("drop", f"{merge_rules.BROKE}; auto-fix couldn't make them pass"))

    def test_the_fix_holds_the_queue_and_notes_the_head_it_mends(self):
        item = {"passed": True}
        self.assertEqual(fix_step(pr(), item=item, cause=merge_rules.BROKE),
                         ("wait", f"{merge_rules.BROKE}; auto-fix adapting it to main"))
        self.assertEqual((item["brokenHead"], item["brokenAt"]), ("h1", NOW))

    def test_a_review_no_fix_will_come_for_leaves_as_its_checks_failed(self):
        self.assertEqual(fix_step(pr(branch="feature/x"), cause=merge_rules.BROKE), ("drop", "checks failed"))


class RanOutOfTimeTest(unittest.TestCase):
    """What the queue does with a head whose checks reached their time limit, as `timeouts` counts them."""

    def late(self, status="timed-out", timeouts=2, **extra):
        return [{**check(status, attempt=2), "timeouts": timeouts, **extra}]

    def test_a_head_the_queue_asked_a_check_of_leaves_naming_the_timeouts_and_never_goes_to_a_fix(self):
        why = ("drop", "checks ran out of time twice, and no test failed")
        for item in ({"checkHead": "h1"}, {"checkHead": "h1", "passed": True},
                     {"checkHead": "h1", "passed": True, "brokenHead": "h0"}):
            self.assertEqual(decide(found=self.late(), item=item), why)
        self.assertEqual(decide(found=self.late(timeouts=4), item={"checkHead": "h1"})[1],
                         "checks ran out of time 4 times, and no test failed")

    def test_a_head_that_ran_out_of_time_before_the_queue_asked_is_checked_again(self):
        self.assertEqual(decide(found=self.late()), ("check", "ran out of time twice; checks starting"))
        self.assertEqual(decide(found=self.late(), item={"checkHead": "h0"})[0], "check")
        # A project that dropped its `test` command has no check to run again.
        self.assertEqual(decide(found=self.late(), testing=False)[0], "drop")

    def test_the_wait_for_another_attempt_says_the_last_one_ran_out_of_time(self):
        self.assertEqual(decide(found=self.late("queued", 1)), ("wait", "ran out of time once; checks starting"))
        self.assertEqual(decide(found=self.late("running", 1)), ("wait", "ran out of time once; checks running"))

    def test_a_re_check_that_ran_out_of_time_takes_main_instead_of_a_fix(self):
        self.assertEqual(decide(found=self.late(recheck=True), has_main=False), ("update", None))

    def test_a_batch_says_its_check_ran_out_of_time(self):
        step = merge_rules.batch_step(batch(), [{"pr": 1}, {"pr": 2}], MAIN, self.late(), ["h1", "h2"],
                                      ["OPEN", "OPEN"])
        self.assertEqual(step, ("fail", "checks ran out of time twice"))


class FixStepTest(unittest.TestCase):
    def test_a_conflicting_agent_review_holds_the_queue_for_its_fix(self):
        item = {}
        self.assertEqual(fix_step(item=item), ("wait", f"{merge_rules.CONFLICTS}; auto-fix resolving"))
        self.assertEqual((item["conflictHead"], item["conflictAt"]), ("h1", NOW))

    def test_a_fix_that_failed_lets_the_review_go_unless_a_run_still_works_it(self):
        starts = [(NOW - 600, 1, "h1", MAIN)]
        self.assertEqual(fix_step(starts=starts), ("drop", f"{merge_rules.CONFLICTS}; auto-fix couldn't resolve them"))
        self.assertEqual(fix_step(starts=starts, active=[1]), ("wait", f"{merge_rules.CONFLICTS}; auto-fix resolving"))

    def test_a_review_no_fix_will_come_for_leaves_at_once(self):
        self.assertEqual(fix_step(chosen={"auto": False, "maxTries": 2}), ("drop", merge_rules.CONFLICTS))

    def test_a_conflicting_head_notes_whether_its_checks_passed_for_the_fix_that_follows(self):
        item = {"brokenHead": "h0", "brokenAt": NOW - 60}
        merge_rules.fix_step(pr(mergeable="CONFLICTING"), 1, [], set(), MAIN, item, NOW, fixes.DEFAULTS,
                             merge_rules.CONFLICTS, [check()])
        self.assertEqual(item, {"conflictHead": "h1", "conflictAt": NOW, "conflicted": True, "passed": True})
        item = {}
        merge_rules.fix_step(pr(mergeable="CONFLICTING"), 1, [], set(), MAIN, item, NOW, fixes.DEFAULTS,
                             merge_rules.CONFLICTS, [check("failed")])
        self.assertFalse(item["passed"])

    def test_the_cause_names_what_broke_a_queued_reviews_checks(self):
        state = {"queue": [{"pr": 1, "brokenHead": "h1", "conflicted": True}, {"pr": 2, "brokenHead": "h2"},
                           {"pr": 3, "conflicted": True}]}
        self.assertEqual([merge_rules.cause(state, n) for n in (1, 2, 3, 4)], ["conflict", "main", None, None])

    def test_a_review_leaves_once_its_head_has_conflicted_for_fix_wait(self):
        item = {"conflictHead": "h1", "conflictAt": NOW - merge_rules.FIX_WAIT}
        self.assertEqual(fix_step(item=item), ("drop", f"{merge_rules.CONFLICTS}; no auto-fix landed in 60 minutes"))


def batch(prs=(1, 2), sha="b1", main=MAIN):
    return {"prs": list(prs), "sha": sha, "main": main, "branch": "merge-queue/1", "base": "main", "at": NOW,
            "heads": [f"h{n}" for n in prs], "branches": [f"agent/issue-{n}" for n in prs]}


class ChooseBatchTest(unittest.TestCase):
    def test_the_passing_reviews_at_the_head_go_together(self):
        sights = [(1, pr(), [check()]), (2, pr(), [check()]), (3, pr(), [check("failed")]), (4, pr(), [check()])]
        self.assertEqual([number for number, _ in merge_rules.choose_batch(sights, "update")], [1, 2])

    def test_a_review_for_another_base_ends_the_batch(self):
        sights = [(1, pr(), [check()]), (2, pr(base="local-desk"), [check()])]
        self.assertEqual(merge_rules.choose_batch(sights, "update"), [])

    def test_a_head_ready_to_merge_alone_is_not_batched(self):
        self.assertEqual(merge_rules.choose_batch([(1, pr(), [check()]), (2, pr(), [check()])], "merge"), [])

    def test_a_review_without_passed_checks_cannot_join(self):
        for found in ([], [check("running")], [check("failed")]):
            self.assertFalse(merge_rules.batchable(pr(), found))
        self.assertFalse(merge_rules.batchable(pr(mergeable="CONFLICTING"), [check()]))


class BatchStepTest(unittest.TestCase):
    def step(self, one=None, main=MAIN, found=(check(),), queue=(1, 2, 3), heads=("h1", "h2"),
             states=("OPEN", "OPEN")):
        return merge_rules.batch_step(one or batch(), [{"pr": n} for n in queue], main, list(found), list(heads),
                                      list(states))

    def test_a_batch_whose_check_passed_lands(self):
        self.assertEqual(self.step(), ("land", None))

    def test_a_batch_waits_for_its_check(self):
        self.assertEqual(self.step(found=[check("queued")]), ("wait", "checks starting"))
        self.assertEqual(self.step(found=[check("running")]), ("wait", "checks running"))

    def test_a_failed_or_cancelled_check_fails_the_batch(self):
        self.assertEqual(self.step(found=[check("failed")]), ("fail", "checks failed"))
        self.assertEqual(self.step(found=[]), ("fail", "check didn't run"))

    def test_main_moving_or_the_queue_changing_starts_the_batch_again(self):
        self.assertEqual(self.step(main="m2"), ("abandon", "main moved"))
        self.assertEqual(self.step(queue=(2, 1)), ("abandon", "the queue changed"))

    def test_a_member_whose_branch_moved_starts_the_batch_again(self):
        self.assertEqual(self.step(heads=("h1", "h9")), ("abandon", "#2 moved"))
        self.assertEqual(self.step(heads=("h1", None)), ("abandon", "#2 moved"))
        unknown = {key: value for key, value in batch().items() if key != "heads"}
        self.assertEqual(self.step(unknown), ("abandon", "a member moved"))

    def test_a_member_that_closed_or_left_the_store_starts_the_batch_again(self):
        self.assertEqual(self.step(states=("CLOSED", "OPEN")), ("abandon", "#1 closed"))
        self.assertEqual(self.step(states=("OPEN", "GONE")), ("abandon", "#2 is no longer in the store"))
        self.assertEqual(self.step(states=("CLOSED", "CLOSED")), ("abandon", "#1 closed, #2 closed"))
        # The close is the reason, whether its cleanup deleted the branch, or the batch's check still runs or failed.
        self.assertEqual(self.step(states=("CLOSED", "OPEN"), heads=(None, "h2")), ("abandon", "#1 closed"))
        for status in ("running", "failed"):
            self.assertEqual(self.step(states=("CLOSED", "OPEN"), found=[check(status)]), ("abandon", "#1 closed"))


if __name__ == "__main__":
    unittest.main()
