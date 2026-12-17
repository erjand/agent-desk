"""Runs one branch check in its systemd unit, which lib/dispatch.py starts:

    python3 checks.py run <check> <main checkout>       tests the check's head merged with its base, and records the
                                                        result
    python3 checks.py stopped <check> <main checkout>   the unit's ExecStopPost: records a check the run left running
                                                        as timed out or failed
    python3 checks.py shrink <owner/repo> <main checkout>
                                                        lib/sweep.sh's step: deletes the project's check slots above
                                                        its check count that no check holds

A check runs in its project's kept worktree for the first check slot no other check holds, a detached worktree under
~/.cache/agent-desk/checks/ named `<owner>__<repo>-slot-<n>`, which keeps its copies of the config's `worktree.seeds`
from one check to the next, so the build tool rebuilds only what changed. The check resets the worktree to its head
and clears every untracked and ignored file outside the seeds, including what a failed merge or an earlier check left,
then merges its base, copies each seed the worktree lacks from the main checkout, runs `worktree.setup` and the
config's `test` command, such as `just test`, then `worktree.prune` and `worktree.teardown`. A slot whose worktree is
missing, or that git can't reset, gets a new worktree with fresh copies of the seeds. A check the unit stopped
before its teardown leaves a mark, and the next check in its slot runs the teardown first, then `worktree.recover`,
which clears what a build stopped part way can leave broken in the seeds, such as Rust's incremental data.

The base is the one base_of names: the base of the branch's open review, the base of the merge-queue batch that made a
merge-queue/ branch, or else main. It merges the base's newest commit and records it on the check, except that a
re-check, which the dispatcher queues when a ready review's base moves, merges the commit of the base it names. Every
step's output goes to the check's log under ~/.local/state/agent-desk/checks/, which ends with the seconds each step
took. A merge conflict ends the check as failed and renamed `merge`, without running the tests, and a setup that fails
ends it as failed and renamed `setup`. A first attempt that fails queues a second of the same head, so a flaky test
counts as failed only when it fails twice; a conflict gets no second attempt, since it would conflict again.

A check whose tree differs only in docs from the tree the newest passed check of its branch tested takes that check's
result without a slot or a step. Each tree is a head merged with the base commit its check merges, so a base that moved
in code still gets tested. The docs are DOCS_PATHS and the config's `docsPaths`, as git pathspecs, and the log names the
check it followed and the files that differ.

The helpers the dispatcher uses to watch the branches sit here too: read_refs lists a checkout's agent/* heads and the
heads of the reviews' bases with one `git for-each-ref`, contains says whether a head's base holds it already, which
leaves nothing to check, and merges_with tries a head against its base with `git merge-tree`, which writes no worktree.
"""

import fcntl
import itertools
import os
import re
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import check_slots  # noqa: E402
import memory  # noqa: E402
import merges  # noqa: E402
import seeds  # noqa: E402
import store  # noqa: E402
from config import lookup, read as read_config  # noqa: E402

LOGS = store.STATE / "checks"
WORK = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "agent-desk" / "checks"
# The base a check merges into a head without an open review, as the PR's test workflow tests the PR merged with its
# base.
BASE = "main"
BRANCHES = "refs/heads/agent/"
# A check's time limit in minutes when the config sets no `testMinutes`, the limit the PR test workflow had.
TEST_MINUTES = 15
# Copies a seed, and copies again when a build in the main checkout deletes files from it during the copy.
SEED = Path(__file__).resolve().parent / "seed.sh"
# How long the config's worktree.teardown may run before it is stopped, as desk_teardown_seconds in lib/common.sh.
TEARDOWN_SECONDS = 60
# The paths in which a check's tree may differ from a tree that passed and still take that check's result, as git
# pathspecs, where `*` matches across folders. A project's `docsPaths` adds more.
DOCS_PATHS = ("*.md", "docs/")
# How many of the files a followed check differs in its log names.
DOCS_NAMED = 10
# The identity of the merge commit a check makes, which never leaves its worktree.
MERGER = ("-c", "user.name=agent-desk", "-c", "user.email=agent-desk@localhost", "-c", "commit.gpgsign=false")
# Resets a kept worktree to the head in $1 and deletes every untracked and ignored file but the seeds, which the
# arguments after it spare as `-e /<seed>`. `reset --hard` first drops a merge that conflicted. Both leave each file
# that already matches alone, so it keeps its time and the build tool sees it unchanged.
RESET = 'git reset -q --hard && git checkout -q --detach --force "$1" && git clean -q -ffdx "${@:2}"'


