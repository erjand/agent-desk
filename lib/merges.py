"""Merges the reviews queued with Merge in order, each tested against the main it lands on, in local git:

    python3 merges.py status <main checkout> [--json]   shows the queue, the reviews that left it, how far main is
                                                       ahead of origin, and the push queue, and changes nothing
    python3 merges.py add <main checkout> <n>...        queues reviews to merge, for the next tick, and refuses
                                                       inside an agent run
    python3 merges.py remove <main checkout> <n>...     takes reviews out of the queue
    python3 merges.py move <main checkout> <n> --before|--after <m>
                                                       moves review n right before or after review m in the queue,
                                                       and refuses inside an agent run
    python3 merges.py tick <main checkout> [--json]     moves the queue on, has lib/pushes.py push what it merged,
                                                       then shows the queue
    python3 merges.py sync <main checkout>              runs the config's sync.run in the main checkout again, in
                                                       the foreground
    python3 merges.py resume <main checkout>            ends the hold of a failed sync without running it again
    python3 merges.py cause <main checkout> <n>         prints `conflict` when the queue holds review n for checks
                                                       that fail since a fix resolved its conflicts with main, `main`
                                                       when they fail since the queue merged main in, and else nothing,
                                                       for lib/fix.sh

The queue reads each review's branch, draft flag, and checks from the local store, and each branch's head from git in
the main checkout. It merges, tests, and lands reviews with no GitHub call. A review's check, which lib/checks.py runs,
tests its head merged with main as main stood when the check started, so two reviews that each pass alone can break
main together.

lib/merge_rules.py decides each step, and the tick carries it out. For a batch, the tick merges up to BATCH of the
oldest queued reviews in queue order onto a merge-queue/ branch cut from main, with `git merge-tree`, which writes no
worktree, queues a check of the branch's head, and waits. Once the check passes, it fast-forwards main to the branch,
which merges the reviews exactly as tested. A failed batch halves the next one, so a review that breaks main ends up
tested alone. When a review taken alone lacks main's newest commit, the tick merges main into the branch, inside the
branch's worktree when it has one, and with `git merge-tree` when it has none, and queues a check of the new head. A
worktree that can't take the merge, as with uncommitted changes or an untracked file where main adds one, keeps its
review waiting with a note that names the cause, and the tick goes on to the reviews behind it. Once a check of a head
that holds main passes, the tick fast-forwards main to a merge commit of the review, whose files match the tested head.
A review that leaves the queue says why in a comment on the review, naming the first failing tests and the check as
lib/failures.py reads them from its log, and Needs You shows why for a day, or until its branch moves.

Each fast-forward holds the main checkout's lock, .git/agent-desk-main.lock, which a release also takes. When a worktree
has the base branch checked out, as the main checkout has main, the tick moves it with `git merge --ff-only`, and never
while it holds uncommitted changes to a tracked file the merge changes: the queue stops there, and the board says why,
until the changes are committed or undone. Once main moves, the tick records each review merged with its merge commit.
Before it decides anything for a review, the tick checks whether the review's base already holds its head, as after a
tick that moved main and died before saving the queue, or a store that couldn't record the merge, and records the review
merged with the commit already there, so no review merges twice. After the tick lets go of the queue, lib/landing.py
brings what runs from the main checkout up to date and starts the config's `sync.run`, and the tick has lib/pushes.py
push main to origin. In a project with a sync, the tick ends after the first landing, and it takes the sync's lock
before main moves. While the sync runs, and after one that failed, a tick lands nothing and starts no check, as
lib/landing.py's sync_hold says.

The queue lives in ~/.local/state/agent-desk/merges/<owner>__<repo>.json, with the head of each review it asked a check
of, when each review joined and when its turn to merge began, and the commit it last moved each base to. While it holds
reviews, what it prints starts with lib/check_slots.py's lines: main's last move, what holds each check slot, and the
checks that wait for one. A tick that finds another tick under way changes nothing and shows the queue as that one left
it. Each review lands on its own base, main for most, and "main" above means that base: a review that targets another
branch, as an issue labelled base:<branch> asks, compares with, takes in, and merges into that branch.
"""

import fcntl
import json
import os
import sqlite3
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import check_slots  # noqa: E402
import checks  # noqa: E402
import failures  # noqa: E402
import fixes  # noqa: E402
import landing  # noqa: E402
import merge_rules  # noqa: E402
import pushes  # noqa: E402
import store  # noqa: E402
from config import read as read_config  # noqa: E402

STATE = store.STATE / "merges"
# How long Needs You shows why a review left the queue.
KEEP_DROPPED = 86400
# Ends every note agent-desk writes on a review, as lib/common.sh's desk_mark does.
DESK_MARK = "\n\n<sub>Posted by agent-desk</sub>"
# The most reviews one batch tests together.
BATCH = 4
# Where batches are tested; nothing else writes there, and each batch's branch is deleted when it ends.
BATCH_PREFIX = "merge-queue/"


class GitError(Exception):
    """A git command that failed where the queue can't go on, which leaves the queue as it stands for the next tick."""


def state_path(repo):
    return STATE / f"{store.project_key(repo)}.json"


