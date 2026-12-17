"""Tests for agent-desk/lib/branch_watch.py, which records each move of a project's agent/* heads and checks the newest
head. tests/test_checks.py tests lib/checks.py's run of one check in its unit."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import branch_watch  # noqa: E402
import checks  # noqa: E402
import landing  # noqa: E402
import run_units  # noqa: E402
from dispatch_case import REPO, GitCase  # noqa: E402


class WatchTest(GitCase):
    def setUp(self):
        super().setUp()
        self.configure({"test": "just test"})

    def test_a_moved_head_is_recorded_and_checked_once_it_stands_still_for_a_minute(self):
        head = self.commit("agent/issue-5", "b.txt", "work\n")
        self.wait(1)
        self.assertEqual(self.moves(), [{"branch": "agent/issue-5", "head": head, "before": None}])
        self.wait(branch_watch.SETTLE_SECONDS - 1)
        self.assertEqual(self.store.checks(("queued", "running")), [])
        self.wait(1)
        [check] = self.store.checks(("running",))
        self.assertEqual((check["branch"], check["head_sha"], check["name"], check["attempt"]),
                         ("agent/issue-5", head, "test", 1))
        self.assertEqual(Path(check["log_path"]), self.folder / "logs" / "org__game" / f"{check['id']}.log")
        unit = f"agent-desk-check-org-game-{check['id']}.service"
        self.assertEqual(self.systemd.units(), [unit])
        properties = self.systemd.properties()
        for setting in ("Nice=10", "CPUWeight=20", "IOWeight=20", "RuntimeMaxSec=15min"):
            self.assertIn(setting, properties)
        self.assertFalse(any(p.startswith("CPUQuota=") for p in properties))
        self.assertIn('checks.py" "stopped"', next(p for p in properties if p.startswith("ExecStopPost=")))
        args = self.systemd.started[0]
        self.assertEqual(args[args.index("--slice") + 1], "agentdesk.slice")
        self.assertEqual(args[args.index("--") + 3:], [str(run_units.LIB / "checks.py"), "run", str(check["id"]),
                                                       str(self.checkout)])
        self.assertEqual(self.systemd.env()["AGENT_DESK_UNIT"], unit)
        self.assertEqual(self.systemd.env()["TMPDIR"], f"/tmp/ad-check-{check['id']}")

    def test_a_check_takes_the_projects_test_minutes_as_its_time_limit(self):
        self.configure({"test": "just test", "testMinutes": 30})
        self.commit("agent/issue-5", "b.txt", "work\n")
        self.settle()
        self.assertEqual(len(self.store.checks(("running",))), 1)
        self.assertIn("RuntimeMaxSec=30min", self.systemd.properties())

    def test_a_check_uses_at_most_the_projects_check_cpus(self):
        self.configure({"test": "just test", "checkCPUs": 16})
        self.commit("agent/issue-5", "b.txt", "work\n")
        self.settle()
        self.assertEqual(len(self.store.checks(("running",))), 1)
        self.assertIn("CPUQuota=1600%", self.systemd.properties())

    def test_a_check_has_no_cpu_quota_without_a_whole_number_of_check_cpus_above_0(self):
        for cpus in (0, -4, 2.5, "16", True, None):
            self.assertIsNone(checks.check_cpus({"checkCPUs": cpus}))
        self.assertIsNone(checks.check_cpus({}))
        self.assertEqual(checks.check_cpus({"checkCPUs": 12}), 12)

    def test_a_check_takes_the_projects_check_memory_gb_as_its_memory_ceiling(self):
        self.configure({"test": "just test", "checkMemoryGB": 16})
        self.commit("agent/issue-5", "b.txt", "work\n")
        self.settle()
        self.assertEqual(len(self.store.checks(("running",))), 1)
        properties = self.systemd.properties()
        self.assertIn("MemoryHigh=16G", properties)
        self.assertEqual(len([p for p in properties if p.startswith("MemoryHigh=")]), 1)

    def test_a_check_keeps_an_agent_runs_memory_ceiling_without_a_whole_number_of_check_memory_gb_above_0(self):
        agent = checks.memory.default_gb("agentMemoryHigh")
        for gb in (0, -4, 2.5, "16", True, None):
            self.assertEqual(checks.check_memory_gb({"checkMemoryGB": gb}), agent)
        self.assertEqual(checks.check_memory_gb({}), agent)
        self.assertEqual(checks.check_memory_gb({"checkMemoryGB": 20}), 20)
        self.commit("agent/issue-5", "b.txt", "work\n")
        self.settle()
        self.assertIn(f"MemoryHigh={agent}G", self.systemd.properties())

    def test_a_check_keeps_15_minutes_when_test_minutes_isnt_a_whole_number_above_0(self):
        for minutes in (0, -5, 2.5, "30", True, None):
            self.assertEqual(checks.test_minutes({"testMinutes": minutes}), 15)
        self.assertEqual(checks.test_minutes({}), 15)
        self.assertEqual(checks.test_minutes({"testMinutes": 45}), 45)

    def test_a_head_is_checked_as_soon_as_the_run_working_its_branch_ends(self):
        run = self.request("agent", "5")
        self.dispatcher.tick()
        head = self.commit("agent/issue-5", "b.txt", "work\n")
        self.wait(10)
        self.assertEqual(self.store.checks(("queued", "running")), [])
        self.end(run)
        self.wait(1)
        [check] = self.store.checks(("running",))
        self.assertEqual(check["head_sha"], head)

    def test_a_head_whose_run_works_past_the_settle_time_waits_for_the_run_to_end(self):
        # A run that commits, then renders and tests for minutes before it opens its review, gets no check beside its
        # own tests.
        run = self.request("agent", "5")
        self.dispatcher.tick()
        head = self.commit("agent/issue-5", "b.txt", "work\n")
        self.wait(1)
        self.wait(branch_watch.SETTLE_SECONDS * 10)
        self.assertEqual(self.store.checks(("queued", "running")), [])
        self.end(run)
        self.wait(1)
        [check] = self.store.checks(("running",))
        self.assertEqual(check["head_sha"], head)

    def test_a_check_starts_in_its_own_slot_while_a_branch_mode_run_holds_the_checkout(self):
        self.configure({"test": "just test", "worktree": {"mode": "branch"}})
        run = self.request("agent", "5")
        self.dispatcher.tick()
        head = self.commit("agent/issue-6", "b.txt", "work\n")
        self.settle()
        [check] = self.store.checks(("running",))
        self.assertEqual((check["branch"], check["head_sha"]), ("agent/issue-6", head))
        self.assertEqual(self.status(run), "running")
        # A chore asked for meanwhile waits for the agent run, and the check doesn't hold it back.
        chore = self.request("chore", "audit")
        self.dispatcher.tick()
        self.assertEqual(self.waits(chore)[0], "slot")
        self.end(run)
        self.dispatcher.tick()
        self.assertEqual(self.status(chore), "running")

    def test_a_discussion_of_the_issue_works_no_branch_so_its_head_settles_as_usual(self):
        self.request("agent", "idea-5")
        self.dispatcher.tick()
        self.assertEqual(branch_watch.run_branch(self.store, {"project": REPO, "kind": "agent", "target": "idea-5"}),
                         None)
        head = self.commit("agent/issue-5", "b.txt", "work\n")
        self.wait(1)
        self.wait(branch_watch.SETTLE_SECONDS)
        [check] = self.store.checks(("running",))
        self.assertEqual(check["head_sha"], head)

    def test_a_branch_that_keeps_moving_waits_for_its_newest_head(self):
        self.commit("agent/issue-5", "b.txt", "one\n")
        self.wait(30)
        head = self.commit("agent/issue-5", "b.txt", "two\n")
        self.wait(branch_watch.SETTLE_SECONDS)
        self.assertEqual(self.store.checks(("queued", "running")), [])
        self.wait(1)
        self.assertEqual([check["head_sha"] for check in self.store.checks(("running",))], [head])

    def test_a_new_head_supersedes_and_stops_the_check_of_the_old_one(self):
        old = self.commit("agent/issue-5", "b.txt", "one\n")
        self.settle()
        [running] = self.store.checks(("running",))
        new = self.commit("agent/issue-5", "b.txt", "two\n")
        self.wait(1)
        self.assertEqual(self.store.check(running["id"])["status"], "superseded")
        self.assertEqual(self.systemd.stopped, [f"agent-desk-check-org-game-{running['id']}.service"])
        self.assertEqual(self.moves()[-1], {"branch": "agent/issue-5", "head": new, "before": old})
        self.settle()
        self.assertEqual([check["head_sha"] for check in self.store.checks(("running",))], [new])

    def test_a_deleted_branch_supersedes_its_check(self):
        self.commit("agent/issue-5", "b.txt", "one\n")
        self.settle()
        [running] = self.store.checks(("running",))
        self.git("branch", "-q", "-D", "agent/issue-5")
        self.wait(1)
        self.assertEqual(self.store.check(running["id"])["status"], "superseded")
        self.assertEqual(self.moves()[-1]["head"], None)
        self.assertEqual(self.store.branch_heads(REPO), {})

    def test_an_empty_test_command_or_a_head_main_holds_gets_no_check(self):
        self.configure({"test": ""})
        self.commit("agent/issue-5", "b.txt", "work\n")
        self.git("branch", "agent/issue-6", "main")
        self.settle()
        self.assertEqual(len(self.moves()), 2)
        self.configure({"test": "just test"})
        self.commit("agent/issue-5", "b.txt", "more\n")
        self.settle()
        self.assertEqual([check["branch"] for check in self.store.checks(("running",))], ["agent/issue-5"])

    def test_a_head_its_review_base_holds_gets_no_check_though_main_lacks_it(self):
        self.commit("local-desk", "desk.txt", "desk\n")
        self.git("branch", "agent/issue-5", "local-desk")
        self.git("branch", "agent/issue-6", "local-desk")
        self.store.create(REPO, "review", "Five", branch="agent/issue-5", base="local-desk")
        self.settle()
        self.assertEqual([check["branch"] for check in self.store.checks(("running",))], ["agent/issue-6"])

    def test_checks_wait_for_a_free_check_slot_and_while_the_desk_holds(self):
        self.configure({"test": "just test", "slots": {"check": 1}})
        self.hold = {"state": "held", "picked": []}
        self.commit("agent/issue-5", "b.txt", "five\n")
        self.commit("agent/issue-6", "b.txt", "six\n")
        self.settle()
        waits = lambda: [(check["wait_gate"], check["wait_reason"]) for check in self.store.checks(("queued",))]
        self.assertEqual(waits(), [("mode", "you to press Resume")] * 2)
        self.hold = {"state": "running", "picked": []}
        self.wait(1)
        [first] = self.store.checks(("running",))
        # The check that started clears its reason, and the one left records the slot it waits for.
        self.assertEqual((first["wait_gate"], first["wait_reason"]), (None, None))
        self.assertEqual(waits(), [("slot", "a free check slot")])
        self.store.check_ended(first["id"], "passed")
        self.wait(1)
        [second] = self.store.checks(("running",))
        self.assertEqual((second["branch"], second["wait_gate"]), ("agent/issue-6", None))
        self.assertEqual(sum(" waits: " in line for line in self.said), 3)

    def test_a_check_slot_override_holds_checks_past_its_count(self):
        self.configure({"test": "just test", "slots": {"check": 2}})
        self.hold = {"state": "running", "picked": [], "slots": {REPO: {"check": 1}}}
        self.commit("agent/issue-5", "b.txt", "five\n")
        self.commit("agent/issue-6", "b.txt", "six\n")
        self.settle()
        self.assertEqual(len(self.store.checks(("running",))), 1)
        [waiting] = self.store.checks(("queued",))
        self.assertEqual((waiting["wait_gate"], waiting["wait_reason"]), ("slot", "a free check slot"))
        self.assertIn(f"Check {waiting['id']} of {waiting['branch']} waits: its project's 1 check slots are busy.",
                      self.said)

    def checked(self, status):
        return sorted(check["branch"] for check in self.store.checks((status,)))

    def test_a_held_project_starts_the_check_of_a_working_agent_run_and_holds_the_rest_for_resume(self):
        self.request("agent", "5")
        self.dispatcher.tick()
        self.hold = {"state": "running", "picked": [], "projects": {REPO: "held"}}
        # The working run asks for its check, as `review checks --watch` does; its push alone waits for the run.
        self.store.check_ask(REPO, "agent/issue-5", self.commit("agent/issue-5", "b.txt", "five\n"))
        self.commit("agent/issue-6", "b.txt", "six\n")
        self.settle()
        self.assertEqual(self.checked("running"), ["agent/issue-5"])
        self.assertEqual(self.checked("queued"), ["agent/issue-6"])
        self.hold = {"state": "running", "picked": []}
        self.wait(1)
        self.assertEqual(self.checked("running"), ["agent/issue-5", "agent/issue-6"])

    def test_checks_wait_while_the_main_checkout_syncs_and_after_its_sync_failed(self):
        self.commit("agent/issue-5", "b.txt", "five\n")
        claim = landing.claim_sync(self.checkout)
        try:
            self.settle()
            [waiting] = self.store.checks(("queued",))
            self.assertEqual((waiting["wait_gate"], waiting["wait_reason"]),
                             ("sync", "main checkout sync"))
            landing.note_sync(self.checkout, {"state": "failed", "command": "just build", "at": 1, "code": 2})
        finally:
            claim.close()
        self.wait(1)
        [waiting] = self.store.checks(("queued",))
        self.assertEqual(waiting["wait_reason"], "the failed main checkout sync")
        landing.note_sync(self.checkout, None)
        self.wait(1)
        self.assertEqual(self.checked("running"), ["agent/issue-5"])

    def test_a_held_project_starts_the_check_of_a_working_fix_run_within_its_check_slots(self):
        self.configure({"test": "just test", "slots": {"check": 1}})
        review = self.store.create(REPO, "review", "Five", branch="agent/issue-5")
        self.request("fix", str(review))
        self.request("agent", "7")
        self.dispatcher.tick()
        self.assertEqual(len(self.dispatcher.running), 2)
        self.hold = {"state": "held", "picked": []}
        for branch in ("agent/issue-5", "agent/issue-6", "agent/issue-7"):
            head = self.commit(branch, "b.txt", f"{branch}\n")
            if branch != "agent/issue-6":
                self.store.check_ask(REPO, branch, head)
        self.settle()
        [first] = self.store.checks(("running",))
        self.assertIn(first["branch"], ("agent/issue-5", "agent/issue-7"))
        self.store.check_ended(first["id"], "passed")
        self.wait(1)
        self.assertEqual(self.checked("running"), sorted({"agent/issue-5", "agent/issue-7"} - {first["branch"]}))
        self.assertEqual(self.checked("queued"), ["agent/issue-6"])

    def test_a_restart_checks_a_move_made_while_the_dispatcher_was_down_and_ends_a_vanished_check(self):
        self.commit("agent/issue-5", "b.txt", "one\n")
        self.settle()
        [running] = self.store.checks(("running",))
        self.systemd.live.clear()
        head = self.commit("agent/issue-6", "b.txt", "six\n")
        self.dispatcher = self.new_dispatcher()
        self.assertEqual(self.store.check(running["id"])["status"], "lost")
        self.settle()
        self.assertEqual([check["head_sha"] for check in self.store.checks(("running",))], [head])
        self.assertEqual([move["branch"] for move in self.moves()], ["agent/issue-5", "agent/issue-6"])

    def test_a_restart_inside_the_settle_window_still_checks_the_head_a_minute_later(self):
        head = self.commit("agent/issue-5", "b.txt", "work\n")
        self.wait(30)
        self.assertEqual(self.moves(), [{"branch": "agent/issue-5", "head": head, "before": None}])
        self.dispatcher = self.new_dispatcher()
        self.wait(branch_watch.SETTLE_SECONDS - 1)
        self.assertEqual(self.store.checks(("queued", "running")), [])
        self.wait(1)
        self.assertEqual([check["head_sha"] for check in self.store.checks(("running",))], [head])
        self.assertEqual(len(self.moves()), 1)

    def test_a_restart_queues_no_check_of_a_head_already_checked_or_held_by_its_base(self):
        self.commit("agent/issue-5", "b.txt", "work\n")
        self.git("branch", "agent/issue-6", "main")
        self.settle()
        [check] = self.store.checks(("running",))
        self.store.check_ended(check["id"], "passed")
        self.dispatcher = self.new_dispatcher()
        self.settle()
        self.assertEqual([row["id"] for row in self.store.checks(("queued", "running", "passed"))], [check["id"]])

    def test_each_open_review_is_tried_against_its_base_whenever_either_moves_without_a_test_command(self):
        self.configure({"test": ""})
        review = self.store.create(REPO, "review", "Five", branch="agent/issue-5")

        def mergeable():
            return {one["number"]: one for one in self.store.board(REPO)["reviews"]}[review]["mergeable"]

        self.commit("agent/issue-5", "a.txt", "five\n")
        self.wait(1)
        self.assertEqual(mergeable(), "MERGEABLE")
        # Main changed the same line, so the head conflicts until the branch takes main in.
        main = self.commit("main", "a.txt", "main\n")
        self.wait(1)
        self.assertEqual(mergeable(), "CONFLICTING")
        branch = self.store.branch(REPO, "agent/issue-5")
        self.assertEqual((branch["base"], branch["base_sha"]), ("main", main))
        self.git("checkout", "-q", "agent/issue-5")
        self.git("merge", "-q", "-X", "theirs", "main")
        self.git("checkout", "-q", "main")
        self.wait(1)
        self.assertEqual(mergeable(), "MERGEABLE")
        tries = [event["payload"]["mergeable"] for event in self.store.events_since(0)
                 if event["type"] == "branch-merges"]
        self.assertEqual(tries, ["MERGEABLE", "CONFLICTING", "MERGEABLE"])
        self.wait(5)
        self.assertEqual(len([one for one in self.store.events_since(0) if one["type"] == "branch-merges"]), 3)
        self.assertEqual(self.store.checks(("queued", "running")), [])

    def test_a_review_into_another_base_is_tried_against_that_base_and_a_closed_one_is_left_alone(self):
        self.configure({"test": ""})
        self.commit("agent/issue-4", "a.txt", "four\n")
        stacked = self.store.create(REPO, "review", "Six", branch="agent/issue-6", base="agent/issue-4")
        closed = self.store.create(REPO, "review", "Seven", branch="agent/issue-7")
        self.store.set_state(REPO, closed, "closed")
        self.commit("agent/issue-6", "a.txt", "six\n")
        self.commit("agent/issue-7", "a.txt", "seven\n")
        self.wait(1)
        self.assertEqual(self.store.branch(REPO, "agent/issue-6")["base"], "agent/issue-4")
        self.assertEqual(self.store.branch(REPO, "agent/issue-6")["mergeable"], "CONFLICTING")
        self.assertIsNone(self.store.branch(REPO, "agent/issue-7")["mergeable"])
        self.assertEqual(self.store.item(REPO, stacked, "review")["mergeable"], "CONFLICTING")

    def test_a_conflict_beside_a_folder_both_sides_changed_is_conflicting(self):
        # git 2.56's `merge-tree --write-tree --quiet` exits 0 on this pair, though the full merge conflicts in a.txt.
        self.configure({"test": ""})
        (self.checkout / "t").mkdir()
        self.commit("main", "t/x.txt", "x\n")
        self.commit("main", "t/y.txt", "y\n")
        review = self.store.create(REPO, "review", "Five", branch="agent/issue-5")
        self.commit("agent/issue-5", "a.txt", "five\n")
        head = self.commit("agent/issue-5", "t/y.txt", "y from the branch\n")
        self.commit("main", "a.txt", "main\n")
        main = self.commit("main", "t/x.txt", "x from main\n")
        self.assertEqual(checks.merges_with(self.checkout, head, main), "CONFLICTING")
        self.wait(1)
        self.assertEqual(self.store.item(REPO, review, "review")["mergeable"], "CONFLICTING")


class DraftTest(GitCase):
    """A draft's pushes, which get a check only when its agent asks, until the review is ready."""

    def setUp(self):
        super().setUp()
        self.configure({"test": "just test"})
        self.review = self.store.create(REPO, "review", "Five", branch="agent/issue-5", draft=True)

    def test_a_drafts_push_gets_no_check_when_it_settles_or_its_run_ends(self):
        run = self.request("agent", "5")
        self.dispatcher.tick()
        self.commit("agent/issue-5", "b.txt", "work\n")
        self.settle()
        self.end(run)
        self.settle()
        self.assertEqual(self.store.checks(("queued", "running")), [])
        # A branch without a review still gets its check.
        self.commit("agent/issue-6", "c.txt", "six\n")
        self.settle()
        self.assertEqual([row["branch"] for row in self.store.checks(("running",))], ["agent/issue-6"])

    def test_an_asked_for_check_of_a_drafts_head_starts_and_a_newer_push_supersedes_it(self):
        head = self.commit("agent/issue-5", "b.txt", "work\n")
        self.wait(1)
        check = self.store.check_ask(REPO, "agent/issue-5", head)
        self.assertIsNone(self.store.check_ask(REPO, "agent/issue-5", head))
        self.wait(1)
        self.assertEqual(self.store.check(check)["status"], "running")
        asked = [event["payload"] for event in self.store.events_since(0) if event["type"] == "check-queued"]
        self.assertEqual(asked[-1]["asked"], True)
        self.commit("agent/issue-5", "b.txt", "more\n")
        self.settle()
        self.assertEqual(self.store.check(check)["status"], "superseded")
        self.assertEqual(self.store.checks(("queued", "running")), [])

    def test_a_draft_that_becomes_ready_gets_a_check_of_its_unchecked_head(self):
        head = self.commit("agent/issue-5", "b.txt", "work\n")
        self.settle()
        self.assertEqual(self.store.checks(("queued", "running")), [])
        self.store.review_update(REPO, self.review, draft=False)
        self.wait(1)
        [check] = self.store.checks(("running",))
        self.assertEqual(check["head_sha"], head)
        # Ready, the review checks each push once it settles, and a checked head isn't checked again.
        self.store.check_ended(check["id"], "passed")
        self.systemd.live.discard(checks.unit_name(REPO, check["id"]))
        newer = self.commit("agent/issue-5", "b.txt", "more\n")
        self.wait(1)
        self.assertEqual(self.store.checks(("queued", "running")), [])
        self.settle()
        self.assertEqual([row["head_sha"] for row in self.store.checks(("queued", "running"))], [newer])