def log_path(project, check):
    return LOGS / store.project_key(project) / f"{check}.log"


def work_path(project, check):
    """A link a running check keeps to the worktree of the slot it holds, and the folder of an older check's scratch
    worktree."""
    return WORK / f"{store.project_key(project)}-{check}"


def slot_path(project, slot):
    """The kept worktree of one of the project's check slots."""
    return WORK / f"{store.project_key(project)}-slot-{slot}"


def lock_path(project, slot):
    """The file whose lock holds one of the project's check slots."""
    return Path(f"{slot_path(project, slot)}.lock")


def set_up_mark(work):
    """The file a check keeps beside its worktree from its setup until its teardown ends, which tells the next check in
    the slot that a stopped check left the teardown to it."""
    return Path(f"{work}.set-up")


def slot_files(project, slot):
    """One of the project's check slots as its worktree, its lock file, and its set-up mark."""
    work = slot_path(project, slot)
    return work, lock_path(project, slot), set_up_mark(work)


def slots(project):
    """The numbers of the project's check slots with a worktree, a lock file, or a set-up mark in WORK."""
    name = re.compile(rf"{re.escape(store.project_key(project))}-slot-(\d+)(?:\.lock|\.set-up)?")
    try:
        found = os.listdir(WORK)
    except FileNotFoundError:
        return []
    return sorted({int(match.group(1)) for match in map(name.fullmatch, found) if match})


def take_slot(project):
    """
    The first of the project's check slots no other check holds, and the open lock file that holds it. The lock lasts
    until the file and each copy a step's process inherited close, so a build that outlives a stopped check keeps the
    next check out of its slot until it ends.
    """
    WORK.mkdir(parents=True, exist_ok=True)
    for slot in itertools.count(1):
        handle = lock(project, slot)
        if handle:
            return slot, handle


def lock(project, slot):
    """
    The open lock file that holds one of the project's check slots, or None when another process holds it. A lock file
    that shrink deleted while this one waited for it is opened again, so two checks never hold one slot through two
    files.
    """
    path = lock_path(project, slot)
    while True:
        handle = open(path, "a")
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            handle.close()
            return None
        try:
            if os.stat(path).st_ino == os.fstat(handle.fileno()).st_ino:
                return handle
        except FileNotFoundError:
            pass
        handle.close()


def drop_slot(files, checkout=None):
    """Deletes a check slot's worktree, lock file, and set-up mark, and prunes git's record of the worktree."""
    work, *marks = files
    # The worktree names its repository until it is gone; a rerun after a delete that failed halfway asks the main
    # checkout.
    common = common_dir(work) if (work / ".git").is_file() else None
    if work.is_dir() and not work.is_symlink():
        shutil.rmtree(work)
    elif os.path.lexists(work):
        work.unlink()
    if common:
        done = git(common, "worktree", "prune")
    elif checkout and Path(checkout).is_dir():
        done = git(checkout, "worktree", "prune")
    else:
        done = None
    if done and done.returncode != 0:
        raise OSError(f"git worktree prune failed for {work}: {done.stderr.strip()}")
    for mark in marks:
        mark.unlink(missing_ok=True)


def shrink(project, checkout, count, out=None):
    """
    Deletes each of the project's check slots numbered above `count`, the project's check slots, once no check holds
    its lock, as drop_slot does, after the config's `worktree.teardown` when a stopped check left the slot set up. A
    slot a check holds stays for a later sweep. Prints a line for each slot to `out`, or standard output, and returns
    whether every slot it tried went.
    """
    out = out or sys.stdout
    gone = True
    for slot in [number for number in slots(project) if number > count]:
        files = slot_files(project, slot)
        handle = lock(project, slot)
        if not handle:
            out.write(f"Kept check slot {slot} of {project}, above the check count of {count}: a check holds it.\n")
            continue
        try:
            if files[2].exists():
                teardown(checkout, files[0], out)
            drop_slot(files, checkout)
        except OSError as problem:
            out.write(f"Couldn't remove check slot {slot} of {project}: {problem}\n")
            gone = False
            continue
        finally:
            handle.close()
        out.write(f"Removed check slot {slot} of {project}, above the check count of {count}.\n")
    out.flush()
    return gone


