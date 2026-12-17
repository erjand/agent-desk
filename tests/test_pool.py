"""Tests for the worktree pool in lib/pool.sh, which agent, chore, and fix runs and `agent-desk start` take turns in.
Each runs the scripts against a temporary store, a real origin and main checkout in a temporary folder, and the stand-in
for claude, with the pool on and a seed the setup builds on."""

import json
import os
import signal
import subprocess
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_end_leftovers import UNIT as OWN_UNIT  # noqa: E402
from test_work_scripts import LIB, REPO, SESSION, Desk, damage_index, git  # noqa: E402

import fixes  # noqa: E402

# The agent opens a review of the branch the run checked out, as the skill tells it to.
OPEN_REVIEW = '"$DESK" review create --branch "$(git branch --show-current)" --title Work --draft'


class PoolDesk(Desk):
    def setUp(self):
        super().setUp()
        self.env.pop("AGENT_DESK_POOL")
        self.configure()
        (self.main / ".gitignore").write_text("target/\nbuilt\nnode_modules/\n")
        git("add", ".gitignore", cwd=self.main)
        git("commit", "-q", "-m", "ignore the build", cwd=self.main)
        git("push", "-q", "origin", "main", cwd=self.main)
        (self.main / "target" / "debug").mkdir(parents=True)
        (self.main / "target" / "debug" / "app").write_text("built\n")
        self.copies = self.root / "state" / "agent-desk" / "seed-copies.log"
        self.setups = self.root / "setups"

    def configure(self, slots=None, **worktree):
        """The project's config: a target seed the setup builds on, no memory wait, and the slots and worktree keys
        given."""
        config = {"resources": {"needGB": {"agent": 0, "chore": 0, "fix": 0}, "reserveGB": 0,
                                "maxMemoryPressure": 100},
                  "worktree": {"seeds": ["target"],
                               "setup": f'touch built; echo "$PWD $(git branch --show-current)" >>"{self.root}/setups"',
                               **worktree}}
        if slots is not None:
            config["slots"] = slots
        (self.main / ".agent-desk.json").write_text(json.dumps(config))

    def pooled(self, k):
        return self.main.parent / f"desk-agent-{k}"

    def work(self, issue, **env):
        result = self.run_lib("work-issue.sh", str(issue), **env)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result

    def copied(self):
        """How many seed copies the log records."""
        return len(self.copies.read_text().splitlines()) if self.copies.exists() else 0

    def ran_in(self):
        """The folder the stand-in for claude ran in last."""
        return Path(self.claude_args()[0])

    def branch_in(self, folder):
        return git("branch", "--show-current", cwd=folder)

    def edit_and_damage(self, folder):
        """Leaves an uncommitted edit in a worktree whose index file is damaged, as after a power cut."""
        (folder / ".gitignore").write_text("edited\n")
        damage_index(folder)

    def assert_edit_kept(self, folder):
        self.assertEqual((folder / ".gitignore").read_text(), "edited\n")

    def break_setup(self, **worktree):
        """Makes the setup fail as a build that stopped compiling does, printing the error before a long tail."""
        self.configure(setup='echo "error[E0432]: unresolved import Cell"; seq 1 150; exit 101', **worktree)

    def assert_started_after_the_failed_setup(self, dest):
        """The agent ran in dest with the setup's command and its first error in its prompt."""
        self.assertEqual(self.ran_in(), dest)
        prompt = self.claude_prompt()
        self.assertIn('the worktree setup, `echo "error[E0432]', prompt)
        self.assertIn("error[E0432]: unresolved import Cell\n1\n2\n", prompt)
        self.assertIn("<setup-output>", prompt)

    def review_of(self, issue):
        """The review the agent opened of the issue's branch."""
        [review] = [one["number"] for one in self.store.items(REPO, "review")
                    if one["headRefName"] == f"agent/issue-{issue}"]
        return review


