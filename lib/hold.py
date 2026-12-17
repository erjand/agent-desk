"""Says which new agent-desk runs the dispatcher starts on this machine:

    python3 hold.py set running | manual | held  Auto, Manual, or holds new runs, for every project
    python3 hold.py set running | manual | held <owner/repo>
                                                 Auto, Manual, or Hold for one project, leaving the others as they are
    python3 hold.py resume                       goes back to Auto or Manual, as the desk was before Hold; exits 1
                                                 and changes nothing when the desk isn't on Hold
    python3 hold.py status                       prints {"state", "since", "before", "picked", "pickedRuns",
                                                 "projects", "slots", "usageLimit", "account", "apiBudget"} as JSON
    python3 hold.py running                      prints the runs working in the dispatcher's units as JSON
    python3 hold.py start <n> [<owner/repo>]     picks issue n for Manual, ahead of the unpicked in the start order;
                                                 on Hold it picks for Resume into Manual
    python3 hold.py start-runs <run>...          picks requests the dispatcher holds, by their ids in the store, for
                                                 Manual; on Hold, for Resume into Manual
    python3 hold.py spend <n>                    drops issue n's pick once its run claims it
    python3 hold.py unpick <n> [<owner/repo>]    drops issue n's pick and those of its agent requests that wait, so
                                                 its run waits for Start again; exits 1 when the issue has no pick
    python3 hold.py unpick --all [<owner/repo>]  drops every pick, or one project's, and prints how many
    python3 hold.py held [fix|codex]             exits 0 unless GH_REPO's project runs. With fix, Manual counts as
                                                 running so the merge queue's fixes can wait in Queued for Start.
                                                 With neither argument, Claude's usage limit and budget hold too.
    python3 hold.py slots [<owner/repo>]         prints each project's slots, or one's, with its config's and its
                                                 overrides, and `-` for a gpu count left unset
    python3 hold.py slots [<owner/repo>] <kind>=<n>... [worktree=worktrees|branch]
                                                 overrides a project's slots of each kind named, or the current
                                                 project's, and its worktree mode; a value equal to its config's
                                                 drops that override
    python3 hold.py slots [<owner/repo>] --reset [<kind>|worktree...]
                                                 drops a project's slot and worktree mode overrides, or those named
    python3 hold.py pool-size <owner/repo> <checkout>
                                                 prints how many worktrees the project's pool may hold: 1 in Branch
                                                 mode, and otherwise its agent, chore, and fix slots added up, with
                                                 the overrides, and at least 1
    python3 hold.py worktree-mode <owner/repo> <checkout>
                                                 prints the project's worktree mode, `worktrees` or `branch`, with
                                                 the override `agent-desk slots` sets

Auto starts runs. Manual starts an agent, fix, or chore run only once you press Start on its row in Queued, however
it got there: an agent-ready label, Retry, Continue, a comment sent to the agent, Fix, a chore's Start Now, and the merge
queue's fixes each ask for a run that waits for Start, and the chore timer starts nothing. Start on an issue's row
picks the issue, which a fresh start of it needs, and every request its row shows, by id in `picked_runs`. Unpick
drops an issue's pick and those of its agent requests that still wait. A project that goes to Auto, by Auto or by a
Resume into Auto, drops its picks, so a Start pressed before can't start the issue the next time the project is in
Manual; Hold and Manual keep them, so Start on Hold still carries into Manual on Resume. Held, the runs working go on
and no new ones start, though the dispatcher still starts the branch checks of the runs working, so they can finish.
The dispatcher holds each request until its project's mode lets it start, before the request takes a slot or claims
anything, so in Manual a request nobody picked waits there until Start picks it.

Each project can have a mode of its own, kept in `projects` by repository; one without takes the desk's `state`.
Setting a mode for every project drops those, and Hold for every project keeps them in `before_projects`, so Resume
gives each project back its own.

`slots` keeps, by repository, the slot counts `agent-desk slots` sets over a project's `.agent-desk.json`, which
lib/run_units.py's slots_of lays over the config's, and under `worktree` the worktree mode it sets over the config's
`worktree.mode`, which run_units.worktree_mode reads. Mode changes and Resume leave them alone. Every change to the state
reads it afresh under a lock, so two changes at once never write back a state the other has changed since.
`issueRunners` keeps each project's choice of Claude Code, Codex, or Local for headless agent runs, and
`issueModels` its choice of Claude model, which lib/models.py lays over every Claude run's model from `models`. Each
one's CLI branch, `issue-runner` or `issue-model`, prints a project's choice with its repository alone, and with a
choice and one or more repositories sets it for each, `default` dropping it.
"""

