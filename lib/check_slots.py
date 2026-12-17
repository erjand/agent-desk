"""
What holds each of a project's check slots and what waits for one, for `agent-desk merges status`, and how each queued
review's check goes, for the Merging list on the board. lib/merges.py's shown adds both to the queue it shows.

Each slot's line names the check that holds it: the review it checks, or the branch of one without a review, and whether
it is the review's own check or a merge check, which the merge queue asked for: a check of a batch's merge-queue/
branch, or of the head the queue merged main into or found without a check. The line says how long the check has run
against the project's usual check time, the median of its newest passed checks, and how far its tests got when its log
says so. The checks that wait for a slot follow in the order lib/branch_watch.py starts them, each with when it was
asked for. Each queued review whose own check or merge check runs or waits carries it beside its place in the queue, and
the base's last move names what moved it: a batch or a review the queue merged, or a commit made elsewhere.
"""

import re
import statistics
import subprocess
import time

import hold
import store
from config import read as read_config
from run_units import slots_of

# How many of the newest passed checks the usual check time takes the median of.
USUAL_OF = 20
# How much of a log's end holds a test runner's newest progress line.
TAIL = 65536
# The slot lib/checks.py's log names in its second line.
SLOT_LINE = re.compile(r"^It runs in check slot (\d+),", re.M)
# A test runner's count, newest last: nextest's progress, as `(  12/3442)`, and the totals nextest and pytest print
# before the first test.
PROGRESS = re.compile(r"^\s*[A-Z]+ +\[[^\]]*\] +\(\s*(\d+)/(\d+)\)", re.M)
TOTAL = re.compile(r"^\s*Starting (\d+) tests? across|^collected (\d+) items?", re.M)
# The message lib/merges.py's review_message gives each merge commit it makes.
REVIEW_MERGE = re.compile(r"^Merge review #(\d+) from ")


def slot_count(checkout, repo):
    """How many check slots the project has, as lib/branch_watch.py counts them."""
    config = read_config(checkout) if checkout else {}
    return slots_of(config, hold.slot_override(hold.status(), repo))["check"]


def usual_seconds(desk, repo):
    """The project's usual check time in seconds, the median of its newest passed checks, or None before any passed."""
    found = desk.passed_seconds(repo, USUAL_OF)
    return statistics.median(found) if found else None


def minutes(seconds):
    """A span as the Merging list words it: `under 1 min`, `6 min`, or `1 h 20 min`."""
    seconds = int(seconds)
    if seconds < 60:
        return "under 1 min"
    if seconds < 3600:
        return f"{seconds // 60} min"
    return f"{seconds // 3600} h {seconds % 3600 // 60} min"


def clock(epoch, now):
    """A time of day as `19:17`, with the date before it, as `Dec 11 19:17`, when it isn't today."""
    shown = time.localtime(epoch)
    day = "" if time.localtime(now)[:3] == shown[:3] else f"{time.strftime('%b', shown)} {shown.tm_mday} "
    return day + time.strftime("%H:%M", shown)


def log_facts(path):
    """
    The slot a check's log says it runs in, or None, and its test count: how far its tests got, as `2294/3442 tests`,
    or how many it runs, as `812 tests`, before a runner prints its progress, or None.
    """
    try:
        with open(path, "rb") as log:
            head = log.read(4096).decode("utf-8", "replace")
            log.seek(0, 2)
            size = log.tell()
            log.seek(max(0, size - TAIL))
            tail = log.read().decode("utf-8", "replace")
            whole = None
            if not PROGRESS.search(tail):
                log.seek(0)
                whole = log.read().decode("utf-8", "replace")
    except (OSError, TypeError):
        return None, None
    found = SLOT_LINE.search(head)
    slot = int(found.group(1)) if found else None
    progress = PROGRESS.findall(tail)
    if progress:
        done, total = progress[-1]
        return slot, f"{int(done)}/{int(total)} tests"
    totals = TOTAL.findall(whole or "")
    if totals:
        return slot, f"{int(next(one for one in totals[-1] if one))} tests"
    return slot, None


def kind_of(row, state):
    """Whether a check is `merge check`, one the merge queue asked for, or the review's `own check`."""
    batch = state.get("batch") or {}
    if batch.get("branch") == row["branch"]:
        return "merge check"
    asked = {item["pr"]: item.get("checkHead") for item in state.get("queue", [])}
    return "merge check" if row["number"] in asked and asked[row["number"]] == row["head_sha"] else "own check"


def who(row, state):
    """What a check checks: the batch's reviews, its review, or its branch."""
    batch = state.get("batch") or {}
    if batch.get("branch") == row["branch"]:
        return ", ".join(f"#{one}" for one in batch.get("prs", []))
    return f"#{row['number']}" if row["number"] else row["branch"]


def running_text(elapsed, usual):
    """How long a check has run against the usual time, and whether it's past it."""
    if usual is None:
        return f"running {minutes(elapsed)}", False
    if elapsed > usual:
        return f"running {minutes(elapsed)}, past its usual {minutes(usual)}", True
    return f"running {minutes(elapsed)} of a usual {minutes(usual)}", False