def load(path, now):
    """
    The queue, oldest first, the reviews that left it in the last KEEP_DROPPED seconds, the batch under test if any,
    how many reviews the next batch may take, and by base, the commit the queue last moved it to, when, and the
    reviews that brought it.
    """
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        state = {}
    queue = [item for item in state.get("queue", []) if isinstance(item, dict) and isinstance(item.get("pr"), int)]
    dropped = [one for one in state.get("dropped", []) if isinstance(one, dict) and isinstance(one.get("pr"), int)
               and now - int(one.get("at", 0)) <= KEEP_DROPPED]
    loaded = {"queue": queue, "dropped": dropped}
    if isinstance(state.get("limit"), int):
        loaded["limit"] = state["limit"]
    if isinstance(state.get("batch"), dict):
        loaded["batch"] = state["batch"]
    if isinstance(state.get("moved"), dict):
        loaded["moved"] = state["moved"]
    return loaded


def save(path, state):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".new")
    temporary.write_text(json.dumps(state, indent=1) + "\n", encoding="utf-8")
    temporary.replace(path)


# Git in the main checkout.

def git(where, *args, check=True):
    """Runs git in `where`, raising GitError with the first line git printed when it fails and `check` is set."""
    done = subprocess.run(["git", "-C", str(where), *args], capture_output=True, text=True, stdin=subprocess.DEVNULL)
    if check and done.returncode != 0:
        said = next((line for line in (done.stderr + done.stdout).splitlines() if line.strip()), "no output")
        raise GitError(f"git {args[0]} failed: {said}")
    return done


def rev(where, ref):
    """The commit `ref` names, or None when there is none."""
    done = git(where, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}", check=False)
    return done.stdout.strip() if done.returncode == 0 else None


def holds(checkout, head, commit):
    """Whether `head` holds `commit`."""
    return git(checkout, "merge-base", "--is-ancestor", commit, head, check=False).returncode == 0


def names(where, *args):
    """The file names a `git diff --name-only` with `args` prints."""
    return {name for name in git(where, "diff", "--name-only", "-z", *args).stdout.split("\0") if name}


def listing(files):
    """Up to three file names, and how many more there are."""
    files = sorted(files)
    return ", ".join(files[:3]) + (f" and {len(files) - 3} more" if len(files) > 3 else "")


def landed_as(checkout, base_sha, head):
    """
    The commit that brought `head` into a base that holds it at `base_sha`: the oldest of the base's commits with `head`
    as a parent, as each merge commit the queue makes has, or the head itself when the base took it as it was.
    """
    listed = git(checkout, "rev-list", "--topo-order", "--reverse", "--parents", base_sha, f"^{head}")
    for line in listed.stdout.splitlines():
        commit, *parents = line.split()
        if head in parents:
            return commit
    return head


def worktree_of(checkout, branch):
    """The folder of the worktree that has `branch` checked out, or None when none has or its folder is gone."""
    folder = None
    for line in git(checkout, "worktree", "list", "--porcelain").stdout.splitlines():
        if line.startswith("worktree "):
            folder = Path(line.removeprefix("worktree "))
        elif line == f"branch refs/heads/{branch}" and folder is not None and folder.is_dir():
            return folder
    return None


def merge_commit(checkout, base_sha, head, message):
    """
    A merge commit of `head` onto `base_sha`, made with `git merge-tree`, which writes no worktree, or None when they
    conflict. A head that holds `base_sha` gives a commit with the head's own files.
    """
    done = git(checkout, "merge-tree", "--write-tree", "--no-messages", base_sha, head, check=False)
    if done.returncode == 1:
        return None
    if done.returncode != 0:
        raise GitError(f"git merge-tree failed: {done.stderr.strip() or 'no output'}")
    tree = done.stdout.split()[0]
    return git(checkout, "commit-tree", tree, "-p", base_sha, "-p", head, "-m", message).stdout.strip()


def review_message(number, pr):
    return f"Merge review #{number} from {pr['headRefName']}\n\n{pr['title']}"


def take_main(checkout, branch, head, base, base_sha):
    """
    Merges `base` at `base_sha` into `branch` at `head`, in the branch's worktree when it has one, and returns
    (new head, None), or (None, why) when it couldn't: merge_rules.CONFLICTS, or why the branch's worktree can't take
    the merge, such as uncommitted changes or an untracked file where main adds one.
    """
    message = f"Merge {base} into {branch}"
    folder = worktree_of(checkout, branch)
    if folder is None:
        made = merge_commit(checkout, head, base_sha, message)
        if made is None:
            return None, merge_rules.CONFLICTS
        git(checkout, "update-ref", "-m", f"agent-desk merge queue: {message}", f"refs/heads/{branch}", made, head)
        return made, None
    if git(folder, "status", "--porcelain", "--untracked-files=no").stdout.strip():
        return None, f"its worktree {folder} has uncommitted changes"
    # The files main added since the branch left it, which git won't write over an untracked file.
    untracked = set(git(folder, "ls-files", "--others", "--exclude-standard", "-z").stdout.split("\0")) - {""}
    clash = untracked & names(checkout, "--no-renames", "--diff-filter=A", f"{head}...{base_sha}")
    if clash:
        return None, f"its worktree {folder} has untracked {listing(clash)}, which merging {base} would overwrite"
    done = git(folder, "merge", "--no-edit", "--no-verify", "-m", message, base_sha, check=False)
    if done.returncode != 0:
        conflicted = names(folder, "--diff-filter=U")
        git(folder, "merge", "--abort", check=False)
        if checks.merges_with(checkout, head, base_sha) == "CONFLICTING":
            return None, merge_rules.CONFLICTS
        if conflicted:
            said = f"{base} conflicts in {listing(conflicted)}"
        else:
            said = next((line for line in (done.stderr + done.stdout).splitlines() if line.strip()), "no output")
        return None, f"git couldn't merge {base} in its worktree {folder}: {said}"
    return rev(folder, "HEAD"), None


