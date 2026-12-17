"""Tests for lib/worktree.sh: the seed copy that lib/seed.sh makes when it creates a worktree, and
`agent-desk worktree --teardown <slug>`, which it runs for a caller about to remove a worktree itself, such as the web
page undoing a failed schedule change. Each runs the script against a real main checkout and a worktree beside it in a
temporary folder."""

import contextlib
import json
import shutil
import subprocess
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_work_scripts import SIGNED, UNIT, Desk, git  # noqa: E402

VANISHED = "cp: cannot stat '{0}/gone': No such file or directory"
HARD_LINK = ("cp: will not create hard link '{0}/debug/incremental/s-2' to directory "
             "'{0}/debug/deps/libfar.rlib'")
FULL = "cp: error writing '{0}/app': No space left on device"

# Rewrites a folder as cargo rewrites target/debug/incremental during a build: each session fills a folder named
# s-<n>-working, renames it to s-<n>, and deletes the session two before it.
BUILD = """
import os, shutil, sys
folder = sys.argv[1]
n = 0
while True:
    n += 1
    work = f"{folder}/s-{n}-working"
    os.mkdir(work)
    for part in range(5):
        with open(f"{work}/part-{part}.bin", "w") as f:
            f.write(str(n))
    os.rename(work, f"{folder}/s-{n}")
    shutil.rmtree(f"{folder}/s-{n - 2}", ignore_errors=True)
"""


@contextlib.contextmanager
def building(folder):
    """
    Runs a build that renames and deletes folders in `folder` for as long as the block runs. The folder first gets 3000
    files, which cp walks before the build's folders because they hold lower inode numbers, so every pass of a copy
    lists folders the build has renamed or deleted by the time cp reaches them.
    """
    folder.mkdir(parents=True, exist_ok=True)
    for n in range(3000):
        (folder / f"old-{n}").write_text("old\n")
    build = subprocess.Popen([sys.executable, "-c", BUILD, str(folder)])
    try:
        # Two sessions stand at any time once the build has made them.
        deadline = time.monotonic() + 10
        while len(list(folder.glob("s-*"))) < 2:
            if build.poll() is not None or time.monotonic() > deadline:
                raise AssertionError("The build never made its session folders.")
            time.sleep(0.01)
        yield
    finally:
        build.kill()
        build.wait()


def fake_cp(folder, failures, error=VANISHED, between=""):
    """
    Puts a `cp` in `folder`, which the caller puts first on PATH, that runs the real one and then, on each of its first
    `failures` calls, reports `error` with the source in place of {0} and exits 1, as GNU cp does when a file of the
    source vanished while the rest copied. `between` runs after the first call, as a build changing the seed before the
    next pass. Each call logs its arguments on a line of `folder`/cp.log, which the function returns.
    """
    calls = folder / "cp.log"
    script = folder / "cp"
    script.write_text(f"""#!/bin/bash
echo "$*" >>"{calls}"
"{shutil.which("cp")}" "$@" || exit
count=$(wc -l <"{calls}")
if ((count == 1)); then
    {between or ":"}
fi
if ((count <= {failures})); then
    from=${{@: -2:1}}
    echo "{error.replace("{0}", "$from")}" >&2
    exit 1
fi
""")
    script.chmod(0o755)
    return calls


