"""Tests for agent-desk/lib/merges.py, which merges the queued reviews in local git, each tested against the main it
lands on. The ticks run git against temporary repositories and a temporary store."""

import copy
import io
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import merge_rules  # noqa: E402
import merges  # noqa: E402
import store  # noqa: E402
from merge_case import NOW, REPO, GitCase, git  # noqa: E402


class ShownTest(unittest.TestCase):
    def test_the_queue_shows_what_merges_and_waits_since_when_and_where_main_stands(self):
        state = {"queue": [{"pr": 1, "note": "checks running", "added": NOW - 600, "began": NOW - 60},
                           {"pr": 2, "added": NOW - 300}], "dropped": [
            {"pr": 3, "reason": "checks failed", "at": NOW, "head": "h3"}]}
        origin = {"ahead": 2, "push": {"state": "ok"}}
        self.assertEqual(merges.shown(state, origin), {
            "queue": [{"pr": 1, "note": "checks running", "state": "merging", "since": NOW - 60},
                      {"pr": 2, "note": "waiting", "state": "waiting", "since": NOW - 300}],
            "dropped": [{"pr": 3, "reason": "checks failed", "head": "h3"}], "ahead": 2, "push": {"state": "ok"}})

    def test_the_status_prints_main_s_last_move_each_check_slot_and_the_waiting_checks_above_the_queue(self):
        state = {"queue": [{"pr": 1, "note": "checks starting", "began": NOW - 240}, {"pr": 2, "added": NOW - 4800},
                           {"pr": 3}], "dropped": []}
        facts = {"slots": [{"text": "check slot 1: #2 own check, running 6 min", "late": False}],
                 "waiting": ["check waiting 1 of 1: #1 merge check, asked 19:05"],
                 "checks": {1: {"state": "queued", "place": 1, "of": 1},
                            2: {"state": "running", "since": NOW - 360, "late": False}},
                 "moved": "main last moved 14 min ago, at 18:54, by review #9"}
        out = io.StringIO()
        with redirect_stdout(out):
            merges.report(merges.shown(state, slots=facts), False, NOW)
        self.assertEqual(out.getvalue().splitlines(), [
            "Main last moved 14 min ago, at 18:54, by review #9.", "Check slot 1: #2 own check, running 6 min.",
            "Check waiting 1 of 1: #1 merge check, asked 19:05.",
            "#1 merging 4 min: checks starting · waiting for a check slot",
            "#2 waiting 1 h 20 min: checks running 6 min", "#3 waiting"])
        # An empty queue shows no slots.
        self.assertNotIn("slots", merges.shown({"queue": [], "dropped": []}, slots=facts))

    def test_a_stopped_review_carries_its_stop_and_the_reviews_behind_it_wait_on_it(self):
        stop = {"where": "the main checkout", "files": "README.md"}
        state = {"queue": [{"pr": 275, "note": "stopped: ...", "stopped": stop}, {"pr": 289}], "dropped": []}
        self.assertEqual(merges.shown(state)["queue"], [
            {"pr": 275, "note": "stopped: ...", "state": "waiting", "stopped": stop},
            {"pr": 289, "note": "waiting", "state": "waiting"}])

    def test_a_move_puts_a_review_beside_another_and_keeps_what_merges(self):
        state = {"queue": [{"pr": 1, "note": "checks running", "began": NOW}, {"pr": 2}, {"pr": 3}], "dropped": []}
        self.assertIsNone(merges.move(state, 3, 2, False))
        self.assertEqual([item["pr"] for item in state["queue"]], [1, 3, 2])
        self.assertIsNone(merges.move(state, 3, 2, True))
        self.assertEqual([item["pr"] for item in state["queue"]], [1, 2, 3])
        self.assertEqual(state["queue"][0], {"pr": 1, "note": "checks running", "began": NOW})
        self.assertEqual(merges.move(state, 9, 1, False), "#9 isn't in the merge queue.")
        self.assertEqual(merges.move(state, 1, 9, False), "#9 isn't in the merge queue.")
        self.assertEqual(merges.move(state, 1, 1, False), "#1 can't move beside itself.")
        self.assertEqual([item["pr"] for item in state["queue"]], [1, 2, 3])

    def test_a_move_ahead_of_what_merges_makes_it_wait_again(self):
        state = {"queue": [{"pr": 1, "note": "checks running", "began": NOW, "added": NOW - 60, "main": "m1"},
                           {"pr": 2, "added": NOW - 30}], "dropped": []}
        merges.move(state, 2, 1, False)
        self.assertTrue(state["queue"][0]["placed"])
        self.assertEqual(merges.shown(state)["queue"], [
            {"pr": 2, "note": "next to merge", "state": "waiting", "since": NOW - 30},
            {"pr": 1, "note": "waiting", "state": "waiting", "since": NOW - 60}])
        # What the queue knows of the review's head stays for its next turn.
        self.assertEqual(state["queue"][1], {"pr": 1, "added": NOW - 60, "main": "m1"})

    def test_a_move_into_a_batch_ends_its_turn_and_one_behind_it_leaves_it(self):
        def state():
            return {"queue": [{"pr": 1, "note": "batch with #2: checks running", "began": NOW},
                              {"pr": 2, "note": "batch with #1: checks running", "began": NOW}, {"pr": 3}, {"pr": 4}],
                    "batch": {"prs": [1, 2]}, "dropped": []}
        behind = state()
        merges.move(behind, 4, 3, False)
        self.assertEqual([one["state"] for one in merges.shown(behind)["queue"]],
                         ["merging", "merging", "waiting", "waiting"])
        into = state()
        merges.move(into, 3, 2, False)
        self.assertEqual([(one["pr"], one["state"]) for one in merges.shown(into)["queue"]],
                         [(1, "waiting"), (3, "waiting"), (2, "waiting"), (4, "waiting")])

    def test_a_stop_names_the_main_checkout_or_the_worktree_folder_and_lists_the_files(self):
        with tempfile.TemporaryDirectory() as root:
            main = Path(root) / "demo"
            main.mkdir()
            self.assertEqual(merges.stop_of(main, Path(root) / "demo" / ".", {"b.md", "a.md"}),
                             {"where": "the main checkout", "files": "a.md, b.md"})
            self.assertEqual(merges.stop_of(main, Path(root) / "demo-local", {"1", "2", "3", "4", "5"}),
                             {"where": "demo-local", "files": "1, 2, 3 and 2 more"})


