"""Decides the merge queue's next step for lib/merges.py, which reads the queue and carries each step out.

The rules take plain values: a review as merges.gather gives it, its head's checks as merges.checks_of gives them, and
its place in the queue, which fix_step also writes notes to. They run no git and read no store. "main" means the base a
review lands on.

The queue tests its oldest reviews as a batch when two or more in a row share a base, each passed their own checks, and
merge cleanly. A batch starts again when its main or a member's branch moved underneath it, or when a member closed.
Otherwise the queue takes its oldest review alone, and has it take in main's newest commit, pass a check, and merge. A
review from an agent branch that conflicts with main, or whose checks passed until the tick merged main into it, or
until a fix resolved its conflicts with main, and fail since, or whose re-check after main moved failed, holds the queue
while lib/fixes.py has an agent resolve its conflicts or adapt it to main, for up to FIX_WAIT. Checks that ran out of
time with no failed test give an agent nothing to mend, so their review never goes to a fix: the note says how often
they ran out, a head the queue hasn't asked a check of gets one, and a review whose second attempt runs out too leaves
the queue for that reason. A review whose checks fail, that no fix mends, or that can't take main leaves the queue. A
project without a `test` command has no checks, so its reviews merge once they hold main, one at a time.
"""

import failures
import fixes
import store

# How long a review that conflicts with main, or whose checks main broke, holds the queue for an auto-fix to mend it.
FIX_WAIT = 3600
# What decide gives fix_step to mend: a conflict with main, or checks that passed until main merged in.
CONFLICTS = "conflicts with main"
BROKE = "main broke its checks"
# Why a review leaves for its head's failed checks, which a note naming the failing tests follows.
FAILED = "checks failed"
# The checks that wait or work, and those that passed, as the store's `checks` rows name them.
PENDING = ("queued", "running")
PASSED = "passed"


def waiting(found):
    """
    What a head whose check waits or runs waits on, after how often its checks ran out of time before, such as `ran out
    of time once; checks running`; None when no check of it waits or runs.
    """
    for status, note in (("queued", "checks starting"), ("running", "checks running")):
        if any(one["status"] == status for one in found):
            late = failures.ran_out(found)
            return f"{late}; {note}" if late else note
    return None


def had_passed(found):
    """
    Whether a head's checks, as checks_of gives them, say it passed: its newest check passed, or it waits, runs, or ran
    out of time as a re-check, which the dispatcher queues only for a head that passed against an older base.
    """
    return bool(found) and all(one["status"] == PASSED or (one.get("recheck") and (one["status"] in PENDING
                                                                                   or failures.ran_out(found)))
                               for one in found)


def decide(pr, found, has_main, main_sha, item, testing=True):
    """
    The next step for the queue's oldest review, as (step, why): step is "drop", "wait", "check", "update", "fix",
    "merge", or "landed", and why says what a dropped review or a waiting one waits on. "landed" records as merged a
    review its base already holds, "fix" leaves to fix_step a review that conflicts with main (CONFLICTS), or whose
    checks fail since the queue merged main into it after they passed, or failed their re-check after main moved
    (BROKE), and "check" queues a check of a head that has none, or whose checks ran out of time before the queue asked
    for one. A head whose checks run out of time after that leaves, and never goes to a fix. `found` are its head's
    checks, `has_main` says whether the head holds main's newest commit `main_sha`, `testing` whether the project has a
    `test` command, and `item` is the review's place in the queue, which notes the main merged into it last, whether its
    checks had passed then, or before a fix resolved its conflicts with main, the head the queue last asked a check of,
    and the head a fix of what main broke started from.
    """
    if pr["state"] == "GONE":
        return "drop", "it's no longer in the store"
    if pr["state"] == "MERGED":
        return "drop", None
    if pr["state"] == "CLOSED":
        return "drop", "closed"
    if pr.get("landedAs"):
        return "landed", None
    if pr.get("isDraft"):
        return "drop", "converted to draft"
    if not pr.get("headRefOid"):
        return "drop", f"its branch {pr['headRefName']} is gone"
    if main_sha is None:
        return "drop", f"the main checkout has no {pr['baseRefName']} branch"
    if pr.get("mergeable") == "CONFLICTING":
        return "fix", CONFLICTS
    if pr.get("mergeable") != "MERGEABLE":
        return "wait", "git couldn't try the merge"
    # A fix of what main broke works this head, so main moving meanwhile doesn't merge in under it.
    if item.get("passed") and item.get("brokenHead") == pr["headRefOid"]:
        return "fix", BROKE
    late = failures.ran_out(found)
    # The dispatcher's re-check after main moved found main broke the head's checks before the queue merged main in.
    if not late and any(one.get("recheck") and one["status"] in store.CHECK_FAILURES for one in found):
        return "fix", BROKE
    # A review that went ahead on its running check waits it out, since a merge of main would end it.
    if item.get("ahead") and waiting(found):
        return "wait", waiting(found)
    if not has_main:
        if item.get("main") == main_sha:
            return "drop", "main merge didn't land"
        return "update", None
    if waiting(found):
        return "wait", waiting(found)
    if not found:
        return ("check", None) if testing else ("merge", None)
    if late:
        if testing and item.get("checkHead") != pr["headRefOid"]:
            return "check", f"{late}; checks starting"
        return "drop", f"checks {late}, and no test failed"
    if any(one["status"] in store.CHECK_FAILURES for one in found):
        if item.get("passed"):
            # A fix moves the head, so failed checks on a head after the one it mended are the fix's.
            if "brokenHead" in item:
                return "drop", f"{BROKE}; auto-fix couldn't make them pass"
            return "fix", BROKE
        return "drop", FAILED
    return "merge", None