class SeedTest(Desk):
    """A seed copy that a build in the main checkout changes under it."""

    def setUp(self):
        super().setUp()
        config = json.loads((self.main / ".agent-desk.json").read_text())
        config["worktree"] = {"seeds": ["target"], "setup": f'touch built; echo set up >>"{self.root}/setups"'}
        (self.main / ".agent-desk.json").write_text(json.dumps(config))
        (self.main / "target" / "debug").mkdir(parents=True)
        (self.main / "target" / "debug" / "app").write_text("built\n")
        self.dest = self.worktree("issue-5")
        self.failure = self.root / "failure"

    def make(self):
        return self.run_lib("worktree.sh", "issue-5", AGENT_DESK_SETUP_FAILURE=str(self.failure))

    def branches(self):
        return git("branch", "--format=%(refname:short)", cwd=self.main).split()

    def test_a_copy_that_meets_a_vanished_file_copies_again_and_goes_on_to_the_setup(self):
        calls = fake_cp(self.root / "fakes", 1, between=f'echo late >"{self.main}/target/debug/late"')
        done = self.make()
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("Pass 1 of 3 met files a build in", done.stderr)
        passes = calls.read_text().splitlines()
        self.assertEqual(len(passes), 2)
        self.assertNotIn("--update", passes[0])
        self.assertIn("--update", passes[1])
        self.assertTrue(all("--reflink=auto" in one for one in passes))
        # The copy goes in the log lib/seeds.py counts, once for the copy whatever its passes.
        [copy] = (self.root / "state" / "agent-desk" / "seed-copies.log").read_text().splitlines()
        self.assertEqual(copy.split("\t")[1], f"{self.main}/target")
        self.assertEqual((self.dest / "target" / "debug" / "app").read_text(), "built\n")
        self.assertEqual((self.dest / "target" / "debug" / "late").read_text(), "late\n")
        self.assertFalse((self.dest / "target" / "target").exists())
        self.assertTrue((self.dest / "built").exists())
        self.assertFalse(self.failure.exists())

    def test_a_copy_that_cp_refuses_to_hard_link_to_a_folder_copies_again(self):
        # tmpfs never reuses an inode number, so the fake gives cp's error for a new folder that took the inode of a
        # hard-linked file cp copied before, while the build renames and replaces files between the passes.
        calls = fake_cp(self.root / "fakes", 1, error=HARD_LINK,
                        between=f'mv "{self.main}/target/debug/app" "{self.main}/target/debug/old"; '
                                f'echo rebuilt >"{self.main}/target/debug/app"')
        done = self.make()
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("Pass 1 of 3 met files a build in", done.stderr)
        self.assertEqual(len(calls.read_text().splitlines()), 2)
        self.assertEqual((self.dest / "target" / "debug" / "app").read_text(), "rebuilt\n")
        self.assertTrue((self.dest / "built").exists())
        self.assertFalse(self.failure.exists())

    def test_a_copy_that_a_build_keeps_changing_goes_without_its_files_in_flight_and_the_run_starts(self):
        issue = self.issue(status="queued")
        dest = self.worktree(f"issue-{issue}")
        with building(self.main / "target" / "debug" / "incremental"):
            done = self.run_lib("work-issue.sh", str(issue), EVENT="issues")
        self.assertEqual(done.returncode, 0, done.stderr)
        for pass_ in (1, 2):
            self.assertIn(f"Pass {pass_} of 3 met files a build in {self.main}/target was changing, so it copies "
                          "again.", done.stderr)
        self.assertIn("Pass 3 of 3 met files a build in", done.stderr)
        self.assertIn("so the seed goes without them for the setup to complete.", done.stderr)
        self.assertEqual((dest / "target" / "debug" / "app").read_text(), "built\n")
        self.assertEqual((dest / "target" / "debug" / "incremental" / "old-2999").read_text(), "old\n")
        self.assertTrue((dest / "built").exists())
        self.assertEqual(self.claude_args()[0], str(dest))

    def test_a_copy_that_fails_for_another_reason_stops_at_the_first_pass_and_removes_the_worktree(self):
        calls = fake_cp(self.root / "fakes", 3, error=FULL)
        done = self.make()
        self.assertEqual(done.returncode, 1, done.stderr)
        self.assertEqual(len(calls.read_text().splitlines()), 1)
        self.assertNotIn("copies again", done.stderr)
        self.assertIn(f"The copy of the seed target failed, so {self.dest} is removed.", done.stderr)
        self.assertFalse(self.dest.exists())
        self.assertNotIn("agent/issue-5", self.branches())
        self.assertFalse((self.root / "setups").exists())
        source = self.main / "target"
        self.assertEqual(self.failure.read_text(), f"the copy of the seed `target` from `{source}` failed: "
                                                   f"`{FULL.format(source)}`\n")
        # The next run seeds and sets up again.
        (self.root / "fakes" / "cp").unlink()
        done = self.make()
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual((self.root / "setups").read_text(), "set up\n")

    def test_a_pass_with_another_error_beside_the_builds_stops_the_copy(self):
        calls = fake_cp(self.root / "fakes", 3, error=f"{VANISHED}\n{FULL}")
        done = self.make()
        self.assertEqual(done.returncode, 1, done.stderr)
        self.assertEqual(len(calls.read_text().splitlines()), 1)
        self.assertFalse(self.dest.exists())

    def test_a_failed_setup_names_its_command(self):
        config = json.loads((self.main / ".agent-desk.json").read_text())
        config["worktree"]["setup"] = "exit 1"
        (self.main / ".agent-desk.json").write_text(json.dumps(config))
        done = self.make()
        self.assertEqual(done.returncode, 1, done.stderr)
        self.assertIn(f"The worktree setup failed: exit 1, so {self.dest} is removed.", done.stderr)
        self.assertEqual(self.failure.read_text(), "the worktree setup, `exit 1`, failed\n")
        self.assertFalse(self.dest.exists())

    def test_a_failed_setup_on_a_branch_that_existed_keeps_the_worktree_for_a_run_that_may_go_on(self):
        config = json.loads((self.main / ".agent-desk.json").read_text())
        config["worktree"]["setup"] = 'echo "error: cannot find Cell"; seq 1 300; exit 1'
        (self.main / ".agent-desk.json").write_text(json.dumps(config))
        output = self.root / "output"
        may_fail = {"AGENT_DESK_SETUP_FAILURE": str(self.failure), "AGENT_DESK_SETUP_OUTPUT": str(output),
                    "AGENT_DESK_SETUP_MAY_FAIL": "1"}
        # A branch the run cuts from its base still goes, since the base doesn't build.
        done = self.run_lib("worktree.sh", "issue-5", **may_fail)
        self.assertEqual(done.returncode, 1, done.stderr)
        self.assertFalse(self.dest.exists())
        self.assertNotIn("agent/issue-5", self.branches())
        git("branch", "agent/issue-5", "main", cwd=self.main)
        done = self.run_lib("worktree.sh", "issue-5", **may_fail)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertTrue(self.dest.is_dir())
        self.assertIn("error: cannot find Cell", done.stdout)
        self.assertEqual(self.failure.read_text(), 'the worktree setup, `echo "error: cannot find Cell"; seq 1 300; '
                                                   'exit 1`, failed\n')
        # The output file keeps the last 200 lines.
        lines = output.read_text().splitlines()
        self.assertEqual((len(lines), lines[0], lines[-1]), (200, "101", "300"))

    def test_the_run_comments_the_step_that_failed(self):
        fake_cp(self.root / "fakes", 3, error=FULL)
        issue = self.issue(status="queued")
        done = self.run_lib("work-issue.sh", str(issue), EVENT="issues")
        self.assertEqual(done.returncode, 1, done.stderr)
        source = self.main / "target"
        self.assertEqual(self.notes(issue)[-1], (
            "desk", f"The agent didn't start: the copy of the seed `target` from `{source}` failed: "
                    f"`{FULL.format(source)}` (log: `journalctl --user -u {UNIT}`).{SIGNED}"))
        self.assertEqual(self.item(issue)["status"], "open")
        self.assertFalse(self.worktree(f"issue-{issue}").exists())
        self.assertEqual(self.claude_args(), [])