import fcntl
import json
import os
import re
import sqlite3
import sys
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

STATE = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state") / "agent-desk"
HOLD = STATE / "hold.json"
LOCK = STATE / "hold.lock"
# The store whose start order Start moves an issue in; None is the desk's own, and a test names one of its own.
STORE = None
STATES = ("running", "manual", "held")
# The states new runs start in, which Hold goes back to on Resume.
MODES = ("running", "manual")
# The fields of the state keyed by project, each with what it holds of the project, as `agent-desk project remove`
# and `rename` report it.
PROJECT_FIELDS = {"projects": "its mode", "before_projects": "its mode before Hold", "slots": "its slot overrides",
                  "issueRunners": "its issue runner override", "issueModels": "its Claude model override"}
ISSUE_RUNNERS = ("claude", "codex", "local")
# The Claude Code aliases a project's model override takes, each passed to `claude --model` as it is.
ISSUE_MODELS = ("fable", "opus", "sonnet", "haiku")
REPO = r"[\w.-]+/[\w.-]+"
# Who a request or check that Hold keeps waiting waits for, as its card says it after "waiting for", and why, as the
# dispatcher's journal says it.
MODE_WAITS = {"held": ("you to press Resume", "the desk holds new runs")}


def status():
    try:
        data = json.loads(HOLD.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    if data.get("state") not in STATES:
        # The weekly usage limit, which lib/usage.py reads, the account, which lib/account.py reads, and the API
        # budget, which lib/budget.py reads, outlast a state that went missing.
        data = {"state": "running", "since": None,
                **{key: data[key] for key in ("usageLimit", "slots", "account", "apiBudget", "issueRunners", "issueModels")
                   if key in data}}
    # The issues picked for Manual, as owner/repo#n, and the requests, by their run ids in the store.
    data.setdefault("picked", [])
    data.setdefault("picked_runs", [])
    return data


def mode_of(data, repo):
    """The state a project's new runs meet: its own mode or the desk's."""
    return data.get("projects", {}).get(repo, data["state"])


def slot_override(data, repo):
    """The slot counts `agent-desk slots` set for a project, by kind, or none."""
    slots = data.get("slots")
    override = slots.get(repo) if isinstance(slots, dict) else None
    return override if isinstance(override, dict) else {}


def override_of(data, field, choices, repo):
    """A project's choice in `field`, issueRunners or issueModels, or None when it follows its config."""
    saved = data.get(field)
    choice = saved.get(repo) if isinstance(saved, dict) else None
    return choice if choice in choices else None


def set_override(field, choices, repo, choice, *more_repos):
    """Sets or, with `default`, clears the named projects' choice in `field` in one update."""
    if choice not in (*choices, "default"):
        raise ValueError(f"Choose {', '.join(choices)}, or default.")

    def change(data):
        saved = data.get(field)
        chosen = dict(saved) if isinstance(saved, dict) else {}
        for project in (repo, *more_repos):
            if choice == "default":
                chosen.pop(project, None)
            else:
                chosen[project] = choice
        if chosen:
            data[field] = chosen
        else:
            data.pop(field, None)

    update(change)


def issue_runner_override(data, repo):
    """The runner selected for this project, or None when it follows its config."""
    return override_of(data, "issueRunners", ISSUE_RUNNERS, repo)


def save(data):
    """Replaces the state in one step so readers see a complete snapshot."""
    HOLD.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=HOLD.parent, delete=False) as handle:
        pending = Path(handle.name)
        try:
            handle.write(json.dumps(data) + "\n")
            handle.close()
            pending.replace(HOLD)
        finally:
            pending.unlink(missing_ok=True)


@contextmanager
def locked():
    """Holds the state's lock, so one change at a time reads it and writes it back."""
    STATE.mkdir(parents=True, exist_ok=True)
    with open(LOCK, "w", encoding="utf-8") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        yield


def update(change):
    """Reads the state afresh under its lock, applies `change` to it, saves it, and returns it."""
    with locked():
        data = status()
        change(data)
        save(data)
    return data


# The workflow each kind of dispatcher run stands in for, which names a working run on the desk.
DESK_WORKFLOWS = {"agent": "agent", "fix": "fix", "chore": "chores"}


