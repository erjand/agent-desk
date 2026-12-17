"""Tests for lib/sweep.sh, which removes the agent worktrees and local agent/* branches no run, review, or person still
needs. Each runs the script against a temporary store and a real origin and main checkout."""

import json
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_work_scripts import REPO, Desk, fail_store_read, git  # noqa: E402


class SweepCase(Desk):
    def setUp(self):
        super().setUp()
        # The dispatcher starts the sweep in a unit of its own, outside any run.
        self.env.update({"AGENT_DESK_RUN": "", "AGENT_DESK_UNIT": ""})

    def sweep(self):
        result = self.run_lib("sweep.sh")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result.stdout

    def branch(self, slug, push=True):
        """A worktree on agent/<slug> from main with one commit, pushed to origin unless push is False."""
        dest = self.worktree(slug)
        git("worktree", "add", "-q", "-b", f"agent/{slug}", str(dest), "main", cwd=self.main)
        git("commit", "-q", "--allow-empty", "-m", f"work on {slug}", cwd=dest)
        if push:
            git("push", "-q", "-u", "origin", f"agent/{slug}", cwd=dest)
        return dest

    def has_local(self, branch):
        return bool(git("branch", "--list", branch, cwd=self.main))


class WorktreeTest(SweepCase):
    def test_a_finished_issues_worktree_and_branch_go(self):
        issue = self.issue(status="closed")
        dest = self.branch(f"issue-{issue}")

        out = self.sweep()
        self.assertIn(f"Removed {dest}.", out)
        self.assertIn(f"Deleted local agent/issue-{issue}.", out)
        self.assertFalse(dest.exists())
        self.assertFalse(self.has_local(f"agent/issue-{issue}"))

    def test_an_open_issue_whose_review_closed_loses_its_worktree(self):
        issue = self.issue(status="open")
        dest = self.branch(f"issue-{issue}")
        review = self.store.create(REPO, "review", "Change", branch=f"agent/issue-{issue}", draft=True)
        self.store.set_state(REPO, review, "closed", "closed")

        self.assertIn(f"Removed {dest}.", self.sweep())
        self.assertFalse(dest.exists())

    def test_a_worktree_whose_run_is_queued_stays(self):
        issue = self.issue(status="queued")
        dest = self.branch(f"issue-{issue}")
        self.store.request_run(REPO, "agent", str(issue))

        out = self.sweep()
        self.assertIn(f"Kept {dest}: a run of #{issue} is running or queued.", out)
        self.assertTrue(dest.is_dir())
        self.assertTrue(self.has_local(f"agent/issue-{issue}"))

    def test_a_worktree_of_an_issue_in_progress_waiting_or_on_hold_stays(self):
        kept = {status: self.issue(status=status) for status in ("in-progress", "waiting", "on-hold")}
        dests = {status: self.branch(f"issue-{issue}") for status, issue in kept.items()}

        out = self.sweep()
        for status, issue in kept.items():
            self.assertIn(f"Kept {dests[status]}: #{issue} is {status}.", out)
            self.assertTrue(dests[status].is_dir())

    def test_a_worktree_and_branch_of_an_issue_whose_state_cannot_be_read_stay(self):
        issue = self.issue(status="on-hold")
        dest = self.branch(f"issue-{issue}")
        fail_store_read(self.root / "fakes", f"issue view {issue}")

        out = self.sweep()
        self.assertIn(f"Kept {dest}: agent-desk couldn't read the state of #{issue}.", out)
        self.assertTrue(dest.is_dir())
        self.assertTrue(self.has_local(f"agent/issue-{issue}"))

    def test_a_worktree_of_an_issue_the_store_lacks_goes(self):
        dest = self.branch("issue-40")

        self.assertIn(f"Removed {dest}.", self.sweep())
        self.assertFalse(dest.exists())

    def test_a_worktree_with_an_open_review_stays(self):
        issue = self.issue(status="open")
        dest = self.branch(f"issue-{issue}")
        review = self.store.create(REPO, "review", "Change", branch=f"agent/issue-{issue}", draft=True)

        self.assertIn(f"Kept {dest}: its review #{review} is open.", self.sweep())
        self.assertTrue(dest.is_dir())

    def test_a_worktree_with_a_process_in_it_stays_for_a_later_sweep(self):
        issue = self.issue(status="open")
        dest = self.branch(f"issue-{issue}")
        worker = subprocess.Popen(["sleep", "30"], cwd=dest)
        self.addCleanup(worker.wait)
        self.addCleanup(worker.kill)

        out = self.sweep()
        self.assertIn(f"Kept {dest}: a process is working in it: {worker.pid} sleep 30", out)
        self.assertTrue(dest.is_dir())
        self.assertTrue(self.has_local(f"agent/issue-{issue}"))

        worker.kill()
        worker.wait()
        self.assertIn(f"Removed {dest}.", self.sweep())
        self.assertFalse(dest.exists())

    def test_a_chore_worktree_goes_once_no_run_of_its_chore_waits(self):
        dest = self.branch("chore-audit-20261111-1200")
        run = self.store.request_run(REPO, "chore", "audit")

        self.assertIn(f"Kept {dest}: a run of the audit chore is running or queued.", self.sweep())
        self.store.run_ended(run, "cancelled")
        self.assertIn(f"Removed {dest}.", self.sweep())
        self.assertFalse(dest.exists())

    def test_a_worktree_with_unpushed_commits_goes_and_its_branch_stays(self):
        issue = self.issue(status="closed")
        dest = self.branch(f"issue-{issue}", push=False)

        out = self.sweep()
        self.assertIn(f"Removed {dest}.", out)
        self.assertIn(f"Kept local agent/issue-{issue}: it has commits that aren't on origin or main.", out)
        self.assertFalse(dest.exists())
        self.assertTrue(self.has_local(f"agent/issue-{issue}"))


