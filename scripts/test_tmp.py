#!/usr/bin/env python3
"""Runs a test command inside a temporary folder of its own, as `just test` does, and fails when the run leaves
anything behind:

    python3 -B scripts/test_tmp.py <command> [args...]

The script makes a folder named `agent-desk-tests-<random>` in the temp folder, `$TMPDIR` or /tmp, and runs the command
with TMPDIR pointing at it, so every folder and file a test makes with Python's tempfile, Node's os.tmpdir(), or mktemp
lands inside it. When the command ends, however it ends, the script removes the folder. A run killed before that leaves
its folder, and the next run removes each `agent-desk-tests-*` folder no live process works in, holds a file open in,
or has as its TMPDIR.

The script then fails the run, exiting 1 when the command passed, for each entry the tests left in the run's folder and
each entry that appeared in the temp folder itself during the run and no live process holds, such as a folder a test
made under a hardcoded /tmp path. It names each entry with the test files whose source holds the entry's name before its
random part, when one does. A SIGTERM or SIGHUP passes on to the command, and the script cleans up once the command
exits.
"""

import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PREFIX = "agent-desk-tests-"
# The files whose source names the temp folders the tests make, searched to say which test made a leftover entry.
SOURCES = ("tests/*.py", "web/*.test.ts", "web/*fixture*.ts", "web/test-env.ts", "inbox/hooks/*.test.ts*",
           "inbox/hooks/*.fixtures.ts")
# A temp name's random part, as mkdtemp, mkstemp, and mktemp make it: six or more letters, digits, or underscores at
# the end, after a separator or Python's bare `tmp`.
RANDOM = re.compile(r"(?:[-_.]|^tmp)[A-Za-z0-9_]{6,}$")


def users(path, proc="/proc"):
    """The PIDs of the live processes that work in `path` or below it, hold a file open there, or have it as their
    TMPDIR. Processes this user can't read count as not using it."""
    path = str(path)

    def inside(target):
        return target == path or target.startswith(path + "/")

    found = []
    for entry in Path(proc).iterdir():
        if not entry.name.isdigit():
            continue
        try:
            targets = [os.readlink(entry / "cwd")]
            targets += [os.readlink(fd) for fd in (entry / "fd").iterdir()]
            environ = (entry / "environ").read_bytes().split(b"\0")
        except OSError:
            continue
        tmpdirs = [value.removeprefix(b"TMPDIR=").decode(errors="replace") for value in environ
                   if value.startswith(b"TMPDIR=")]
        if any(inside(target) for target in targets + tmpdirs):
            found.append(int(entry.name))
    return found


def sweep(base, proc="/proc"):
    """Removes each earlier run's folder in `base` that no live process uses, and returns their names."""
    removed = []
    for folder in sorted(Path(base).glob(f"{PREFIX}*")):
        if folder.is_dir() and not folder.is_symlink() and not users(folder, proc):
            shutil.rmtree(folder, ignore_errors=True)
            removed.append(folder.name)
    return removed


def makers(name, root=ROOT):
    """The test files, relative to `root`, whose source holds `name` before its random part, such as
    web/server.test.ts for `agent-desk-restart-gvsPQM`. A name with no random part, or one as bare as Python's `tmp`,
    gives none."""
    random = RANDOM.search(name)
    stem = name[:random.start() + 1] if random else ""
    if len(stem.strip("-_.")) < 4:
        return []
    files = sorted({path for pattern in SOURCES for path in root.glob(pattern)})
    return [str(path.relative_to(root)) for path in files if stem in path.read_text(errors="replace")]


def entries(count):
    return f"{count} entr{'y' if count == 1 else 'ies'}"


def describe(name, root=ROOT):
    """One line naming a leftover entry and the test files that may have made it."""
    found = makers(name, root)
    return f"  {name}" + (f" (made by {', '.join(found)})" if found else "")


def run(command, base):
    """Runs `command` with TMPDIR set to a new folder in `base`, removes the folder, and returns the command's exit
    status, the entries left in the folder, and its name."""
    folder = tempfile.mkdtemp(prefix=PREFIX, dir=base)
    # Held open, so a run beside this one sees the folder in use even before a test opens anything in it.
    held = os.open(folder, os.O_RDONLY | os.O_DIRECTORY)
    child = None

    def forward(number, _frame):
        if child is not None and child.poll() is None:
            child.send_signal(number)

    # A Ctrl-C in the terminal reaches the command on its own, so the script waits for it to end instead.
    previous = {signal.SIGTERM: signal.signal(signal.SIGTERM, forward),
                signal.SIGHUP: signal.signal(signal.SIGHUP, forward),
                signal.SIGINT: signal.signal(signal.SIGINT, signal.SIG_IGN)}
    try:
        child = subprocess.Popen(command, env={**os.environ, "TMPDIR": folder})
        status = child.wait()
    finally:
        for number, handler in previous.items():
            signal.signal(number, handler)
        left = sorted(os.listdir(folder))
        os.close(held)
        shutil.rmtree(folder, ignore_errors=True)
    return status, left, Path(folder).name


def test_tmp_main(argv, base=None, proc="/proc"):
    if not argv:
        print("usage: python3 -B scripts/test_tmp.py <command> [args...]", file=sys.stderr)
        return 2
    base = base or tempfile.gettempdir()
    removed = sweep(base, proc)
    if removed:
        print(f"test_tmp.py: removed {len(removed)} temp folder{'s' * (len(removed) != 1)} that earlier test runs "
              f"left in {base}: {', '.join(removed)}", flush=True)
    before = set(os.listdir(base))
    status, left, own = run(argv, base)
    appeared = sorted(name for name in set(os.listdir(base)) - before - {own}
                      if not users(Path(base) / name, proc))
    if left:
        print(f"\ntest_tmp.py: FAILED: the tests left {entries(len(left))} in their temp folder, which each test "
              f"should remove when it ends:", file=sys.stderr)
        print("\n".join(describe(name) for name in left), file=sys.stderr)
    if appeared:
        print(f"\ntest_tmp.py: FAILED: {entries(len(appeared))} appeared in {base} during the run, outside the run's "
              f"own temp folder, held by no live process:", file=sys.stderr)
        print("\n".join(describe(name) for name in appeared), file=sys.stderr)
    if status:
        return status if status > 0 else 128 - status
    return 1 if left or appeared else 0


if __name__ == "__main__":
    sys.exit(test_tmp_main(sys.argv[1:]))
