"""Records each `agent-desk gpu` call in the store, and lists the waits and holds `agent-desk gpu status` prints.

    python3 gpu_log.py asked <checkout> <exclusive> <asked> [--held-by <names>] [--got <time>]
    python3 gpu_log.py got <call> <time>
    python3 gpu_log.py released <call> <time>
    python3 gpu_log.py status [--hours <n>] [--locks <folder>] [--json]

lib/gpu.sh runs `asked` when a call has to wait for its slots, or once it took them without waiting, and `asked`
prints the call's id; `got` when a waiting call takes its slots; and `released` as the wrapper exits. Times are epoch
seconds with their fractions, as bash's EPOCHREALTIME gives them in any locale, and `<exclusive>` is `true` or
`false`. The call belongs to the run AGENT_DESK_RUN names, and to none when it is unset, as outside a run. `status`
lists the waits of the last day, or of the last `<n>` hours, by checkout, then the time the slots were held in it by
checkout and by project, and with `--json` prints both as one object. `--locks` names the lock folder, whose
gpu.held.<pid> files tell a call that still holds its slots from one killed before it recorded its release.
"""

import json
import os
import sys
import time
from bisect import bisect_left
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from store import Store, StoreError, project_key  # noqa: E402

DAY_HOURS = 24
# The most seconds between the time a gpu.held.<pid> file gives and the `got` of the open call it matches. lib/gpu.sh
# writes the file's whole seconds just before it records the call's slots.
HELD_SLACK = 5


def option(args, name):
    """Takes `name` and the value after it out of `args`, and returns the value, or None when it is absent."""
    if name in args[:-1]:
        at = args.index(name)
        value = args[at + 1]
        del args[at:at + 2]
        return value
    return None


def seconds_of(text):
    """Epoch seconds as bash's EPOCHREALTIME prints them, with the locale's decimal comma or a point."""
    return float(text.replace(",", "."))


def length(seconds):
    """
    A length of time as `agent-desk gpu status` prints it: seconds under a minute, whole minutes under an hour and a
    half, then hours with one decimal.
    """
    if seconds < 60:
        return f"{round(seconds)} s"
    if seconds < 90 * 60:
        return f"{round(seconds / 60)} min"
    return f"{seconds / 3600:.1f} h"


def waits_by_checkout(waits):
    """
    The waits grouped by the checkout each ran in, most queued first: each group's checkout, how many waits, the
    seconds they queued in all, and its longest wait with who held the slots then.
    """
    groups = {}
    for wait in waits:
        group = groups.setdefault(wait["checkout"], {"checkout": wait["checkout"], "count": 0, "queued": 0.0,
                                                     "longest": None})
        group["count"] += 1
        group["queued"] += wait["waited"]
        if group["longest"] is None or wait["waited"] > group["longest"]["waited"]:
            group["longest"] = wait
    return sorted(groups.values(), key=lambda group: (-group["queued"], group["checkout"]))


def window(hours):
    """The window `agent-desk gpu status` reports on, as its lines name it: the day, or a number of hours."""
    return "day" if hours == DAY_HOURS else f"{hours:g} hours"


def status_lines(waits, hours):
    """The lines `agent-desk gpu status` prints about the waits of the last `hours`."""
    groups = waits_by_checkout(waits)
    if not groups:
        return [f"No GPU call waited in the last {window(hours)}."]
    lines = [f"GPU waits in the last {window(hours)}, by checkout:"]
    for group in groups:
        longest = group["longest"]
        lines.append(f"  {Path(group['checkout']).name}: {plural(group['count'], 'wait')},"
                     f" {length(group['queued'])} queued, longest {length(longest['waited'])}"
                     f" behind {longest['held_by'] or 'nobody'}")
    return lines


def plural(count, noun):
    return f"{count} {noun}{'' if count == 1 else 's'}"


