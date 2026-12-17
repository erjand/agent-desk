"""Tests for scripts/test_tmp.py, which runs `just test`'s suites in a temp folder of their own and fails on what they
leave behind. Each test gives the script a temp folder of its own to work in."""

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "test_tmp.py"
sys.path.insert(0, str(ROOT / "scripts"))

import test_tmp  # noqa: E402

# A process that waits, working in the folder its first argument names.
WAIT = [sys.executable, "-c", "import os, sys, time; os.chdir(sys.argv[1]); print(flush=True); time.sleep(60)"]


class TestTmpTest(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def run_script(self, script):
        """Runs `bash -c script` through test_tmp.py with the test's folder as the temp folder."""
        return subprocess.run([sys.executable, "-B", str(SCRIPT), "bash", "-c", script], capture_output=True,
                              text=True, env={**os.environ, "TMPDIR": str(self.base)})

    def test_the_command_runs_in_a_folder_of_its_own_which_goes_when_it_ends(self):
        done = self.run_script('echo "$TMPDIR"; mktemp -d >/dev/null; touch "$TMPDIR/made"; rm -r "$TMPDIR"/*')
        self.assertEqual(done.returncode, 0, done.stderr)
        folder = Path(done.stdout.strip())
        self.assertEqual(folder.parent, self.base)
        self.assertTrue(folder.name.startswith("agent-desk-tests-"))
        self.assertEqual(list(self.base.iterdir()), [])

    def test_an_entry_left_in_the_runs_folder_fails_the_run_and_still_goes(self):
        done = self.run_script('mktemp -d -t agent-desk-restart-XXXXXX >/dev/null')
        self.assertEqual(done.returncode, 1)
        self.assertIn("FAILED: the tests left 1 entry in their temp folder", done.stderr)
        self.assertRegex(done.stderr, r"agent-desk-restart-\w{6} \(made by [^)]*web/server\.test\.ts")
        self.assertEqual(list(self.base.iterdir()), [])

    def test_an_entry_made_outside_the_runs_folder_fails_the_run(self):
        done = self.run_script(f'mkdir {self.base}/stray-folder')
        self.assertEqual(done.returncode, 1)
        self.assertIn(f"FAILED: 1 entry appeared in {self.base} during the run", done.stderr)
        self.assertIn("  stray-folder", done.stderr)

    def test_a_failing_command_keeps_its_status_and_its_folder_still_goes(self):
        done = self.run_script('touch "$TMPDIR/x"; exit 3')
        self.assertEqual(done.returncode, 3)
        self.assertEqual(list(self.base.iterdir()), [])

    def test_the_next_run_removes_a_killed_runs_folder_unless_a_process_still_uses_it(self):
        dead = self.base / "agent-desk-tests-dead00"
        (dead / "inner").mkdir(parents=True)
        live = self.base / "agent-desk-tests-live00"
        live.mkdir()
        waiter = subprocess.Popen([*WAIT, str(live)], stdout=subprocess.PIPE)
        self.addCleanup(waiter.wait)
        self.addCleanup(waiter.kill)
        waiter.stdout.readline()
        done = self.run_script("true")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("removed 1 temp folder that earlier test runs left", done.stdout)
        self.assertFalse(dead.exists())
        self.assertTrue(live.exists())

    def test_a_process_uses_a_folder_it_works_in_or_has_as_its_tmpdir(self):
        folder = self.base / "used"
        folder.mkdir()
        self.assertEqual(test_tmp.users(folder), [])
        inside = subprocess.Popen(["sleep", "60"], cwd=folder)
        self.addCleanup(inside.wait)
        self.addCleanup(inside.kill)
        self.assertEqual(test_tmp.users(folder), [inside.pid])
        inside.kill()
        inside.wait()
        pointed = subprocess.Popen(["sleep", "60"], env={**os.environ, "TMPDIR": str(folder / "below")})
        self.addCleanup(pointed.wait)
        self.addCleanup(pointed.kill)
        self.assertEqual(test_tmp.users(folder), [pointed.pid])
        self.assertEqual(test_tmp.users(self.base / "use"), [])

    def test_a_leftover_names_the_test_files_that_hold_its_name_before_the_random_part(self):
        root = self.base / "checkout"
        (root / "web").mkdir(parents=True)
        (root / "tests").mkdir()
        (root / "web" / "server.test.ts").write_text("mkdtempSync(join(tmpdir(), 'agent-desk-restart-'))\n")
        (root / "web" / "server.ts").write_text("'agent-desk-restart-'\n")
        (root / "tests" / "test_gpu.py").write_text("tempfile.mkdtemp()\n")
        self.assertEqual(test_tmp.makers("agent-desk-restart-gvsPQM", root), ["web/server.test.ts"])
        self.assertEqual(test_tmp.makers("agent-desk-other-gvsPQM", root), [])
        self.assertEqual(test_tmp.makers("tmpjz2k07vd", root), [])
        self.assertEqual(test_tmp.makers("plain", root), [])

    def test_it_needs_a_command(self):
        done = subprocess.run([sys.executable, "-B", str(SCRIPT)], capture_output=True, text=True)
        self.assertEqual(done.returncode, 2)
        self.assertIn("usage:", done.stderr)


if __name__ == "__main__":
    unittest.main()
