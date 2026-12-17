"""Tests for lib/store_gpu.py, the store's records of `agent-desk gpu` calls, and lib/gpu_log.py, which writes them
and prints the waits and holds `agent-desk gpu status` lists."""

import io
import json
import os
import sqlite3
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))

import gpu_log  # noqa: E402
import store  # noqa: E402


class GpuStoreCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "desk.sqlite"
        self.desk = store.Store(self.path)
        self.addCleanup(self.desk.close)
        self.run_id = self.desk.request_run("org/game", "agent", "12")
        self.desk.run_started(self.run_id, "agent-desk-agent-org-game-12-1")


class TotalsTest(GpuStoreCase):
    def test_a_run_s_totals_add_each_released_call_in_minutes_and_leave_open_ones_out(self):
        shared = self.desk.gpu_asked(self.run_id, "/src/game-issue-12", False, 1000, got=1000)
        waited = self.desk.gpu_asked(self.run_id, "/src/game-issue-12", True, 2000, held_by="game-issue-7")
        open_call = self.desk.gpu_asked(self.run_id, "/src/game-issue-12", False, 3000, got=3000)
        self.assertIsNone(self.desk.run(self.run_id)["gpu_held"])

        self.assertTrue(self.desk.gpu_released(shared, 1120))
        row = self.desk.run(self.run_id)
        self.assertEqual((row["gpu_held"], row["gpu_queued"]), (2.0, 0.0))

        self.desk.gpu_got(waited, 2540)
        self.assertTrue(self.desk.gpu_released(waited, 2600))
        row = self.desk.run(self.run_id)
        self.assertEqual((row["gpu_held"], row["gpu_queued"]), (3.0, 9.0))
        self.assertIsNotNone(open_call)
        self.assertEqual([event["type"] for event in self.desk.events_since()][-2:], ["gpu-used", "gpu-used"])

    def test_a_call_that_stopped_waiting_counts_its_wait_and_no_hold(self):
        call = self.desk.gpu_asked(self.run_id, "/src/game-issue-12", False, 1000, held_by="game-issue-7")
        self.desk.gpu_released(call, 1300)
        row = self.desk.run(self.run_id)
        self.assertEqual((row["gpu_held"], row["gpu_queued"]), (0.0, 5.0))

    def test_a_call_releases_once_and_takes_no_slot_after(self):
        call = self.desk.gpu_asked(self.run_id, "/src/game", False, 1000, got=1000)
        self.assertTrue(self.desk.gpu_released(call, 1060))
        last = self.desk.last_event()
        self.assertFalse(self.desk.gpu_released(call, 2000))
        self.desk.gpu_got(call, 1500)
        self.assertEqual(self.desk.last_event(), last)
        self.assertEqual(self.desk.run(self.run_id)["gpu_held"], 1.0)
        with self.assertRaises(store.StoreError):
            self.desk.gpu_released(call + 1, 2000)

    def test_a_call_outside_a_run_adds_no_totals_and_no_event(self):
        last = self.desk.last_event()
        call = self.desk.gpu_asked(None, "/src/game", False, 1000, got=1000)
        self.assertTrue(self.desk.gpu_released(call, 1060))
        self.assertEqual(self.desk.last_event(), last)
        self.assertIsNone(self.desk.run(self.run_id)["gpu_held"])

    def test_the_board_s_runs_carry_the_totals_once_a_call_ended(self):
        [listed] = self.desk.live_runs("org/game")
        self.assertNotIn("gpu_held", listed)
        call = self.desk.gpu_asked(self.run_id, "/src/game", False, 1000, held_by="game-issue-7")
        self.desk.gpu_got(call, 1030)
        self.desk.gpu_released(call, 1150)
        [listed] = self.desk.live_runs("org/game")
        self.assertEqual((listed["gpu_held"], listed["gpu_queued"]), (2.0, 0.5))