def live_holds(locks):
    """
    The calls that hold slots now, from the gpu.held.<pid> files in the lock folder `locks` whose process still runs:
    for each, the folder the process runs in and the whole second it took its slots.
    """
    holds = []
    for path in Path(locks).glob("gpu.held.*"):
        pid = path.name.removeprefix("gpu.held.")
        if not pid.isdigit():
            continue
        try:
            got = int(path.read_text().split()[0])
            holds.append((os.readlink(f"/proc/{pid}/cwd"), got))
        except (OSError, ValueError, IndexError):
            continue
    return holds


def still_held(calls, live):
    """
    The IDs of the open calls that still hold their slots: for each of the `live` holds, the open call from the same
    folder whose `got` lies nearest the hold's, within HELD_SLACK seconds. An open call no live hold matches was killed
    before it recorded its release.
    """
    held = set()
    for folder, got in live:
        near = [call for call in calls
                if call["released"] is None and call["got"] is not None and call["id"] not in held
                and os.path.realpath(call["checkout"]) == folder and abs(call["got"] - got) <= HELD_SLACK]
        if near:
            held.add(min(near, key=lambda call: abs(call["got"] - got))["id"])
    return held


def project_of(call, projects):
    """
    The project whose code a call ran, by its slug: the project whose main checkout's folder name, or the
    `<owner>__<repo>` name a branch check's folder carries, begins the call's folder name, the longest such name
    first, so `game-issue-12` and `org__game-17` belong to `org/game`. A folder no project's name begins belongs to the
    call's run's project, and to None outside a run. The folder comes first because a run may call the GPU from another
    project's checkout, such as an engine's run benchmarking the game.
    """
    folder = Path(call["checkout"]).name
    best = (0, call.get("project"))
    for slug, path in projects:
        for name in {Path(path).name if path else "", project_key(slug)} - {""}:
            if (folder == name or folder.startswith(name + "-")) and len(name) > best[0]:
                best = (len(name), slug)
    return best[1]


def clipped(start, end, since, now):
    """The part of the span from `start` to `end` inside the window from `since` to `now`, or None if none is."""
    start, end = max(start, since), min(end, now)
    return (start, end) if end >= start else None


def held_summary(calls, since, now, live=(), projects=()):
    """
    The time the GPU slots were held between `since` and `now`, from the calls `Store.gpu_holds` lists: the total,
    each checkout's calls, held time, share of the total, exclusive time, and calls still held, the longest held first,
    and each project's checkouts, held time, share, and the time its calls queued behind each project's holds. A call
    still open counts until `now` when one of the `live` holds that `live_holds` lists matches it, and not at all when
    none does.
    """
    live_ids = still_held(calls, live)
    spans = []
    for call in calls:
        is_live = call["id"] in live_ids
        if call["released"] is None and not is_live:
            continue
        released = now if is_live else call["released"]
        ended_wait = released if call["got"] is None else call["got"]
        project = project_of(call, projects)
        group = project.rsplit("/", 1)[-1] if project else Path(call["checkout"]).name
        spans.append({**call, "live": is_live, "group": group,
                      "wait": clipped(call["asked"], ended_wait, since, now) if ended_wait > call["asked"] else None,
                      "hold": None if call["got"] is None else clipped(call["got"], released, since, now)})
    holds = sorted((span for span in spans if span["hold"]), key=lambda span: span["hold"][0])
    total = sum(span["hold"][1] - span["hold"][0] for span in holds)
    checkouts, groups = {}, {}
    for span in spans:
        group = groups.setdefault(span["group"], {"project": span["group"], "checkouts": set(), "held": 0.0,
                                                  "exclusive": 0.0, "behind": {}})
        group["checkouts"].add(span["checkout"])
    for span in holds:
        held = span["hold"][1] - span["hold"][0]
        exclusive = held if span["exclusive"] else 0.0
        entry = checkouts.setdefault(span["checkout"], {
            "checkout": span["checkout"], "project": span["group"], "calls": 0, "held": 0.0, "exclusive": 0.0,
            "still_held": 0})
        entry["calls"] += 1
        entry["still_held"] += span["live"]
        for counted in (entry, groups[span["group"]]):
            counted["held"] += held
            counted["exclusive"] += exclusive
    starts = [span["hold"][0] for span in holds]
    longest = max((span["hold"][1] - span["hold"][0] for span in holds), default=0.0)
    for span in spans:
        if not span["wait"]:
            continue
        begun, ended = span["wait"]
        behind = groups[span["group"]]["behind"]
        for other in holds[bisect_left(starts, begun - longest):bisect_left(starts, ended)]:
            overlap = min(ended, other["hold"][1]) - max(begun, other["hold"][0])
            if other is not span and overlap > 0:
                behind[other["group"]] = behind.get(other["group"], 0.0) + overlap
    for entry in [*checkouts.values(), *groups.values()]:
        entry["share"] = entry["held"] / total if total else 0.0
    for group in groups.values():
        group["checkouts"] = len(group["checkouts"])
        group["behind"] = [{"project": name, "queued": queued} for name, queued in
                           sorted(group["behind"].items(), key=lambda item: (-item[1], item[0]))]
    return {"total": total,
            "checkouts": sorted(checkouts.values(), key=lambda entry: (-entry["held"], entry["checkout"])),
            "projects": sorted((group for group in groups.values() if group["held"] or group["behind"]),
                               key=lambda group: (-group["held"], group["project"]))}