def reviews_of(row, state):
    """The numbers of the reviews a check tests: the batch's, its branch's review, or none."""
    batch = state.get("batch") or {}
    if batch.get("branch") == row["branch"]:
        return batch.get("prs", [])
    return [row["number"]] if row["number"] else []


def ordinal(number):
    """A place in words, such as `2nd`."""
    ending = "th" if number % 100 in (11, 12, 13) else {1: "st", 2: "nd", 3: "rd"}.get(number % 10, "th")
    return f"{number}{ending}"


def check_text(check, now):
    """
    A queued review's check in words, such as `checks running 6 min` or `waiting for a check slot, 2nd in line`, with
    the place left out when no other check waits.
    """
    if check["state"] == "running":
        return f"checks running {minutes(max(0, now - check['since']))}"
    return "waiting for a check slot" + (f", {ordinal(check['place'])} in line" if check["of"] > 1 else "")


def moved(checkout, state, base, now):
    """When `base` last moved and what moved it, as one line, or None when git can't say."""
    done = subprocess.run(["git", "-C", str(checkout), "log", "-g", "-1", "--date=unix",
                           "--format=%gd%x00%H%x00%ct%x00%s", f"refs/heads/{base}"],
                          capture_output=True, text=True, stdin=subprocess.DEVNULL)
    parts = done.stdout.rstrip("\n").split("\0")
    if done.returncode != 0 or len(parts) != 4:
        done = subprocess.run(["git", "-C", str(checkout), "log", "-1", "--format=@{%ct}%x00%H%x00%ct%x00%s",
                               f"refs/heads/{base}"], capture_output=True, text=True, stdin=subprocess.DEVNULL)
        parts = done.stdout.rstrip("\n").split("\0")
        if done.returncode != 0 or len(parts) != 4:
            return None
    selector, sha, committed, subject = parts
    stamp = re.search(r"@\{(\d+)\}$", selector)
    at = int(stamp.group(1)) if stamp else int(committed)
    record = (state.get("moved") or {}).get(base) or {}
    prs = record.get("prs") if record.get("sha") == sha else None
    merged = REVIEW_MERGE.match(subject)
    if prs and len(prs) > 1:
        by = "a batch of " + ", ".join(f"#{one}" for one in prs)
    elif prs:
        by = f"review #{prs[0]}"
    elif merged:
        by = f"review #{merged.group(1)}"
    else:
        by = f"a direct commit, {sha[:7]} {subject[:60]}"
    return f"{base} last moved {minutes(max(0, now - at))} ago, at {clock(at, now)}, by {by}"


def describe(desk, repo, checkout, state, now, count, base="main"):
    """
    The merge queue's view of the project's checks: `slots`, a line for each check slot with what holds it, where
    `late` marks a check past its usual time; `waiting`, a line for each check that waits for a slot, in the order
    they start; `checks`, by review, its check that runs, with when it began, its tests, and whether it's `late`, or
    else the one that waits, with its place in line; and `moved`, the base's last move, or None.
    """
    running = desk.checks(("running",), repo)
    # The order lib/branch_watch.py's start_queued starts them in.
    queued = sorted(desk.checks(("queued",), repo), key=lambda row: (bool(row.get("recheck")), row["id"]))
    usual = usual_seconds(desk, repo) if running else None
    held, loose, found = {}, [], {}
    for row in running:
        slot, tests = log_facts(row.get("log_path"))
        started = store.epoch_of(row["started_at"]) if row.get("started_at") else now
        said, late = running_text(max(0, now - started), usual)
        text = f"{who(row, state)} {kind_of(row, state)}, {said}" + (f", {tests}" if tests else "")
        one = {"text": text, "late": late}
        counted = re.match(r"(\d+)/(\d+) ", tests or "")
        check = {"state": "running", "since": int(started), "late": late,
                 **({"attempt": row["attempt"]} if row["attempt"] > 1 else {}),
                 **({"usual": int(usual)} if usual is not None else {}),
                 **({"done": int(counted[1]), "total": int(counted[2])} if counted else {})}
        for number in reviews_of(row, state):
            found[number] = check
        if slot is not None and slot not in held:
            held[slot] = one
        else:
            loose.append(one)
    for one in loose:
        held[next(slot for slot in range(1, len(held) + 2) if slot not in held)] = one
    slots = [{"text": f"check slot {slot}: {held[slot]['text']}", "late": held[slot]["late"]} if slot in held
             else {"text": f"check slot {slot}: free", "late": False}
             for slot in sorted(set(range(1, count + 1)) | set(held))]
    asked = desk.checks_asked([row["id"] for row in queued])
    waiting = []
    for place, row in enumerate(queued, 1):
        text = f"check waiting {place} of {len(queued)}: {who(row, state)} {kind_of(row, state)}"
        if row["id"] in asked:
            text += f", asked {clock(store.epoch_of(asked[row['id']]), now)}"
        if row.get("wait_gate") and row["wait_gate"] != "slot" and row.get("wait_reason"):
            text += f", waits for {row['wait_reason']}"
        waiting.append(text)
    for place, row in enumerate(queued, 1):
        for number in reviews_of(row, state):
            found.setdefault(number, {"state": "queued", "place": place, "of": len(queued)})
    return {"slots": slots, "waiting": waiting, "checks": found,
            "moved": moved(checkout, state, base, now) if checkout else None}