def lock_path(checkout):
    """The main checkout's lock, which lib/pushes.py also holds while it publishes a release."""
    return Path(checkout) / ".git" / "agent-desk-main.lock"


@contextmanager
def main_lock(checkout):
    with open(lock_path(checkout), "w", encoding="utf-8") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def land(checkout, base, old, new):
    """
    Fast-forwards `base` from `old` to `new` under the main checkout's lock, moving the worktree that has it checked
    out. Returns None once it moved, or (kind, why, stop) when it didn't: "stopped" for a worktree with uncommitted
    changes to a file the merge changes, or an untracked file where the merge adds one, which waits for the person, with
    the stop as stop_of gives it, or "moved", with no stop, for a base that moved or a fast-forward git refused, which
    the queue tries afresh.
    """
    with main_lock(checkout):
        if rev(checkout, f"refs/heads/{base}") != old:
            return "moved", f"{base} moved", None
        folder = worktree_of(checkout, base)
        if folder is None:
            git(checkout, "update-ref", "-m", "agent-desk merge queue", f"refs/heads/{base}", new, old)
            return None
        # Files git would refuse to overwrite: tracked ones with changes, and untracked ones the merge adds.
        untracked = git(folder, "ls-files", "--others", "--exclude-standard", "-z").stdout.split("\0")
        clash = names(checkout, old, new) & (names(folder, "HEAD") | set(untracked))
        if clash:
            stop = stop_of(checkout, folder, clash)
            return "stopped", f"stopped: {stop['where']} has uncommitted changes to {stop['files']}, which the merge " \
                "changes", stop
        done = git(folder, "merge", "--ff-only", "-q", new, check=False)
        if done.returncode != 0:
            said = next((line for line in done.stderr.splitlines() if line.strip()), "no output")
            return "moved", f"git couldn't fast-forward {base}: {said}", None
    return None


def stop_of(checkout, folder, files):
    """
    What the board shows of a stop: where the changes are, as "the main checkout" or the worktree's folder name, and
    the files, as listing gives them.
    """
    where = "the main checkout" if Path(folder).resolve() == Path(checkout).resolve() else Path(folder).name
    return {"where": where, "files": listing(files)}


# What the queue reads.

def checks_of(desk, repo, branch, head):
    """
    The checks of `head` on `branch`: a queued or running one when the head has one, as a first attempt's failure
    queues a second, and else the store's newest attempt. `timeouts` counts the checks of the head that ran out of time
    last, as lib/failures.py counts them, when any did.
    """
    pending = [row for row in desk.checks(merge_rules.PENDING, repo, branch) if row["head_sha"] == head]
    found = [{"name": row["name"], "status": row["status"], "attempt": row["attempt"],
              "recheck": bool(row["recheck"])} for row in pending[-1:]] or desk.newest_checks(repo, branch, head)
    late = failures.timeouts(desk, repo, branch, head)
    return [{**one, "timeouts": late} for one in found] if late else found


def gather(desk, repo, checkout, number, mains):
    """
    The review as decide takes it, its head's checks, whether its head holds its base's newest commit, and that commit.
    An open review whose base already holds its head carries the commit that brought it in as `landedAs`, as after a
    tick that moved the base but didn't live to record the review. `mains` caches each base's newest commit across the
    reviews of one step.
    """
    try:
        review = desk.item(repo, number, "review")
    except store.StoreError:
        return {"state": "GONE"}, [], False, None
    base, branch = review["baseRefName"], review["headRefName"]
    if base not in mains:
        mains[base] = rev(checkout, f"refs/heads/{base}")
    main_sha = mains[base]
    head = rev(checkout, f"refs/heads/{branch}")
    pr = {"state": review["state"], "isDraft": review["isDraft"], "headRefName": branch, "baseRefName": base,
          "title": review["title"], "headRefOid": head}
    if pr["state"] != "OPEN" or head is None or main_sha is None:
        return pr, [], False, main_sha
    if holds(checkout, main_sha, head):
        pr["landedAs"] = landed_as(checkout, main_sha, head)
        return pr, [], True, main_sha
    has_main = holds(checkout, head, main_sha)
    pr["mergeable"] = "MERGEABLE" if has_main else (checks.merges_with(checkout, head, main_sha) or "UNKNOWN")
    return pr, checks_of(desk, repo, branch, head), has_main, main_sha


def state_of(desk, repo, number):
    """The review's state in the store, as gather gives it: OPEN, CLOSED, MERGED, or GONE."""
    try:
        return desk.item(repo, number, "review")["state"]
    except store.StoreError:
        return "GONE"


def sight(desk, repo, checkout, number, seen):
    """gather, once per review per step: `seen` holds this step's answers, and its "mains" entry each base's head."""
    if number not in seen:
        seen[number] = gather(desk, repo, checkout, number, seen.setdefault("mains", {}))
    return seen[number]


# How the queue moves on.