def held_lines(summary, hours):
    """The lines `agent-desk gpu status` prints about the time the slots were held in the last `hours`."""
    if not summary["checkouts"]:
        return [f"No GPU call held a slot in the last {window(hours)}."]
    lines = [f"GPU held in the last {window(hours)}, {length(summary['total'])} in all, by checkout:"]
    for entry in summary["checkouts"]:
        exclusive = f"{length(entry['exclusive'])} exclusive" if entry["exclusive"] else "none exclusive"
        still = f", {entry['still_held']} still held" if entry["still_held"] else ""
        lines.append(f"  {Path(entry['checkout']).name}: {plural(entry['calls'], 'call')},"
                     f" {length(entry['held'])} held, {entry['share']:.0%}, {exclusive}{still}")
    lines.append("GPU held by project, and the time its calls queued behind each project's:")
    for group in summary["projects"]:
        behind = ", ".join(f"{length(item['queued'])} behind {item['project']}" for item in group["behind"])
        lines.append(f"  {group['project']}: {plural(group['checkouts'], 'checkout')}, {length(group['held'])} held,"
                     f" {group['share']:.0%}; queued {behind or 'behind no one'}")
    return lines


def main(argv, environ=os.environ, store=None):
    args = list(argv[1:])
    verb = args.pop(0) if args else ""
    try:
        if verb == "status":
            as_json = "--json" in args
            args = [arg for arg in args if arg != "--json"]
            hours = float(option(args, "--hours") or DAY_HOURS)
            locks = option(args, "--locks")
            if args or not 0 < hours < float("inf"):
                raise ValueError
            store = store or Store(read_only=True)
            now = time.time()
            since = now - hours * 3600
            waits = store.gpu_waits(since)
            held = held_summary(store.gpu_holds(since), since, now, live_holds(locks) if locks else (),
                                [(slug, store.project_path(slug)) for slug in store.projects()])
            if as_json:
                print(json.dumps({"hours": hours, "since": since, "waits": waits_by_checkout(waits), "held": held},
                                 indent=2))
            else:
                print("\n".join(status_lines(waits, hours) + held_lines(held, hours)))
            return 0
        if verb == "asked":
            held_by, got = option(args, "--held-by"), option(args, "--got")
            checkout, exclusive, asked = args
            run = environ.get("AGENT_DESK_RUN", "")
            store = store or Store()
            print(store.gpu_asked(int(run) if run.isdigit() else None, checkout, exclusive == "true",
                                  seconds_of(asked), held_by or None, None if got is None else seconds_of(got)))
            return 0
        if verb in ("got", "released"):
            call, at = args
            store = store or Store()
            (store.gpu_got if verb == "got" else store.gpu_released)(int(call), seconds_of(at))
            return 0
    except ValueError:
        pass
    except StoreError as error:
        print(f"agent-desk: {error}", file=sys.stderr)
        return 1
    print(__doc__.strip(), file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