class WaitsTest(GpuStoreCase):
    def test_waits_list_the_released_calls_that_waited_since_a_time(self):
        self.desk.gpu_released(self.desk.gpu_asked(None, "/src/game", False, 500, held_by="old"), 600)
        self.desk.gpu_released(self.desk.gpu_asked(None, "/src/game", False, 1000, got=1000), 1100)
        waited = self.desk.gpu_asked(self.run_id, "/src/game-issue-12", True, 1200, held_by="game-issue-7")
        self.desk.gpu_got(waited, 1290)
        self.desk.gpu_released(waited, 1300)
        self.desk.gpu_asked(None, "/src/game", False, 1250, held_by="game-issue-12")
        self.assertEqual(self.desk.gpu_waits(900), [
            {"run": self.run_id, "checkout": "/src/game-issue-12", "exclusive": True, "held_by": "game-issue-7",
             "asked": 1200.0, "waited": 90.0}])

    def test_a_database_older_than_the_records_reads_as_no_waits(self):
        self.desk.close()
        older = sqlite3.connect(self.path)
        older.execute("DROP TABLE gpu_calls")
        older.execute(f"PRAGMA user_version = {store.GPU_SCHEMA - 1}")
        older.commit()
        older.close()
        older_store = store.Store(self.path, read_only=True)
        self.assertEqual(older_store.gpu_waits(0), [])
        self.assertEqual(older_store.gpu_holds(0), [])
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(gpu_log.main(["gpu_log.py", "status"], {}, older_store), 0)
        self.assertEqual(out.getvalue(),
                         "No GPU call waited in the last day.\nNo GPU call held a slot in the last day.\n")


class GpuLogTest(GpuStoreCase):
    def test_asked_got_and_released_record_a_call_in_the_run_agent_desk_run_names(self):
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(gpu_log.main(["gpu_log.py", "asked", "/src/game", "true", "1000,25", "--held-by",
                                           "game-issue-7"], {"AGENT_DESK_RUN": str(self.run_id)}, self.desk), 0)
        call = int(out.getvalue())
        self.assertEqual(gpu_log.main(["gpu_log.py", "got", str(call), "1060.25"], {}, self.desk), 0)
        self.assertEqual(gpu_log.main(["gpu_log.py", "released", str(call), "1120.25"], {}, self.desk), 0)
        row = self.desk.run(self.run_id)
        self.assertEqual((row["gpu_queued"], row["gpu_held"]), (1.0, 1.0))
        record = self.desk.db.execute("SELECT * FROM gpu_calls WHERE id = ?", (call,)).fetchone()
        self.assertEqual((record["run"], record["exclusive"], record["held_by"], record["asked"]),
                         (self.run_id, 1, "game-issue-7", 1000.25))

    def test_a_call_outside_a_run_records_no_run(self):
        with redirect_stdout(io.StringIO()):
            gpu_log.main(["gpu_log.py", "asked", "/src/game", "false", "1000", "--got", "1000"], {}, self.desk)
        self.assertEqual(self.desk.db.execute("SELECT run, got FROM gpu_calls").fetchone()[:], (None, 1000.0))

    def test_wrong_arguments_print_the_usage(self):
        for args in ([], ["asked", "/src/game"], ["got", "one", "1000"], ["status", "--hours", "0"], ["status", "x"]):
            with redirect_stderr(io.StringIO()):
                self.assertEqual(gpu_log.main(["gpu_log.py", *args], {}, self.desk), 2, args)

    def test_status_lists_each_checkout_s_waits_most_queued_first(self):
        waits = [{"checkout": "/src/game-issue-12", "held_by": "game-issue-7", "waited": 40},
                 {"checkout": "/src/game-issue-9", "held_by": "game-issue-12; next in line: game-issue-4",
                  "waited": 900},
                 {"checkout": "/src/game-issue-12", "held_by": "game-issue-9", "waited": 150}]
        self.assertEqual(gpu_log.status_lines(waits, 24), [
            "GPU waits in the last day, by checkout:",
            "  game-issue-9: 1 wait, 15 min queued, longest 15 min behind game-issue-12; next in line: game-issue-4",
            "  game-issue-12: 2 waits, 3 min queued, longest 2 min behind game-issue-9"])
        self.assertEqual(gpu_log.status_lines([], 6), ["No GPU call waited in the last 6 hours."])