class Tick:
    """One tick's view of the project: the store, the main checkout, and what landed, for after the queue's lock."""

    def __init__(self, desk, repo, checkout, now, say=print, chosen=None, testing=None):
        self.desk, self.repo, self.checkout, self.now, self.say = desk, repo, Path(checkout), now, say
        self.chosen = chosen or fixes.DEFAULTS
        config = read_config(checkout)
        self.testing = bool(checks.test_command(config)) if testing is None else testing
        # Each landing, as (base, old head, new head).
        self.landed = []
        # Whether a landing runs a sync in the main checkout, and the sync's lock once the tick took it.
        self.syncs = bool(landing.sync_commands(config))
        self.claim = None

    def hold_sync(self):
        """Takes the sync's lock before main moves in a project with a sync, so no check starts until the sync ends."""
        if self.syncs and self.claim is None:
            self.claim = landing.claim_sync(self.checkout)

    def release_sync(self):
        if self.claim is not None:
            self.claim.close()
            self.claim = None

    def record(self, number, sha):
        """
        Records the review merged as `sha`, and returns None, or why the store couldn't, which leaves the review queued
        for a later tick to find in its base and record.
        """
        try:
            self.desk.merge(self.repo, number, sha)
        except store.StoreError as problem:
            self.say(f"#{number}: merged as {sha[:12]}, but the store couldn't record it: {problem}")
            return f"merged as {sha[:7]}; the store couldn't record it: {problem}"
        self.say(f"#{number}: merged.")
        return None

    def comment(self, number, body):
        """A note on a review from the desk; a store that can't take it changes nothing else."""
        try:
            with desk_author():
                self.desk.comment(self.repo, number, body + DESK_MARK)
        except store.StoreError:
            pass


@contextmanager
def desk_author():
    """Writes as the desk, as lib/common.sh's desk_store does."""
    saved = {name: os.environ.get(name) for name in ("AGENT_DESK_RUN", "AGENT_DESK_AUTHOR")}
    os.environ.pop("AGENT_DESK_RUN", None)
    os.environ["AGENT_DESK_AUTHOR"] = "desk"
    try:
        yield
    finally:
        for name, value in saved.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value


def tick(at, state):
    """
    Moves the queue on until it waits: tests the oldest reviews as a batch when it can, and otherwise drops, merges,
    or merges main into its oldest review. A review whose worktree can't take main waits there, and the queue goes on
    to the reviews behind it. In a project with a sync, it ends after a landing, so the next step waits for the sync.
    """
    queue = state["queue"]
    # A stop lasts until a tick finds the queue can move: each tick that lands on the same changes marks it again.
    for item in queue:
        item.pop("stopped", None)
    # The reviews that wait on their own worktree this tick, which the queue goes past.
    aside = set()
    while any(item["pr"] not in aside for item in queue):
        if at.syncs and at.landed:
            return
        if "batch" in state:
            if batch_tick(at, state):
                continue
            return
        # A step that merges moves main, so each step looks afresh. A batch takes the queue's oldest reviews, so none
        # starts past a review set aside.
        seen = {}
        run_ahead(at, state, seen, aside)
        if (not aside and start_batch(at, state, seen)) or not step_one(at, state, seen, aside):
            return
    if "batch" in state:
        end_batch(at, state)


def fix_wait(at, item, seen):
    """
    What queued review `item` waits on while a run works the fix of its conflicts or of what main broke, or waits to;
    None when it needs no fix, none is asked for yet, or the review is about to leave the queue.
    """
    number = item["pr"]
    pr, found, has_main, main_sha = sight(at.desk, at.repo, at.checkout, number, seen)
    step, why = merge_rules.decide(pr, found, has_main, main_sha, item, at.testing)
    if step != "fix":
        return None
    active = fixes.active_reviews(at.desk, at.repo)
    if number not in active:
        return None
    step, why = merge_rules.fix_step(pr, number, fixes.read_ledger(fixes.ledger_path(at.repo), at.now), active,
                                     main_sha, item, at.now, at.chosen, why, found)
    return why if step == "wait" else None