class PoolTest(PoolDesk):
    def test_a_second_issue_reuses_the_first_ones_worktree_without_copying_the_seeds(self):
        first, second = self.issue(), self.issue()
        self.work(first, FAKE_AGENT=f'{OPEN_REVIEW} && echo shot >shot.png && mkdir -p node_modules && touch '
                                    'node_modules/x && echo more >>target/debug/app')
        dest = self.pooled(1)
        self.assertEqual(self.ran_in(), dest)
        self.assertEqual(self.copied(), 1)
        # The review's branch stays checked out once the run ends, so its review keeps its worktree until another run
        # takes it.
        self.assertEqual(self.branch_in(dest), f"agent/issue-{first}")
        self.assertIn(f"in `{dest}`.", self.notes(first)[0][1])

        result = self.work(second, FAKE_AGENT=OPEN_REVIEW)
        self.assertIn(f"Reusing {dest} from the pool, on agent/issue-{second}.", result.stdout)
        self.assertEqual(self.ran_in(), dest)
        self.assertEqual(self.copied(), 1)
        self.assertEqual(self.branch_in(dest), f"agent/issue-{second}")
        # The last run's untracked and ignored files are gone, and the seed, with what its build added, stays.
        self.assertFalse((dest / "shot.png").exists())
        self.assertFalse((dest / "node_modules").exists())
        self.assertEqual((dest / "target" / "debug" / "app").read_text(), "built\nmore\n")
        self.assertEqual(self.setups.read_text().splitlines(),
                         [f"{dest} agent/issue-{first}", f"{dest} agent/issue-{second}"])
        self.assertFalse((self.main.parent / f"desk-issue-{first}").exists())
        # The first issue's branch keeps its commits for its review.
        self.assertTrue(git("rev-parse", "--verify", f"agent/issue-{first}", cwd=self.main))

    def test_a_worktree_with_uncommitted_changes_or_commits_on_no_branch_is_passed_over(self):
        first, second, third = self.issue(), self.issue(), self.issue()
        self.work(first, FAKE_AGENT=f"{OPEN_REVIEW} && echo changed >>.gitignore")
        result = self.work(second, FAKE_AGENT=OPEN_REVIEW)
        self.assertIn(f"Passed over {self.pooled(1)}: it has uncommitted changes.", result.stdout)
        self.assertEqual(self.ran_in(), self.pooled(2))
        self.assertEqual(self.copied(), 2)
        # A commit made on no branch would be lost when the worktree switches.
        git("checkout", "-q", "--detach", cwd=self.pooled(2))
        git("commit", "-q", "--allow-empty", "-m", "lost", cwd=self.pooled(2))
        result = self.work(third, FAKE_AGENT=OPEN_REVIEW)
        self.assertIn(f"Passed over {self.pooled(2)}: it has commits on no branch.", result.stdout)
        self.assertEqual(self.ran_in(), self.pooled(3))
        self.assertIn("changed", (self.pooled(1) / ".gitignore").read_text())

    def test_a_worktree_whose_changes_git_cant_read_is_passed_over_with_its_edit(self):
        self.work(self.issue(), FAKE_AGENT=OPEN_REVIEW)
        self.edit_and_damage(self.pooled(1))
        result = self.work(self.issue(), FAKE_AGENT=OPEN_REVIEW)
        self.assertIn(f"Passed over {self.pooled(1)}: git can't read its changes.\n"
                      "error: bad signature 0x00000000\nfatal: index file corrupt\n", result.stdout)
        self.assertEqual(self.ran_in(), self.pooled(2))
        self.assert_edit_kept(self.pooled(1))

    def test_a_worktree_whose_commits_git_cant_check_is_passed_over(self):
        self.work(self.issue(), FAKE_AGENT=OPEN_REVIEW)
        git("checkout", "-q", "--detach", cwd=self.pooled(1))
        git("commit", "-q", "--allow-empty", "-m", "lost", cwd=self.pooled(1))
        lost = git("rev-parse", "HEAD", cwd=self.pooled(1))
        # git status still works here, and only the check for commits on no branch fails.
        fake = self.root / "fakes" / "git"
        fake.write_text('#!/bin/bash\n[[ " $* " == *" --not --branches --remotes "* ]] && '
                        '{ echo "fatal: bad object HEAD" >&2; exit 128; }\nPATH=${PATH#*:} exec git "$@"\n')
        fake.chmod(0o755)
        result = self.work(self.issue(), FAKE_AGENT=OPEN_REVIEW)
        self.assertIn(f"Passed over {self.pooled(1)}: git can't read its changes.\nfatal: bad object HEAD\n",
                      result.stdout)
        self.assertEqual(self.ran_in(), self.pooled(2))
        self.assertEqual(git("rev-parse", "HEAD", cwd=self.pooled(1)), lost)

    def test_a_worktree_git_doesnt_recognize_any_more_is_made_again_from_the_seeds(self):
        self.work(self.issue(), FAKE_AGENT="true")
        (self.pooled(1) / ".git").write_text("gitdir: /nowhere\n")
        result = self.work(self.issue(), FAKE_AGENT=OPEN_REVIEW)
        self.assertIn(f"git can't read {self.pooled(1)} as a worktree of {self.main}, so the run makes it again from "
                      "the seeds.", result.stderr)
        self.assertEqual(self.ran_in(), self.pooled(1))
        self.assertEqual(self.copied(), 2)

    def test_a_return_to_a_worktree_whose_changes_git_cant_read_leaves_the_base_unmerged(self):
        issue = self.issue()
        self.work(issue, FAKE_AGENT=OPEN_REVIEW)
        self.edit_and_damage(self.pooled(1))
        result = self.work(issue, REPLY_PR=str(self.review_of(issue)))
        self.assertIn("git can't read the worktree's changes, so agent-desk left main unmerged", result.stdout)
        self.assert_edit_kept(self.pooled(1))

    def test_a_merge_the_last_run_left_is_aborted_before_the_worktree_is_reused(self):
        first, second = self.issue(), self.issue()
        self.work(first, FAKE_AGENT=f"{OPEN_REVIEW} && echo ours >file && git add file && git commit -qm ours")
        dest = self.pooled(1)
        (self.main / "file").write_text("theirs\n")
        git("add", "file", cwd=self.main)
        git("commit", "-q", "-m", "theirs", cwd=self.main)
        merged = subprocess.run(["git", "merge", "-q", "main"], cwd=dest, capture_output=True, text=True)
        self.assertNotEqual(merged.returncode, 0)
        self.work(second, FAKE_AGENT=OPEN_REVIEW)
        self.assertEqual(self.ran_in(), dest)
        self.assertEqual(self.branch_in(dest), f"agent/issue-{second}")
        self.assertEqual((dest / "file").read_text(), "theirs\n")
        self.assertEqual(self.copied(), 1)

    def test_a_process_left_in_a_worktree_keeps_it_from_the_next_run(self):
        first, second = self.issue(), self.issue()
        self.work(first, FAKE_AGENT=OPEN_REVIEW)
        # Someone plays the review's build in its worktree.
        game = subprocess.Popen(["sleep", "60"], cwd=self.pooled(1))
        self.addCleanup(game.wait)
        self.addCleanup(game.kill)
        result = self.work(second, FAKE_AGENT=OPEN_REVIEW)
        self.assertIn(f"Passed over {self.pooled(1)}: a process is working in it: {game.pid} sleep 60", result.stdout)
        self.assertEqual(self.ran_in(), self.pooled(2))
        self.assertIsNone(game.poll())

    @unittest.skipUnless(OWN_UNIT, "needs a cgroup v2 path below the root")
    def test_a_runs_leftover_processes_end_with_it_so_the_next_run_reuses_the_worktree(self):
        first, second = self.issue(), self.issue()
        # A build server the agent started, in the run's unit, which the test's own cgroup stands in for.
        server = self.root / "server.pid"
        self.work(first, AGENT_DESK_UNIT=OWN_UNIT, AGENT_DESK_LEFTOVER_GRACE="0.1",
                  FAKE_AGENT=f'{OPEN_REVIEW} && (setsid sleep 60 </dev/null >/dev/null 2>&1 & echo $! >"{server}")')
        pid = int(server.read_text())
        self.addCleanup(lambda: subprocess.run(["kill", str(pid)], capture_output=True))
        self.assertFalse(Path(f"/proc/{pid}").exists() and "sleep" in Path(f"/proc/{pid}/cmdline").read_text())
        self.work(second, FAKE_AGENT=OPEN_REVIEW)
        self.assertEqual(self.ran_in(), self.pooled(1))

    def test_a_return_to_a_review_takes_up_its_session_in_the_worktree_that_has_its_branch(self):
        first = self.issue()
        self.work(first, FAKE_AGENT=OPEN_REVIEW)
        review = self.review_of(first)
        dest = self.pooled(1)
        self.store.comment(REPO, first, f"An agent started on `agent/issue-{first}`. To take over, run "
                                        f"`claude --resume {SESSION}` in `{dest}`.")
        self.store.comment(REPO, first, "The agent run was cancelled or timed out (log: x).")
        sessions = self.home / ".claude" / "projects" / "desk-agent-1"
        sessions.mkdir(parents=True)
        (sessions / f"{SESSION}.jsonl").touch()
        self.work(first, REPLY_PR=str(review))
        self.assertEqual(self.ran_in(), dest)
        args = self.claude_args()
        self.assertEqual(args[args.index("--resume") + 1], SESSION)
        self.assertEqual(self.copied(), 1)

    def test_a_return_to_a_review_whose_worktree_another_run_took_checks_its_branch_out_and_merges_main(self):
        first, second = self.issue(), self.issue()
        self.work(first, FAKE_AGENT=f"{OPEN_REVIEW} && echo work >work && git add work && git commit -qm work")
        review = self.review_of(first)
        self.work(second, FAKE_AGENT=OPEN_REVIEW)
        git("commit", "-q", "--allow-empty", "-m", "landed", cwd=self.main)
        # The second run still holds worktree 1 by its branch, and someone works in it, so the first issue takes the
        # next.
        game = subprocess.Popen(["sleep", "60"], cwd=self.pooled(1))
        self.addCleanup(game.wait)
        self.addCleanup(game.kill)
        result = self.work(first, REPLY_PR=str(review))
        dest = self.pooled(2)
        self.assertEqual(self.ran_in(), dest)
        self.assertEqual(self.branch_in(dest), f"agent/issue-{first}")
        self.assertIn("agent-desk merged main into the branch", result.stdout)
        self.assertEqual((dest / "work").read_text(), "work\n")
        args = self.claude_args()
        self.assertIn("--session-id", args)
        self.assertTrue(any(f"in `{dest}`." in body for _, body in self.notes(review)))

    def test_a_return_to_a_review_starts_the_agent_after_the_setup_fails_on_its_branch(self):
        first, second = self.issue(), self.issue()
        self.work(first, FAKE_AGENT=OPEN_REVIEW)
        review = self.review_of(first)
        self.work(second, FAKE_AGENT=OPEN_REVIEW)
        self.break_setup()
        result = self.work(first, REPLY_PR=str(review))
        dest = self.pooled(1)
        self.assertIn(f"The worktree setup failed on agent/issue-{first}", result.stdout)
        self.assert_started_after_the_failed_setup(dest)
        self.assertFalse(any("didn't start" in body for _, body in self.notes(review)))
        # The worktree stays in the pool with the review's branch, as after a passing setup, and isn't parked.
        self.assertEqual(self.branch_in(dest), f"agent/issue-{first}")
        self.assertFalse((self.main / ".git" / "agent-desk-pool" / "1.running").exists())
        self.configure()
        self.work(self.issue(), FAKE_AGENT=OPEN_REVIEW)
        self.assertEqual(self.ran_in(), dest)

    def test_a_failed_setup_on_a_newly_cut_branch_still_stops_the_run(self):
        self.work(self.issue(), FAKE_AGENT=OPEN_REVIEW)
        self.break_setup()
        issue = self.issue()
        self.claude_log.unlink()
        result = self.run_lib("work-issue.sh", str(issue), FAKE_AGENT=OPEN_REVIEW)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertEqual(self.claude_args(), [])
        self.assertIn("The agent didn't start: the worktree setup", self.notes(issue)[-1][1])
        self.assertEqual(git("rev-parse", "--abbrev-ref", "HEAD", cwd=self.pooled(1)), "HEAD")
        self.assertEqual(git("branch", "--list", f"agent/issue-{issue}", cwd=self.main), "")

    def test_a_return_to_a_review_starts_the_agent_after_the_setup_fails_in_a_new_worktree(self):
        self.configure(pool=False)
        issue = self.issue()
        self.work(issue, FAKE_AGENT=OPEN_REVIEW)
        review = self.review_of(issue)
        dest = self.worktree(f"issue-{issue}")
        git("worktree", "remove", "--force", str(dest), cwd=self.main)
        self.break_setup(pool=False)
        self.work(issue, REPLY_PR=str(review))
        self.assert_started_after_the_failed_setup(dest)
        self.assertEqual(self.branch_in(dest), f"agent/issue-{issue}")

    def test_a_run_without_a_review_puts_the_worktree_back_without_its_branch(self):
        issue = self.issue()
        self.work(issue, FAKE_AGENT="echo left >left")
        dest = self.pooled(1)
        self.assertTrue(dest.is_dir())
        self.assertEqual(git("rev-parse", "--abbrev-ref", "HEAD", cwd=dest), "HEAD")
        self.assertEqual(git("branch", "--list", f"agent/issue-{issue}", cwd=self.main), "")
        # The next run takes it as it found it.
        self.work(self.issue(), FAKE_AGENT=OPEN_REVIEW)
        self.assertEqual(self.ran_in(), dest)
        self.assertFalse((dest / "left").exists())

    def test_a_pooled_worktree_deleted_by_hand_is_made_again_and_a_stranger_folder_is_left_alone(self):
        self.work(self.issue(), FAKE_AGENT="true")
        subprocess.run(["rm", "-rf", str(self.pooled(1))], check=True)
        self.work(self.issue(), FAKE_AGENT=OPEN_REVIEW)
        self.assertEqual(self.ran_in(), self.pooled(1))
        self.assertEqual(self.copied(), 2)
        (self.pooled(1) / ".gitignore").write_text("changed\n")
        self.pooled(2).mkdir()
        (self.pooled(2) / "notes.txt").write_text("mine\n")
        result = self.work(self.issue(), FAKE_AGENT=OPEN_REVIEW)
        self.assertIn(f"Passed over {self.pooled(2)}: it isn't a worktree of {self.main}.", result.stdout)
        self.assertEqual(self.ran_in(), self.pooled(3))
        self.assertEqual((self.pooled(2) / "notes.txt").read_text(), "mine\n")

    def test_the_teardown_runs_before_a_reuse_and_the_recovery_after_a_run_stopped_part_way(self):
        self.configure(teardown=f'echo "teardown $(git branch --show-current)" >>"{self.root}/steps"',
                       recover=f'echo recover >>"{self.root}/steps"')
        first, second, third = self.issue(), self.issue(), self.issue()
        self.work(first, FAKE_AGENT=OPEN_REVIEW)
        self.work(second, FAKE_AGENT=OPEN_REVIEW)
        steps = self.root / "steps"
        self.assertEqual(steps.read_text().splitlines(), [f"teardown agent/issue-{first}"])
        # A run its unit stopped leaves the mark that a run works there.
        (self.main / ".git" / "agent-desk-pool" / "1.running").touch()
        self.work(third, FAKE_AGENT=OPEN_REVIEW)
        self.assertEqual(steps.read_text().splitlines(),
                         [f"teardown agent/issue-{first}", f"teardown agent/issue-{second}", "recover"])
        self.assertFalse((self.main / ".git" / "agent-desk-pool" / "1.running").exists())

    def test_the_prune_runs_in_a_pooled_worktree_each_run_takes_and_a_failed_one_doesnt_stop_the_run(self):
        self.configure(prune=f'echo "prune $(git branch --show-current)" >>"{self.root}/steps"; rm -f target/debug/old')
        first, second = self.issue(), self.issue()
        dest = self.pooled(1)
        # A new pooled worktree is made from the seeds the main checkout's own prune keeps trimmed.
        self.work(first, FAKE_AGENT=f"{OPEN_REVIEW} && touch target/debug/old")
        steps = self.root / "steps"
        self.assertFalse(steps.exists())

        result = self.work(second, FAKE_AGENT=OPEN_REVIEW)
        self.assertIn(f"Pruned the seeds in {dest}.", result.stdout)
        self.assertFalse((dest / "target" / "debug" / "old").exists())
        self.assertEqual(steps.read_text().splitlines(), [f"prune agent/issue-{second}"])
        # The setup builds on the pruned seeds.
        self.assertEqual(self.setups.read_text().splitlines()[-1], f"{dest} agent/issue-{second}")

        # A return to the review whose branch the worktree has checked out prunes it too.
        self.work(second, REPLY_PR=str(self.review_of(second)))
        self.assertEqual(self.ran_in(), dest)
        self.assertEqual(steps.read_text().splitlines(), [f"prune agent/issue-{second}"] * 2)

        self.configure(prune="exit 3")
        result = self.work(self.issue(), FAKE_AGENT=OPEN_REVIEW)
        self.assertIn(f"The prune in {dest} failed, so the run goes on with the seeds as they are.", result.stdout)
        self.assertEqual(self.ran_in(), dest)

    def test_a_project_without_a_prune_skips_it_in_the_pool(self):
        first, second = self.issue(), self.issue()
        self.work(first, FAKE_AGENT=OPEN_REVIEW)
        result = self.work(second, FAKE_AGENT=OPEN_REVIEW)
        self.assertIn(f"Reusing {self.pooled(1)} from the pool", result.stdout)
        self.assertNotIn("Pruned the seeds", result.stdout)
        self.assertNotIn("The prune in", result.stdout)

    def test_a_full_pool_gives_the_run_a_worktree_of_its_own(self):
        self.configure(slots={"agent": 1, "chore": 0, "fix": 0})
        first, second = self.issue(), self.issue()
        self.work(first, FAKE_AGENT=f"{OPEN_REVIEW} && echo changed >>.gitignore")
        result = self.work(second, FAKE_AGENT=OPEN_REVIEW)
        own = self.worktree(f"issue-{second}")
        self.assertIn(f"The pool's 1 worktrees are all busy, so the run makes {own} for itself.", result.stdout)
        self.assertEqual(self.ran_in(), own)
        self.assertFalse(self.pooled(2).exists())

    def test_a_project_can_turn_the_pool_off(self):
        self.configure(pool=False)
        first = self.issue()
        self.work(first, FAKE_AGENT=OPEN_REVIEW)
        self.assertEqual(self.ran_in(), self.worktree(f"issue-{first}"))
        self.assertFalse(self.pooled(1).exists())

    def test_the_cleanup_after_a_merge_keeps_the_worktree_in_the_pool_and_deletes_the_branch(self):
        issue = self.issue()
        self.work(issue, FAKE_AGENT=f"{OPEN_REVIEW} && git commit -q --allow-empty -m work && git push -q origin HEAD")
        review = self.review_of(issue)
        git("merge", "-q", "--no-ff", "-m", "Merge", f"agent/issue-{issue}", cwd=self.main)
        git("push", "-q", "origin", "main", cwd=self.main)
        self.store.merge(REPO, review, git("rev-parse", "HEAD", cwd=self.main))
        result = self.run_lib("clean.sh", f"agent/issue-{issue}", "true")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f"Put {self.pooled(1)} back in the pool without agent/issue-{issue}.", result.stdout)
        self.assertTrue(self.pooled(1).is_dir())
        self.assertEqual(git("branch", "--list", f"agent/issue-{issue}", cwd=self.main), "")

    def test_the_sweep_leaves_the_pool_and_removes_a_worktree_past_its_size(self):
        self.configure(slots={"agent": 2, "chore": 0, "fix": 0})
        self.work(self.issue(), FAKE_AGENT=f"{OPEN_REVIEW} && echo changed >>.gitignore")
        self.work(self.issue(), FAKE_AGENT="true")
        git("checkout", "-q", ".gitignore", cwd=self.pooled(1))
        swept = self.run_lib("sweep.sh")
        self.assertEqual(swept.returncode, 0, swept.stderr)
        self.assertIn(f"Kept {self.pooled(2)}: it waits in the pool.", swept.stdout)
        self.configure(slots={"agent": 1, "chore": 0, "fix": 0})
        swept = self.run_lib("sweep.sh")
        self.assertEqual(swept.returncode, 0, swept.stderr)
        self.assertIn(f"Removed {self.pooled(2)}: the pool holds 1 worktrees at most.", swept.stdout)
        self.assertFalse(self.pooled(2).exists())
        self.assertTrue(self.pooled(1).is_dir())

    def test_the_sweep_keeps_a_worktree_past_the_pools_size_whose_changes_git_cant_read(self):
        self.configure(slots={"agent": 2, "chore": 0, "fix": 0})
        first, second = self.issue(), self.issue()
        self.work(first, FAKE_AGENT=f"{OPEN_REVIEW} && echo changed >>.gitignore")
        self.work(second, FAKE_AGENT="true")
        self.edit_and_damage(self.pooled(2))
        self.configure(slots={"agent": 1, "chore": 0, "fix": 0})
        kept = f"Kept {self.pooled(2)}: git can't read its changes.\nerror: bad signature"
        swept = self.run_lib("sweep.sh")
        self.assertEqual(swept.returncode, 0, swept.stderr)
        self.assertIn(kept, swept.stdout)
        self.assert_edit_kept(self.pooled(2))
        # One that still has its branch checked out keeps the branch too.
        git("branch", "agent/issue-900", "main", cwd=self.main)
        git("symbolic-ref", "HEAD", "refs/heads/agent/issue-900", cwd=self.pooled(2))
        swept = self.run_lib("sweep.sh")
        self.assertEqual(swept.returncode, 0, swept.stderr)
        self.assertIn(kept, swept.stdout)
        self.assert_edit_kept(self.pooled(2))
        self.assertEqual(self.branch_in(self.pooled(2)), "agent/issue-900")

    def test_an_older_reviews_branch_checks_out_in_a_free_pooled_worktree_to_play(self):
        older = self.issue()
        self.work(older, FAKE_AGENT=f"{OPEN_REVIEW} && echo older >older && git add older && git commit -qm older")
        self.work(self.issue(), FAKE_AGENT=OPEN_REVIEW)
        self.assertEqual(git("branch", "--list", f"agent/issue-{older}", cwd=self.main), f"agent/issue-{older}")
        player = subprocess.Popen(["sleep", "60"])
        self.addCleanup(player.wait)
        self.addCleanup(player.kill)
        result = self.run_lib("worktree.sh", "--pool", f"issue-{older}", AGENT_DESK_HOLDER=str(player.pid))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.splitlines()[-1], f"Worktree ready: {self.pooled(1)} on agent/issue-{older}")
        self.assertEqual((self.pooled(1) / "older").read_text(), "older\n")
        # The worktree stays the player's while they play.
        result = self.work(self.issue(), FAKE_AGENT=OPEN_REVIEW)
        self.assertEqual(self.ran_in(), self.pooled(2))

    def test_an_interactive_session_holds_its_worktree_while_it_lives(self):
        session = subprocess.Popen(["sleep", "60"])
        self.addCleanup(session.wait)
        self.addCleanup(session.kill)
        mine = self.issue(status="open")
        started = self.run_lib("start.sh", str(mine), AGENT_DESK_RUN="", AGENT_DESK_UNIT="", CLAUDE_PID=str(session.pid))
        self.assertEqual(started.returncode, 0, started.stderr)
        self.assertEqual(started.stdout.splitlines()[-1], f"Working #{mine} in {self.pooled(1)}")
        result = self.work(self.issue(), FAKE_AGENT=OPEN_REVIEW)
        self.assertIn(f"Passed over {self.pooled(1)}: an interactive session holds it.", result.stdout)
        self.assertEqual(self.ran_in(), self.pooled(2))
        session.kill()
        session.wait()
        self.work(self.issue(), FAKE_AGENT=OPEN_REVIEW)
        self.assertEqual(self.ran_in(), self.pooled(1))

    def test_a_hold_whose_pid_belongs_to_another_process_or_a_thread_doesnt_keep_its_worktree(self):
        other = subprocess.Popen([sys.executable, "-c", "import threading, time; "
                                  "one = threading.Thread(target=time.sleep, args=(60,), daemon=True); one.start(); "
                                  "print(one.native_id, flush=True); time.sleep(60)"],
                                 stdout=subprocess.PIPE, text=True)
        self.addCleanup(other.wait)
        self.addCleanup(other.kill)
        self.addCleanup(other.stdout.close)
        thread = int(other.stdout.readline())
        mine = self.issue(status="open")
        started = self.run_lib("start.sh", str(mine), AGENT_DESK_RUN="", AGENT_DESK_UNIT="", CLAUDE_PID=str(other.pid))
        self.assertEqual(started.returncode, 0, started.stderr)
        hold = self.main / ".git" / "agent-desk-pool" / "1.held"
        pid, ticks, boot = hold.read_text().split()
        self.assertEqual(pid, str(other.pid))
        # The session had the number before the process or thread that has it now, in this boot or an earlier one.
        for stale in (f"{pid} {int(ticks) - 1} {boot}", f"{pid} {ticks} another-boot",
                      f"{thread} {int(ticks) - 1} {boot}", pid):
            with self.subTest(stale=stale):
                hold.write_text(f"{stale}\n")
                result = self.work(self.issue(), FAKE_AGENT=OPEN_REVIEW)
                self.assertNotIn("Passed over", result.stdout)
                self.assertEqual(self.ran_in(), self.pooled(1))