class HandMadeTest(SweepCase):
    """Worktrees made with `agent-desk worktree <slug>` or `git worktree add`, outside any run."""

    def reviewed(self, slug, state="merged", push=True):
        dest = self.branch(slug, push=push)
        review = self.store.create(REPO, "review", "Change", branch=f"agent/{slug}", draft=True)
        if state == "merged":
            self.store.merge(REPO, review, git("rev-parse", "HEAD", cwd=dest))
        elif state == "closed":
            self.store.set_state(REPO, review, "closed", "closed")
        return dest, review

    def test_one_whose_review_merged_goes_after_its_teardown(self):
        torn = self.root / "torn"
        (self.main / ".agent-desk.json").write_text(json.dumps({"worktree": {"teardown": f"pwd >{torn}"}}))
        dest, _ = self.reviewed("audit-disk-use")

        out = self.sweep()
        self.assertIn(f"Tearing down {dest}", out)
        self.assertEqual(torn.read_text().strip(), str(dest))
        self.assertIn(f"Removed {dest}.", out)
        self.assertIn("Deleted local agent/audit-disk-use.", out)
        self.assertFalse(dest.exists())
        self.assertFalse(self.has_local("agent/audit-disk-use"))

    def test_one_under_any_name_beside_the_main_checkout_goes_once_its_review_closed(self):
        dest = self.main.parent / "scratch"
        git("worktree", "add", "-q", "-b", "agent/sound-try", str(dest), "main", cwd=self.main)
        review = self.store.create(REPO, "review", "Change", branch="agent/sound-try", draft=True)
        self.store.set_state(REPO, review, "closed", "closed")

        self.assertIn(f"Removed {dest}.", self.sweep())
        self.assertFalse(dest.exists())

    def test_one_with_uncommitted_changes_stays(self):
        dest, _ = self.reviewed("audit-disk-use")
        (dest / "notes.txt").write_text("draft\n")

        self.assertIn(f"Kept {dest}: it has uncommitted changes.", self.sweep())
        self.assertTrue(dest.is_dir())
        self.assertTrue(self.has_local("agent/audit-disk-use"))

    def test_one_with_unpushed_commits_stays(self):
        dest, _ = self.reviewed("audit-disk-use", push=False)

        self.assertIn(f"Kept {dest}: it was made by hand, and it has commits that aren't on origin or main.",
                      self.sweep())
        self.assertTrue(dest.is_dir())
        self.assertTrue(self.has_local("agent/audit-disk-use"))

    def test_one_whose_review_is_open_stays(self):
        dest, review = self.reviewed("audit-disk-use", state="open")

        self.assertIn(f"Kept {dest}: its review #{review} is open.", self.sweep())
        self.assertTrue(dest.is_dir())

    def test_one_whose_branch_has_another_review_open_stays(self):
        dest, _ = self.reviewed("audit-disk-use")
        again = self.store.create(REPO, "review", "Again", branch="agent/audit-disk-use", draft=True)

        self.assertIn(f"Kept {dest}: its review #{again} is open.", self.sweep())
        self.assertTrue(dest.is_dir())

    def test_one_without_a_review_stays(self):
        dest = self.branch("sound-try")

        self.assertIn(f"Kept {dest}: it was made by hand, and agent/sound-try has never had a review.", self.sweep())
        self.assertTrue(dest.is_dir())
        self.assertTrue(self.has_local("agent/sound-try"))

    def test_one_on_a_branch_outside_agent_stays(self):
        dest = self.main.parent / "desk-scratch"
        git("worktree", "add", "-q", "-b", "scratch", str(dest), "main", cwd=self.main)
        self.store.create(REPO, "review", "Change", branch="scratch", draft=True)

        self.assertIn(f"Kept {dest}: it isn't on an agent/* branch.", self.sweep())
        self.assertTrue(dest.is_dir())

    def test_one_away_from_the_main_checkout_stays(self):
        dest = self.root / "elsewhere" / "desk-audit-disk-use"
        git("worktree", "add", "-q", "-b", "agent/audit-disk-use", str(dest), "main", cwd=self.main)
        review = self.store.create(REPO, "review", "Change", branch="agent/audit-disk-use", draft=True)
        self.store.set_state(REPO, review, "closed", "closed")

        self.assertIn(f"Kept {dest}: it isn't beside the main checkout.", self.sweep())
        self.assertTrue(dest.is_dir())

    def test_one_whose_reviews_fix_run_is_queued_stays(self):
        dest, review = self.reviewed("audit-disk-use", state="closed")
        self.store.request_run(REPO, "fix", str(review))

        self.assertIn(f"Kept {dest}: a run on its review #{review} is running or queued.", self.sweep())
        self.assertTrue(dest.is_dir())