def call(id, checkout, asked, got, released, exclusive=False, project=None):
    return {"id": id, "run": None, "project": project, "checkout": checkout, "exclusive": exclusive, "asked": asked,
            "got": got, "released": released}


class HeldTest(GpuStoreCase):
    def test_holds_list_the_calls_that_reach_a_time_with_their_run_s_project(self):
        self.desk.gpu_released(self.desk.gpu_asked(None, "/src/game", False, 500, got=500), 600)
        held = self.desk.gpu_asked(self.run_id, "/src/game-issue-12", True, 800, got=850)
        self.desk.gpu_released(held, 1100)
        open_call = self.desk.gpu_asked(None, "/src/game", False, 100, got=100)
        self.assertEqual(self.desk.gpu_holds(1000), [
            {"id": open_call, "run": None, "project": None, "checkout": "/src/game", "exclusive": False,
             "asked": 100.0, "got": 100.0, "released": None},
            {"id": held, "run": self.run_id, "project": "org/game", "checkout": "/src/game-issue-12",
             "exclusive": True, "asked": 800.0, "got": 850.0, "released": 1100.0}])

    def test_totals_clip_each_hold_to_the_window_and_list_the_longest_held_first(self):
        calls = [call(1, "/src/game-issue-12", 0, 0, 1600, exclusive=True),
                 call(2, "/src/game-issue-12", 2000, 2000, 2600),
                 call(3, "/src/game-issue-9", 2600, 2600, 3000),
                 call(4, "/src/game-issue-9", 3000, 3000, 9000)]
        summary = gpu_log.held_summary(calls, 1000, 4000)
        self.assertEqual(summary["total"], 2600)
        self.assertEqual([(entry["checkout"], entry["calls"], entry["held"], entry["exclusive"])
                          for entry in summary["checkouts"]],
                         [("/src/game-issue-9", 2, 1400, 0), ("/src/game-issue-12", 2, 1200, 600)])
        self.assertAlmostEqual(summary["checkouts"][0]["share"], 1400 / 2600)

    def test_a_project_groups_its_worktrees_and_counts_the_time_its_calls_queued_behind_each_project(self):
        projects = [("org/engine", "/src/engine"), ("org/game", "/src/game"), ("org/game-tools", "/src/game-tools")]
        calls = [call(1, "/src/engine-issue-4", 0, 0, 600, project="org/engine"),
                 call(2, "/src/engine-issue-5", 100, 600, 900, project="org/engine"),
                 call(3, "/src/game-baseline", 200, 900, 1000, project="org/engine"),
                 call(4, "/cache/checks/org__game-17", 300, 1000, 1200, exclusive=True),
                 call(5, "/src/game-tools-issue-2", 0, 0, 100),
                 call(6, "/tmp/scratch", 1100, None, 1150),
                 call(7, "/tmp/bench", 1300, 1300, 1400, project="org/engine")]
        summary = gpu_log.held_summary(calls, 0, 2000, projects=projects)
        self.assertEqual(summary["total"], 1400)
        self.assertEqual(summary["projects"], [
            {"project": "engine", "checkouts": 3, "held": 1000.0, "exclusive": 0.0, "share": 1000 / 1400,
             "behind": [{"project": "engine", "queued": 500.0}]},
            {"project": "game", "checkouts": 2, "held": 300.0, "exclusive": 200.0, "share": 300 / 1400,
             "behind": [{"project": "engine", "queued": 1300.0}, {"project": "game", "queued": 100.0}]},
            {"project": "game-tools", "checkouts": 1, "held": 100.0, "exclusive": 0.0, "share": 100 / 1400,
             "behind": []},
            {"project": "scratch", "checkouts": 1, "held": 0.0, "exclusive": 0.0, "share": 0.0,
             "behind": [{"project": "game", "queued": 50.0}]}])

    def test_an_open_call_counts_until_now_only_while_a_live_hold_matches_it(self):
        here = os.path.realpath(os.getcwd())
        calls = [call(1, here, 900, 1000.5, None, exclusive=True), call(2, here, 100, 100, None),
                 call(3, "/src/game", 1500, 1500, 1800)]
        summary = gpu_log.held_summary(calls, 0, 2000, live=[(here, 1000)])
        self.assertEqual([(entry["checkout"], entry["held"], entry["still_held"]) for entry in summary["checkouts"]],
                         [(here, 999.5, 1), ("/src/game", 300.0, 0)])
        self.assertEqual(gpu_log.held_summary(calls, 0, 2000)["total"], 300)

    def test_live_holds_read_the_held_files_of_running_processes(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        (Path(folder.name) / f"gpu.held.{os.getpid()}").write_text("1000 true\n")
        (Path(folder.name) / "gpu.held.999999999").write_text("1000 true\n")
        (Path(folder.name) / "gpu.held.x").write_text("1000 true\n")
        self.assertEqual(gpu_log.live_holds(folder.name), [(os.path.realpath(os.getcwd()), 1000)])

    def test_status_prints_the_holds_by_checkout_and_project(self):
        summary = gpu_log.held_summary(
            [call(1, "/src/game-issue-12", 0, 0, 2 * 3600, exclusive=True),
             call(2, "/src/game-issue-9", 0, 2 * 3600, 3 * 3600, project="org/game"),
             call(3, "/src/game-issue-12", 3 * 3600, 3 * 3600, 3 * 3600 + 30)], 0, 4 * 3600,
            live=[], projects=[("org/game", "/src/game")])
        self.assertEqual(gpu_log.held_lines(summary, 6), [
            "GPU held in the last 6 hours, 3.0 h in all, by checkout:",
            "  game-issue-12: 2 calls, 2.0 h held, 67%, 2.0 h exclusive",
            "  game-issue-9: 1 call, 60 min held, 33%, none exclusive",
            "GPU held by project, and the time its calls queued behind each project's:",
            "  game: 2 checkouts, 3.0 h held, 100%; queued 2.0 h behind game"])
        self.assertEqual(gpu_log.held_lines(gpu_log.held_summary([], 0, 10), 24),
                         ["No GPU call held a slot in the last day."])

    def test_status_with_json_prints_the_waits_and_holds_as_data(self):
        now = time.time()
        waited = self.desk.gpu_asked(self.run_id, "/src/game-issue-12", False, now - 300, held_by="game")
        self.desk.gpu_got(waited, now - 240)
        self.desk.gpu_released(waited, now - 60)
        self.desk.gpu_released(self.desk.gpu_asked(None, "/src/game", True, now - 400, got=now - 400), now - 240)
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(gpu_log.main(["gpu_log.py", "status", "--json", "--hours", "2"], {}, self.desk), 0)
        data = json.loads(out.getvalue())
        self.assertEqual((data["hours"], [group["checkout"] for group in data["waits"]]), (2, ["/src/game-issue-12"]))
        self.assertEqual([(entry["checkout"], entry["project"]) for entry in data["held"]["checkouts"]],
                         [("/src/game-issue-12", "game"), ("/src/game", "game")])
        [group] = data["held"]["projects"]
        self.assertEqual((group["project"], group["checkouts"]), ("game", 2))
        self.assertAlmostEqual(group["behind"][0]["queued"], 60, places=3)


if __name__ == "__main__":
    unittest.main()