class HeldBranchTest(PoolDesk):
    """A run, a fix, or a command on a branch whose worktree a session holds, or that the main checkout has."""

    def session(self):
        """A session whose working folder is outside the worktree, as Claude Code's is when it runs `agent-desk start`
        from the main checkout."""
        session = subprocess.Popen(["sleep", "60"], cwd=self.root)
        self.addCleanup(session.wait)
        self.addCleanup(session.kill)
        return session

    def start(self, issue, session):
        return self.run_lib("start.sh", str(issue), AGENT_DESK_RUN="", AGENT_DESK_UNIT="", CLAUDE_PID=str(session.pid))

    def held_issue(self, session):
        """An issue the session works in pooled worktree 1, with an edit it hasn't committed."""
        issue = self.issue(status="open")
        started = self.start(issue, session)
        self.assertEqual(started.returncode, 0, started.stderr)
        (self.pooled(1) / ".gitignore").write_text("edited\n")
        return issue

    def status(self, issue):
        return self.item(issue)["status"]

    def assert_held(self, note, session, branch):
        self.assertIn(f"an interactive session ({session.pid} sleep 60", note)
        self.assertIn(f") holds `{self.pooled(1)}`, which has `{branch}` checked out", note)

    def test_an_agent_run_leaves_the_worktree_branch_and_issue_of_a_live_session_alone(self):
        session = self.session()
        issue = self.held_issue(session)
        branch = f"agent/issue-{issue}"
        head = git("rev-parse", branch, cwd=self.main)
        for status in ("in-progress", "queued"):
            with self.subTest(status=status):
                self.store.set_state(REPO, issue, status)
                result = self.run_lib("work-issue.sh", str(issue), FAKE_AGENT="git checkout -q -- .gitignore")
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                self.assertEqual(self.claude_args(), [])
                note = self.notes(issue)[-1][1]
                self.assertTrue(note.startswith("The agent didn't start: "), note)
                self.assert_held(note, session, branch)
                self.assertEqual(self.status(issue), status)
                self.assert_edit_kept(self.pooled(1))
                self.assertEqual(self.branch_in(self.pooled(1)), branch)
                self.assertEqual(git("rev-parse", branch, cwd=self.main), head)
        session.kill()
        session.wait()
        self.work(issue, FAKE_AGENT=OPEN_REVIEW)
        self.assertEqual(self.ran_in(), self.pooled(1))

    def test_a_worktree_taken_after_the_claim_gives_the_issue_back_its_state(self):
        session = self.session()
        issue = self.issue(status="queued")
        self.work(issue, FAKE_AGENT=OPEN_REVIEW)
        self.claude_log.unlink()
        self.store.set_state(REPO, issue, "queued")
        # The memory wait comes after the claim, so the stand-in for python3 takes the hold there.
        hold = self.main / ".git" / "agent-desk-pool" / "1.held"
        fake = self.root / "fakes" / "python3"
        fake.write_text(f'#!/bin/bash\nif [[ " $* " == *"/memory.py wait "* ]]; then\n    "{sys.executable}" -B '
                        f'"{LIB}/pool_hold.py" take "{hold}" {session.pid}\nfi\nexec "{sys.executable}" "$@"\n')
        fake.chmod(0o755)
        result = self.run_lib("work-issue.sh", str(issue))
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertEqual(self.claude_args(), [])
        self.assert_held(self.notes(issue)[-1][1], session, f"agent/issue-{issue}")
        self.assertEqual(self.status(issue), "queued")

    def test_a_fix_leaves_the_worktree_of_a_live_session_alone(self):
        session = self.session()
        issue = self.issue()
        branch = f"agent/issue-{issue}"
        self.work(issue, FAKE_AGENT=f"{OPEN_REVIEW} && echo ours >file && git add file && git commit -qm ours")
        self.assertEqual(self.start(issue, session).returncode, 0)
        self.claude_log.unlink()
        (self.main / "file").write_text("theirs\n")
        git("add", "file", cwd=self.main)
        git("commit", "-q", "-m", "theirs", cwd=self.main)
        head = git("rev-parse", branch, cwd=self.main)
        review = self.review_of(issue)
        self.assertTrue(fixes.busy_worktree(self.main, branch))
        result = self.run_lib("fix.sh", str(review), FAKE_AGENT="git commit -q -am both")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.claude_args(), [])
        note = self.notes(review)[-1][1]
        self.assertTrue(note.startswith("The fix didn't start: "), note)
        self.assert_held(note, session, branch)
        self.assertIn("Press Fix once the worktree is free.", note)
        self.assertEqual(git("rev-parse", branch, cwd=self.main), head)
        session.kill()
        session.wait()
        self.assertFalse(fixes.busy_worktree(self.main, branch))

    def test_a_review_run_leaves_the_worktree_of_a_live_session_alone(self):
        session = self.session()
        result = self.run_lib("run-chore.sh", "tidy", FAKE_AGENT=OPEN_REVIEW)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.claude_log.unlink()
        [review] = self.store.items(REPO, "review")
        branch = review["headRefName"]
        readied = self.run_lib("worktree.sh", "--pool", branch.removeprefix("agent/"),
                               AGENT_DESK_HOLDER=str(session.pid))
        self.assertEqual(readied.returncode, 0, readied.stderr)
        result = self.run_lib("work-pr.sh", str(review["number"]), REQUEST="Rename it")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.claude_args(), [])
        self.assert_held(self.notes(review["number"])[-1][1], session, branch)

    def test_the_session_that_holds_a_worktree_starts_its_issue_again_and_another_one_cant(self):
        session, other = self.session(), self.session()
        issue = self.held_issue(session)
        again = self.start(issue, session)
        self.assertEqual(again.returncode, 0, again.stderr)
        self.assertEqual(again.stdout.splitlines()[-1], f"Working #{issue} in {self.pooled(1)}")
        refused = self.start(issue, other)
        self.assertEqual(refused.returncode, 1, refused.stdout)
        self.assert_held(refused.stderr, session, f"agent/issue-{issue}")
        self.assertEqual(self.status(issue), "in-progress")
        self.assert_edit_kept(self.pooled(1))
        # The first session still holds the worktree.
        refused = self.run_lib("worktree.sh", "--pool", f"issue-{issue}", AGENT_DESK_HOLDER=str(other.pid))
        self.assertEqual(refused.returncode, 1, refused.stdout)
        self.assert_held(refused.stderr, session, f"agent/issue-{issue}")

    def test_nothing_works_in_the_main_checkout_when_it_has_the_branch_checked_out(self):
        issue = self.issue()
        branch = f"agent/issue-{issue}"
        self.work(issue, FAKE_AGENT=f"{OPEN_REVIEW} && echo ours >file && git add file && git commit -qm ours")
        self.work(self.issue(), FAKE_AGENT=OPEN_REVIEW)
        result = self.run_lib("run-chore.sh", "tidy", FAKE_AGENT=OPEN_REVIEW)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        (self.main / "file").write_text("theirs\n")
        git("add", "file", cwd=self.main)
        git("commit", "-q", "-m", "theirs", cwd=self.main)
        review = self.review_of(issue)
        [chore] = [one for one in self.store.items(REPO, "review") if "/chore-" in one["headRefName"]]
        git("checkout", "-q", "--detach", cwd=self.pooled(1))
        self.claude_log.unlink()
        drop = "git checkout -q -- . && git commit -q --allow-empty -m dropped"

        def refuses(branch, script, *args, code, **env):
            git("checkout", "-q", branch, cwd=self.main)
            (self.main / ".gitignore").write_text("mine\n")
            head = git("rev-parse", branch, cwd=self.main)
            result = self.run_lib(script, *args, FAKE_AGENT=drop, **env)
            self.assertEqual(result.returncode, code, result.stdout + result.stderr)
            self.assertEqual(self.claude_args(), [])
            self.assertEqual((self.main / ".gitignore").read_text(), "mine\n")
            self.assertEqual(git("rev-parse", branch, cwd=self.main), head)
            git("checkout", "-q", "--", ".gitignore", cwd=self.main)
            return result

        def says(branch):
            return f"the main checkout, `{self.main}`, has `{branch}` checked out; switch it to another branch"

        refuses(branch, "work-issue.sh", str(issue), code=1)
        self.assertIn(f"The agent didn't start: {says(branch)}", self.notes(issue)[-1][1])
        self.assertEqual(self.status(issue), "in-progress")
        refuses(branch, "fix.sh", str(review), code=0)
        self.assertIn(f"The fix didn't start: {says(branch)}. Press Fix once the worktree is free.",
                      self.notes(review)[-1][1])
        self.assertIn(says(branch), refuses(branch, "start.sh", str(issue), code=1).stderr)
        self.assertIn(says(branch), refuses(branch, "worktree.sh", "--pool", f"issue-{issue}", code=1).stderr)
        refuses(chore["headRefName"], "work-pr.sh", str(chore["number"]), code=0, REQUEST="Rename it")
        self.assertIn(f"The agent didn't start: {says(chore['headRefName'])}", self.notes(chore["number"])[-1][1])


