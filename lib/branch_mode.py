"""What keeps a run out of the worktree that has its branch checked out, and a Branch mode run out of its project's one
checkout, `../<repo>-agent-1`.

In both worktree modes, the dispatcher asks before it starts an agent or fix run whether a worktree has the run's branch
checked out and can't take it: an interactive session that `agent-desk start` handed it to lives, or it's the main
checkout. Git checks a branch out in one worktree only, so the run waits in Queued until the session ends or the main
checkout moves to another branch. lib/pool.sh's desk_pool_taken stops a run that started anyway.

The dispatcher also asks before it starts an agent, chore, or fix run of a project in Branch mode, so a run that can't have
the checkout waits in Queued with the reason on its card. lib/pool.sh's desk_pool_pick refuses the checkout for the
same reasons, and in Branch mode it stops the run instead of making a worktree of its own and copying the seeds.

A run whose branch a worktree has checked out works there, so the one checkout doesn't hold it back. Otherwise the
checkout holds a run back while an interactive session that `agent-desk start` handed it to lives, while a process outside the
dispatcher's runs holds its pool lock or works in it, while it has uncommitted changes to tracked files or commits on
no branch, while git can't read either, and while a folder at its path isn't a worktree of the main checkout. A merge in
progress doesn't hold a run back: the run aborts it, the way lib/pool.sh's desk_pool_refusal does.
"""

import os
import re
import subprocess
from pathlib import Path

import pool_hold
import store

# How many changed files a reason names before it counts the rest.
NAMED_FILES = 3


def checkout_path(main):
    """The project's one checkout in Branch mode, pooled worktree 1 beside the main checkout."""
    main = Path(main)
    return main.parent / f"{main.name}-agent-1"


class GitError(Exception):
    """A git command that failed, with the last line of its error."""


def read(*args, cwd):
    """A git command's output. Raises GitError when it fails."""
    done = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True)
    if done.returncode:
        raise GitError((done.stderr.strip().splitlines() or [f"git {args[0]} exited {done.returncode}"])[-1])
    return done.stdout


def git(*args, cwd):
    """A git command's output, or None when it fails."""
    try:
        return read(*args, cwd=cwd)
    except GitError:
        return None


def worktrees(main):
    """Each worktree git lists for the main checkout, by path, with the branch it has checked out or None."""
    found, path = {}, None
    for line in (git("worktree", "list", "--porcelain", cwd=main) or "").splitlines():
        if line.startswith("worktree "):
            path = line.removeprefix("worktree ")
            found[path] = None
        elif line.startswith("branch refs/heads/") and path is not None:
            found[path] = line.removeprefix("branch refs/heads/")
    return found


def branch_of(desk, request):
    """The branch a request's run works on, or None for a chore, which cuts a new one, or for a review the store
    lacks."""
    kind, target = request["kind"], request["target"]
    if kind == "agent" and target.isdigit():
        return f"agent/issue-{target}"
    if kind == "chore":
        return None
    try:
        review = desk.item(request["project"], int(target.removeprefix("pr-")), "review")
    except (ValueError, store.StoreError):
        return None
    return review.get("headRefName")


def process(pid):
    """A process on one line: its PID, its command line cut to 120 characters, and the last part of its cgroup, as
    lib/common.sh's desk_process_report prints it."""
    try:
        command = Path(f"/proc/{pid}/cmdline").read_bytes().replace(b"\0", b" ").decode(errors="replace").strip()
    except OSError:
        command = ""
    command = re.sub(r"[\n\t\r]", " ", command)
    if len(command) > 120:
        command = command[:119] + "…"
    try:
        cgroup = next((line.removeprefix("0::") for line in Path(f"/proc/{pid}/cgroup").read_text().splitlines()
                       if line.startswith("0::")), "")
    except OSError:
        cgroup = ""
    leaf = cgroup.rstrip("/").rsplit("/", 1)[-1]
    return " ".join(part for part in (str(pid), command, f"({leaf})" if leaf else "") if part)


def lock_holder(main):
    """The PID of the process that holds the checkout's pool lock, as /proc/locks lists it, or None."""
    try:
        inode = (Path(main) / ".git" / "agent-desk-pool" / "1.lock").stat().st_ino
        lines = Path("/proc/locks").read_text().splitlines()
    except OSError:
        return None
    for line in lines:
        fields = line.split()
        # A line whose second field is `->` is a process that waits for the lock.
        if len(fields) >= 6 and fields[1] == "FLOCK" and fields[5].rsplit(":", 1)[-1] == str(inode):
            return int(fields[4]) if fields[4].isdigit() else None
    return None


def worker(path):
    """The PID of a process whose working folder is the checkout or under it, or None."""
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit() or int(entry.name) == os.getpid():
            continue
        try:
            cwd = os.readlink(entry / "cwd")
        except OSError:
            continue
        if cwd == str(path) or cwd.startswith(f"{path}/"):
            return int(entry.name)
    return None


def changes(path):
    """The tracked files the checkout changed and didn't commit. Raises GitError when git can't tell."""
    status = read("status", "--porcelain", "--untracked-files=no", cwd=path)
    return [line[3:].split(" -> ")[-1] for line in status.splitlines() if len(line) > 3]


def named(files):
    """Changed files as a reason names them: the first NAMED_FILES, then how many more."""
    shown = ", ".join(files[:NAMED_FILES])
    return shown if len(files) <= NAMED_FILES else f"{shown}, and {len(files) - NAMED_FILES} more"


def taken(main, branch):
    """Why a run on `branch` can't have the worktree that has it checked out, or None when it can or none has it: what
    the run waits for, as its card shows it after "waits for", and a clause for the journal."""
    if branch is None:
        return None
    path = next((path for path, has in worktrees(main).items() if has == branch and Path(path).is_dir()), None)
    if path is None:
        return None
    if Path(path).samefile(main):
        return (f"you to switch the main checkout, {main}, to another branch: it has {branch} checked out",
                f"the main checkout, {main}, has {branch} checked out")
    pid = pool_hold.session(main, path)
    if pid is None:
        return None
    holder = f"an interactive session ({process(pid)})"
    return f"{holder} that holds {path}", f"{holder} holds {path}"


def refusal(main, branch):
    """Why a run on `branch` can't have the project's one checkout yet, as a clause that follows "branch mode: " on
    its card, or None when it can."""
    path = checkout_path(main)
    listed = worktrees(main)
    if branch is not None and branch in listed.values():
        return None
    if not path.exists():
        return None
    if str(path) not in listed:
        return f"{path} isn't a worktree of {main}"
    pid = pool_hold.session(main, path)
    if pid is not None:
        return f"an interactive session ({process(pid)}) holds {path}"
    pid = lock_holder(main)
    if pid is not None:
        return f"{process(pid)} holds {path}"
    pid = worker(path)
    if pid is not None:
        return f"{process(pid)} works in {path}"
    if git("rev-parse", "--path-format=absolute", "--git-common-dir", cwd=path) is None:
        # The run makes a worktree git can't read again from the seeds, in the same place.
        return None
    try:
        files = changes(path)
        loose = read("rev-list", "-1", "HEAD", "--not", "--branches", "--remotes", cwd=path).strip()
    except GitError as error:
        return f"git can't read the changes in {path}: {error}"
    if files and git("rev-parse", "-q", "--verify", "MERGE_HEAD", cwd=path) is None:
        return f"{path} has uncommitted changes to {named(files)}"
    if loose:
        return f"{path} has commits on no branch"
    return None
