"""Tests for agent-desk/lib/check_slots.py, what holds each check slot and what waits for one in the Merging list."""

import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))

import check_slots  # noqa: E402
import merges  # noqa: E402
import store  # noqa: E402

REPO = "org/game"


class SlotsCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.clock = ["2026-12-12T18:00:00Z"]
        env = {key: value for key, value in os.environ.items() if key not in ("AGENT_DESK_RUN", "AGENT_DESK_AUTHOR")}
        env.update(GH_REPO=REPO, TZ="UTC")
        patches = [mock.patch.dict(os.environ, env, clear=True),
                   mock.patch.object(store, "STATE", self.folder),
                   mock.patch.object(store, "DATABASE", self.folder / "desk.sqlite"),
                   mock.patch.object(store, "now", lambda: self.clock[0])]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)
        time.tzset()
        self.addCleanup(time.tzset)
        self.desk = store.Store()
        self.addCleanup(self.desk.close)
        self.reviews = {}

    def at(self, stamp):
        self.clock[0] = f"2026-12-12T{stamp}:00Z"

    def review(self, number):
        """A review of `agent/issue-<number>`, with the store's number for it."""
        branch = f"agent/issue-{number}"
        issue = self.desk.create(REPO, "issue", f"Issue {number}")
        self.reviews[number] = self.desk.create(REPO, "review", f"Review {number}", branch=branch, fixes=[issue])
        return self.reviews[number], branch

    def log(self, check, text):
        path = self.folder / f"{check}.log"
        path.write_text(text)
        return path

    def passed(self, branch, head, start, end):
        """A check of `head` that ran from `start` to `end`, as HH:MM."""
        self.at(start)
        check = self.desk.check_queue(REPO, branch, head)
        self.desk.check_started(check, str(self.log(check, "")))
        self.at(end)
        self.desk.check_ended(check, "passed")

    def describe(self, state, now, count=1, checkout=None):
        return check_slots.describe(self.desk, REPO, checkout, state, store.epoch_of(f"2026-12-12T{now}:00Z"), count)


class DescribeTest(SlotsCase):
    def test_a_slot_held_by_a_reviews_own_check_names_it_while_the_queue_front_waits(self):
        front, front_branch = self.review(1441)
        later, later_branch = self.review(1449)
        self.passed(later_branch, "old", "17:00", "17:10")
        self.at("19:02")
        own = self.desk.check_queue(REPO, later_branch, "h1449")
        self.desk.check_started(own, str(self.log(own, "Check\nIt runs in check slot 1, in /w.\n"
                                                       "        PASS [   1.5s] (  12/3442) a test\n"
                                                       "        PASS [   1.5s] (  13/3442) another\n")))
        self.at("19:05")
        merge = self.desk.check_queue(REPO, front_branch, "h1441")
        self.desk.check_waits(merge, "slot", "a free check slot")
        state = {"queue": [{"pr": front, "checkHead": "h1441"}, {"pr": later}], "dropped": []}
        facts = self.describe(state, "19:08")
        self.assertEqual(facts["slots"], [{"text": f"check slot 1: #{later} own check, running 6 min of a usual "
                                                   "10 min, 13/3442 tests", "late": False}])
        self.assertEqual(facts["waiting"], [f"check waiting 1 of 1: #{front} merge check, asked 19:05"])
        own = {"state": "running", "since": store.epoch_of("2026-12-12T19:02:00Z"), "late": False,
               "usual": 600, "done": 13, "total": 3442}
        waits = {"state": "queued", "place": 1, "of": 1}
        self.assertEqual(facts["checks"], {later: own, front: waits})
        self.assertEqual([check_slots.check_text(one, store.epoch_of("2026-12-12T19:08:00Z")) for one in (own, waits)],
                         ["checks running 6 min", "waiting for a check slot"])
        view = merges.shown(state, slots=facts)
        self.assertEqual(view["queue"], [
            {"pr": front, "note": "next to merge", "state": "waiting", "check": waits},
            {"pr": later, "note": "waiting", "state": "waiting", "check": own}])
        self.assertEqual(view["slots"], facts["slots"])

    def test_a_check_without_a_slot_gives_its_place_only_when_others_wait_too(self):
        said = [check_slots.check_text({"state": "queued", "place": place, "of": 22}, 0) for place in (1, 2, 3, 11, 22)]
        self.assertEqual(said, [f"waiting for a check slot, {place} in line"
                                for place in ("1st", "2nd", "3rd", "11th", "22nd")])

    def test_a_free_slot_says_so_beside_a_held_one(self):
        number, branch = self.review(7)
        self.at("10:00")
        check = self.desk.check_queue(REPO, branch, "h7")
        self.desk.check_started(check, str(self.log(check, "It runs in check slot 2, in /w.\n")))
        facts = self.describe({"queue": [{"pr": number}]}, "10:03", count=2)
        self.assertEqual([one["text"] for one in facts["slots"]],
                         ["check slot 1: free", f"check slot 2: #{number} own check, running 3 min"])
        self.assertEqual(facts["waiting"], [])

    def test_a_check_past_its_usual_time_is_marked_late(self):
        number, branch = self.review(7)
        for start, end in (("08:00", "08:10"), ("08:20", "08:32"), ("08:40", "08:48")):
            self.passed(branch, f"h{start}", start, end)
        self.at("10:00")
        check = self.desk.check_queue(REPO, branch, "h7")
        self.desk.check_started(check, str(self.log(check, "    Starting 3442 tests across 179 binaries\n")))
        facts = self.describe({"queue": [{"pr": number}]}, "10:21")
        self.assertEqual(facts["slots"], [{"text": f"check slot 1: #{number} own check, running 21 min, past its "
                                                   "usual 10 min, 3442 tests", "late": True}])

    def test_waiting_checks_list_in_start_order_with_re_checks_last(self):
        first, first_branch = self.review(1)
        second, second_branch = self.review(2)
        self.at("09:00")
        recheck = self.desk.check_queue(REPO, first_branch, "h1", base="main", base_sha="m1", recheck=True)
        self.at("09:05")
        self.desk.check_queue(REPO, second_branch, "h2")
        self.desk.check_waits(recheck, "mode", "Resume")
        facts = self.describe({"queue": [{"pr": first}, {"pr": second}]}, "09:10")
        self.assertEqual(facts["waiting"], [f"check waiting 1 of 2: #{second} own check, asked 09:05",
                                            f"check waiting 2 of 2: #{first} own check, asked 09:00, waits for Resume"])
        self.assertEqual(facts["checks"], {
            second: {"state": "queued", "place": 1, "of": 2},
            first: {"state": "queued", "place": 2, "of": 2}})
        self.assertEqual(facts["slots"], [{"text": "check slot 1: free", "late": False}])

    def test_a_batchs_check_is_a_merge_check_of_its_reviews(self):
        self.at("09:00")
        check = self.desk.check_queue(REPO, "merge-queue/1", "b1")
        self.desk.check_started(check, str(self.log(check, "")))
        state = {"queue": [{"pr": 3}, {"pr": 4}], "batch": {"branch": "merge-queue/1", "prs": [3, 4]}}
        facts = self.describe(state, "09:02")
        self.assertEqual(facts["slots"][0]["text"], "check slot 1: #3, #4 merge check, running 2 min")
        self.assertEqual([(number, one["state"]) for number, one in facts["checks"].items()],
                         [(3, "running"), (4, "running")])