class PoolChoreTest(PoolDesk):
    def test_ten_chores_in_one_chore_slot_run_in_one_worktree_and_copy_the_seeds_once(self):
        self.configure(slots={"agent": 0, "chore": 1, "fix": 0})
        folders = []
        # The dispatcher starts a chore's queued runs one after another in the project's one chore slot.
        for _ in range(10):
            result = self.run_lib("run-chore.sh", "tidy")
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            folders.append(self.ran_in())
        self.assertEqual(set(folders), {self.pooled(1)})
        self.assertEqual(self.copied(), 1)
        self.assertEqual(sorted(path.name for path in self.root.glob("desk-*")), ["desk-agent-1"])


class PoolFixTest(PoolDesk):
    def setUp(self):
        super().setUp()
        self.mark = self.main / ".git" / "agent-desk-pool" / "1.running"

    def conflicting_review(self):
        """An issue's review that conflicts with main on a file, whose pooled worktree another issue's run took since."""
        issue = self.issue()
        self.work(issue, FAKE_AGENT=f"{OPEN_REVIEW} && echo ours >file && git add file && git commit -qm ours")
        self.work(self.issue(), FAKE_AGENT=OPEN_REVIEW)
        (self.main / "file").write_text("theirs\n")
        git("add", "file", cwd=self.main)
        git("commit", "-q", "-m", "theirs", cwd=self.main)
        return issue, self.review_of(issue)

    def stop_fix(self, review, started, **env):
        """Starts a fix, stops it once the file `started` exists, as systemd stops a cancelled or timed-out unit, with
        SIGTERM to each of its processes. Returns the fix's temp folder."""
        tmp = self.root / "fix-tmp"
        tmp.mkdir()
        run = subprocess.Popen(["bash", str(LIB / "fix.sh"), str(review)], cwd=self.main,
                               env={**self.env, "TMPDIR": str(tmp), **env}, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, start_new_session=True)
        self.addCleanup(lambda: run.poll() is None and os.killpg(run.pid, signal.SIGKILL))
        deadline = time.monotonic() + 30
        while not started.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertTrue(started.exists(), "the fix never got there")
        self.assertTrue(self.mark.exists())
        os.killpg(run.pid, signal.SIGTERM)
        # It ends by the signal, which systemd counts as a cancelled run. An exit with 143 would count as a failed one.
        self.assertEqual(run.wait(timeout=30), -signal.SIGTERM)
        return tmp

    def assert_the_next_run_recovers(self):
        """The stopped fix left its mark, and the next run in its worktree recovers once."""
        self.assertTrue(self.mark.exists())
        dest, recovered = self.pooled(1), self.root / "recovered"
        self.assertFalse(recovered.exists())
        result = self.work(self.issue(), FAKE_AGENT=OPEN_REVIEW)
        self.assertEqual(self.ran_in(), dest)
        self.assertIn(f"The last run in {dest} stopped part way, so it recovers: echo recover", result.stdout)
        self.assertEqual(recovered.read_text(), "recover\n")
        self.assertFalse(self.mark.exists())

    def test_the_run_after_a_fix_stopped_while_its_agent_worked_recovers(self):
        self.configure(recover=f'echo recover >>"{self.root}/recovered"')
        issue, review = self.conflicting_review()
        head = git("rev-parse", f"agent/issue-{issue}", cwd=self.main)
        started = self.root / "started"
        tmp = self.stop_fix(review, started, FAKE_AGENT=f'touch "{started}"; sleep 60')
        # The stream file is gone, and so is the peak file, which the end of the memory watch removes.
        self.assertEqual(list(tmp.iterdir()), [])
        dest = self.pooled(1)
        merging = subprocess.run(["git", "rev-parse", "-q", "--verify", "MERGE_HEAD"], cwd=dest)
        self.assertNotEqual(merging.returncode, 0)
        self.assertEqual(git("status", "--porcelain", cwd=dest), "")
        self.assertEqual(git("rev-parse", f"agent/issue-{issue}", cwd=self.main), head)
        self.assert_the_next_run_recovers()

    def test_the_run_after_a_fix_stopped_during_its_setup_recovers(self):
        recover = f'echo recover >>"{self.root}/recovered"'
        _, review = self.conflicting_review()
        started = self.root / "started"
        self.configure(recover=recover, setup=f'touch "{started}"; sleep 60')
        self.claude_log.unlink()
        self.stop_fix(review, started)
        self.assertEqual(self.claude_args(), [])
        self.configure(recover=recover)
        self.assert_the_next_run_recovers()

    def test_a_fix_that_fails_clears_its_mark(self):
        _, review = self.conflicting_review()
        result = self.run_lib("fix.sh", str(review), FAKE_AGENT=f'test -e "{self.mark}" && touch "{self.root}/marked"; '
                                                                "exit 3")
        self.assertEqual(result.returncode, 3, result.stdout + result.stderr)
        self.assertTrue((self.root / "marked").exists())
        self.assertFalse(self.mark.exists())

    def fix_without_agent(self, review, setup):
        """Runs a fix whose setup clears the conflict its trial merge found, and checks that it ends without an agent
        and clears its mark."""
        self.configure(setup=f'test -e "{self.mark}" && touch "{self.root}/marked"; {setup}')
        self.claude_log.unlink()
        result = self.run_lib("fix.sh", str(review))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.claude_args(), [])
        self.assertTrue((self.root / "marked").exists())
        self.assertFalse(self.mark.exists())
        return result

    def test_a_fix_that_merges_without_an_agent_clears_its_mark(self):
        _, review = self.conflicting_review()
        git("checkout", "-q", "-b", "elsewhere", "main~1", cwd=self.main)
        git("commit", "-q", "--allow-empty", "-m", "elsewhere", cwd=self.main)
        self.fix_without_agent(review, f'git -C "{self.main}" branch -f main elsewhere')
        self.assertIn("with no conflicts left to resolve", self.notes(review)[-1][1])

    def test_a_fix_whose_branch_holds_its_base_clears_its_mark(self):
        issue, review = self.conflicting_review()
        result = self.fix_without_agent(review, "git merge -q -s ours --no-edit main")
        self.assertIn(f"agent/issue-{issue} already holds main.", result.stdout)

    def test_a_fix_checks_the_branch_out_in_the_pool_when_no_worktree_has_it(self):
        issue = self.issue()
        self.work(issue, FAKE_AGENT=f"{OPEN_REVIEW} && echo ours >file && git add file && git commit -qm ours")
        review = self.review_of(issue)
        self.work(self.issue(), FAKE_AGENT=OPEN_REVIEW)
        (self.main / "file").write_text("theirs\n")
        git("add", "file", cwd=self.main)
        git("commit", "-q", "-m", "theirs", cwd=self.main)
        resolve = "echo both >file && git add file && git commit -q --no-edit"
        result = self.run_lib("fix.sh", str(review), FAKE_AGENT=resolve)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.ran_in(), self.pooled(1))
        self.assertEqual(git("show", f"agent/issue-{issue}:file", cwd=self.main), "both")
        self.assertEqual(self.copied(), 1)


    def test_a_fix_starts_the_agent_after_the_setup_fails_on_the_reviews_branch(self):
        issue = self.issue()
        self.work(issue, FAKE_AGENT=f"{OPEN_REVIEW} && echo ours >file && git add file && git commit -qm ours")
        review = self.review_of(issue)
        self.work(self.issue(), FAKE_AGENT=OPEN_REVIEW)
        (self.main / "file").write_text("theirs\n")
        git("add", "file", cwd=self.main)
        git("commit", "-q", "-m", "theirs", cwd=self.main)
        self.break_setup()
        resolve = "echo both >file && git add file && git commit -q --no-edit"
        result = self.run_lib("fix.sh", str(review), FAKE_AGENT=resolve)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assert_started_after_the_failed_setup(self.pooled(1))
        self.assertEqual(git("show", f"agent/issue-{issue}:file", cwd=self.main), "both")
        self.assertEqual(self.branch_in(self.pooled(1)), f"agent/issue-{issue}")