class TickTest(GitCase):
    def test_a_clean_review_holding_main_lands_on_main_as_tested(self):
        number, _ = self.review("issue-7", {"new.txt": "new\n"})
        before, head = self.head("main"), self.head("agent/issue-7")
        self.finish("agent/issue-7")

        state = self.tick(self.queue(number))
        self.assertEqual(state["queue"], [])
        main = self.head("main")
        self.assertEqual(git(self.main, "rev-parse", "HEAD"), main)
        self.assertEqual(git(self.main, "log", "-1", "--format=%P", main).split(), [before, head])
        self.assertEqual(git(self.main, "rev-parse", f"{main}^{{tree}}"), git(self.main, "rev-parse", f"{head}^{{tree}}"))
        self.assertEqual(git(self.main, "log", "-1", "--format=%s", main), "Merge review #1 from agent/issue-7")
        self.assertEqual((self.main / "new.txt").read_text(), "new\n")
        self.assertEqual(self.merged_sha(number), main)
        self.assertEqual(self.desk.item(REPO, number)["state"], "MERGED")
        self.assertEqual(self.at.landed, [("main", before, main)])
        self.assertEqual(state["moved"], {"main": {"sha": main, "at": NOW, "prs": [number]}})

    def test_a_tick_killed_after_landing_records_the_merge_it_made_on_the_next(self):
        number, _ = self.review("issue-7", {"new.txt": "new\n"})
        self.finish("agent/issue-7")
        saved = self.queue(number)
        # The tick dies once main moved, before it records the review or saves the queue.
        with mock.patch.object(merges.Tick, "record", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                self.tick(copy.deepcopy(saved))
        landed = self.head("main")
        self.assertEqual(self.desk.item(REPO, number)["state"], "OPEN")

        state = self.tick(saved)
        self.assertEqual(state["queue"], [])
        self.assertEqual(self.head("main"), landed)
        self.assertEqual(self.merged_sha(number), landed)
        self.assertEqual(self.desk.checks(("queued",), REPO), [])

    def test_a_merge_the_store_failed_to_record_stays_queued_until_a_later_tick_records_it(self):
        number, _ = self.review("issue-7", {"new.txt": "new\n"})
        self.finish("agent/issue-7")
        failing = mock.patch.object(self.desk, "merge", side_effect=store.StoreError("database is locked"))
        with failing:
            state = self.tick(self.queue(number))
        landed = self.head("main")
        self.assertEqual(state["queue"][0]["note"],
                         f"merged as {landed[:7]}; the store couldn't record it: database is locked")
        self.assertEqual(self.desk.item(REPO, number)["state"], "OPEN")

        self.now += 60
        state = self.tick(state)
        self.assertEqual(state["queue"], [])
        self.assertEqual(self.head("main"), landed)
        self.assertEqual(self.merged_sha(number), landed)

    def test_a_review_its_base_took_as_it_was_records_its_own_head(self):
        number, _ = self.review("issue-7", {"new.txt": "new\n"})
        head = self.head("agent/issue-7")
        git(self.main, "merge", "-q", "--ff-only", "agent/issue-7")
        self.assertEqual(self.tick(self.queue(number))["queue"], [])
        self.assertEqual(self.merged_sha(number), head)
        self.assertEqual(self.at.landed, [])

    def test_a_head_without_a_check_gets_one_and_waits(self):
        number, _ = self.review("issue-7", {"new.txt": "new\n"})
        state = self.tick(self.queue(number))
        self.assertEqual(state["queue"][0]["note"], "checks starting")
        [row] = self.desk.checks(("queued",), REPO, "agent/issue-7")
        self.assertEqual(row["head_sha"], self.head("agent/issue-7"))

    def test_a_project_without_tests_merges_a_review_once_it_holds_main(self):
        number, _ = self.review("issue-7", {"new.txt": "new\n"})
        self.move_main({"other.txt": "other\n"})
        state = self.tick(self.queue(number), testing=False)
        self.assertEqual(state["queue"], [])
        self.assertTrue((self.main / "new.txt").exists())
        self.assertEqual(self.desk.checks(("queued",), REPO), [])

    def test_a_review_behind_main_takes_main_in_its_worktree_and_lands_once_that_head_passes(self):
        number, folder = self.review("issue-7", {"new.txt": "new\n"}, worktree=True)
        self.finish("agent/issue-7")
        main = self.move_main({"other.txt": "other\n"})

        state = self.tick(self.queue(number))
        item = state["queue"][0]
        head = self.head("agent/issue-7")
        self.assertEqual(git(folder, "rev-parse", "HEAD"), head)
        self.assertEqual(git(self.main, "log", "-1", "--format=%P", head).split()[1], main)
        self.assertTrue((folder / "other.txt").exists())
        self.assertEqual((item["note"], item["main"], item["passed"]), ("merged main; checks starting", main, True))
        self.assertEqual([row["head_sha"] for row in self.desk.checks(("queued",), REPO, "agent/issue-7")], [head])
        # The queue notes the head it asked a check of, which the Merging list calls a merge check.
        self.assertEqual(item["checkHead"], head)

        self.now += 60
        self.finish("agent/issue-7")
        state = self.tick(state)
        self.assertEqual(state["queue"], [])
        self.assertEqual(git(self.main, "log", "-1", "--format=%P", self.head("main")).split(), [main, head])

    def test_a_review_merged_during_its_re_check_holds_the_queue_when_main_breaks_it(self):
        number, _ = self.review("issue-7", {"new.txt": "new\n"})
        self.finish("agent/issue-7")
        main = self.move_main({"other.txt": "other\n"})
        recheck = self.desk.check_queue(REPO, "agent/issue-7", self.head("agent/issue-7"), "main", main, recheck=True)
        self.desk.check_started(recheck, self.root / "recheck.log")

        state = self.tick(self.queue(number))
        self.assertTrue(state["queue"][0]["passed"])
        self.finish("agent/issue-7", "failed")
        [item] = self.tick(state)["queue"]
        self.assertEqual(item["note"], f"{merge_rules.BROKE}; auto-fix adapting it to main")

    def test_a_waiting_or_running_check_counts_as_passed_only_when_it_is_a_re_check(self):
        for slug, recheck in (("issue-7", True), ("issue-8", False)):
            branch = f"agent/{slug}"
            self.review(slug, {f"{slug}.txt": "new\n"})
            head = self.head(branch)
            if recheck:
                self.finish(branch)
            number = self.desk.check_queue(REPO, branch, head, "main", self.head("main"), recheck=recheck)
            # The check waits, then runs, then fails its first attempt, whose retry waits.
            for step in (lambda: None, lambda: self.desk.check_started(number, self.root / "check.log"),
                         lambda: self.desk.check_ended(number, "failed", rerun=True)):
                step()
                self.assertEqual(merge_rules.had_passed(merges.checks_of(self.desk, REPO, branch, head)), recheck)

    def test_a_review_merged_during_its_first_check_leaves_when_its_checks_fail(self):
        number, _ = self.review("issue-7", {"new.txt": "new\n"})
        self.desk.check_queue(REPO, "agent/issue-7", self.head("agent/issue-7"))
        self.move_main({"other.txt": "other\n"})
        state = self.tick(self.queue(number))
        self.assertFalse(state["queue"][0]["passed"])
        self.finish("agent/issue-7", "failed")
        state = self.tick(state)
        self.assertEqual(state["queue"], [])
        self.assertTrue(state["dropped"][0]["reason"].startswith(merge_rules.FAILED))

    def test_a_review_without_a_worktree_takes_main_without_one(self):
        number, _ = self.review("issue-7", {"new.txt": "new\n"})
        old = self.head("agent/issue-7")
        main = self.move_main({"other.txt": "other\n"})
        self.tick(self.queue(number))
        self.assertEqual(git(self.main, "log", "-1", "--format=%P", self.head("agent/issue-7")).split(), [old, main])

    def test_a_worktree_with_uncommitted_changes_waits(self):
        number, folder = self.review("issue-7", {"new.txt": "new\n"}, worktree=True)
        self.move_main({"other.txt": "other\n"})
        (folder / "new.txt").write_text("half done\n")
        old = self.head("agent/issue-7")
        state = self.tick(self.queue(number))
        self.assertEqual(state["queue"][0]["note"], f"its worktree {folder} has uncommitted changes")
        self.assertEqual(self.head("agent/issue-7"), old)

    def test_an_untracked_file_main_adds_keeps_its_review_waiting_and_the_queue_goes_on(self):
        first, folder = self.review("issue-7", {"seven.txt": "7\n"}, worktree=True)
        self.move_main({"other.txt": "other\n"})
        (folder / "other.txt").write_text("mine\n")
        old = self.head("agent/issue-7")
        second, _ = self.review("issue-8", {"eight.txt": "8\n"})
        self.finish("agent/issue-8")

        state = self.tick(self.queue(first, second))
        why = f"its worktree {folder} has untracked other.txt, which merging main would overwrite"
        self.assertEqual(state["queue"], [{"pr": first, "added": NOW, "note": why, "aside": True}])
        self.assertEqual(self.head("agent/issue-7"), old)
        self.assertEqual((folder / "other.txt").read_text(), "mine\n")
        self.assertEqual(self.merged_sha(second), self.head("main"))
        self.assertEqual(merges.shown(state)["queue"], [{"pr": first, "note": why, "state": "waiting", "since": NOW,
                                                         "aside": True}])

        # Once the file goes, the review takes main on the next tick.
        (folder / "other.txt").unlink()
        state = self.tick(state)
        self.assertEqual(state["queue"][0]["note"], "merged main; checks starting")
        self.assertNotIn("aside", state["queue"][0])

    def running(self, branch):
        """Queues and starts a check of the branch's head, and returns its number."""
        number = self.desk.check_queue(REPO, branch, self.head(branch))
        self.desk.check_started(number, self.root / f"check-{number}.log")
        return number

    def order(self, state):
        return [item["pr"] for item in state["queue"]]

    def test_a_review_whose_checks_run_goes_ahead_of_one_that_needs_the_only_slot(self):
        first, _ = self.review("issue-7", {"seven.txt": "7\n"})
        second, _ = self.review("issue-8", {"eight.txt": "8\n"})
        third, _ = self.review("issue-9", {"nine.txt": "9\n"})
        self.finish("agent/issue-7")
        self.move_main({"other.txt": "other\n"})
        check = self.running("agent/issue-9")
        head = self.head("agent/issue-9")
        with mock.patch.object(merges.check_slots, "slot_count", return_value=1):
            state = self.tick(self.queue(first, second, third))
            self.assertEqual(self.order(state), [third, first, second])
            self.assertEqual([(one["pr"], one["state"], one["note"]) for one in merges.shown(state)["queue"]],
                             [(third, "merging", "checks running"), (first, "waiting", "waiting"),
                              (second, "waiting", "waiting")])
            # Its check runs on: the queue merges main into neither review while it does.
            self.tick(state)
            self.assertEqual((self.desk.check(check)["status"], self.head("agent/issue-9")), ("running", head))
            self.assertEqual(self.order(state), [third, first, second])
            # Once it passes, it goes on as the first, here in a batch with the next passed review.
            self.desk.check_ended(check, "passed")
            self.tick(state)
        self.assertEqual(state["batch"]["prs"], [third, first])

    def test_a_review_that_went_ahead_gives_its_place_back_when_its_checks_fail(self):
        first, _ = self.review("issue-7", {"seven.txt": "7\n"})
        second, _ = self.review("issue-8", {"eight.txt": "8\n"})
        self.finish("agent/issue-7")
        self.move_main({"other.txt": "other\n"})
        check = self.running("agent/issue-8")
        with mock.patch.object(merges.check_slots, "slot_count", return_value=1):
            state = self.tick(self.queue(first, second))
            self.assertEqual(self.order(state), [second, first])
            # A second try keeps its place until it ends too.
            self.desk.check_ended(check, "failed", rerun=True)
            self.tick(state)
            self.assertEqual(self.order(state), [second, first])
            self.finish("agent/issue-8", "failed")
            self.tick(state)
        self.assertEqual(self.order(state), [first, second])
        self.assertEqual(state["queue"][0]["note"], "merged main; checks starting")
        self.assertNotIn("ahead", state["queue"][1])

    def test_no_review_goes_ahead_with_a_free_slot_or_past_one_the_person_put_first(self):
        first, _ = self.review("issue-7", {"seven.txt": "7\n"})
        second, _ = self.review("issue-8", {"eight.txt": "8\n"})
        self.move_main({"other.txt": "other\n"})
        self.running("agent/issue-8")
        with mock.patch.object(merges.check_slots, "slot_count", return_value=2):
            self.assertEqual(self.order(self.tick(self.queue(first, second))), [first, second])
        state = self.queue(second, first)
        merges.move(state, first, second, False)
        with mock.patch.object(merges.check_slots, "slot_count", return_value=1):
            self.assertEqual(self.order(self.tick(state)), [first, second])

    def test_a_review_set_aside_comes_after_the_reviews_that_go_past_it(self):
        state = {"queue": [{"pr": 1, "note": "its worktree has uncommitted changes", "aside": True},
                           {"pr": 2, "note": "checks running"}, {"pr": 3}], "dropped": []}
        self.assertEqual([one["note"] for one in merges.shown(state)["queue"]],
                         ["checks running", "waiting", "its worktree has uncommitted changes"])

    def test_a_conflict_holds_the_queue_for_a_fix_or_leaves_without_one(self):
        number, folder = self.review("issue-7", {"shared.txt": "one\nTWO\nthree\n"}, worktree=True)
        self.finish("agent/issue-7")
        self.move_main({"shared.txt": "one\n2\nthree\n"})
        old = self.head("agent/issue-7")

        state = self.tick(self.queue(number))
        self.assertEqual(state["queue"][0]["note"], f"{merge_rules.CONFLICTS}; auto-fix resolving")
        self.assertEqual(self.head("agent/issue-7"), old)
        self.assertEqual(git(folder, "status", "--porcelain"), "")

        state = self.tick(self.queue(number), chosen={"auto": False, "maxTries": 2})
        self.assertEqual(state["queue"], [])
        self.assertEqual(state["dropped"][0]["reason"], merge_rules.CONFLICTS)
        [note] = self.desk.item(REPO, number)["comments"]
        self.assertEqual(note["author"]["login"], "desk")
        self.assertEqual(note["body"], f"Left the merge queue on {old[:7]}: {merge_rules.CONFLICTS}.{merges.DESK_MARK}")

    def test_a_conflict_beside_a_folder_both_sides_changed_holds_the_queue_for_a_fix(self):
        # git 2.56's `merge-tree --write-tree --quiet` exits 0 on this pair, though the full merge conflicts in
        # shared.txt.
        (self.main / "t").mkdir()
        self.move_main({"t/x.txt": "x\n", "t/y.txt": "y\n"})
        number, folder = self.review("issue-7", {"shared.txt": "one\nTWO\nthree\n", "t/y.txt": "y from the branch\n"},
                                     worktree=True)
        self.finish("agent/issue-7")
        self.move_main({"shared.txt": "one\n2\nthree\n", "t/x.txt": "x from main\n"})

        state = self.tick(self.queue(number))
        self.assertEqual(state["queue"][0]["note"], f"{merge_rules.CONFLICTS}; auto-fix resolving")
        self.assertEqual(git(folder, "status", "--porcelain"), "")

    def test_a_worktree_merge_that_conflicts_where_merge_tree_finds_none_names_the_files(self):
        number, folder = self.review("issue-7", {"shared.txt": "one\nTWO\nthree\n"}, worktree=True)
        self.finish("agent/issue-7")
        self.move_main({"shared.txt": "one\n2\nthree\n"})

        with mock.patch.object(merges.checks, "merges_with", return_value="MERGEABLE"):
            state = self.tick(self.queue(number))
        why = f"git couldn't merge main in its worktree {folder}: main conflicts in shared.txt"
        self.assertEqual(state["queue"], [{"pr": number, "added": NOW, "note": why, "aside": True}])
        self.assertEqual(git(folder, "status", "--porcelain"), "")

    def test_a_failed_check_drops_the_review_and_the_queue_goes_on(self):
        first, _ = self.review("issue-7", {"seven.txt": "7\n"})
        second, _ = self.review("issue-8", {"eight.txt": "8\n"})
        check_id = self.finish("agent/issue-7", "failed")
        self.finish("agent/issue-8")
        state = self.tick(self.queue(first, second))
        self.assertEqual([one["pr"] for one in state["dropped"]], [first])
        self.assertEqual(state["dropped"][0]["reason"], f"checks failed (check {check_id})")
        # The second took main, since the first never landed, and waits for its check.
        self.assertEqual(state["queue"], [])
        self.assertTrue((self.main / "eight.txt").exists())
        self.assertFalse((self.main / "seven.txt").exists())

    def test_a_dirty_main_checkout_stops_the_queue_until_the_change_goes(self):
        number, _ = self.review("issue-7", {"shared.txt": "one\ntwo\nthree\nfour\n"})
        self.finish("agent/issue-7")
        (self.main / "shared.txt").write_text("mine\n")
        before = self.head("main")

        second, _ = self.review("issue-8", {"eight.txt": "8\n"})
        state = self.tick(self.queue(number, second), testing=False)
        self.assertEqual(self.head("main"), before)
        self.assertEqual(state["queue"][0]["note"],
                         "stopped: the main checkout has uncommitted changes to shared.txt, which the merge changes")
        self.assertEqual(state["queue"][0]["stopped"], {"where": "the main checkout", "files": "shared.txt"})
        self.assertNotIn("stopped", state["queue"][1])
        self.assertEqual((self.main / "shared.txt").read_text(), "mine\n")
        # A tick that finds the change still there keeps the stop.
        self.assertEqual(self.tick(state, testing=False)["queue"][0]["stopped"]["files"], "shared.txt")

        git(self.main, "checkout", "--", "shared.txt")
        self.assertEqual(self.tick(state, testing=False)["queue"], [])
        self.assertEqual((self.main / "shared.txt").read_text(), "one\ntwo\nthree\nfour\n")

    def test_a_change_to_a_file_the_merge_leaves_alone_stays(self):
        number, _ = self.review("issue-7", {"new.txt": "new\n"})
        self.finish("agent/issue-7")
        (self.main / "shared.txt").write_text("mine\n")
        self.assertEqual(self.tick(self.queue(number))["queue"], [])
        self.assertEqual((self.main / "shared.txt").read_text(), "mine\n")
        self.assertTrue((self.main / "new.txt").exists())

    def test_a_main_checkout_on_another_branch_keeps_its_files_while_main_moves(self):
        number, _ = self.review("issue-7", {"new.txt": "new\n"})
        self.finish("agent/issue-7")
        git(self.main, "checkout", "-q", "-b", "mine")
        self.assertEqual(self.tick(self.queue(number))["queue"], [])
        self.assertFalse((self.main / "new.txt").exists())
        self.assertEqual(git(self.main, "show", f"{self.head('main')}:new.txt"), "new")

    def test_a_detached_main_checkout_keeps_its_files_while_main_moves(self):
        number, _ = self.review("issue-7", {"new.txt": "new\n"})
        self.finish("agent/issue-7")
        detached = git(self.main, "rev-parse", "HEAD")
        git(self.main, "checkout", "-q", "--detach")
        self.assertEqual(self.tick(self.queue(number))["queue"], [])
        self.assertEqual(git(self.main, "rev-parse", "HEAD"), detached)
        self.assertFalse((self.main / "new.txt").exists())
        self.assertEqual(self.merged_sha(number), self.head("main"))

    def test_a_review_for_another_base_lands_on_that_base(self):
        git(self.main, "branch", "local-desk")
        number, _ = self.review("issue-7", {"new.txt": "new\n"}, base="local-desk")
        self.finish("agent/issue-7")
        main = self.head("main")
        self.assertEqual(self.tick(self.queue(number))["queue"], [])
        self.assertEqual(self.head("main"), main)
        self.assertEqual(self.merged_sha(number), self.head("local-desk"))


class BatchTest(GitCase):
    def two_behind_main(self):
        """Two reviews whose checks passed, then a main that moved past both."""
        first, _ = self.review("issue-7", {"seven.txt": "7\n"})
        second, _ = self.review("issue-8", {"eight.txt": "8\n"})
        self.finish("agent/issue-7")
        self.finish("agent/issue-8")
        return first, second, self.move_main({"other.txt": "other\n"})

    def test_passing_reviews_are_merged_onto_a_branch_and_tested_together_then_land(self):
        first, second, main = self.two_behind_main()
        state = self.tick(self.queue(first, second))
        batch = state["batch"]
        self.assertEqual((batch["prs"], batch["branch"], batch["main"]), ([first, second], f"merge-queue/{NOW}", main))
        self.assertEqual(self.head(batch["branch"]), batch["sha"])
        [row] = self.desk.checks(("queued",), REPO, batch["branch"])
        self.assertEqual(row["head_sha"], batch["sha"])
        self.assertEqual(state["queue"][0]["note"], f"batch with #{second}: checks starting")
        # Neither branch moved: the batch merged them as they stood.
        self.assertEqual(self.head("main"), main)

        self.now += 60
        self.finish(batch["branch"], head=batch["sha"])
        state = self.tick(state)
        self.assertNotIn("batch", state)
        self.assertEqual(state["queue"], [])
        self.assertEqual(self.head("main"), batch["sha"])
        self.assertEqual([self.merged_sha(first), self.merged_sha(second)], batch["merges"])
        self.assertEqual(state["moved"]["main"]["prs"], [first, second])
        self.assertTrue((self.main / "seven.txt").exists() and (self.main / "eight.txt").exists())
        self.assertEqual(git(self.main, "branch", "--list", "merge-queue/*"), "")

    def test_a_failed_batch_halves_the_next_one(self):
        first, second, _ = self.two_behind_main()
        state = self.tick(self.queue(first, second))
        branch, sha = state["batch"]["branch"], state["batch"]["sha"]
        self.finish(branch, "failed", head=sha)
        self.now += 60
        state = self.tick(state)
        self.assertNotIn("batch", state)
        self.assertEqual(state["limit"], 1)
        self.assertEqual(git(self.main, "branch", "--list", "merge-queue/*"), "")
        # The oldest goes alone: it takes main and waits for its check.
        self.assertEqual(state["queue"][0]["note"], "merged main; checks starting")
        self.assertIn(f"#{first}, #{second}: the batch's checks failed, so the next batch takes 1.", self.said)

    def test_main_moving_starts_the_batch_again_and_ends_its_check(self):
        first, second, _ = self.two_behind_main()
        state = self.tick(self.queue(first, second))
        old = state["batch"]
        self.move_main({"more.txt": "more\n"})
        self.now += 60
        with mock.patch.object(merges.subprocess, "run", wraps=subprocess.run):
            state = self.tick(state)
        self.assertIn(f"#{first}, #{second}: the batch starts again, since main moved.", self.said)
        self.assertEqual(self.desk.checks(("queued",), REPO, old["branch"]), [])
        self.assertEqual(state["batch"]["branch"], f"merge-queue/{self.now}")

    def test_a_member_pushed_to_during_its_test_starts_the_batch_again(self):
        first, second, _ = self.two_behind_main()
        state = self.tick(self.queue(first, second))
        tested = state["batch"]
        self.finish(tested["branch"], head=tested["sha"])
        # An agent commits to the first review's branch while the batch is tested.
        where = self.root / "late"
        git(self.main, "worktree", "add", "-q", str(where), "agent/issue-7")
        late = self.commit(where, {"late.txt": "late\n"}, "late work")
        self.now += 60
        state = self.tick(state)
        self.assertIn(f"#{first}, #{second}: the batch starts again, since #{first} moved.", self.said)
        self.assertNotEqual(self.head("main"), tested["sha"])
        self.assertEqual(self.desk.item(REPO, first)["state"], "OPEN")
        # The first review's new head takes main and waits for its own check.
        self.assertNotIn("batch", state)
        self.assertEqual(git(self.main, "rev-parse", "agent/issue-7^1"), late)

    def test_a_member_closed_during_its_test_leaves_the_queue_and_never_lands(self):
        first, second, main = self.two_behind_main()
        state = self.tick(self.queue(first, second))
        tested = state["batch"]
        self.finish(tested["branch"], head=tested["sha"])
        # The close leaves the branch, as it does when the branch's worktree has uncommitted changes.
        self.desk.set_state(REPO, first, "closed")
        self.now += 60
        state = self.tick(state)
        self.assertIn(f"#{first}, #{second}: the batch starts again, since #{first} closed.", self.said)
        self.assertEqual([(one["pr"], one["reason"]) for one in state["dropped"]], [(first, "closed")])
        self.assertEqual(self.desk.item(REPO, first)["state"], "CLOSED")
        self.assertEqual(self.head("main"), main)
        self.assertEqual(git(self.main, "branch", "--list", "merge-queue/*"), "")
        # The other review goes on alone, and lands without the closed one's file.
        self.assertEqual([item["pr"] for item in state["queue"]], [second])
        self.finish("agent/issue-8")
        state = self.tick(state)
        self.assertEqual((state["queue"], self.desk.item(REPO, second)["state"]), ([], "MERGED"))
        self.assertTrue((self.main / "eight.txt").exists())
        self.assertFalse((self.main / "seven.txt").exists())

    def test_a_close_while_the_batch_is_checked_ends_its_check(self):
        first, second, main = self.two_behind_main()
        state = self.tick(self.queue(first, second))
        tested = state["batch"]
        self.desk.set_state(REPO, second, "closed")
        self.now += 60
        state = self.tick(state)
        self.assertIn(f"#{first}, #{second}: the batch starts again, since #{second} closed.", self.said)
        self.assertEqual(self.desk.checks(("queued", "running"), REPO, tested["branch"]), [])
        self.assertEqual(self.head("main"), main)
        # The closed review leaves once the one ahead of it landed.
        self.finish("agent/issue-7")
        state = self.tick(state)
        self.assertEqual([(one["pr"], one["reason"]) for one in state["dropped"]], [(second, "closed")])
        self.assertEqual((state["queue"], self.desk.item(REPO, second)["state"]), ([], "CLOSED"))
        self.assertFalse((self.main / "eight.txt").exists())

    def test_a_batch_onto_a_dirty_main_checkout_waits(self):
        first, second, _ = self.two_behind_main()
        state = self.tick(self.queue(first, second))
        self.finish(state["batch"]["branch"], head=state["batch"]["sha"])
        (self.main / "eight.txt").write_text("mine\n")
        state = self.tick(state)
        self.assertIn("batch", state)
        self.assertIn("has uncommitted changes to eight.txt", state["queue"][0]["note"])
        stop = {"where": "the main checkout", "files": "eight.txt"}
        self.assertEqual([item.get("stopped") for item in state["queue"]], [stop, stop])

        (self.main / "eight.txt").unlink()
        state = self.tick(state)
        self.assertEqual(state["queue"], [])


class CommandTest(GitCase):
    def test_a_tick_git_cannot_finish_keeps_the_queue_and_says_why_on_its_first_review(self):
        with mock.patch.object(merges, "STATE", self.root / "merges"), \
                mock.patch.dict(os.environ, {"GH_REPO": REPO}), \
                mock.patch.object(merges.store, "Store", return_value=self.desk), \
                mock.patch.object(merges, "tick", side_effect=merges.GitError("git commit-tree failed: no identity")), \
                mock.patch.object(merges.pushes, "run_tick") as pushed, \
                mock.patch.object(merges.pushes, "shown", return_value={"ahead": 0, "push": {"state": "ok"}}), \
                mock.patch("builtins.print"):
            merges.save(merges.state_path(REPO), self.queue(4))
            self.assertEqual(merges.main(["merges.py", "tick", str(self.main)]), 0)
            state = merges.load(merges.state_path(REPO), NOW)
        self.assertEqual(state["queue"], [{"pr": 4, "added": NOW, "note": "waits: git commit-tree failed: no identity"}])
        pushed.assert_called_once()

    def command(self, mode, *numbers, run=""):
        """merges.main in `mode`, inside a run when `run` names one, returning its status and what it printed."""
        with mock.patch.object(merges, "STATE", self.root / "merges"), \
                mock.patch.dict(os.environ, {"GH_REPO": REPO, "AGENT_DESK_RUN": run, "AGENT_DESK_AUTHOR": ""}), \
                mock.patch.object(merges.store, "Store", return_value=self.desk), \
                mock.patch.object(merges, "tick") as ticked, \
                mock.patch.object(merges.pushes, "run_tick"), \
                mock.patch.object(merges.pushes, "shown", return_value={"ahead": 0, "push": {"state": "ok"}}), \
                mock.patch("sys.stdout", new_callable=io.StringIO) as out, \
                mock.patch("sys.stderr", new_callable=io.StringIO) as err:
            status = merges.main(["merges.py", mode, str(self.main), *numbers])
        self.ticked = ticked
        return status, out.getvalue() + err.getvalue()

    def queue_file(self):
        with mock.patch.object(merges, "STATE", self.root / "merges"):
            return merges.state_path(REPO).read_bytes()

    def test_an_agent_run_cannot_queue_a_merge_and_leaves_the_queue_as_it_was(self):
        with mock.patch.object(merges, "STATE", self.root / "merges"):
            merges.save(merges.state_path(REPO), self.queue(4))
        before = self.queue_file()
        status, said = self.command("add", "7", run="12")
        self.assertEqual(status, 1)
        self.assertIn("An agent run can't queue a merge", said)
        self.assertEqual(self.queue_file(), before)

    def test_an_agent_run_queues_nothing_when_no_queue_file_exists(self):
        status, _ = self.command("add", "7", run="12")
        self.assertEqual(status, 1)
        self.assertFalse((self.root / "merges").exists())

    def test_outside_a_run_merges_add_queues_as_before(self):
        status, said = self.command("add", "7")
        self.assertEqual(status, 0)
        self.assertIn("#7: queued to merge.", said)
        with mock.patch.object(merges, "STATE", self.root / "merges"):
            self.assertEqual([item["pr"] for item in merges.load(merges.state_path(REPO), NOW)["queue"]], [7])

    def test_move_reorders_the_queue_outside_a_run_and_says_when_it_cannot(self):
        with mock.patch.object(merges, "STATE", self.root / "merges"):
            merges.save(merges.state_path(REPO), self.queue(4, 5, 6))
        self.assertEqual(self.command("move", "6", "--before", "4")[0], 0)
        self.assertEqual(self.command("move", "4", "--after", "5")[0], 0)
        after = self.queue_file()
        with mock.patch.object(merges, "STATE", self.root / "merges"):
            self.assertEqual([item["pr"] for item in merges.load(merges.state_path(REPO), NOW)["queue"]], [6, 5, 4])
        status, said = self.command("move", "9", "--before", "4")
        self.assertEqual((status, said), (1, "#9 isn't in the merge queue.\n"))
        status, said = self.command("move", "4", "--before", "6", run="12")
        self.assertEqual(status, 1)
        self.assertIn("An agent run can't reorder a merge", said)
        self.assertEqual(self.command("move", "4", "6")[0], 2)
        self.assertEqual(self.queue_file(), after)

    def test_remove_status_and_tick_work_inside_a_run_as_outside_one(self):
        for run in ("", "12"):
            with self.subTest(run=run):
                with mock.patch.object(merges, "STATE", self.root / "merges"):
                    merges.save(merges.state_path(REPO), self.queue(4, 5))
                self.assertEqual(self.command("status", run=run)[0], 0)
                self.assertEqual(self.command("tick", run=run)[0], 0)
                self.ticked.assert_called_once()
                self.assertEqual(self.command("remove", "4", run=run)[0], 0)
                with mock.patch.object(merges, "STATE", self.root / "merges"):
                    self.assertEqual([item["pr"] for item in merges.load(merges.state_path(REPO), NOW)["queue"]], [5])


class MainCase(GitCase):
    """Runs merges.main, its tick included, against the temporary repositories and store."""

    def run_main(self, mode, *numbers, start=None):
        """
        The queue as merges.main in `mode` saved it, with pushes left out, and what it printed. With `start`, a landing
        runs and starts the sync with it; without, a landing does nothing.
        """
        opened, real = [], store.Store

        def desk(*_, **__):
            opened.append(real(self.root / "desk.sqlite"))
            return opened[-1]

        with mock.patch.object(merges, "STATE", self.root / "merges"), \
                mock.patch.dict(os.environ, {"GH_REPO": REPO}), \
                mock.patch.object(merges.store, "Store", side_effect=desk), \
                mock.patch.object(merges.pushes, "run_tick"), \
                mock.patch.object(merges.pushes, "shown", return_value={"ahead": 0, "push": {"state": "ok"}}), \
                mock.patch.object(merges.landing, *(("start_sync", start) if start else ("after_landing",))), \
                mock.patch("sys.stdout", new_callable=io.StringIO) as out, \
                mock.patch("sys.stderr", new_callable=io.StringIO):
            merges.main(["merges.py", mode, str(self.main), *map(str, numbers), "--json"])
            for one in opened:
                one.close()
            return merges.load(merges.state_path(REPO), NOW), out.getvalue()


class EmptiedQueueTest(MainCase):
    """A batch whose reviews all leave the queue while its check waits or runs."""

    def setUp(self):
        super().setUp()
        (self.main / ".agent-desk.json").write_text('{"test": "just test"}')
        (self.main / ".git" / "info" / "exclude").write_text(".agent-desk.json\n")
        self.numbers = []
        for slug in ("issue-7", "issue-8"):
            self.numbers.append(self.review(slug, {f"{slug}.txt": "new\n"})[0])
            self.finish(f"agent/{slug}")
        self.move_main({"other.txt": "other\n"})
        with mock.patch.object(merges, "STATE", self.root / "merges"):
            merges.save(merges.state_path(REPO), self.queue(*self.numbers))
        self.batch = self.run_main("tick")[0]["batch"]
        self.assertEqual(self.batch["prs"], self.numbers)

    def empty_and_tick(self):
        """Takes both reviews out, ticks, and returns the saved queue and the units the tick stopped."""
        state, _ = self.run_main("remove", *self.numbers)
        self.assertEqual((state["queue"], state["batch"]), ([], self.batch))
        stopped, real = [], subprocess.run

        def run(args, **kwargs):
            if args[0] != "systemctl":
                return real(args, **kwargs)
            stopped.append(args[-1])
            return subprocess.CompletedProcess(args, 0, "", "")

        with mock.patch.object(merges.subprocess, "run", side_effect=run):
            state, _ = self.run_main("tick")
        return state, stopped

    def assert_ended(self, state):
        self.assertEqual(state["queue"], [])
        self.assertNotIn("batch", state)
        self.assertEqual(self.desk.checks(merge_rules.PENDING, REPO, self.batch["branch"]), [])
        self.assertEqual(git(self.main, "branch", "--list", "merge-queue/*"), "")

    def test_the_next_tick_ends_the_running_check_stops_its_unit_and_deletes_the_branch(self):
        self.desk.check_started(self.batch["check"], self.root / "check.log")
        main = self.head("main")
        state, stopped = self.empty_and_tick()
        self.assert_ended(state)
        self.assertEqual(stopped, [merges.checks.unit_name(REPO, self.batch["check"])])
        self.assertEqual(self.head("main"), main)

    def test_a_tick_while_a_failed_sync_holds_the_queue_ends_the_waiting_check_too(self):
        merges.landing.note_sync(self.main, {"state": "failed", "command": "just atlas", "at": NOW, "code": 2,
                                             "log": "journalctl --user -u agent-desk-merges.service"})
        state, _ = self.empty_and_tick()
        self.assert_ended(state)


class SyncHoldTest(MainCase):
    """A project whose sync runs in the main checkout after a landing, which holds the queue while it runs or failed."""

    def setUp(self):
        super().setUp()
        (self.main / ".agent-desk.json").write_text('{"test": "just test", "sync": {"run": "true"}}')
        (self.main / ".git" / "info" / "exclude").write_text(".agent-desk.json\n")

    def ready(self, slug):
        number, _ = self.review(slug, {f"{slug}.txt": "new\n"})
        self.finish(f"agent/{slug}")
        return number

    def main_tick(self, start=None):
        """The queue as merges.main's tick leaves it, and what the tick printed."""
        return self.run_main("tick", start=start)

    def test_a_tick_during_a_running_sync_lands_nothing_and_says_the_queue_waits(self):
        number = self.ready("issue-7")
        with mock.patch.object(merges, "STATE", self.root / "merges"):
            merges.save(merges.state_path(REPO), self.queue(number))
        before = self.head("main")
        claim = merges.landing.claim_sync(self.main)
        try:
            merges.landing.note_sync(self.main, {"state": "running", "command": "just atlas", "at": NOW})
            state, out = self.main_tick()
        finally:
            claim.close()
        self.assertEqual(self.head("main"), before)
        self.assertEqual([item["pr"] for item in state["queue"]], [number])
        view = merges.json.loads(out)
        self.assertEqual(view["sync"]["state"], "running")
        self.assertIn("`just atlas` runs in the main checkout", view["sync"]["text"])
        self.assertEqual(view["queue"][0]["note"], "waiting for main checkout sync")

    def test_a_tick_after_a_failed_sync_lands_nothing_until_the_hold_ends(self):
        number = self.ready("issue-7")
        with mock.patch.object(merges, "STATE", self.root / "merges"):
            merges.save(merges.state_path(REPO), self.queue(number))
        before = self.head("main")
        merges.landing.note_sync(self.main, {"state": "failed", "command": "just atlas", "at": NOW, "code": 2,
                                             "log": "journalctl --user -u agent-desk-merges.service"})
        state, out = self.main_tick()
        self.assertEqual(self.head("main"), before)
        view = merges.json.loads(out)
        self.assertEqual(view["queue"][0]["note"], "held: the sync failed")
        self.assertIn("the sync `just atlas` failed with exit code 2", view["sync"]["text"])
        self.assertIn("Its output: journalctl --user -u agent-desk-merges.service.", view["sync"]["text"])
        merges.landing.note_sync(self.main, None)
        state, out = self.main_tick()
        self.assertEqual(state["queue"], [])
        self.assertNotEqual(self.head("main"), before)
        self.assertNotIn("sync", merges.json.loads(out))

    def test_a_tick_starts_the_sync_in_its_unit_and_the_next_lands_nothing_until_the_unit_ends(self):
        first, second = self.ready("issue-7"), self.ready("issue-8")
        with mock.patch.object(merges, "STATE", self.root / "merges"):
            merges.save(merges.state_path(REPO), self.queue(first, second))
        started, real = [], merges.landing.start_sync

        def systemd_run(args, **_):
            started.append(args)
            # The tick still holds the sync's lock when it starts the unit.
            hold = merges.landing.sync_hold(self.main)
            self.assertEqual((hold["state"], hold["command"]), ("running", "true"))
            return subprocess.CompletedProcess(args, 0, "", "")

        start = lambda *args: real(*args, run=systemd_run)
        with mock.patch.object(merges, "BATCH", 1):
            state, _ = self.main_tick(start)
            self.assertEqual([item["pr"] for item in state["queue"]], [second])
            self.assertEqual([args[args.index("--unit") + 1] for args in started], [merges.landing.sync_unit(REPO)])
            # The tick let go, and the unit hasn't taken the lock yet: the next tick lands nothing.
            moved = self.head("main")
            state, out = self.main_tick(start)
            self.assertEqual(self.head("main"), moved)
            self.assertEqual([item["pr"] for item in state["queue"]], [second])
            self.assertEqual(merges.json.loads(out)["queue"][0]["note"], "waiting for main checkout sync")
            # Nor while the unit holds the lock and runs the sync.
            claim = merges.landing.claim_sync(self.main)
            try:
                state, out = self.main_tick(start)
            finally:
                claim.close()
            self.assertEqual(self.head("main"), moved)
            self.assertEqual(merges.json.loads(out)["sync"]["state"], "running")
            self.assertEqual(merges.landing.run_unit_sync(self.main, merges.lock_path(self.main), lambda _: None), 0)
            self.assertIsNone(merges.landing.sync_hold(self.main))
            # Once the unit ends, the queue moves on: the next review takes the new main for its check.
            state, _ = self.main_tick(start)
        self.assertEqual(state["queue"][0]["note"], "merged main; checks starting")
        self.assertEqual(len(started), 1)

    def test_a_tick_takes_the_sync_lock_before_main_moves_and_ends_after_the_first_landing(self):
        first, second = self.ready("issue-7"), self.ready("issue-8")
        held = []
        land = merges.land

        def landing_while_held(*args):
            held.append(merges.landing.sync_hold(self.main))
            return land(*args)

        with mock.patch.object(merges, "land", side_effect=landing_while_held), \
                mock.patch.object(merges, "BATCH", 1):
            state = self.tick(self.queue(first, second))
        try:
            self.assertEqual(held, [{"state": "running"}])
            self.assertEqual([item["pr"] for item in state["queue"]], [second])
            self.assertEqual(self.desk.checks(("queued",), REPO, "agent/issue-8"), [])
        finally:
            self.at.release_sync()
        self.assertIsNone(merges.landing.sync_hold(self.main))


if __name__ == "__main__":
    unittest.main()
