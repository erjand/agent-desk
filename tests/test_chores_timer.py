"""Tests for lib/chores-timer.sh, which the systemd timers run: `tick-all` and `merges-all` tick each registered
project, and `on` writes the timers' units. Each test runs a copy of the script in a temporary lib folder beside
stand-ins for merges.sh, pushes.sh, fixes.sh, chores.sh, and systemctl that log how they were called."""

import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# Logs the script's name, its arguments, and the folder it ran in, and fails when FAIL_IN names that folder and
# FAIL_STEP names the script.
STEP = """#!/usr/bin/env bash
echo "$(basename "$0") $* @ $(basename "$PWD")" >>"$CALLS"
[[ $(basename "$PWD") == "${FAIL_IN:-}" && $(basename "$0") == "${FAIL_STEP:-}" ]] && exit 1
exit 0
"""


QUEUED = {"queue": [{"pr": 4}], "dropped": []}
# An emptied queue, whose last move of main names the reviews it merged.
EMPTY = {"queue": [], "dropped": [], "moved": {"main": {"sha": "a1", "at": 1, "prs": [2, 3]}}}


class ChoresTimerTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="agent-desk-chores-timer-"))
        self.addCleanup(shutil.rmtree, self.root)
        self.lib = self.root / "desk" / "lib"
        self.lib.mkdir(parents=True)
        shutil.copy(ROOT / "lib" / "chores-timer.sh", self.lib)
        for name in ("merges.sh", "pushes.sh", "fixes.sh", "chores.sh"):
            (self.lib / name).write_text(STEP)
            (self.lib / name).chmod(0o755)
        self.bin = self.root / "bin"
        self.bin.mkdir()
        (self.bin / "systemctl").write_text('#!/usr/bin/env bash\necho "systemctl $*" >>"$CALLS"\n')
        (self.bin / "systemctl").chmod(0o755)
        self.config = self.root / "config"
        self.state = self.root / "state"
        self.calls = self.root / "calls"
        self.projects = []

    def project(self, repo, desk=True, queue=None):
        """Registers a checkout for repo, set up for agent-desk when desk is set, and with `queue` as its saved merge
        queue when given."""
        path = self.root / repo.replace("/", "-")
        path.mkdir()
        if desk:
            (path / ".agent-desk.json").write_text("{}")
        if queue is not None:
            merges = self.state / "agent-desk" / "merges"
            merges.mkdir(parents=True, exist_ok=True)
            (merges / f"{repo.replace('/', '__')}.json").write_text(json.dumps(queue, indent=1))
        self.projects.append(f"{repo} {path}")
        return path.name

    def run_timer(self, *args, **env):
        if self.projects:
            listed = self.config / "agent-desk" / "projects"
            listed.parent.mkdir(parents=True, exist_ok=True)
            listed.write_text("\n".join(self.projects) + "\n")
        environ = {"PATH": f"{self.bin}:/usr/bin:/bin", "HOME": str(self.root), "CALLS": str(self.calls),
                   "XDG_CONFIG_HOME": str(self.config), "XDG_STATE_HOME": str(self.state), **env}
        return subprocess.run(["bash", str(self.lib / "chores-timer.sh"), *args], env=environ, capture_output=True,
                              text=True, timeout=30)

    def called(self):
        return self.calls.read_text().splitlines() if self.calls.exists() else []

    def test_merges_all_ticks_the_merge_queue_only_where_a_review_waits_or_a_batch_is_left_and_pushes_elsewhere(self):
        queued = self.project("org/queued", queue=QUEUED)
        emptied = self.project("org/emptied", queue={**EMPTY, "batch": {"prs": [4, 5]}})
        empty = self.project("org/empty", queue=EMPTY)
        idle = self.project("org/idle")
        done = self.run_timer("merges-all")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(self.called(), [f"merges.sh tick @ {queued}", f"merges.sh tick @ {emptied}",
                                         f"pushes.sh tick @ {empty}", f"pushes.sh tick @ {idle}"])

    def test_both_ticks_skip_a_project_without_a_desk_config_or_a_path(self):
        bare = self.project("org/bare", desk=False)
        self.projects.append("org/pathless")
        for mode in ("merges-all", "tick-all"):
            with self.subTest(mode=mode):
                done = self.run_timer(mode)
                self.assertEqual(done.returncode, 0, done.stderr)
                self.assertEqual(self.called(), [])
                self.assertNotIn(bare, done.stdout)

    def test_merges_all_names_a_failed_tick_and_goes_on_to_the_next_project(self):
        first = self.project("org/first", queue=QUEUED)
        second = self.project("org/second")
        done = self.run_timer("merges-all", FAIL_IN=first, FAIL_STEP="merges.sh")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(done.stdout, "org/first: the merges tick failed.\n")
        self.assertIn(f"pushes.sh tick @ {second}", self.called())

    def test_tick_all_runs_merges_fixes_and_chores_ticks_and_saves_the_chores_status_in_each_project(self):
        one = self.project("org/one")
        two = self.project("org/two")
        done = self.run_timer("tick-all")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(done.stdout, "org/one:\norg/two:\n")
        for name in (one, two):
            self.assertEqual([call for call in self.called() if call.endswith(f"@ {name}")],
                             [f"merges.sh tick @ {name}", f"fixes.sh tick @ {name}", f"chores.sh tick @ {name}",
                              f"chores.sh status @ {name}"])

    def test_tick_all_names_each_failed_step_and_still_runs_the_rest(self):
        for step, message in (("merges.sh", "the merges tick failed"), ("fixes.sh", "the fixes tick failed"),
                              ("chores.sh", "the tick failed")):
            with self.subTest(step=step):
                self.calls.unlink(missing_ok=True)
                self.projects = []
                shutil.rmtree(self.root / "org-one", ignore_errors=True)
                shutil.rmtree(self.root / "org-two", ignore_errors=True)
                one = self.project("org/one")
                two = self.project("org/two")
                done = self.run_timer("tick-all", FAIL_IN=one, FAIL_STEP=step)
                self.assertEqual(done.returncode, 0, done.stderr)
                self.assertIn(f"org/one: {message}.\n", done.stdout)
                # chores.sh fails its status too, so the status line follows the tick's.
                if step == "chores.sh":
                    self.assertIn("org/one: the chores status failed.\n", done.stdout)
                self.assertEqual(len([call for call in self.called() if call.endswith(f"@ {one}")]), 4)
                self.assertEqual(len([call for call in self.called() if call.endswith(f"@ {two}")]), 4)

    def test_without_a_projects_file_tick_all_says_so_and_merges_all_stays_quiet(self):
        done = self.run_timer("tick-all")
        self.assertEqual((done.returncode, done.stdout),
                         (0, f"No projects in {self.config}/agent-desk/projects.\n"))
        done = self.run_timer("merges-all")
        self.assertEqual((done.returncode, done.stdout), (0, ""))
        self.assertEqual(self.called(), [])

    def test_on_writes_units_that_run_this_checkout_and_enables_both_timers(self):
        done = self.run_timer("on")
        self.assertEqual(done.returncode, 0, done.stderr)
        units = self.config / "systemd" / "user"
        desk = self.root / "desk"
        for name, mode in (("chores", "tick-all"), ("merges", "merges-all")):
            service = (units / f"agent-desk-{name}.service").read_text()
            self.assertIn(f'Environment="AGENT_DESK_INSTALLED={desk}"\n', service)
            self.assertIn(f"ExecStart={desk}/bin/agent-desk chores {mode}\n", service)
        self.assertIn("OnUnitActiveSec=5min\n", (units / "agent-desk-chores.timer").read_text())
        self.assertIn("OnUnitActiveSec=1min\n", (units / "agent-desk-merges.timer").read_text())
        self.assertEqual(self.called(), ["systemctl --user daemon-reload",
                                         "systemctl --user enable --now agent-desk-chores.timer "
                                         "agent-desk-merges.timer"])

    def test_off_disables_both_timers(self):
        done = self.run_timer("off")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(self.called(), ["systemctl --user disable --now agent-desk-chores.timer "
                                         "agent-desk-merges.timer"])

    def test_another_mode_prints_the_usage(self):
        for args in ((), ("tick",)):
            with self.subTest(args=args):
                done = self.run_timer(*args)
                self.assertEqual(done.returncode, 2)
                self.assertIn("usage: agent-desk chores on | off | tick-all | merges-all", done.stderr)


if __name__ == "__main__":
    unittest.main()