def run_ahead(at, state, seen, aside):
    """
    Moves the queued reviews whose own checks run ahead of the review next to merge, so the queue works on what runs
    instead of waiting behind it. It does so when the next review needs a check and none of the project's check slots
    is free, or while a run fixes the next review. lib/fixes.py asks for a fix of the first review only, so one whose
    fix nobody asked for yet stays first. So does a review the person put first.

    A review that went ahead has `ahead`: the number of the review under a fix that it passed, or else True. Once its
    check ends, it goes back behind the review under a fix, so main stays where the fix merged it. Otherwise it goes
    right behind the next review when the check failed, and goes on as the first when it passed.
    """
    queue = [item for item in state["queue"] if item["pr"] not in aside]
    first = queue[0]
    _, found, _, _ = sight(at.desk, at.repo, at.checkout, first["pr"], seen)
    if first.get("ahead"):
        fixed = next((item for item in queue[1:] if first["ahead"] is not True and item["pr"] == first["ahead"]), None)
        if merge_rules.waiting(found):
            if fixed:
                fixed["note"] = fix_wait(at, fixed, seen) or "waiting"
            return
        del first["ahead"]
        failed = any(one["status"] in store.CHECK_FAILURES for one in found)
        behind = fixed or (queue[1] if failed and len(queue) > 1 else None)
        if behind:
            state["queue"].remove(first)
            state["queue"].insert(state["queue"].index(behind) + 1, first)
            for key in ("began", "note"):
                first.pop(key, None)
            at.say(f"#{first['pr']}: its checks {'failed' if failed else 'ended'}, so #{behind['pr']} goes first.")
        return run_ahead(at, state, seen, aside)
    running = at.desk.checks(("running",), at.repo)
    if not at.testing or not running or first.get("placed"):
        return
    fixing = fix_wait(at, first, seen)
    if not fixing:
        if len(running) < check_slots.slot_count(at.checkout, at.repo):
            return
        pr, found, has_main, main_sha = sight(at.desk, at.repo, at.checkout, first["pr"], seen)
        step, _ = merge_rules.decide(pr, found, has_main, main_sha, first, at.testing)
        if step not in ("update", "check") and not (
                step == "wait" and any(one["status"] == "queued" for one in found)):
            return
    numbers = {row["number"] for row in running}
    if first["pr"] in numbers:
        return
    for item in queue[1:]:
        if item["pr"] not in numbers:
            continue
        pr, found, _, main_sha = sight(at.desk, at.repo, at.checkout, item["pr"], seen)
        if not any(one["status"] == "running" for one in found) or merge_rules.decide(
                pr, found, False, main_sha, {"ahead": True}, at.testing)[0] != "wait":
            continue
        state["queue"].remove(item)
        state["queue"].insert(state["queue"].index(first), item)
        item["ahead"] = first["pr"] if fixing else True
        for key in ("began", "note"):
            first.pop(key, None)
        if fixing:
            first["note"] = fixing
        why = "waits for its fix" if fixing else "needs a check slot"
        at.say(f"#{item['pr']}: goes ahead of #{first['pr']}, which {why}, since its checks run already.")


def start_batch(at, state, seen):
    """
    Starts testing the oldest queued reviews together when choose_batch finds two or more, and returns whether it did.
    It looks past the oldest review only when that one could join a batch, and stops at the first that could not.
    """
    queue = state["queue"]
    limit = min(BATCH, int(state.get("limit", BATCH)))
    if not at.testing or limit < 2 or len(queue) < 2:
        return False
    sights, head = [], None
    for item in queue[:limit]:
        pr, found, has_main, main_sha = sight(at.desk, at.repo, at.checkout, item["pr"], seen)
        if pr["state"] != "OPEN" or main_sha is None:
            break
        if head is None:
            head = (merge_rules.decide(pr, found, has_main, main_sha, item, at.testing)[0], main_sha, pr["baseRefName"])
        elif pr["baseRefName"] != head[2]:
            # A batch lands on one base, so a review for another ends it.
            break
        sights.append((item["pr"], pr, found))
        if not merge_rules.batchable(pr, found) or head[0] == "merge":
            break
    if head is None:
        return False
    members = merge_rules.choose_batch(sights, head[0])
    if not members:
        return False
    _, main_sha, base = head
    sha, prs, merges, heads, branches = main_sha, [], [], [], []
    for number, pr in members:
        made = merge_commit(at.checkout, sha, pr["headRefOid"], review_message(number, pr))
        if made is None:
            break
        sha = made
        prs.append(number)
        merges.append(made)
        heads.append(pr["headRefOid"])
        branches.append(pr["headRefName"])
    if len(prs) < 2:
        return False
    branch = f"{BATCH_PREFIX}{at.now}"
    git(at.checkout, "update-ref", f"refs/heads/{branch}", sha)
    check = at.desk.check_queue(at.repo, branch, sha)
    state["batch"] = {"prs": prs, "merges": merges, "heads": heads, "branches": branches, "branch": branch, "sha": sha,
                      "main": main_sha, "base": base, "at": at.now, "check": check}
    for item in queue[:len(prs)]:
        item.setdefault("began", at.now)
    note_batch(state, "checks starting")
    at.say(f"{', '.join(f'#{n}' for n in prs)}: testing together on {branch}.")
    return True


def note_move(state, base, sha, now, prs):
    """Notes that the queue moved `base` to `sha` with the reviews `prs`, which the base's last move names."""
    state.setdefault("moved", {})[base] = {"sha": sha, "at": now, "prs": list(prs)}


def note_batch(state, why):
    prs = state["batch"]["prs"]
    for item in state["queue"][:len(prs)]:
        others = ", ".join(f"#{n}" for n in prs if n != item["pr"])
        item["note"] = f"batch with {others}: {why}"


def end_batch(at, state):
    """Deletes the batch's branch and ends a check of it that still waits or runs."""
    batch = state.pop("batch")
    if any(row["head_sha"] == batch["sha"] for row in at.desk.checks(merge_rules.PENDING, at.repo, batch["branch"])):
        for row in at.desk.branch_moved(at.repo, batch["branch"], None, batch["sha"]):
            try:
                subprocess.run(["systemctl", "--user", "stop", "--no-block", checks.unit_name(at.repo, row["id"])],
                               capture_output=True)
            except OSError:
                pass
    git(at.checkout, "update-ref", "-d", f"refs/heads/{batch['branch']}", check=False)