def fix_step(pr, number, starts, active, main_sha, item, now, chosen, cause=CONFLICTS, found=()):
    """
    The next step for a queued review that conflicts with main, or whose checks main broke, as decide gives it with
    its `cause`: wait while lib/fixes.py will fix it or a fix works it, and drop it once a fix fails, after FIX_WAIT, or
    when no fix will come. `starts` are the fixes ledger's, `active` the reviews a run works or waits to, `found` the
    checks of a conflicting head, and `item` notes the head the queue first saw need a fix, and when. A fix that
    resolves conflicts moves the head, which may conflict again later and waits afresh. Its head's checks that fail,
    when the conflicting head's had passed, are main's doing as after the queue's own merge of main, and get a fix of
    what main broke. That fix gets one wait, since decide drops the review once a later head fails.
    """
    broke = cause == BROKE
    if not chosen["auto"] or not fixes.AGENT_BRANCH.match(pr["headRefName"]):
        return "drop", FAILED if broke else cause
    if broke:
        item.setdefault("brokenHead", pr["headRefOid"])
        since = int(item.setdefault("brokenAt", now))
    else:
        if item.get("conflictHead") != pr["headRefOid"]:
            # The fix merges main as the queue's own merge would, so its head's checks fail by main's doing when this
            # head's passed, and a fix of what main broke may follow once more.
            for key in ("brokenHead", "brokenAt"):
                item.pop(key, None)
            item.update(conflictHead=pr["headRefOid"], conflictAt=now, conflicted=True,
                        passed=had_passed(found))
        since = int(item["conflictAt"])
    tries = [start for start in starts if start[1] == number and start[2] == pr["headRefOid"]]
    if number not in active and (any(start[3] == main_sha for start in tries) or len(tries) >= int(chosen["maxTries"])):
        return "drop", f"{cause}; auto-fix couldn't {'make them pass' if broke else 'resolve them'}"
    if now - since >= FIX_WAIT:
        return "drop", f"{cause}; no auto-fix landed in {FIX_WAIT // 60} minutes"
    return "wait", f"{cause}; auto-fix {'adapting it to main' if broke else 'resolving'}"


def batchable(pr, found):
    """Whether a queued review may join a batch: open, not yet in its base, mergeable, and its newest checks passed."""
    return (pr["state"] == "OPEN" and not pr.get("isDraft") and not pr.get("landedAs")
            and pr.get("mergeable") == "MERGEABLE" and bool(found)
            and all(one["status"] == PASSED for one in found))


def choose_batch(sights, head_step):
    """
    The queued reviews to test together, oldest first: the run of batchable reviews at the head of `sights`, the
    (number, pr, checks) of the oldest queued reviews up to the batch limit, that share the oldest one's base. Empty
    when fewer than two qualify, or when the oldest is ready to merge alone (`head_step` is decide's step for it).
    """
    if head_step == "merge":
        return []
    members = []
    for number, pr, found in sights:
        if not batchable(pr, found) or pr["baseRefName"] != sights[0][1]["baseRefName"]:
            break
        members.append((number, pr))
    return members if len(members) > 1 else []


def batch_step(batch, queue, main_sha, found, heads, states):
    """
    The next step for the batch under test, as (step, why): "land" once the check of the batch's head passed, "wait"
    while it waits or runs, "fail" when it fails, runs out of time, or was cancelled, and "abandon" when the queue's
    head, main, or a member's branch moved since the batch began, or a member isn't open anymore. `found` are the checks
    of the batch's head, and `heads` and `states` each member's branch head and state now, in the batch's order. A
    member that closed is named as closed even when its branch went with it.
    """
    if [item["pr"] for item in queue[:len(batch["prs"])]] != batch["prs"]:
        return "abandon", "the queue changed"
    ended = [f"#{n} {'is no longer in the store' if state == 'GONE' else state.lower()}"
             for n, state in zip(batch["prs"], states) if state != "OPEN"]
    if ended:
        return "abandon", ", ".join(ended)
    if main_sha != batch["main"]:
        return "abandon", "main moved"
    tested = batch.get("heads") or []
    if len(tested) != len(batch["prs"]) or list(heads) != tested:
        moved = [f"#{n}" for n, was, now in zip(batch["prs"], tested, heads) if was != now] or ["a member"]
        return "abandon", f"{', '.join(moved)} moved"
    if not found:
        return "fail", "check didn't run"
    if waiting(found):
        return "wait", waiting(found)
    if any(one["status"] != PASSED for one in found):
        return "fail", f"checks {failures.ran_out(found) or 'failed'}"
    return "land", None


def cause(state, number):
    """
    What broke the checks of review `number` that the queue holds for a fix of them: "conflict" when they fail since a
    fix resolved its conflicts with main, "main" when since the queue merged main in, and None when it holds none.
    """
    item = next((item for item in state["queue"] if item["pr"] == number), None)
    if not item or not item.get("brokenHead"):
        return None
    return "conflict" if item.get("conflicted") else "main"