class MovedTest(SlotsCase):
    def setUp(self):
        super().setUp()
        self.checkout = self.folder / "checkout"
        subprocess.run(["git", "init", "-q", "-b", "main", str(self.checkout)], check=True)
        for key, value in (("user.name", "t"), ("user.email", "t@example.test"), ("commit.gpgsign", "false")):
            subprocess.run(["git", "-C", str(self.checkout), "config", key, value], check=True)

    def commit(self, message):
        subprocess.run(["git", "-C", str(self.checkout), "commit", "-q", "--allow-empty", "-m", message], check=True)
        return subprocess.run(["git", "-C", str(self.checkout), "rev-parse", "HEAD"], capture_output=True, text=True,
                              check=True).stdout.strip()

    def moved(self, state):
        return check_slots.moved(self.checkout, state, "main", int(time.time()))

    def test_the_base_names_the_batch_the_review_or_the_direct_commit_that_last_moved_it(self):
        sha = self.commit("Merge review #12 from agent/issue-9")
        self.assertRegex(self.moved({}), r"^main last moved under 1 min ago, at \d\d:\d\d, by review #12$")
        self.assertRegex(self.moved({"moved": {"main": {"sha": sha, "prs": [12, 14]}}}), r"by a batch of #12, #14$")
        direct = self.commit("Fix the build by hand")
        self.assertRegex(self.moved({"moved": {"main": {"sha": sha, "prs": [12, 14]}}}),
                         rf"by a direct commit, {direct[:7]} Fix the build by hand$")

    def test_a_missing_base_says_nothing(self):
        self.assertIsNone(check_slots.moved(self.checkout, {}, "trunk", int(time.time())))


class FormatTest(unittest.TestCase):
    def test_spans_read_in_minutes_and_hours(self):
        self.assertEqual([check_slots.minutes(one) for one in (5, 360, 4800)], ["under 1 min", "6 min", "1 h 20 min"])

    def test_a_log_without_a_runners_count_gives_its_slot_alone(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "1.log"
            path.write_text("It runs in check slot 3, in /w.\ncollected 812 items\n")
            self.assertEqual(check_slots.log_facts(path), (3, "812 tests"))
            path.write_text("Compiling\n")
            self.assertEqual(check_slots.log_facts(path), (None, None))
        self.assertEqual(check_slots.log_facts(None), (None, None))


if __name__ == "__main__":
    unittest.main()