class BranchTest(SweepCase):
    def without_worktree(self, slug, push=True):
        dest = self.branch(slug, push=push)
        git("worktree", "remove", str(dest), cwd=self.main)

    def test_a_branch_whose_worktree_went_by_hand_goes_once_origin_holds_it(self):
        self.without_worktree("sound-try")

        self.assertIn("Deleted local agent/sound-try.", self.sweep())
        self.assertFalse(self.has_local("agent/sound-try"))

    def test_a_branch_main_holds_goes(self):
        self.without_worktree("visibility-sweep", push=False)
        git("merge", "-q", "--ff-only", "agent/visibility-sweep", cwd=self.main)

        self.assertIn("Deleted local agent/visibility-sweep.", self.sweep())
        self.assertFalse(self.has_local("agent/visibility-sweep"))

    def test_a_branch_with_unpushed_commits_stays(self):
        self.without_worktree("night-hike", push=False)

        self.assertIn("Kept local agent/night-hike: it has commits that aren't on origin or main.", self.sweep())
        self.assertTrue(self.has_local("agent/night-hike"))

    def test_a_branch_with_an_open_review_stays(self):
        self.without_worktree("serial-groups")
        review = self.store.create(REPO, "review", "Change", branch="agent/serial-groups", draft=True)

        self.assertIn(f"Kept local agent/serial-groups: its review #{review} is open.", self.sweep())
        self.assertTrue(self.has_local("agent/serial-groups"))

    def test_the_branch_of_an_issue_in_progress_stays(self):
        issue = self.issue(status="in-progress")
        self.without_worktree(f"issue-{issue}")

        self.assertIn(f"Kept local agent/issue-{issue}: #{issue} is in-progress.", self.sweep())
        self.assertTrue(self.has_local(f"agent/issue-{issue}"))

    def test_each_worktree_and_branch_gets_one_line(self):
        issue = self.issue(status="closed")
        self.branch(f"issue-{issue}", push=False)

        out = self.sweep()
        self.assertEqual(out.count(f"desk-issue-{issue}"), 1, out)
        self.assertEqual(out.count(f"agent/issue-{issue}"), 1, out)



class CheckSlotTest(SweepCase):
    def test_a_check_slot_above_the_projects_check_count_goes(self):
        config = json.loads((self.main / ".agent-desk.json").read_text())
        (self.main / ".agent-desk.json").write_text(json.dumps({**config, "slots": {"check": 1}}))
        work = Path(self.env["XDG_CACHE_HOME"]) / "agent-desk" / "checks"
        work.mkdir(parents=True)
        name = REPO.replace("/", "__")
        for slot in (1, 2):
            git("worktree", "add", "-q", "--detach", str(work / f"{name}-slot-{slot}"), "main", cwd=self.main)
            (work / f"{name}-slot-{slot}.lock").touch()

        self.assertIn(f"Removed check slot 2 of {REPO}, above the check count of 1.", self.sweep())
        self.assertEqual(sorted(path.name for path in work.iterdir()), [f"{name}-slot-1", f"{name}-slot-1.lock"])
        self.assertNotIn("slot-2", git("worktree", "list", cwd=self.main))


if __name__ == "__main__":
    unittest.main()
