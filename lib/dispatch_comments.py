"""Handle agent comments and review cleanups. See The dispatcher in `docs/reference.md`."""

import contextlib
import os
import re

import store
from dispatch_wake import NOTE_MARK
from run_units import CARRIED_ENV, PRIORITY, SLICE, checkout_of

# The workflow states an issue labelled `idea` leaves Ideas for, as AGENT_STATES in inbox/hooks/board.ts names them.
AGENT_STATES = ("queued", "in-progress", "waiting")
WRONG_BRANCH_NOTE = ("Send to agent works only on reviews from `agent/<slug>` branches, and this one is from "
                     "`{branch}`.")
ISSUE_BRANCH = re.compile(r"agent/issue-(\d+)")
AGENT_BRANCH = re.compile(r"agent/[a-z0-9][a-z0-9-]*")
CLEAN_MINUTES = 15


def is_idea(item):
    """Apply the Ideas column's `isIdea` rule from `inbox/hooks/board.ts` to open issues."""
    return (item["kind"] == "issue" and item["status"] not in (*AGENT_STATES, "closed")
            and any(label["name"] == "idea" for label in item["labels"]))


def clean_unit(project, branch, event):
    """The unit that cleans up after a branch's review, named with the event that asked, so a review closed again
    later gets a unit of its own."""
    clean = lambda text: re.sub(r"[^A-Za-z0-9_.-]+", "-", text)
    return f"agent-desk-clean-{clean(project)}-{clean(branch.removeprefix('agent/'))}-{event}.service"



class CommentsMixin:
    """The methods of `Dispatcher` that answer comments sent to the agent and start the cleanups of ended reviews."""

    def answer_comments(self):
        """
        Answer comments sent to the agent in event order. With no recorded answer, start at the newest event to
        skip old and imported comments.
        """
        if self.desk.schema_newer():
            return
        if self.answered_to is None:
            with self.desk.write():
                self.answered_to = self.desk.last_answer()
                if self.answered_to is None:
                    self.answered_to = self.desk.last_event()
                    self.desk.comment_answered(None, None, self.answered_to, "start")
        for event in self.desk.agent_comments(self.answered_to):
            self.ask_agent(event)
            self.answered_to = event["id"]

    def ask_agent(self, event):
        """
        Handle a `comment-added` event and return the requested run ID, or None. Record the answer in the same
        transaction as the request so a restart processes each comment once.
        """
        comment = event["payload"]["comment"]

        def answered(answer, run=None):
            self.desk.comment_answered(event["project"], event["number"], event["id"], answer, comment, run)
            return run

        with self.desk.write():
            row = self.desk.comment_of(comment)
            if row is None:
                return answered("none")
            project, number = row["project"], row["number"]
            if row["author"] == "agent":
                self.say(f"Ignored comment {comment} on #{number} in {project}: an agent sent it to the agent.")
                return answered("ignored")
            try:
                item = self.desk.item(project, number)
            except store.StoreError:
                return answered("none")
            labels = {label["name"] for label in item["labels"]}
            if is_idea(item):
                # A discussion runs under its own limit, whatever the issue's benchmark label says.
                target, env, labels = f"idea-{number}", {}, set()
            elif item["kind"] == "issue":
                target, env = str(number), {"EVENT": "issue_comment"}
            elif found := ISSUE_BRANCH.fullmatch(item["headRefName"]):
                target, env = found[1], {"EVENT": "issue_comment", "REPLY_PR": str(number)}
                with contextlib.suppress(store.StoreError):
                    labels |= {label["name"] for label in self.desk.item(project, int(found[1]), "issue")["labels"]}
            elif AGENT_BRANCH.fullmatch(item["headRefName"]):
                target, env = f"pr-{number}", {"REQUEST": row["body"]}
            else:
                self.desk.comment(project, number, WRONG_BRANCH_NOTE.format(branch=item["headRefName"]) + NOTE_MARK)
                self.say(f"Comment {comment} on #{number} in {project} asks for no run: its branch isn't an agent's.")
                return answered("note")
            run = self.desk.request_run(project, "agent", target, "benchmark" in labels, env)
            self.say(f"Comment {comment} on #{number} in {project} asked for run {run}.")
            return answered("run", run)

    def catch_up(self):
        """Starts the cleanups of the reviews that ended since `cleaned_to`: those that ended while the dispatcher was
        down, and those whose cleanup failed to start."""
        if self.desk.schema_newer():
            return
        newest, failed = self.cleaned_to, None
        for event in self.desk.review_ends(self.cleaned_to):
            newest = event["id"]
            if not self.clean(event) and failed is None:
                failed = event["id"] - 1
        self.cleaned_to = newest if failed is None else failed
        self.ended = {done for done in self.ended if done > self.cleaned_to}

    def clean(self, event):
        """
        Start cleanup for an agent review's merge or close event. Use a separate unit so cleanup survives a
        dispatcher restart if it fast-forwards agent-desk's main checkout. Return False when startup fails and the
        event needs a retry.
        """
        if event["id"] <= self.cleaned_to or event["id"] in self.ended:
            return True
        payload = event["payload"]
        project = event["project"]
        if event["type"] == "review-merged":
            merged = "true"
        elif payload.get("state") == "closed" and not (payload.get("reason") == "merged"
                                                        and self.desk.review_merged(project, event["number"])):
            merged = "false"
        else:
            return True
        self.ended.add(event["id"])
        branch = self.desk.review_branch(project, event["number"])
        if not branch or not branch.startswith("agent/"):
            return True
        checkout = checkout_of(self.desk, project)
        if not checkout:
            self.say(f"Review #{event['number']} of {branch} closed in {project}, which has no checkout here, so "
                     "nothing cleaned up after it.")
            return True
        unit = clean_unit(project, branch, event["id"])
        env = {name: os.environ[name] for name in CARRIED_ENV if os.environ.get(name)}
        env["GH_REPO"] = project
        args = ["systemd-run", "--user", "--unit", unit, "--slice", SLICE, "--collect", "--quiet", "--description",
                f"agent-desk cleanup of {branch} in {project}", "--working-directory", str(checkout),
                "-p", f"RuntimeMaxSec={CLEAN_MINUTES}min"]
        for setting in PRIORITY:
            args += ["-p", setting]
        for name, value in env.items():
            args += ["--setenv", f"{name}={value}"]
        args += ["--", str(self.desk_lib.parent / "bin" / "agent-desk"), "clean", branch, merged]
        done = self.systemd(args)
        if done.returncode != 0:
            self.ended.discard(event["id"])
            self.say(f"The cleanup of {branch} failed to start: {(done.stderr or done.stdout).strip()}")
            return False
        self.desk.cleanup_started(project, event["number"], event["id"], unit)
        self.say(f"Started the cleanup of {branch} in {unit}: review #{event['number']} "
                 f"{'merged' if merged == 'true' else 'closed'}.")
        return True
