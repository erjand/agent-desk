"""What lib/merges.py starts once a tick moved main in the main checkout itself, after it lets go of the queue's lock.

In agent-desk's own checkout, after_landing writes current bytecode for lib/, which no `python3 -B` script writes, and
restarts each running service whose code the merges changed. It then starts the sync in a transient unit of its own,
agent-desk-sync-<owner>__<repo>.service, and returns without waiting for it, unless a program in `sync.skipWhile` runs
in the main checkout. The unit runs `python3 landing.py sync`, which runs the config's `sync.run` there, then its
`worktree.prune`, which trims what the build left stale in the seeds. lib/merges.py passes in the git helpers it reads
the checkout with, so this module imports nothing from it.

While the sync runs, and after a `sync.run` that failed or stopped before it ended, the merge queue lands nothing and
the dispatcher starts no check of the project, and no agent, chore, or fix run of a project with seeds, as sync_hold
tells them. The tick takes the sync's lock before it moves main. It notes the sync as starting before it lets go of the
lock, and the unit takes the lock once the tick lets go, so no check starts on a main the sync hasn't built. A later
sync that passes ends the hold. retry serves `agent-desk merges sync`, which runs the sync again in the foreground, and
`agent-desk merges resume`, which ends the hold without it.
"""

import ast
import fcntl
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

from config import lookup, read as read_config
from run_units import CARRIED_ENV, PRIORITY, SLICE

# The module the dispatcher's serve process starts from; dispatcher_code finds the lib/ files it runs.
DISPATCHER = "dispatch"
DISPATCH_UNIT = "agent-desk-dispatch.service"
# The folders the web page's server runs from, whose change in agent-desk's own checkout restarts it.
WEB_CODE = ("web/", "inbox/hooks/")
WEB_UNIT = "agent-desk-web.service"
# How long, in seconds, the main checkout's lib/ gets to compile after a landing.
COMPILE_WAIT = 120
# The files in the main checkout's .git that say whether its sync runs: a lock the sync holds while it runs, and what
# the newest sync.run runs or how it failed.
SYNC_LOCK = "agent-desk-sync.lock"
SYNC_STATE = "agent-desk-sync.json"
# The config's commands a landing runs in the main checkout, in order. Only a failed sync.run holds the queue.
SYNC_KEYS = ("sync.run", "worktree.prune")
# How long, in seconds, the sync's unit gets to take the sync's lock after the tick started it. Until then the note that
# the sync starts holds the queue and the checks as a running sync does, and after it as one that stopped.
START_WAIT = 120


def running_in(folder, programs):
    """The first of `programs` running with `folder` as its working directory, or None."""
    for name in programs:
        if not isinstance(name, str) or not name.strip():
            continue
        found = subprocess.run(["pgrep", name], capture_output=True, text=True)
        for pid in found.stdout.split():
            try:
                if os.readlink(f"/proc/{pid}/cwd") == str(folder):
                    return name
            except OSError:
                continue
    return None


def runs_from(files, code):
    """Whether any of `files` is one of `code`'s files, or lies in one of its folders, which end in a slash."""
    return any(name == part or (part.endswith("/") and name.startswith(part)) for name in files for part in code)


