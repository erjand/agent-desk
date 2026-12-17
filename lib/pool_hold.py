"""Holds a pooled worktree for the interactive session, or other process, that took it, while that process lives:

    python3 pool_hold.py take <file> <pid>   writes the process's hold to the file, or removes the file when no process
                                             has the PID
    python3 pool_hold.py held <file>         exits 0 while the process that took the hold lives

The file is .git/agent-desk-pool/<k>.held in the main checkout, as lib/pool.sh describes. Nothing removes it when the
process ends, and Linux gives a PID out again, to a thread as well as to a process, and starts over at each boot. So the
file names the process by three fields on one line: its PID, its start time in clock ticks since boot, and the boot's
ID. A file that lacks any of them holds nothing.
"""

import sys
from pathlib import Path

BOOT_ID = Path("/proc/sys/kernel/random/boot_id")


def identity(pid):
    """The fields that tell a live process apart from any other that gets its PID, or None when none has it."""
    try:
        # The command's name, in parentheses, can hold spaces and parentheses, so the fields count from the last one.
        started = Path(f"/proc/{pid}/stat").read_text(errors="replace").rsplit(")", 1)[1].split()[19]
        return [str(pid), started, BOOT_ID.read_text().strip()]
    except (OSError, IndexError):
        return None


def take(path, pid):
    """Writes the hold of the process with this PID over any earlier one."""
    fields = identity(pid) if pid.isdigit() else None
    if fields is None:
        Path(path).unlink(missing_ok=True)
    else:
        Path(path).write_text(" ".join(fields) + "\n")


def holder(path):
    """The PID of the process that took the hold in the file while it lives, or None."""
    try:
        fields = Path(path).read_text().split()
    except (OSError, UnicodeDecodeError):
        return None
    if not fields or not fields[0].isdigit() or fields != identity(fields[0]):
        return None
    return int(fields[0])


def session(main, path):
    """The PID of the process that holds the pooled worktree at `path` while it lives, or None, as for a worktree
    outside the main checkout's pool."""
    main, path = Path(main), Path(path)
    number = path.name.removeprefix(f"{main.name}-agent-")
    if path.parent != main.parent or number == path.name or not number.isdigit():
        return None
    return holder(main / ".git" / "agent-desk-pool" / f"{number}.held")


def pool_hold_main(argv):
    match argv:
        case ["take", path, pid]:
            take(path, pid)
            return 0
        case ["held", path]:
            return 0 if holder(path) is not None else 1
    print("usage: pool_hold.py take <file> <pid> | held <file>", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(pool_hold_main(sys.argv[1:]))
