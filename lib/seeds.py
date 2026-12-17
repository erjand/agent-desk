"""The copies lib/seed.sh makes of each project's `worktree.seeds`, and the note the dispatcher writes about them once at
startup.

seed.sh appends a line to COPIES for each copy it makes, its time in epoch seconds and its source, tab-separated. The
note names each seed of NOTE_BYTES or more whose main checkout sits on a filesystem that can't share blocks between a
file and its copy, as ext4 can't, so each worktree's copy writes all of it: the seed's size, the filesystem, and the
count of copies in the last day. It also drops the log's lines older than a day.
"""

import os
import shutil
import subprocess
import sys
import tempfile
import time
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import store  # noqa: E402
from config import lookup, read as read_config  # noqa: E402

COPIES = store.STATE / "seed-copies.log"
# The size of a seed whose copies, on a filesystem that can't share blocks, earn a note.
NOTE_BYTES = 10 * 10**9
DAY = 24 * 60 * 60


def copies_since(log, since):
    """The copies the log records at or after `since`, counted by the real path of their source, and the log's lines
    from then."""
    counted, kept = Counter(), []
    try:
        lines = Path(log).read_text().splitlines()
    except OSError:
        return counted, kept
    for line in lines:
        stamp, _, source = line.partition("\t")
        if stamp.isdigit() and int(stamp) >= since and source:
            counted[os.path.realpath(source)] += 1
            kept.append(line)
    return counted, kept


def shares_blocks(folder):
    """Whether `folder`'s filesystem can share a file's blocks with its copy, from a copy of a small file there with
    `cp --reflink=always`; False when the folder takes no file."""
    try:
        with tempfile.TemporaryDirectory(prefix=".agent-desk-reflink-", dir=folder) as probe:
            (Path(probe) / "a").write_bytes(b"agent-desk")
            done = subprocess.run(["cp", "--reflink=always", "a", "b"], cwd=probe, capture_output=True)
            return done.returncode == 0
    except OSError:
        return False


def filesystem(folder):
    """The type of `folder`'s filesystem, such as ext2/ext3 for ext4, as `stat -f` names it."""
    done = subprocess.run(["stat", "-f", "-c", "%T", str(folder)], capture_output=True, text=True)
    return done.stdout.strip() if done.returncode == 0 else "unknown"


def size_of(path):
    """The bytes `path` takes on disk, from `du`; 0 when du can't read it."""
    done = subprocess.run(["du", "-s", "-B1", str(path)], capture_output=True, text=True)
    first = done.stdout.split(None, 1)
    return int(first[0]) if first and first[0].isdigit() else 0


def probe_folder(checkout):
    """Where to try a shared copy for a checkout: its .git folder, which no build or test reads, else the checkout."""
    git = Path(checkout) / ".git"
    return git if git.is_dir() else Path(checkout)


def notes(projects, now, log=None, minimum=None):
    """
    The note for each seed of `minimum` bytes or more, NOTE_BYTES by default, in a main checkout whose filesystem can't
    share blocks, for `projects` as (repo, checkout) pairs, counting the copies `log` records in the day before `now`.
    """
    counted, _ = copies_since(log or COPIES, now - DAY)
    minimum = NOTE_BYTES if minimum is None else minimum
    said, shared = [], {}
    for repo, checkout in projects:
        listed = lookup(read_config(checkout), "worktree.seeds")
        for seed in listed if isinstance(listed, list) else []:
            path = Path(checkout) / seed if isinstance(seed, str) and seed.strip("/") else None
            if path is None or not path.exists():
                continue
            if checkout not in shared:
                shared[checkout] = shares_blocks(probe_folder(checkout))
            if shared[checkout]:
                continue
            size = size_of(path)
            if size < minimum:
                continue
            copies = counted[os.path.realpath(path)]
            said.append(f"{repo}: the seed {seed} holds {size / 10**9:.1f} GB in {checkout}, on a {filesystem(path)} "
                        f"filesystem that can't share blocks between copies, so each worktree's copy writes all of it. "
                        f"The desk copied it {copies} time{'' if copies == 1 else 's'} in the last day.")
    return said


def trim(log, now):
    """Drops the log's lines from before the last day."""
    _, kept = copies_since(log, now - DAY)
    path = Path(log)
    if not path.exists():
        return
    new = path.with_name(f".{path.name}.{os.getpid()}")
    new.write_text("".join(f"{line}\n" for line in kept))
    shutil.move(new, path)


def note(projects, say, now=None, log=None):
    """Says each note, then trims the log; a failure says why and stops nothing."""
    now = time.time() if now is None else now
    try:
        for line in notes(projects, now, log):
            say(line)
        trim(log or COPIES, now)
    except (OSError, subprocess.SubprocessError) as problem:
        say(f"Couldn't read the seeds' copies: {problem}")