def running():
    """
    The runs working in the dispatcher's units, each with its project, run id, kind, and unit. None on a machine whose
    store holds no runs yet.
    """
    import store
    desk = store.Store(read_only=True)
    try:
        return [{"repo": row["project"], "run": row["id"], "workflow": DESK_WORKFLOWS.get(row["kind"], row["kind"]),
                 "runner": row["kind"], "unit": row["unit"], "desk": True} for row in desk.runs(("running",))]
    finally:
        desk.close()


def set_state(state, now=None, repo=None):
    """
    Moves every project to a state, or with `repo` that one project. Auto drops the picks of each project it moves.
    """
    def move(data):
        if repo is not None:
            data.setdefault("projects", {})[repo] = state
        else:
            move_every(data)
        drop_auto(data, requests)

    def move_every(data):
        if data["state"] != state:
            data["since"] = None if state == "running" else (now or time.strftime("%Y-%m-%dT%H:%M:%S%z"))
            if state == "held" and data["state"] in MODES:
                data["before"] = data["state"]
                if data.get("projects"):
                    data["before_projects"] = dict(data["projects"])
        data["state"] = state
        data.pop("projects", None)
        if state in MODES:
            data.pop("before", None)
            data.pop("before_projects", None)

    requests = picked_requests()
    update(move)


def resume():
    """
    Goes back to Auto or Manual, whichever the desk was in before Hold, and each project to its own. A project back in
    Auto drops its picks, and one back in Manual keeps those Start made on Hold. Returns False and leaves the state
    unsaved when the desk isn't on Hold, which the check under the lock decides, so a mode change from elsewhere can't
    slip in between.
    """
    requests = picked_requests()
    with locked():
        data = status()
        if data["state"] != "held":
            return False
        before = data.get("before", "running")
        projects = {**data.get("before_projects", {}), **data.get("projects", {})}
        data.update(state=before, since=None if before == "running" else time.strftime("%Y-%m-%dT%H:%M:%S%z"))
        for key in ("before", "before_projects", "projects"):
            data.pop(key, None)
        if projects:
            data["projects"] = projects
        drop_auto(data, requests)
        save(data)
    return True


def repo_here():
    """The project the checkout this runs in belongs to, as lib/store.py's repo_here finds it, or "" for none."""
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import store
    try:
        return store.repo_here()
    except store.StoreError:
        return ""


def pick(issue, repo):
    """
    Picks an issue for Manual, so the dispatcher starts its requests until its run claims the issue. On Hold, Resume
    into Manual starts them.
    """
    key = f"{repo}#{issue}"
    update(lambda data: data["picked"].append(key) if key not in data["picked"] else None)


def move_ahead(issue, repo):
    """
    Moves a picked issue in its project's start order to just ahead of the first issue before it that has no pick,
    so the issues Start picked lead the order. Leaves the order alone when every issue before it is picked, when the
    issue has no place in the order, or when the store can't be opened. A busy store gets the retries of
    `store.retry_busy`, and one that stays busy leaves the order alone with a line on stderr.
    """
    import store
    picked = {int(key.rsplit("#", 1)[1]) for key in status()["picked"] if key.rsplit("#", 1)[0] == repo}
    try:
        desk = store.Store(STORE)
    except (store.StoreError, sqlite3.Error):
        return

    def move():
        numbers = [one["number"] for one in desk.order(repo)]
        if issue not in numbers:
            return
        ahead = numbers[:numbers.index(issue)]
        place = next((place for place, number in enumerate(ahead, start=1) if number not in picked), None)
        if place is not None:
            desk.move(repo, issue, place)

    try:
        store.retry_busy(move)
    except sqlite3.OperationalError as error:
        if store.busy(error):
            print(f"agent-desk: Could not move {repo}#{issue} up the start order: {error}", file=sys.stderr)
    except (store.StoreError, sqlite3.Error):
        pass
    finally:
        desk.close()


def waiting_requests(path=None):
    """
    The store's runs that still wait, each with its id, project, kind, and target, or None when the store can't be
    read.
    """
    import store
    try:
        desk = store.Store(path, read_only=True)
    except (store.StoreError, sqlite3.Error):
        return None
    try:
        return [{key: row[key] for key in ("id", "project", "kind", "target")} for row in desk.runs(("requested",))]
    except sqlite3.Error:
        return None
    finally:
        desk.close()