def dispatcher_code(checkout):
    """
    The files the dispatcher runs from in `checkout`: lib/dispatch.py and each lib/ module it imports, directly or
    through other lib/ modules, as its source in the checkout names them.
    """
    lib = Path(checkout) / "lib"
    seen, todo = set(), [DISPATCHER]
    while todo:
        name = todo.pop()
        path = lib / f"{name}.py"
        if name in seen or not path.is_file():
            continue
        seen.add(name)
        try:
            tree = ast.parse(path.read_text(), str(path))
        except (OSError, SyntaxError, ValueError):
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                todo.extend(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and not node.level and node.module:
                todo.append(node.module.split(".")[0])
    return tuple(sorted({f"lib/{name}.py" for name in seen | {DISPATCHER}}))


def services(checkout):
    """
    Each service a landing in `checkout` restarts, the files or folders it runs from, and the command that installs it
    again.
    """
    return ((DISPATCH_UNIT, dispatcher_code(checkout), "agent-desk dispatch install"),
            (WEB_UNIT, WEB_CODE, "agent-desk web on"))


def compile_lib(lib, say, run=subprocess.run):
    """
    Writes current bytecode for each module in `lib` to its __pycache__, which every `python3 -B` the desk starts reads
    and none writes. compileall skips a module whose bytecode is current and replaces a file atomically, so a script
    starting meanwhile reads old bytecode or new. A failure says one line and lets the caller go on.
    """
    try:
        done = run([sys.executable, "-m", "compileall", "-q", "-l", str(lib)], capture_output=True, text=True,
                   stdin=subprocess.DEVNULL, timeout=COMPILE_WAIT)
    except (OSError, subprocess.SubprocessError) as problem:
        say(f"Couldn't compile {lib}: {problem}")
        return
    if done.returncode != 0:
        said = next((line for line in (done.stdout + done.stderr).splitlines() if line.strip()), "no output")
        say(f"Couldn't compile {lib}: {said.strip().removeprefix('*** ')}")


def sync_files(checkout):
    """The main checkout's sync lock and the file that says what its newest sync.run runs or how it failed."""
    folder = Path(checkout) / ".git"
    return folder / SYNC_LOCK, folder / SYNC_STATE


def sync_commands(config):
    """The config's commands a landing runs in the main checkout, as (key, command), in SYNC_KEYS' order."""
    return [(key, command) for key, command in ((key, lookup(config, key)) for key in SYNC_KEYS)
            if isinstance(command, str) and command.strip()]


def claim_sync(checkout, wait=True):
    """
    Takes the main checkout's sync lock, waiting while a sync holds it unless `wait` is off, and returns the open file
    that holds it, which the caller closes once the sync ends, or None when another holds it and `wait` is off.
    """
    handle = open(sync_files(checkout)[0], "a", encoding="utf-8")
    try:
        fcntl.flock(handle, fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))
    except BlockingIOError:
        handle.close()
        return None
    return handle


