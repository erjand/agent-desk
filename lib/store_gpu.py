"""Store GPU calls and waits. See GPU slots in `docs/reference.md` for the call lifecycle."""

from store_schema import GPU_SCHEMA, StoreError


class GpuMixin:
    """The methods of `Store` that write and read `gpu_calls`."""

    def gpu_asked(self, run, checkout, exclusive, asked, held_by=None, got=None):
        """
        Records a slot request at `asked` (epoch seconds) and returns its ID. `run` is None outside a run.
        `held_by` names the checkouts it waited on, and `got` records any acquisition before the write.
        """
        with self.write():
            return self.db.execute(
                "INSERT INTO gpu_calls (run, checkout, exclusive, held_by, asked, got) VALUES (?, ?, ?, ?, ?, ?)",
                (run, checkout, int(bool(exclusive)), held_by, asked, got)).lastrowid

    def gpu_got(self, call, got):
        """Records when a waiting call took its slots, in epoch seconds."""
        with self.write():
            self.db.execute("UPDATE gpu_calls SET got = ? WHERE id = ? AND got IS NULL AND released IS NULL",
                            (got, call))

    def gpu_released(self, call, released):
        """
        Records a release or the end of a wait in epoch seconds. A recorded release returns True and, if the
        call belongs to a run, updates its totals and emits `gpu-used` for the board. A repeat returns False.
        Raises `StoreError` if the call is missing.
        """
        with self.write():
            row = self.db.execute("SELECT run FROM gpu_calls WHERE id = ?", (call,)).fetchone()
            if row is None:
                raise StoreError(f"There is no GPU call {call}.")
            done = self.db.execute("UPDATE gpu_calls SET released = MAX(?, asked) WHERE id = ? AND released IS NULL",
                                   (released, call)).rowcount
            run = self.db.execute("SELECT id, project FROM runs WHERE id = ?", (row["run"],)).fetchone()
            if done and run is not None:
                queued, held = self.db.execute(
                    "SELECT SUM(COALESCE(got, released) - asked), SUM(COALESCE(released - got, 0)) FROM gpu_calls"
                    " WHERE run = ? AND released IS NOT NULL", (run["id"],)).fetchone()
                self.db.execute("UPDATE runs SET gpu_queued = ?, gpu_held = ? WHERE id = ?",
                                (queued / 60, held / 60, run["id"]))
                self._event(run["project"], None, "gpu-used", run=run["id"], call=call)
        return bool(done)

    def gpu_waits(self, since):
        """
        Returns completed calls that waited and requested slots at or after `since` (epoch seconds), oldest first.
        Each row includes the run, checkout, exclusivity, slot holders, request time, and wait in seconds.
        Returns an empty list on schemas that predate `gpu_calls`.
        """
        if self.version < GPU_SCHEMA:
            return []
        rows = self.db.execute(
            "SELECT run, checkout, exclusive, held_by, asked, COALESCE(got, released) - asked AS waited"
            " FROM gpu_calls WHERE asked >= ? AND released IS NOT NULL AND held_by IS NOT NULL ORDER BY asked, id",
            (since,)).fetchall()
        return [{**dict(row), "exclusive": bool(row["exclusive"])} for row in rows]

    def gpu_holds(self, since):
        """
        Returns the calls whose request, wait, or hold reaches `since` (epoch seconds) or later, oldest first, with the
        project of each one's run. Each row includes the run, project, checkout, exclusivity, and the request, slot,
        and release times; a call still open has no release. Returns an empty list on schemas that predate
        `gpu_calls`.
        """
        if self.version < GPU_SCHEMA:
            return []
        rows = self.db.execute(
            "SELECT gpu_calls.id, run, runs.project, checkout, exclusive, asked, got, released FROM gpu_calls"
            " LEFT JOIN runs ON runs.id = gpu_calls.run WHERE released IS NULL OR released >= ?"
            " ORDER BY asked, gpu_calls.id", (since,)).fetchall()
        return [{**dict(row), "exclusive": bool(row["exclusive"])} for row in rows]