def picked_requests():
    """
    The store's runs that wait, as waiting_requests reads them, while Start has picked any request, and none
    otherwise, so a change to the picks reads the store only when a request pick could drop.
    """
    return waiting_requests() if status()["picked_runs"] else []


def waiting_runs(path=None):
    """
    The ids of the store's runs that still wait, or None when the store can't be read, so a pick of a request that
    started or ended can drop.
    """
    requests = waiting_requests(path)
    return None if requests is None else {one["id"] for one in requests}


def start_runs(runs, waiting=None):
    """
    Picks requests the dispatcher holds, by their run ids, so in Manual it starts each, and on Hold, Resume into Manual
    does. Drops the picks of runs that no longer wait, so the list keeps only live picks.
    Prints how many it picked.
    """
    live = waiting_runs() if waiting is None else waiting

    def pick_runs(data):
        kept = [one for one in data["picked_runs"] if live is None or one in live]
        data["picked_runs"] = kept + [one for one in dict.fromkeys(runs) if one not in kept]
    update(pick_runs)
    print(json.dumps({"picked": len(runs)}))


def spend(issue, repo):
    key = f"{repo}#{issue}"
    update(lambda data: data.update(picked=[one for one in data["picked"] if one != key]))


def drop_picks(data, drops, requests):
    """
    Drops each issue pick that `drops` takes, given the pick's project and issue number, and each pick of a request
    among `requests`, the store's runs that wait, that it takes, given the request's project and the issue an agent
    request is for, or else None. Keeps the request picks when `requests` is None, as when the store can't be read.
    Returns how many issue picks it dropped.
    """
    def issue_drops(key):
        repo, _, number = key.rpartition("#")
        return number.isdigit() and drops(repo, int(number))

    def run_drops(run):
        request = waiting.get(run)
        if request is None:
            return False
        target = request["target"]
        return drops(request["project"], int(target) if request["kind"] == "agent" and target.isdigit() else None)

    kept = [key for key in data["picked"] if not issue_drops(key)]
    dropped = len(data["picked"]) - len(kept)
    data["picked"] = kept
    if requests is not None:
        waiting = {one["id"]: one for one in requests}
        data["picked_runs"] = [run for run in data["picked_runs"] if not run_drops(run)]
    return dropped


def drop_auto(data, requests):
    """Drops the picks of each project the state starts every run in, where a pick means nothing."""
    drop_picks(data, lambda repo, issue: mode_of(data, repo) == "running", requests)


def unpick(issue, repo, requests=None):
    """
    Drops an issue's pick and the picks of its agent requests that wait, so in Manual its run waits for Start again.
    False, changing nothing, when the issue has no pick, as after its run claimed it.
    """
    key = f"{repo}#{issue}"
    found = []
    requests = picked_requests() if requests is None else requests

    def drop(data):
        found.append(key in data["picked"])
        if found[0]:
            drop_picks(data, lambda one, number: one == repo and number == issue, requests)
    update(drop)
    return found[0]


def unpick_all(repo=None, requests=None):
    """
    Drops every pick, or with `repo` that project's, of issues and of requests that wait. Prints how many issue picks
    it dropped.
    """
    dropped = []
    requests = picked_requests() if requests is None else requests
    update(lambda data: dropped.append(drop_picks(data, lambda one, issue: repo is None or one == repo, requests)))
    print(json.dumps({"dropped": dropped[0]}))


def project_config(repo):
    """The project's `.agent-desk.json`, or None for a project this machine's desk lacks."""
    import config
    import run_units
    import store
    checkout = dict(run_units.projects()).get(repo)
    if checkout is None:
        try:
            desk = store.Store(read_only=True)
        except (store.StoreError, sqlite3.Error):
            return None
        try:
            checkout = desk.project_path(repo)
        finally:
            desk.close()
    return config.read(checkout) if checkout else None


def project_slots(repo):
    """The project's slots and, under `worktree`, its worktree mode, as its `.agent-desk.json` sets them, or None for
    a project this machine's desk lacks."""
    import run_units
    configured = project_config(repo)
    if configured is None:
        return None
    return {**run_units.slots_of(configured), "worktree": run_units.worktree_mode(configured)}


def keep_override(data, repo, override):
    """Saves a project's slot overrides into the state, dropping the project, and the field, when none is left."""
    slots = data.setdefault("slots", {})
    if override:
        slots[repo] = override
    else:
        slots.pop(repo, None)
    if not slots:
        data.pop("slots")