class TeardownTest(Desk):
    def setUp(self):
        super().setUp()
        self.dest = self.worktree("chore-schedule")
        git("worktree", "add", "-q", "-b", "agent/chore-schedule", str(self.dest), "main", cwd=self.main)

    def configure(self, teardown):
        (self.main / ".agent-desk.json").write_text(json.dumps({"worktree": {"teardown": teardown}}))

    def test_the_teardown_runs_in_the_worktree_and_leaves_its_removal_to_the_caller(self):
        self.configure(f'pwd >"{self.root}/torn"; echo dropped the db')
        done = self.run_lib("worktree.sh", "--teardown", "chore-schedule")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual((self.root / "torn").read_text(), f"{self.dest}\n")
        self.assertIn("dropped the db", done.stdout)
        self.assertTrue(self.dest.exists())

    def test_a_failed_teardown_says_why_and_exits_0(self):
        self.configure("exit 3")
        done = self.run_lib("worktree.sh", "--teardown", "chore-schedule")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("The worktree teardown failed with status 3: exit 3", done.stdout)

    def test_a_missing_worktree_or_teardown_runs_nothing(self):
        self.configure(f'touch "{self.root}/torn"')
        done = self.run_lib("worktree.sh", "--teardown", "elsewhere")
        self.assertEqual((done.returncode, done.stdout), (0, ""))
        self.configure("")
        done = self.run_lib("worktree.sh", "--teardown", "chore-schedule")
        self.assertEqual((done.returncode, done.stdout), (0, ""))
        self.assertFalse((self.root / "torn").exists())

    def test_a_slug_outside_the_pattern_is_refused(self):
        done = self.run_lib("worktree.sh", "--teardown", "../desk")
        self.assertEqual(done.returncode, 2)
        self.assertIn("The slug takes lowercase letters", done.stderr)


if __name__ == "__main__":
    unittest.main()