class RecheckTest(GitCase):
    """The re-check of a ready review whose base moved after its head's check passed, with `testOnBaseMove` on."""

    def setUp(self):
        super().setUp()
        self.configure({"test": "just test", "testOnBaseMove": True})
        self.review = self.store.create(REPO, "review", "Five", branch="agent/issue-5")
        self.head = self.commit("agent/issue-5", "b.txt", "work\n")
        self.settle()
        [check] = self.store.checks(("running",))
        self.finish(check["id"], self.git("rev-parse", "main"))

    def finish(self, check, base_sha, status="passed"):
        """Ends a running check as its unit does once it merged main at `base_sha`."""
        if not self.store.check(check)["base_sha"]:
            self.store.check_merges(check, "main", base_sha)
        self.store.check_ended(check, status)
        self.systemd.live.discard(checks.unit_name(REPO, check))

    def rechecks(self, statuses=("queued", "running")):
        return [row for row in self.store.checks(statuses) if row["recheck"]]

    def test_a_base_that_moves_once_gets_one_re_check_of_the_head_merged_with_it_a_minute_later(self):
        main = self.commit("main", "c.txt", "main\n")
        self.wait(1)
        self.assertEqual(self.rechecks(), [])
        self.wait(branch_watch.SETTLE_SECONDS)
        [recheck] = self.rechecks(("running",))
        self.assertEqual((recheck["head_sha"], recheck["base"], recheck["base_sha"], recheck["attempt"]),
                         (self.head, "main", main, 1))
        self.assertEqual(self.store.head_checks(REPO, self.head)[0]["id"], recheck["id"])
        self.finish(recheck["id"], main)
        self.settle()
        self.assertEqual([row["id"] for row in self.store.checks(("queued", "running", "passed"))
                          if row["recheck"]], [recheck["id"]])

    def test_a_base_that_moves_three_times_in_a_row_gets_one_re_check_of_its_newest_commit(self):
        for name in ("c.txt", "d.txt", "e.txt"):
            newest = self.commit("main", name, "main\n")
            self.wait(20)
        self.assertEqual(self.rechecks(), [])
        self.wait(branch_watch.SETTLE_SECONDS)
        [recheck] = self.rechecks(("running",))
        self.assertEqual(recheck["base_sha"], newest)
        # A move while it runs supersedes it and stops its unit, and the newer commit gets a re-check of its own.
        newer = self.commit("main", "f.txt", "main\n")
        self.wait(1)
        self.assertEqual(self.store.check(recheck["id"])["status"], "superseded")
        self.assertEqual(self.systemd.stopped, [checks.unit_name(REPO, recheck["id"])])
        self.wait(branch_watch.SETTLE_SECONDS)
        [again] = self.rechecks(("running",))
        self.assertEqual(again["base_sha"], newer)
        # The head's own result stands while the re-check runs.
        [shown] = self.store.newest_checks(REPO, "agent/issue-5", self.head)
        self.assertEqual((shown["status"], shown["recheck"]), ("passed", False))

    def test_a_review_that_conflicts_with_its_moved_base_gets_no_re_check(self):
        self.commit("main", "b.txt", "main's own\n")
        self.wait(branch_watch.SETTLE_SECONDS + 1)
        self.assertEqual(self.store.branch(REPO, "agent/issue-5")["mergeable"], "CONFLICTING")
        self.assertEqual(self.rechecks(), [])

    def test_a_project_with_the_key_off_gets_no_re_check_and_cancels_one_queued(self):
        self.configure({"test": "just test"})
        self.commit("main", "c.txt", "main\n")
        self.wait(branch_watch.SETTLE_SECONDS + 1)
        self.assertEqual(self.rechecks(), [])
        queued = self.store.check_queue(REPO, "agent/issue-5", self.head, "main", self.git("rev-parse", "main"),
                                        recheck=True)
        self.wait(1)
        self.assertEqual(self.store.check(queued)["status"], "cancelled")

    def test_a_draft_a_review_an_agent_works_and_a_head_that_failed_get_no_re_check(self):
        self.store.review_update(REPO, self.review, draft=True)
        self.commit("main", "c.txt", "main\n")
        self.wait(branch_watch.SETTLE_SECONDS + 1)
        self.assertEqual(self.rechecks(), [])
        self.store.review_update(REPO, self.review, draft=False)
        run = self.request("agent", "5")
        self.wait(branch_watch.SETTLE_SECONDS + 1)
        self.assertEqual(self.rechecks(), [])
        self.end(run)
        self.store.create(REPO, "review", "Six", branch="agent/issue-6")
        self.commit("agent/issue-6", "g.txt", "six\n")
        self.settle()
        [check] = [row for row in self.store.checks(("running",)) if row["branch"] == "agent/issue-6"]
        self.finish(check["id"], self.git("rev-parse", "main"), "failed")
        self.commit("main", "d.txt", "main\n")
        self.wait(branch_watch.SETTLE_SECONDS + 1)
        # Once its run ends, the ready review of agent/issue-5 gets its re-check, and the failed head none.
        self.assertEqual([row["branch"] for row in self.rechecks()], ["agent/issue-5"])

    def test_a_re_check_starts_after_the_check_of_a_moved_head_and_waits_for_a_free_slot(self):
        self.configure({"test": "just test", "testOnBaseMove": True, "slots": {"check": 1}})
        self.commit("agent/issue-6", "g.txt", "six\n")
        self.settle()
        [six] = self.store.checks(("running",))
        self.commit("main", "c.txt", "main\n")
        self.wait(branch_watch.SETTLE_SECONDS + 1)
        [recheck] = self.rechecks(("queued",))
        self.assertEqual((recheck["wait_gate"], recheck["wait_reason"]), ("slot", "a free check slot"))
        self.commit("agent/issue-7", "h.txt", "seven\n")
        self.settle()
        self.finish(six["id"], self.git("rev-parse", "main"))
        self.wait(1)
        [running] = self.store.checks(("running",))
        self.assertEqual(running["branch"], "agent/issue-7")
        self.finish(running["id"], self.git("rev-parse", "main"))
        self.wait(1)
        self.assertEqual([row["id"] for row in self.store.checks(("running",))], [recheck["id"]])


if __name__ == "__main__":
    unittest.main()