def unit_name(project, check):
    return f"agent-desk-check-{re.sub(r'[^A-Za-z0-9_.-]+', '-', project)}-{check}.service"


def test_command(config):
    """The project's `test` command, or "" when it has none, which turns its checks off."""
    value = config.get("test")
    return value.strip() if isinstance(value, str) else ""


def rechecks_on(config):
    """Whether the project's `testOnBaseMove` asks for a re-check of each ready review whose base moved."""
    return config.get("testOnBaseMove") is True


def test_minutes(config):
    """A check's time limit in minutes: the project's `testMinutes`, or TEST_MINUTES when it sets no whole number
    above 0."""
    value = config.get("testMinutes")
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else TEST_MINUTES


def check_cpus(config):
    """The CPU threads a check may use at once: the project's `checkCPUs`, or None, which leaves the check unlimited,
    when it sets no whole number above 0."""
    value = config.get("checkCPUs")
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else None


def check_memory_gb(config):
    """A check's MemoryHigh in GB: the project's `checkMemoryGB`, or an agent run's ceiling when it sets no whole number
    above 0."""
    value = config.get("checkMemoryGB")
    if isinstance(value, int) and not isinstance(value, bool) and value > 0:
        return value
    return memory.default_gb("agentMemoryHigh")


def git(checkout, *args, **options):
    return subprocess.run(["git", "-C", str(checkout), *args], capture_output=True, text=True, **options)


def read_refs(checkout, bases=()):
    """
    Each agent/* branch's head in a checkout, by the branch's short name, and the head of each of `bases`, from its
    local branch or else from origin's, by its name; None when git can't read them.
    """
    wanted = {f"refs/{place}/{base}": base for base in bases for place in ("heads", "remotes/origin")}
    done = git(checkout, "for-each-ref", "--format=%(refname) %(objectname)", BRANCHES, *wanted)
    if done.returncode != 0:
        return None
    refs = dict(line.split(" ", 1) for line in done.stdout.splitlines() if " " in line)
    heads = {name.removeprefix("refs/heads/"): sha for name, sha in refs.items() if name.startswith(BRANCHES)}
    found = {}
    for ref, base in wanted.items():
        if ref in refs:
            found.setdefault(base, refs[ref])
    return heads, found


def merges_with(checkout, head, base_sha):
    """
    Whether `head` merges with `base_sha` without conflicts, as MERGEABLE or CONFLICTING, from the exit status of a full
    `git merge-tree`, which writes no worktree; None when git couldn't try, as with a commit it lacks. `--quiet` would
    stop at the first conflict, but git 2.56 exits 0 with it on some merges that conflict.
    """
    done = git(checkout, "merge-tree", "--write-tree", "--no-messages", base_sha, head)
    return {0: "MERGEABLE", 1: "CONFLICTING"}.get(done.returncode)


def base_of(desk, project, branch):
    """
    The base a check of `branch` merges in: for a merge-queue/ branch, the base of the batch the merge queue's state
    names it for, and for any other branch, the base of its open review in the store; main when there is neither.
    """
    if branch.startswith(merges.BATCH_PREFIX):
        batch = merges.load(merges.state_path(project), 0).get("batch") or {}
        base = batch.get("base") if batch.get("branch") == branch else None
    else:
        base = desk.review_base(project, branch)
    return base or BASE


def base_ref(checkout, base):
    """
    The ref of `base` in a checkout: its local branch, or else origin's, as read_refs reads a review's base; `base`
    itself when the checkout has neither, so the git command that uses it says why it can't.
    """
    for ref in (f"refs/heads/{base}", f"refs/remotes/origin/{base}"):
        if git(checkout, "rev-parse", "--quiet", "--verify", f"{ref}^{{commit}}").returncode == 0:
            return ref
    return base


def contains(checkout, head, base=BASE):
    """Whether `base` holds `head` already, as it does once the branch merged or before its first commit."""
    return git(checkout, "merge-base", "--is-ancestor", head, base_ref(checkout, base)).returncode == 0