def sync_note(checkout):
    """What the main checkout's sync note says, or {} without one."""
    try:
        saved = json.loads(sync_files(checkout)[1].read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return saved if isinstance(saved, dict) else {}


def sync_hold(checkout, now=time.time):
    """
    What holds the merge queue and the project's checks, or None: `running` while a sync holds the main checkout's
    sync lock, or while the unit the tick started has had START_WAIT to take it, with the command and when it started,
    and `failed` once a sync.run exited non-zero, stopped before it ended, or its unit never started, with the command,
    when it started, its exit code, and `log`, where its output went. Testers take the lock shared, so two of them
    never see each other as a sync.
    """
    lock = sync_files(checkout)[0]
    saved = sync_note(checkout)
    started = {key: saved[key] for key in ("command", "at") if key in saved} \
        if saved.get("state") in ("running", "starting") else {}
    try:
        with open(lock, encoding="utf-8") as handle:
            fcntl.flock(handle, fcntl.LOCK_SH | fcntl.LOCK_NB)
    except BlockingIOError:
        return {"state": "running", **started}
    except OSError:
        pass
    at = saved.get("at")
    if saved.get("state") == "starting" and isinstance(at, (int, float)) and 0 <= now() - at < START_WAIT:
        # The tick let go of the lock, and the unit it started hasn't taken it yet.
        return {"state": "running", **started}
    if saved.get("state") in ("running", "starting"):
        # The lock is free, so the sync that wrote this ended without saying how, as when its unit was stopped.
        return {**saved, "state": "failed", "stopped": True}
    return saved if saved.get("state") == "failed" else None


def hold_wait(hold):
    """
    What a check or run that a sync_hold `hold` keeps waiting waits for, as its card reads it after "waits for", and
    what holds it, as the journal says it.
    """
    if hold["state"] == "running":
        return "main checkout sync", "the main checkout's sync runs"
    return "the failed main checkout sync", "the main checkout's sync failed"


def note_sync(checkout, saved):
    """Writes what the newest sync.run runs or how it failed, or removes the file once it passed, with None."""
    path = sync_files(checkout)[1]
    if saved is None:
        path.unlink(missing_ok=True)
        return
    temporary = path.with_suffix(".new")
    temporary.write_text(json.dumps(saved) + "\n", encoding="utf-8")
    temporary.replace(path)


def own_unit(cgroup="/proc/self/cgroup"):
    """The systemd service this process runs in, as its cgroup's last part names it, or None outside one."""
    try:
        lines = Path(cgroup).read_text(encoding="utf-8").splitlines()
    except OSError:
        return None
    path = next((line.removeprefix("0::") for line in lines if line.startswith("0::")), "")
    leaf = path.rstrip("/").rsplit("/", 1)[-1]
    return leaf if leaf.endswith(".service") else None


def sync_unit(project):
    """The transient unit a project's sync runs in, the same for each one, so two never run at once."""
    return f"agent-desk-sync-{re.sub(r'[^A-Za-z0-9_.-]+', '-', project.replace('/', '__'))}.service"


def log_of(unit, at):
    """Where the output of a sync that started at `at` in `unit` went: the journal command that shows it."""
    if unit is None:
        return "the terminal of the agent-desk command that ran it"
    return f"journalctl --user -u {unit} --since '{time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(at))}'"


def hold_said(hold):
    """One line on what holds the queue and the checks, as the board and `agent-desk merges` show it."""
    command = f"`{hold['command']}`" if hold.get("command") else "the sync"
    since = time.strftime("%H:%M", time.localtime(hold["at"])) if isinstance(hold.get("at"), int) else None
    if hold["state"] == "running":
        return f"{command} runs in the main checkout{f' since {since}' if since else ''}, so the merge queue and the " \
            "checks wait for it"
    how = f"couldn't start: {hold['unstarted']}" if hold.get("unstarted") else "stopped before it ended" \
        if hold.get("stopped") else f"failed with exit code {hold.get('code', '?')}"
    log = f" Its output: {hold['log']}." if hold.get("log") else ""
    return (f"merge queue held: the sync {command} {how}{f' at {since}' if since else ''}, so the queue and the checks "
            f"wait.{log} Run `agent-desk merges sync` to run it again, or `agent-desk merges resume` once the main "
            "checkout is right")


def run_sync(checkout, commands, say, lock, run=subprocess.run, unit=None, now=time.time):
    """
    Runs each of `commands` in the main checkout under `lock`, its main lock, while the caller holds its sync lock, and
    notes how sync.run went: running while it runs, then failed with its exit code and log, or nothing once it passed.
    Returns whether sync.run passed, or True without one.
    """
    passed = True
    said = {"sync.run": ("Ran the sync in {}.", "The sync in {} failed."),
            "worktree.prune": ("Pruned the seeds in {}.", "The prune in {} failed.")}
    for key, command in commands:
        started = int(now())
        if key == "sync.run":
            note_sync(checkout, {"state": "running", "command": command, "at": started, "log": log_of(unit, started)})
        # flock -o keeps the lock from the build servers and games the sync leaves running.
        done = run(["flock", "-o", str(lock), "bash", "-c", command], cwd=checkout, stdin=subprocess.DEVNULL)
        say(said[key][0 if done.returncode == 0 else 1].format(checkout))
        if key == "sync.run":
            passed = done.returncode == 0
            note_sync(checkout, None if passed else {
                "state": "failed", "command": command, "at": started, "code": done.returncode,
                "log": log_of(unit, started)})
    return passed


def retry(mode, checkout, queue_lock, lock, say, run=subprocess.run):
    """
    `agent-desk merges sync`, which runs sync.run and worktree.prune in the main checkout again whatever runs there,
    and `resume`, which ends the hold of a failed sync without running it. Waits for a tick under way, and refuses
    while a sync runs. Returns the exit status.
    """
    checkout = Path(checkout).resolve()
    with open(queue_lock, "w", encoding="utf-8") as queue:
        fcntl.flock(queue, fcntl.LOCK_EX)
        claim = claim_sync(checkout, wait=False)
    if claim is None:
        say(f"A sync runs in {checkout} already.")
        return 1
    try:
        if mode == "resume":
            note_sync(checkout, None)
            say("The merge queue and the checks go on.")
            return 0
        commands = sync_commands(read_config(checkout))
        if not commands:
            note_sync(checkout, None)
            say(f"{checkout}'s config has no sync.run or worktree.prune to run.")
            return 0
        return 0 if run_sync(checkout, commands, say, lock, run, own_unit()) else 1
    finally:
        claim.close()


def start_sync(checkout, project, commands, lock, say, run=subprocess.run, now=time.time):
    """
    Starts the sync of `project` in sync_unit's transient unit, which runs `python3 landing.py sync` in the main
    checkout and doesn't wait for it. Notes the sync as starting first, while the caller still holds the sync's lock, so
    the hold lasts from the moment the caller lets go until the unit takes the lock. A unit that can't start leaves a
    failed sync.run's hold, or none without a sync.run, as a failed prune does.
    """
    unit = sync_unit(project)
    started = int(now())
    command = dict(commands).get("sync.run")
    note_sync(checkout, {"state": "starting", "at": started, "unit": unit, "log": log_of(unit, started),
                         **({"command": command} if command else {})})
    env = {name: os.environ[name] for name in CARRIED_ENV if os.environ.get(name)}
    env["GH_REPO"] = project
    args = ["systemd-run", "--user", "--unit", unit, "--slice", SLICE, "--collect", "--quiet", "--description",
            f"agent-desk sync of {project}", "--working-directory", str(checkout)]
    for setting in PRIORITY:
        args += ["-p", setting]
    for name, value in env.items():
        args += ["--setenv", f"{name}={value}"]
    args += ["--", sys.executable, "-B", str(Path(__file__).resolve()), "sync", str(checkout), str(lock)]
    try:
        done = run(args, capture_output=True, text=True, stdin=subprocess.DEVNULL)
        problem = None if done.returncode == 0 else (done.stderr or done.stdout or "").strip() or \
            f"systemd-run exited with {done.returncode}"
    except OSError as error:
        problem = str(error)
    if problem is None:
        say(f"Started the sync of {project} in {unit}.")
        return unit
    say(f"Couldn't start the sync of {project} in {unit}: {problem}")
    note_sync(checkout, {"state": "failed", "command": command, "at": started, "unstarted": problem}
              if command else None)
    return None


def run_unit_sync(checkout, lock, say=lambda line: print(line, flush=True), unit=None):
    """
    What the sync's unit runs: waits for the tick to let go of the sync's lock, then runs the config's sync.run and
    worktree.prune under it, unless the note no longer says the sync starts, as when `agent-desk merges sync` ran it
    meanwhile. Returns the exit status.
    """
    checkout = Path(checkout).resolve()
    claim = claim_sync(checkout)
    try:
        if sync_note(checkout).get("state") != "starting":
            say(f"Another sync ran in {checkout} meanwhile, so this one runs nothing.")
            return 0
        note_sync(checkout, None)
        return 0 if run_sync(checkout, sync_commands(read_config(checkout)), say, lock, unit=unit or own_unit()) \
            else 1
    finally:
        claim.close()


def after_landing(checkout, landed, say, names, worktree_of, lock, project, desk_root=None, run=subprocess.run,
                  start=None):
    """
    Once main moved in the main checkout itself: in agent-desk's own checkout, writes lib/'s bytecode and restarts each
    active service whose code the merges changed, and in any project starts the sync of `project` in a unit of its own
    unless a program in sync.skipWhile runs there.
    `landed` holds each landing as (base, old, new). `names` and `worktree_of` are lib/merges.py's git helpers of those
    names, and `lock` is the main checkout's lock, which the sync holds. The caller holds the sync lock, and the unit
    takes it once the caller lets go.
    """
    checkout = Path(checkout).resolve()
    moved = [(old, new) for base, old, new in landed if worktree_of(checkout, base) == checkout]
    if not moved:
        return
    old, new = moved[0][0], moved[-1][1]
    desk_root = Path(desk_root or Path(__file__).resolve().parent.parent).resolve()
    changed = names(checkout, old, new) if checkout == desk_root else set()
    if checkout == desk_root:
        compile_lib(checkout / "lib", say, run)
    for unit, code, install in services(checkout) if changed else ():
        if not runs_from(changed, code):
            continue
        active = run(["systemctl", "--user", "--quiet", "is-active", unit], capture_output=True)
        if active.returncode == 0:
            restarted = run(["systemctl", "--user", "restart", unit], capture_output=True)
            say(f"Restarted {unit}." if restarted.returncode == 0 else f"Couldn't restart {unit}; run {install}.")
    config = read_config(checkout)
    commands = sync_commands(config)
    if not commands:
        return
    skip = lookup(config, "sync.skipWhile")
    busy = running_in(checkout, skip if isinstance(skip, list) else [])
    if busy:
        say(f"Skipped the sync: {busy} is running in {checkout}.")
        return
    (start or start_sync)(checkout, project, commands, lock, say)


def main(argv):
    if len(argv) != 3 or argv[0] != "sync":
        print("usage: python3 landing.py sync <main checkout> <main lock>", file=sys.stderr)
        return 2
    return run_unit_sync(argv[1], argv[2])


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