def batch_tick(at, state):
    """Moves the batch under test on, and returns whether the queue may go on to its next step this tick."""
    batch = state["batch"]
    main_sha = rev(at.checkout, f"refs/heads/{batch['base']}")
    heads = [rev(at.checkout, f"refs/heads/{branch}") for branch in batch.get("branches", [])]
    found = checks_of(at.desk, at.repo, batch["branch"], batch["sha"])
    states = [state_of(at.desk, at.repo, number) for number in batch["prs"]]
    step, why = merge_rules.batch_step(batch, state["queue"], main_sha, found, heads, states)
    if step == "wait":
        note_batch(state, why)
        return False
    if step == "land":
        at.hold_sync()
        problem = land(at.checkout, batch["base"], batch["main"], batch["sha"])
        if problem is None:
            at.landed.append((batch["base"], batch["main"], batch["sha"]))
            note_move(state, batch["base"], batch["sha"], at.now, batch["prs"])
            members = state["queue"][:len(batch["prs"])]
            unrecorded = []
            for item, sha in zip(members, batch["merges"]):
                why = at.record(item["pr"], sha)
                if why:
                    item["note"] = why
                    unrecorded.append(item)
            state["queue"][:len(members)] = unrecorded
            state.pop("limit", None)
            end_batch(at, state)
            return not unrecorded
        kind, why, stop = problem
        if kind == "stopped":
            note_batch(state, why)
            for item in state["queue"][:len(batch["prs"])]:
                item["stopped"] = stop
            return False
        step = "abandon"
    listed = ", ".join(f"#{n}" for n in batch["prs"])
    if step == "fail":
        state["limit"] = max(1, len(batch["prs"]) // 2)
        at.say(f"{listed}: the batch's {why}, so the next batch takes {state['limit']}.")
    else:
        at.say(f"{listed}: the batch starts again, since {why}.")
    for item in state["queue"]:
        item.pop("note", None)
        item.pop("began", None)
    end_batch(at, state)
    return True


def step_one(at, state, seen, aside):
    """
    Moves the oldest queued review not in `aside` on alone, and returns whether the queue may go on to the next. A
    review whose worktree can't take main joins `aside`.
    """
    queue = state["queue"]
    item = next(item for item in queue if item["pr"] not in aside)
    item.pop("aside", None)
    item.setdefault("began", at.now)
    number = item["pr"]
    pr, found, has_main, main_sha = sight(at.desk, at.repo, at.checkout, number, seen)
    step, why = merge_rules.decide(pr, found, has_main, main_sha, item, at.testing)
    if step == "landed":
        # A tick that moved the base and died before it saved the queue, or a store that couldn't record the merge.
        made = pr["landedAs"]
        if made != pr["headRefOid"]:
            at.hold_sync()
            at.landed.append((pr["baseRefName"], rev(at.checkout, f"{made}^1"), made))
        note_move(state, pr["baseRefName"], made, at.now, [number])
        why = at.record(number, made)
        if why:
            item["note"] = why
            return False
        queue.remove(item)
        state.pop("limit", None)
        return True
    if step == "check":
        at.desk.check_queue(at.repo, pr["headRefName"], pr["headRefOid"])
        item.update(note=why or "checks starting", checkHead=pr["headRefOid"])
        return False
    if step == "update":
        new, why = take_main(at.checkout, pr["headRefName"], pr["headRefOid"], pr["baseRefName"], main_sha)
        if new is not None:
            for key in ("brokenHead", "brokenAt", "conflicted"):
                item.pop(key, None)
            # Checks that passed before main merged in and fail after it are main's doing, which a fix can mend.
            item.update(main=main_sha, updatedAt=at.now, passed=merge_rules.had_passed(found),
                        note="merged main; checks starting" if at.testing else "merged main")
            if at.testing:
                at.desk.check_queue(at.repo, pr["headRefName"], new)
                item["checkHead"] = new
            at.say(f"#{number}: merged {pr['baseRefName']} into {pr['headRefName']}.")
            # Without checks to wait for, the merged head lands on the next step.
            return not at.testing
        if why != merge_rules.CONFLICTS:
            item.update(note=why, aside=True)
            item.pop("began", None)
            aside.add(number)
            at.say(f"#{number}: waits, and the queue goes on: {why}.")
            return True
        step = "fix"
    if step == "fix":
        step, why = merge_rules.fix_step(pr, number, fixes.read_ledger(fixes.ledger_path(at.repo), at.now),
                                         fixes.active_reviews(at.desk, at.repo), main_sha, item, at.now, at.chosen,
                                         why, found)
    if step == "merge":
        made = merge_commit(at.checkout, main_sha, pr["headRefOid"], review_message(number, pr))
        if made is None:
            raise GitError(f"#{number} holds {pr['baseRefName']} yet git couldn't merge it")
        at.hold_sync()
        problem = land(at.checkout, pr["baseRefName"], main_sha, made)
        if problem is None:
            at.landed.append((pr["baseRefName"], main_sha, made))
            note_move(state, pr["baseRefName"], made, at.now, [number])
            # A merge, as a passed batch does, ends a failed batch's search, so the next tick batches again.
            state.pop("limit", None)
            why = at.record(number, made)
            if why:
                item["note"] = why
                return False
            queue.remove(item)
            return True
        step, why = "wait", problem[1]
        if problem[2] is not None:
            item["stopped"] = problem[2]
    if step == "wait":
        item["note"] = why
        return False
    queue.remove(item)
    # A review that leaves ends a failed batch's search for the review that broke it, so batches grow again.
    state.pop("limit", None)
    if why and (why == merge_rules.FAILED or why.startswith((merge_rules.BROKE, f"checks {failures.RAN_OUT}"))):
        why += failures.what_failed(at.desk, at.repo, pr.get("headRefOid"))
    if why:
        state["dropped"] = [one for one in state["dropped"] if one["pr"] != number]
        state["dropped"].append({"pr": number, "reason": why, "at": at.now, "head": pr.get("headRefOid")})
        at.say(f"#{number}: left the queue: {why}.")
        at.comment(number, f"Left the merge queue on {(pr.get('headRefOid') or '')[:7]}: {why}.")
    else:
        at.say(f"#{number}: merged.")
    return True


# What the board and the command show.

def leads(state):
    """The reviews the queue works on: its batch, while that still heads the queue, or else the first not set aside."""
    prs = [item["pr"] for item in state["queue"]]
    batch = state.get("batch", {}).get("prs", [])
    if batch and prs[:len(batch)] == batch:
        return batch
    return [item["pr"] for item in state["queue"] if not item.get("aside")][:1]


def move(state, number, beside, after):
    """
    Moves review `number` right before review `beside` in the queue, or right `after` it, and returns None, or why it
    can't. When that changes the reviews the queue works on, they wait their turn again, and the next tick starts with
    the new first review. It ends a batch that no longer heads the queue, as batch_step says.
    """
    queue = state["queue"]
    for one in (number, beside):
        if not any(item["pr"] == one for item in queue):
            return f"#{one} isn't in the merge queue."
    if number == beside:
        return f"#{number} can't move beside itself."
    led = leads(state)
    item = next(item for item in queue if item["pr"] == number)
    queue.remove(item)
    queue.insert(next(at for at, one in enumerate(queue) if one["pr"] == beside) + (1 if after else 0), item)
    if leads(state) != led:
        for one in queue:
            if not one.get("aside"):
                for key in ("began", "note", "stopped", "placed", "ahead"):
                    one.pop(key, None)
        # The person chose what goes first, so run_ahead leaves it there.
        for one in queue:
            if one["pr"] in leads(state)[:1]:
                one["placed"] = True
    return None


def shown(state, origin=None, slots=None, sync=None):
    """
    The queue as the inbox reads it: each queued review in the order they merge, so one set aside on its own worktree
    comes after those that go past it. Each has its `state`, `merging` for the review or batch the queue works on and
    else `waiting`, with `since`, when that began in seconds since the epoch; what it waits on as `note`; and the stop
    that holds it when the queue stopped on uncommitted changes to land it. One set aside has `aside`. The view also has
    why each dropped review left and the head it had then; and with `origin`, how far main is ahead of origin and the
    push queue's state, as lib/pushes.py's shown gives them. With `slots`, as lib/check_slots.py's describe gives them,
    a queue that holds reviews also shows each check slot's holder, the checks that wait for a slot, and main's last
    move, and each review whose check runs or waits carries it as `check`. With `sync`, the hold lib/landing.py's
    sync_hold gives, it shows the hold's state and line, and the first review waits on it.
    """
    queue = []
    leading = leads(state)
    for place, item in enumerate(sorted(state["queue"], key=lambda item: bool(item.get("aside")))):
        turn = place == 0 or item["pr"] in leading
        note = item.get("note") or "next to merge"
        if sync and place == 0:
            note = "waiting for main checkout sync" if sync["state"] == "running" else "held: the sync failed"
        elif not turn and not item.get("aside"):
            # A review under a fix keeps its note while another goes ahead of it.
            passed = state["queue"][0].get("ahead")
            note = note if passed is not True and passed == item["pr"] and item.get("note") else "waiting"
        merging = turn and "began" in item and not sync and not item.get("stopped") and not item.get("aside")
        one = {"pr": item["pr"], "note": note, "state": "merging" if merging else "waiting"}
        since = item["began"] if merging else item.get("added")
        if since is not None:
            one["since"] = since
        if slots and item["pr"] in slots["checks"]:
            one["check"] = slots["checks"][item["pr"]]
        if item.get("stopped"):
            one["stopped"] = item["stopped"]
        if item.get("aside"):
            one["aside"] = True
        queue.append(one)
    view = {"queue": queue, "dropped": [{"pr": one["pr"], "reason": one["reason"], "head": one.get("head")}
                                        for one in state["dropped"]]}
    if slots and queue:
        view.update(slots=slots["slots"], waiting=slots["waiting"], moved=slots["moved"])
    if sync:
        view["sync"] = {"state": sync["state"], "text": landing.hold_said(sync)}
    if origin is not None:
        view.update(origin)
    return view


def slot_facts(checkout, repo, state, desk=None, now=None):
    """
    lib/check_slots.py's describe of the project's check slots, for a queue that holds reviews, or None. Without
    `desk`, it reads a store of its own.
    """
    if not state["queue"]:
        return None
    own = desk is None
    try:
        desk = desk or store.Store(read_only=True)
        return check_slots.describe(desk, repo, checkout, state, int(time.time() if now is None else now),
                                    check_slots.slot_count(checkout, repo), checks.BASE)
    except (store.StoreError, sqlite3.Error):
        # The queue shows without them when the store can't say.
        return None
    finally:
        if own and desk is not None:
            desk.close()


def queue_line(one, now):
    """A queued review as `agent-desk merges` prints it, such as `#12 waiting 6 min: checks running 2 min`."""
    span = f" {check_slots.minutes(max(0, now - one['since']))}" if "since" in one else ""
    said = [] if one["note"] == one["state"] else [one["note"]]
    if one.get("check"):
        said.append(check_slots.check_text(one["check"], now))
    return f"#{one['pr']} {one['state']}{span}" + (f": {' · '.join(said)}" if said else "")


def report(view, as_json, now=None):
    if as_json:
        print(json.dumps(view))
        return
    if view.get("sync"):
        print(view["sync"]["text"][0].upper() + view["sync"]["text"][1:] + ".")
    if not view["queue"] and not view["dropped"]:
        print("No review waits to merge.")
    for line in [view.get("moved"), *(one["text"] for one in view.get("slots", [])), *view.get("waiting", [])]:
        if line:
            print(line[0].upper() + line[1:] + ".")
    for one in view["queue"]:
        print(queue_line(one, int(time.time()) if now is None else now))
    for one in view["dropped"]:
        print(f"#{one['pr']} left the queue: {one['reason']}")
    line = pushes.describe(view)
    if line:
        print(line)


def main(argv):
    args = [arg for arg in argv[1:] if arg != "--json"]
    as_json = "--json" in argv
    side = args.pop(3) if len(args) == 5 and args[0] == "move" and args[3] in ("--before", "--after") else None
    modes = ("status", "add", "remove", "move", "tick", "cause", "sync", "resume")
    if len(args) < 2 or args[0] not in modes or (args[0] in ("add", "remove", "move", "cause")) != (len(args) > 2) \
            or (args[0] == "move" and side is None) \
            or (args[0] == "cause" and len(args) != 3) or not all(arg.isdigit() for arg in args[2:]):
        print(__doc__.strip(), file=sys.stderr)
        return 2
    mode, checkout, numbers = args[0], args[1], [int(arg) for arg in args[2:]]
    if mode == "cause":
        said = merge_rules.cause(load(state_path(os.environ["GH_REPO"]), int(time.time())), numbers[0])
        if said:
            print(said)
        return 0
    if mode in ("add", "move") and store.author() == "agent":
        # Merging, and in what order, stays the person's choice. Like the dispatcher's check of a request's author,
        # this stops a run from changing the queue by mistake, and a run that clears AGENT_DESK_RUN gets past it.
        print(f"An agent run can't {'queue' if mode == 'add' else 'reorder'} a merge: merging a review is yours to "
              "choose, from the page, the pane, or your own terminal.", file=sys.stderr)
        return 1
    repo = os.environ["GH_REPO"]
    path = state_path(repo)
    path.parent.mkdir(parents=True, exist_ok=True)
    say = (lambda line: print(line, file=sys.stderr)) if as_json else print
    if mode in ("sync", "resume"):
        return landing.retry(mode, checkout, path.with_suffix(".lock"), lock_path(checkout), say)
    at = None
    with open(path.with_suffix(".lock"), "w", encoding="utf-8") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | (fcntl.LOCK_NB if mode in ("status", "tick") else 0))
        except BlockingIOError:
            state = load(path, int(time.time()))
            report(shown(state, pushes.shown(checkout, repo), slot_facts(checkout, repo, state),
                         landing.sync_hold(checkout)), as_json)
            return 0
        now = int(time.time())
        state = load(path, now)
        hold = landing.sync_hold(checkout)
        if mode == "add":
            for number in numbers:
                state["dropped"] = [one for one in state["dropped"] if one["pr"] != number]
                if any(item["pr"] == number for item in state["queue"]):
                    say(f"#{number} is queued already.")
                else:
                    state["queue"].append({"pr": number, "added": now})
                    say(f"#{number}: queued to merge.")
        elif mode == "remove":
            state["queue"] = [item for item in state["queue"] if item["pr"] not in numbers]
        elif mode == "move":
            why = move(state, *numbers, side == "--after")
            if why:
                print(why, file=sys.stderr)
                return 1
        elif mode == "tick" and state["queue"] and hold:
            said = landing.hold_said(hold)
            say(f"{said[0].upper()}{said[1:]}.")
        elif mode == "tick" and (state["queue"] or "batch" in state):
            # A queue emptied while its batch is tested still needs a tick to end the batch, even while a sync holds
            # the queue, since that lands nothing and starts no check.
            desk = store.Store()
            try:
                at = Tick(desk, repo, checkout, now, say, fixes.settings(Path(checkout) / ".agent-desk.json"))
                tick(at, state)
            except (GitError, store.StoreError) as problem:
                # A tick git or the store can't finish leaves the queue as it stands for the next one, and says why.
                say(f"The queue waits: {problem}")
                if state["queue"]:
                    state["queue"][0]["note"] = f"waits: {problem}"
            finally:
                desk.close()
        if mode != "status":
            save(path, state)
    if at is not None:
        try:
            if at.landed:
                landing.after_landing(checkout, at.landed, say, names, worktree_of, lock_path(checkout), repo)
        finally:
            at.release_sync()
    if mode == "tick":
        pushes.run_tick(checkout, repo, say)
    report(shown(state, pushes.shown(checkout, repo), slot_facts(checkout, repo, state), landing.sync_hold(checkout)),
           as_json)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