def teardown(checkout, work, out):
    """
    Runs the main checkout's `worktree.teardown` in a check's worktree before its removal, with its output in `out`, so
    resources the setup made outside the worktree go with it. One that fails or runs past TEARDOWN_SECONDS says so in
    `out` and blocks nothing; the timeout ends every process the teardown started.
    """
    command = lookup(read_config(checkout), "worktree.teardown")
    if not isinstance(command, str) or not command.strip() or not Path(work).is_dir():
        return
    out.write(f"\n== Tear down: {command}\n")
    out.flush()
    try:
        run = subprocess.Popen(["bash", "-c", command], cwd=work, stdout=out, stderr=subprocess.STDOUT,
                               stdin=subprocess.DEVNULL, start_new_session=True)
    except OSError as error:
        out.write(f"The worktree teardown didn't start: {error}\n")
        return
    try:
        status = run.wait(timeout=TEARDOWN_SECONDS)
    except subprocess.TimeoutExpired:
        os.killpg(run.pid, signal.SIGKILL)
        run.wait()
        out.write(f"The worktree teardown ran past {TEARDOWN_SECONDS}s and was stopped.\n")
        return
    if status:
        out.write(f"The worktree teardown failed with status {status}.\n")


def drop_worktree(checkout, work):
    """Removes a worktree and git's record of it, whatever state a check left it in."""
    git(checkout, "worktree", "remove", "--force", str(work))
    if Path(work).exists():
        shutil.rmtree(work, ignore_errors=True)
    git(checkout, "worktree", "prune")


def remove_worktree(checkout, work, out=None):
    """
    Removes an older check's scratch worktree after the config's `worktree.teardown`, whose output goes to `out`, or
    else to standard output.
    """
    teardown(checkout, work, out or sys.stdout)
    drop_worktree(checkout, work)


def forget(checkout, project, check, out=None):
    """Drops the link a check kept to its slot's worktree, or the scratch worktree a check from before the kept
    worktrees made."""
    record = work_path(project, check)
    if record.is_symlink():
        record.unlink(missing_ok=True)
    elif record.exists():
        remove_worktree(checkout, record, out)


def common_dir(where):
    """The git folder of the repository a checkout or worktree belongs to, or None when git can't read it."""
    done = git(where, "rev-parse", "--path-format=absolute", "--git-common-dir")
    return done.stdout.strip() if done.returncode == 0 else None


def is_worktree_of(checkout, work):
    """Whether `work` is a worktree of the checkout's repository that git can still read."""
    if not (Path(work) / ".git").is_file():
        return False
    ours = common_dir(checkout)
    return ours is not None and common_dir(work) == ours


class Steps:
    """Runs a check's steps with their output in its log, and keeps the seconds each took."""

    def __init__(self, log, lock=None):
        self.log = log
        self.lock = lock
        self.seconds = []

    def run(self, label, title, args, cwd):
        """Runs one step, and returns whether it succeeded."""
        self.log.write(f"\n== {title}\n")
        self.log.flush()
        start = time.monotonic()
        done = subprocess.run(args, cwd=cwd, stdout=self.log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                              pass_fds=(self.lock.fileno(),) if self.lock else ())
        self.seconds.append((label, time.monotonic() - start))
        return done.returncode == 0

    def teardown(self, checkout, work):
        """Runs the config's `worktree.teardown` in `work`, timed as the other steps are."""
        start = time.monotonic()
        teardown(checkout, work, self.log)
        self.seconds.append(("teardown", time.monotonic() - start))

    def summary(self):
        """The log's line of the seconds each step took."""
        return "Seconds by step: " + ", ".join(f"{label} {seconds:.0f}" for label, seconds in self.seconds) + ".\n"


def ready_worktree(steps, checkout, work, head, listed):
    """
    Resets the slot's kept worktree to `head` with only its seeds left of earlier checks, or makes a new one there when
    it is missing or git can't reset it; False when git can't make one either.
    """
    if is_worktree_of(checkout, work):
        spared = [arg for seed in listed for arg in ("-e", f"/{seed.strip('/')}")]
        if steps.run("reset", f"Reset the kept worktree to {head[:12]}", ["bash", "-c", RESET, "reset", head, *spared],
                     work):
            return True
        steps.log.write("The kept worktree didn't reset, so the check makes a new one.\n")
    drop_worktree(checkout, work)
    return steps.run("worktree", f"Make a kept worktree at {head[:12]}",
                     ["git", "-C", str(checkout), "worktree", "add", "--detach", str(work), head], checkout)