class BranchModeTest(PoolDesk):
    """Branch mode, where the project's runs take turns in one checkout, the pool at size one."""

    def override(self, mode):
        """Sets the project's worktree mode as `agent-desk slots worktree=<mode>` does, or with None drops it."""
        hold = self.root / "state" / "agent-desk" / "hold.json"
        hold.parent.mkdir(parents=True, exist_ok=True)
        hold.write_text(json.dumps({"state": "running", "slots": {REPO: {"worktree": mode}} if mode else {}}))

    def test_an_agent_a_chore_and_a_fix_share_the_one_checkout(self):
        self.configure(mode="branch")
        issue = self.issue()
        self.work(issue, FAKE_AGENT=f"{OPEN_REVIEW} && echo ours >file && git add file && git commit -qm ours")
        review = self.review_of(issue)
        result = self.run_lib("run-chore.sh", "tidy")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.ran_in(), self.pooled(1))
        (self.main / "file").write_text("theirs\n")
        git("add", "file", cwd=self.main)
        git("commit", "-q", "-m", "theirs", cwd=self.main)
        resolve = "echo both >file && git add file && git commit -q --no-edit"
        result = self.run_lib("fix.sh", str(review), FAKE_AGENT=resolve)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.ran_in(), self.pooled(1))
        self.assertEqual(self.branch_in(self.pooled(1)), f"agent/issue-{issue}")
        self.assertEqual(self.copied(), 1)
        self.assertEqual(sorted(path.name for path in self.root.glob("desk-*")), ["desk-agent-1"])

    def test_a_work_pr_run_starts_the_agent_after_the_setup_fails_in_the_one_checkout(self):
        self.configure(mode="branch")
        result = self.run_lib("run-chore.sh", "tidy", FAKE_AGENT=OPEN_REVIEW)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        [review] = [one["number"] for one in self.store.items(REPO, "review")]
        self.work(self.issue(), FAKE_AGENT=OPEN_REVIEW)
        self.break_setup(mode="branch")
        result = self.run_lib("work-pr.sh", str(review), REQUEST="Rename it")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assert_started_after_the_failed_setup(self.pooled(1))

    def test_ten_chores_run_in_the_one_checkout_and_copy_the_seeds_once(self):
        self.configure(slots={"chore": 3}, mode="branch")
        for _ in range(10):
            result = self.run_lib("run-chore.sh", "tidy")
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual(self.ran_in(), self.pooled(1))
        self.assertEqual(self.copied(), 1)
        self.assertEqual(sorted(path.name for path in self.root.glob("desk-*")), ["desk-agent-1"])

    def test_a_run_makes_no_worktree_of_its_own_while_the_one_checkout_has_uncommitted_changes(self):
        self.configure(mode="branch")
        first, second = self.issue(), self.issue()
        self.work(first, FAKE_AGENT=f"{OPEN_REVIEW} && echo changed >>.gitignore")
        result = self.run_lib("work-issue.sh", str(second), FAKE_AGENT=OPEN_REVIEW)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn(f"Passed over {self.pooled(1)}: it has uncommitted changes.", result.stdout)
        self.assertFalse(self.worktree(f"issue-{second}").exists())
        self.assertEqual(self.copied(), 1)
        self.assertEqual(sorted(path.name for path in self.root.glob("desk-*")), ["desk-agent-1"])
        self.assertIn(f"The agent didn't start: the project is in Branch mode and `{self.pooled(1)}` isn't free: it "
                      "has uncommitted changes, so the run doesn't make a worktree of its own", self.notes(second)[-1][1])
        # Once someone removes the change, the next run reuses the one checkout.
        git("checkout", "-q", "--", ".gitignore", cwd=self.pooled(1))
        self.store.set_state(REPO, second, "in-progress")
        self.work(second, FAKE_AGENT=OPEN_REVIEW)
        self.assertEqual(self.ran_in(), self.pooled(1))
        self.assertEqual(self.branch_in(self.pooled(1)), f"agent/issue-{second}")
        self.assertEqual(self.copied(), 1)

    def test_a_run_stops_and_keeps_the_one_checkout_when_git_cant_read_its_changes(self):
        self.configure(mode="branch")
        second = self.issue()
        self.work(self.issue(), FAKE_AGENT=OPEN_REVIEW)
        self.edit_and_damage(self.pooled(1))
        result = self.run_lib("work-issue.sh", str(second), FAKE_AGENT=OPEN_REVIEW)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn(f"`{self.pooled(1)}` isn't free: git can't read its changes, so the run doesn't make a worktree "
                      "of its own", self.notes(second)[-1][1])
        self.assert_edit_kept(self.pooled(1))

    def test_a_run_makes_no_worktree_of_its_own_while_a_session_or_another_run_holds_the_one_checkout(self):
        self.configure(mode="branch")
        session = subprocess.Popen(["sleep", "60"])
        self.addCleanup(session.wait)
        self.addCleanup(session.kill)
        started = self.run_lib("start.sh", str(self.issue(status="open")), AGENT_DESK_RUN="", AGENT_DESK_UNIT="",
                               CLAUDE_PID=str(session.pid))
        self.assertEqual(started.returncode, 0, started.stderr)
        waiting = self.issue()
        result = self.run_lib("work-issue.sh", str(waiting), FAKE_AGENT=OPEN_REVIEW)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn(f"the project is in Branch mode and an interactive session holds `{self.pooled(1)}`",
                      self.notes(waiting)[-1][1])
        session.kill()
        session.wait()
        # Another run holds the checkout's lock, so a chore that starts beside it doesn't make a worktree either.
        lock = self.main / ".git" / "agent-desk-pool" / "1.lock"
        working = subprocess.Popen([sys.executable, "-c", "import fcntl, sys, time; held = open(sys.argv[1], 'a'); "
                                    "fcntl.flock(held, fcntl.LOCK_EX); print('held', flush=True); time.sleep(60)",
                                    str(lock)], stdout=subprocess.PIPE, text=True)
        self.addCleanup(working.wait)
        self.addCleanup(working.kill)
        self.addCleanup(working.stdout.close)
        self.assertEqual(working.stdout.readline(), "held\n")
        result = self.run_lib("run-chore.sh", "tidy")
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn(f"the project is in Branch mode and another run holds `{self.pooled(1)}`", result.stderr)
        self.assertIn(f"Passed over {self.pooled(1)}: another run holds it.", result.stdout)
        self.assertEqual(sorted(path.name for path in self.root.glob("desk-*")), ["desk-agent-1"])
        working.kill()
        working.wait()
        self.store.set_state(REPO, waiting, "in-progress")
        self.work(waiting, FAKE_AGENT=OPEN_REVIEW)
        self.assertEqual(self.ran_in(), self.pooled(1))
        self.assertEqual(self.copied(), 1)

    def test_a_switch_leaves_a_working_run_its_worktree_and_the_sweep_removes_it_once_free(self):
        first, second = self.issue(), self.issue()
        self.work(first, FAKE_AGENT=OPEN_REVIEW)
        # Someone plays the first review's build, so the second run takes the next pooled worktree.
        game = subprocess.Popen(["sleep", "60"], cwd=self.pooled(1))
        self.work(second, FAKE_AGENT=OPEN_REVIEW)
        game.kill()
        game.wait()
        self.assertEqual(self.branch_in(self.pooled(2)), f"agent/issue-{second}")
        for issue in (first, second):
            self.store.set_state(REPO, issue, "open")
        # A run works in the second worktree while the project moves to Branch mode.
        lock = self.main / ".git" / "agent-desk-pool" / "2.lock"
        working = subprocess.Popen([sys.executable, "-c", "import fcntl, sys, time; held = open(sys.argv[1], 'a'); "
                                    "fcntl.flock(held, fcntl.LOCK_EX); print('held', flush=True); time.sleep(60)",
                                    str(lock)], stdout=subprocess.PIPE, text=True)
        self.addCleanup(working.wait)
        self.addCleanup(working.kill)
        self.addCleanup(working.stdout.close)
        self.assertEqual(working.stdout.readline(), "held\n")
        self.override("branch")
        swept = self.run_lib("sweep.sh")
        self.assertEqual(swept.returncode, 0, swept.stderr)
        self.assertIn(f"Kept {self.pooled(2)}: a run holds it.", swept.stdout)
        self.assertEqual(self.branch_in(self.pooled(2)), f"agent/issue-{second}")
        working.kill()
        working.wait()
        swept = self.run_lib("sweep.sh")
        self.assertEqual(swept.returncode, 0, swept.stderr)
        self.assertIn(f"Removed {self.pooled(2)}: the pool holds 1 worktrees at most.", swept.stdout)
        self.assertFalse(self.pooled(2).exists())
        self.assertTrue(self.pooled(1).is_dir())
        # The open review keeps its branch, and its next run checks it out in the one checkout.
        self.work(second, REPLY_PR=str(self.review_of(second)))
        self.assertEqual(self.ran_in(), self.pooled(1))
        # Back in Worktrees mode, the pool grows again as runs need it.
        self.override("worktrees")
        game = subprocess.Popen(["sleep", "60"], cwd=self.pooled(1))
        self.addCleanup(game.wait)
        self.addCleanup(game.kill)
        self.work(self.issue(), FAKE_AGENT=OPEN_REVIEW)
        self.assertEqual(self.ran_in(), self.pooled(2))


if __name__ == "__main__":
    unittest.main()
