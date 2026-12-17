"""A stand-in for another process holding the store's write lock, which the tests of `store.retry_busy`'s callers
share."""

import sqlite3
import sys
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))

import store  # noqa: E402


def hold_write_lock(case, desk, release_after=None):
    """
    Takes the write lock on `desk`'s database from a second connection until the test ends, and returns the list of
    waits `store.retry_busy` makes. Each try gives up after 10 ms instead of the busy timeout, and each wait is
    recorded instead of slept. The wait numbered `release_after`, counting from 1, releases the lock first.
    """
    blocker = sqlite3.connect(desk.path, isolation_level=None)
    case.addCleanup(blocker.close)
    blocker.execute("BEGIN IMMEDIATE")
    desk.db.execute("PRAGMA busy_timeout = 10")
    waits = []

    def sleep(seconds):
        waits.append(seconds)
        if len(waits) == release_after:
            blocker.execute("ROLLBACK")

    for patch in (mock.patch.object(store, "BUSY_MS", 10), mock.patch.object(store.time, "sleep", sleep)):
        patch.start()
        case.addCleanup(patch.stop)
    return waits