def test_in(steps, checkout, work, config, head, merge_from, base):
    """Tests `head` merged with `merge_from` in the slot's worktree, and returns the check's status and name."""
    listed = [seed for seed in lookup(config, "worktree.seeds") or [] if isinstance(seed, str) and seed.strip("/")]
    mark = set_up_mark(work)
    if mark.exists():
        steps.log.write("\nThe check before in this slot stopped before its teardown, so it runs here first.\n")
        steps.teardown(checkout, work)
        recover = lookup(config, "worktree.recover")
        if isinstance(recover, str) and recover.strip() and work.is_dir() and not steps.run(
                "recover", f"Recover: {recover}", ["bash", "-c", recover], work):
            steps.log.write("The recovery failed, so the setup builds on what the stopped check left.\n")
        mark.unlink()
    if not ready_worktree(steps, checkout, work, head, listed):
        return "failed", "setup"
    mark.touch()
    try:
        merge = ["git", *MERGER, "merge", "--no-edit", "--no-verify", merge_from]
        if not steps.run("merge", f"Merge {base}", merge, work):
            return "failed", "merge"
        for seed in listed:
            if (checkout / seed).exists() and not os.path.lexists(work / seed):
                copy = [str(SEED), str(checkout / seed), str(work / seed), str(seeds.COPIES)]
                if not steps.run(f"copy {seed}", f"Copy {seed}", copy, work):
                    return "failed", "setup"
        setup = lookup(config, "worktree.setup")
        if isinstance(setup, str) and setup.strip() and not steps.run("setup", f"Set up: {setup}",
                                                                      ["bash", "-c", setup], work):
            return "failed", "setup"
        test = test_command(config)
        passed = steps.run("test", f"Test: {test}", ["bash", "-c", test], work)
        prune = lookup(config, "worktree.prune")
        if isinstance(prune, str) and prune.strip():
            steps.run("prune", f"Prune: {prune}", ["bash", "-c", prune], work)
        return ("passed" if passed else "failed"), "test"
    finally:
        steps.teardown(checkout, work)
        mark.unlink(missing_ok=True)


def base_commit(checkout, base):
    """The commit `base` names in a checkout, from its local branch or else origin's; None when it has neither."""
    done = git(checkout, "rev-parse", "--quiet", "--verify", f"{base_ref(checkout, base)}^{{commit}}")
    return done.stdout.strip() if done.returncode == 0 else None


def docs_paths(config):
    """DOCS_PATHS and the pathspecs the config's `docsPaths` lists."""
    listed = config.get("docsPaths")
    extra = [path for path in listed if isinstance(path, str) and path.strip()] if isinstance(listed, list) else []
    return [*DOCS_PATHS, *extra]


def merged_tree(checkout, head, base_sha):
    """The tree of `head` merged with commit `base_sha`, as the check's merge makes it; None on a conflict or when git
    can't merge them."""
    done = git(checkout, "merge-tree", "--write-tree", "--no-messages", base_sha, head)
    return done.stdout.strip() if done.returncode == 0 and done.stdout.strip() else None


def docs_change(checkout, before, after, paths):
    """The files in which tree `after` differs from tree `before` when each matches one of `paths`; None when one
    doesn't or git can't compare them."""
    changed = git(checkout, "diff", "--name-only", "--no-renames", before, after)
    excluded = [f":(exclude,{path[2:]}" if path.startswith(":(") else f":(exclude){path}" for path in paths]
    rest = git(checkout, "diff", "--name-only", "--no-renames", before, after, "--", ".", *excluded)
    if changed.returncode or rest.returncode or rest.stdout.strip():
        return None
    return changed.stdout.splitlines()


def follow(desk, row, checkout, config, base_sha):
    """
    The log's line saying which check this one follows, when it takes the result of the newest passed check of its
    branch because the tree that check tested and the tree this one would test differ only in docs_paths; else None.
    """
    if not base_sha:
        return None
    passed = [one for one in desk.checks(("passed",), row["project"], row["branch"]) if one["base_sha"]]
    if not passed:
        return None
    last = passed[-1]
    before = merged_tree(checkout, last["head_sha"], last["base_sha"])
    after = merged_tree(checkout, row["head_sha"], base_sha)
    files = docs_change(checkout, before, after, docs_paths(config)) if before and after else None
    if files is None:
        return None
    named = ", ".join(files[:DOCS_NAMED]) + (f", and {len(files) - DOCS_NAMED} more" if len(files) > DOCS_NAMED else "")
    return (f"It follows check {last['id']}, which passed {last['head_sha'][:12]} merged with {last['base']} at "
            f"{last['base_sha'][:12]}. The two differ only in docs ({named or 'no files'}), so this check takes that "
            f"result and doesn't run `{test_command(config)}`.\n")