def set_slots(repo, counts, configured):
    """
    Overrides a project's slots of each kind in `counts`, keeping its other overrides, and drops each override equal
    to `configured`, its config's count, so the project follows its config there again.
    """
    def change(data):
        override = {**slot_override(data, repo), **counts}
        keep_override(data, repo, {kind: n for kind, n in override.items() if n != configured.get(kind)})
    update(change)


def reset_slots(repo, kinds=()):
    """Drops a project's slot overrides, or with `kinds` those of the kinds named."""
    update(lambda data: keep_override(
        data, repo, {kind: n for kind, n in slot_override(data, repo).items() if kinds and kind not in kinds}))


def shown(count):
    """A slot count as `agent-desk slots` prints it: `-` for a `gpu` count left unset, which caps nothing beyond the
    agent slots."""
    return "-" if count is None else count


def show_slots(repos):
    """Each project's slots of each kind, with its config's count and whether an override sets it, as lines."""
    import run_units
    data = status()
    lines = []
    for repo in repos:
        configured = project_slots(repo) or {**run_units.DEFAULT_SLOTS, "worktree": "worktrees"}
        override = slot_override(data, repo)
        lines.append(repo)
        for kind in run_units.DEFAULT_SLOTS:
            count = override.get(kind, configured[kind])
            lines.append(f"  {kind:<10}{shown(count):>3}   config {shown(configured[kind]):>2}"
                         + ("   override" if kind in override else ""))
        mode = run_units.worktree_mode({"worktree": {"mode": configured["worktree"]}}, override)
        lines.append(f"  {'worktree':<10}{mode}   config {configured['worktree']}"
                     + ("   override" if "worktree" in override else ""))
    return lines


def pool_size(repo, checkout):
    """How many worktrees a project's pool may hold: 1 in Branch mode, where its runs take turns in one checkout, and
    otherwise its agent, chore, and fix slots added up, as the dispatcher counts them with the overrides, and at least
    1, for `agent-desk start` in a project whose slots are all 0."""
    import config
    import run_units
    configured, override = config.read(checkout), slot_override(status(), repo)
    if run_units.worktree_mode(configured, override) == "branch":
        return 1
    slots = run_units.slots_of(configured, override)
    return max(1, sum(slots[kind] for kind in run_units.CHECKOUT_KINDS))


def worktree_mode(repo, checkout):
    """A project's worktree mode, `worktrees` or `branch`, from its config and the override `agent-desk slots`
    sets."""
    import config
    import run_units
    return run_units.worktree_mode(config.read(checkout), slot_override(status(), repo))


def slots_main(args):
    """`agent-desk slots`: prints, sets, or drops a project's slot overrides. Returns the exit status."""
    import run_units
    kinds = (*run_units.DEFAULT_SLOTS, "worktree")
    repo = args.pop(0) if args and re.fullmatch(REPO, args[0]) else None
    if not args:
        repos = [repo] if repo else list(dict.fromkeys(
            [name for name, _ in run_units.projects()] + sorted(status().get("slots", {}))))
        if repo and project_slots(repo) is None:
            print(f"agent-desk: {repo} is no project on this machine's desk.", file=sys.stderr)
            return 1
        print("\n".join(show_slots(repos)) or "No projects on this machine's desk.")
        return 0
    reset = args[0] == "--reset"
    names = args[1:] if reset else []
    pairs = [] if reset else [one.partition("=") for one in args]
    counts = {kind: n for kind, _, n in pairs}
    wrong = [one for one in names if one not in kinds] if reset else [
        "".join(pair) for pair in pairs if pair[0] not in kinds or not pair[1]
        or not (pair[2] in run_units.WORKTREE_MODES if pair[0] == "worktree" else pair[2].isdigit())]
    if wrong:
        print(f"agent-desk slots: {' '.join(wrong)}: name a kind of {', '.join(kinds[:-1])}, as <kind>=<n> with n a "
              f"whole number of 0 or more, or set worktree={'|'.join(run_units.WORKTREE_MODES)}.", file=sys.stderr)
        return 2
    repo = repo or repo_here()
    if not repo:
        print("No project here: run this from a checkout of a project agent-desk install recorded, or name one.",
              file=sys.stderr)
        return 1
    if reset:
        reset_slots(repo, tuple(names))
    else:
        configured = project_slots(repo)
        if configured is None:
            print(f"agent-desk: {repo} is no project on this machine's desk.", file=sys.stderr)
            return 1
        set_slots(repo, {kind: n if kind == "worktree" else int(n) for kind, n in counts.items()}, configured)
    print("\n".join(show_slots([repo])))
    return 0