def intro(row, base, base_sha):
    """The log's first line, which names the check's head and the base it merges."""
    at = f" at {base_sha}" if base_sha else ""
    return (f"Check {row['id']} of {row['branch']} at {row['head_sha']} merged with {base}{at}, attempt "
            f"{row['attempt']}{', a re-check after the base moved' if row.get('recheck') else ''}.\n")


def run_check(row, checkout, config, log, base=BASE, base_sha=None):
    """
    Tests a check's head merged with `base` in the kept worktree of a free check slot, writing each step to `log`, and
    returns the check's status and name: passed or failed `test`, or failed `merge` or `setup`. It merges commit
    `base_sha` of the base when given, and else the base's newest commit.
    """
    checkout, head = Path(checkout), row["head_sha"]
    log.write(intro(row, base, base_sha))
    slot, lock = take_slot(row["project"])
    work, record = slot_path(row["project"], slot), work_path(row["project"], row["id"])
    log.write(f"It runs in check slot {slot}, in {work}.\n")
    steps = Steps(log, lock)
    try:
        record.unlink(missing_ok=True)
        record.symlink_to(work)
        return test_in(steps, checkout, work, config, head, base_sha or base_ref(checkout, base), base)
    finally:
        log.write(f"\n{steps.summary()}")
        record.unlink(missing_ok=True)
        lock.close()


def run_main(desk, check, checkout):
    row = desk.check(check)
    path = log_path(row["project"], check)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as log:
        if row.get("recheck") and row.get("base_sha"):
            base, base_sha = row["base"] or BASE, row["base_sha"]
        else:
            base = base_of(desk, row["project"], row["branch"])
            base_sha = base_commit(checkout, base)
            if base_sha:
                desk.check_merges(check, base, base_sha)
        config = read_config(checkout)
        followed = follow(desk, row, checkout, config, base_sha)
        if followed:
            log.write(intro(row, base, base_sha) + followed)
            status, name = "passed", "test"
        else:
            status, name = run_check(row, checkout, config, log, base, base_sha)
        log.write(f"\nThe check {status}.\n")
    # A merge conflict would conflict again, so only a failed setup or test gets a second attempt.
    desk.check_ended(check, status, name, rerun=status == "failed" and name != "merge")
    print(f"Check {check} of {row['branch']} at {row['head_sha'][:12]}: {name} {status}. Log: {path}")
    return 0 if status == "passed" else 1


def stopped(desk, check, checkout, environ):
    """
    Records the end of a check its run didn't record, from the SERVICE_RESULT and EXIT_CODE systemd gives
    ExecStopPost: a timeout, a stop by hand, or a crash. A check the dispatcher stopped as superseded has its end
    already. Then drops the check's link to its slot's worktree, whose next check runs the teardown this one missed.
    """
    try:
        if desk.check(check)["status"] == "running":
            result, code = environ.get("SERVICE_RESULT"), environ.get("EXIT_CODE")
            if result == "timeout":
                desk.check_ended(check, "timed-out", rerun=True)
            elif result == "success" and code != "exited":
                desk.check_ended(check, "cancelled")
            else:
                desk.check_ended(check, "failed", rerun=True)
    finally:
        project = desk.check(check)["project"]
        path = log_path(project, check)
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a", encoding="utf-8") as log:
            forget(checkout, project, check, log)


def main(argv):
    if len(argv) == 4 and argv[1] == "shrink":
        return 0 if shrink(argv[2], argv[3], check_slots.slot_count(argv[3], argv[2])) else 1
    if len(argv) != 4 or argv[1] not in ("run", "stopped") or not argv[2].isdigit():
        print(__doc__.strip(), file=sys.stderr)
        return 2
    os.environ["AGENT_DESK_AUTHOR"] = "desk"
    try:
        desk = store.Store()
        if argv[1] == "run":
            return run_main(desk, int(argv[2]), argv[3])
        stopped(desk, int(argv[2]), argv[3], os.environ)
    except store.StoreError as problem:
        print(f"agent-desk: {problem}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