def main(argv):
    if len(argv) == 3 and argv[1] == "set" and argv[2] in STATES:
        set_state(argv[2])
    elif (len(argv) == 4 and argv[1] == "set" and argv[2] in STATES
          and re.fullmatch(REPO, argv[3])):
        set_state(argv[2], repo=argv[3])
    elif len(argv) == 2 and argv[1] == "resume":
        if not resume():
            print("agent-desk: the desk isn't on Hold, so Resume left the mode as it was.", file=sys.stderr)
            return 1
    elif len(argv) == 2 and argv[1] == "status":
        current = status()
        print(json.dumps({**{key: current.get(key) for key in ("state", "since", "before", "picked")},
                          "pickedRuns": current["picked_runs"], "projects": current.get("projects", {}),
                          "slots": current.get("slots", {}), "usageLimit": current.get("usageLimit"),
                          "account": current.get("account", "subscription"),
                          "apiBudget": current.get("apiBudget")}))
    elif len(argv) >= 2 and argv[1] == "slots":
        return slots_main(argv[2:])
    elif len(argv) == 4 and argv[1] == "pool-size" and re.fullmatch(REPO, argv[2]):
        print(pool_size(argv[2], argv[3]))
    elif len(argv) == 4 and argv[1] == "worktree-mode" and re.fullmatch(REPO, argv[2]):
        print(worktree_mode(argv[2], argv[3]))
    elif (len(argv) >= 3 and argv[1] in ("issue-runner", "issue-model")
          and all(re.fullmatch(REPO, repo) for repo in (argv[2], *argv[4:]))):
        field, choices = ("issueRunners", ISSUE_RUNNERS) if argv[1] == "issue-runner" else ("issueModels", ISSUE_MODELS)
        if len(argv) == 3:
            print(override_of(status(), field, choices, argv[2]) or "")
        else:
            try:
                set_override(field, choices, argv[2], argv[3], *argv[4:])
            except ValueError as error:
                print(f"agent-desk: {error}", file=sys.stderr)
                return 2
    elif len(argv) == 2 and argv[1] == "running":
        print(json.dumps(running()))
    elif len(argv) in (3, 4) and argv[1] == "start" and argv[2].isdigit():
        repo = argv[3] if len(argv) == 4 else repo_here()
        if not repo:
            print("No project here: run this from a checkout of a project agent-desk install recorded.", file=sys.stderr)
            return 1
        pick(int(argv[2]), repo)
        move_ahead(int(argv[2]), repo)
    elif len(argv) >= 3 and argv[1] == "start-runs" and all(one.isdigit() for one in argv[2:]):
        start_runs([int(one) for one in argv[2:]])
    elif len(argv) in (3, 4) and argv[1] == "unpick" and argv[2] == "--all" and (
            len(argv) == 3 or re.fullmatch(REPO, argv[3])):
        unpick_all(argv[3] if len(argv) == 4 else None)
    elif len(argv) in (3, 4) and argv[1] == "unpick" and argv[2].isdigit():
        repo = argv[3] if len(argv) == 4 else repo_here()
        if not repo:
            print("No project here: run this from a checkout of a project agent-desk install recorded.", file=sys.stderr)
            return 1
        if not unpick(int(argv[2]), repo):
            print(f"#{argv[2]} in {repo} has no pick: its run claimed it, or Move to Open or Auto dropped it.",
                  file=sys.stderr)
            return 1
    elif len(argv) == 3 and argv[1] == "spend" and argv[2].isdigit():
        repo = os.environ.get("GH_REPO", "")
        if repo:
            spend(int(argv[2]), repo)
    elif len(argv) in (2, 3) and argv[1] == "held" and argv[2:] in ([], ["fix"], ["codex"]):
        current = status()
        repo = os.environ.get("GH_REPO", "")
        state = mode_of(current, repo) if repo else current["state"]
        if state != "running" and not (state == "manual" and argv[2:] == ["fix"]):
            return 0
        if argv[2:] == []:
            import budget
            import usage
            return 0 if usage.holds(current) or budget.holds(current) else 1
        return 1
    else:
        print(__doc__.strip(), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
