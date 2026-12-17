"""
The store's start order: one order of each project's issues that are queued or waiting, in `items.rank`, which the
dispatcher starts fresh starts and hands serial slots by. `Store` in `lib/store.py` inherits `StartOrderMixin`, whose
methods use the store's `db`, `version`, `write`, `_row`, `_labels`, `_event`, and `request_of`.

- An issue joins the end when it enters either state, keeps its place as it moves between them, and leaves the order
  when it moves to any other state.
- An issue in another state, except in-progress, on-hold, and closed, holds a place too while an agent request waits
  for it: a follow-up a comment sent to the agent asked for on the issue joins at the top, and a discussion of an idea
  at the end, and the issue leaves the order once no such request waits.
- `Store.move` moves one up, down, to the top, or to the bottom, with a `queue-moved` event, and `Store.sort_order`
  sorts the whole order with a `queue-sorted` one. `--json position` prints an issue's place, from 1, or null outside
  it.
"""

from start_order import sorted_order
from store_schema import ORDER_STATES, RANK_SCHEMA, StoreError

# The states whose issues hold no place in the start order while an agent request waits for them: an in-progress
# issue's requests go ahead of the order, and an on-hold one's wait until Resume queues it at the top.
UNPLACED_STATES = ("in-progress", "on-hold", "closed")


class StartOrderMixin:
    """The methods of `Store` that read, keep, and move a project's start order."""

    def order(self, project):
        """
        A project's issues in their start order, first first, each with its number, title, and status: the queued and
        waiting ones, and those an agent request holds a place for, as _sync_place keeps them. An issue that holds no
        rank yet, as one restored from a backup, follows the ranked ones by number, and a read-only store on a database
        older than the ranks lists the queued and waiting ones by number.
        """
        where, values = f"state IN ({', '.join('?' * len(ORDER_STATES))})", [project, *ORDER_STATES]
        ranked = ""
        if self.version >= RANK_SCHEMA:
            # A rank outside queued and waiting counts only while an agent request still waits on the issue, so a
            # stale one a restore left behind doesn't.
            where = (f"({where} OR (rank IS NOT NULL AND state NOT IN ({', '.join('?' * len(UNPLACED_STATES))})"
                     " AND EXISTS (SELECT 1 FROM runs WHERE runs.project = items.project AND runs.kind = 'agent'"
                     " AND runs.status = 'requested' AND runs.target IN (CAST(items.number AS TEXT),"
                     " 'idea-' || items.number))))")
            values += UNPLACED_STATES
            ranked = "rank IS NULL, rank, "
        rows = self.db.execute(f"SELECT number, title, state FROM items WHERE project = ? AND kind = 'issue' AND {where}"
                               f" ORDER BY {ranked}number", values).fetchall()
        return [{"number": row["number"], "title": row["title"], "status": row["state"]} for row in rows]

    def position(self, project, number):
        """An issue's place in its project's start order, from 1, or None when it holds none."""
        numbers = [one["number"] for one in self.order(project)]
        return numbers.index(number) + 1 if number in numbers else None

    def _asked_issues(self, project):
        """
        The issues of a project with an agent request waiting that gives them a place in the start order, each mapped
        to how it joins: `follow-up` for a run a comment sent to the agent asked for on the issue, by its
        `issue_comment` event, which joins at the top, and `discussion` for a discussion of an idea, by its `idea-<n>`
        target, which joins at the end. A follow-up on a review, by its `pr-<n>` target, and a fresh start give none.
        """
        asked = {}
        for row in self.db.execute("SELECT id, target FROM runs WHERE project = ? AND kind = 'agent'"
                                   " AND status = 'requested' ORDER BY id", (project,)).fetchall():
            target = row["target"]
            if target.startswith("idea-") and target[5:].isdigit():
                asked[int(target[5:])] = "discussion"
            elif target.isdigit() and int(target) not in asked:
                request = self.request_of(row["id"])
                if request and (request["payload"].get("env") or {}).get("EVENT") == "issue_comment":
                    asked[int(target)] = "follow-up"
        return asked

    def _sync_place(self, project, number, asked=None):
        """
        Gives an issue its place in its project's start order, or takes it away, after its state or its agent requests
        changed: a queued or waiting issue joins at the end, and keeps the place a waiting request gave it before. Any
        other issue outside UNPLACED_STATES holds a place while _asked_issues, or `asked` when given, lists
        it, and joins at the top or the end as that says. Leaves an issue with the place it should have alone.
        """
        row = self.db.execute("SELECT kind, state, rank FROM items WHERE project = ? AND number = ?",
                              (project, number)).fetchone()
        if row is None or row["kind"] != "issue":
            return
        joins = None
        if row["state"] in ORDER_STATES:
            joins = "end"
        elif row["state"] not in UNPLACED_STATES:
            how = (self._asked_issues(project) if asked is None else asked).get(number)
            joins = {"follow-up": "top", "discussion": "end"}.get(how)
        if joins is not None and row["rank"] is None:
            rank = self._first_rank(project) - 1 if joins == "top" else self._last_rank(project) + 1
            self.db.execute("UPDATE items SET rank = ? WHERE project = ? AND number = ?", (rank, project, number))
        elif joins is None and row["rank"] is not None:
            self.db.execute("UPDATE items SET rank = NULL WHERE project = ? AND number = ?", (project, number))

    def _first_rank(self, project):
        """The lowest rank in a project's start order, or 1 when it is empty."""
        return self.db.execute("SELECT COALESCE(MIN(rank), 1) FROM items WHERE project = ?", (project,)).fetchone()[0]

    def _last_rank(self, project):
        """The highest rank in a project's start order, or 0 when it is empty."""
        return self.db.execute("SELECT COALESCE(MAX(rank), 0) FROM items WHERE project = ?", (project,)).fetchone()[0]

    def _settle_order(self, project):
        """
        Gives each issue that should hold a place in its project's start order and holds no rank a place, the queued
        and waiting ones at the end by number, and takes the rank off every other issue, as after an import or a
        restore wrote states directly, or after a request that waited before this rule began.
        """
        asked = self._asked_issues(project)
        ranked = self.db.execute("SELECT number FROM items WHERE project = ? AND kind = 'issue' AND rank IS NOT NULL",
                                 (project,)).fetchall()
        unranked = self.db.execute(
            f"SELECT number FROM items WHERE project = ? AND kind = 'issue' AND rank IS NULL AND (state IN"
            f" ({', '.join('?' * len(ORDER_STATES))}) OR number IN ({', '.join('?' * len(asked))})) ORDER BY number",
            (project, *ORDER_STATES, *asked)).fetchall()
        for row in [*ranked, *unranked]:
            self._sync_place(project, row["number"], asked)

    def move(self, project, number, where):
        """
        Moves an issue with a place in its project's start order, `up` one place, `down` one place, to the `top` or
        the `bottom`, or to a place given as a number from 1, with a `queue-moved` event naming its places before and
        after, and returns its place, from 1. A place past the end moves it last. A move past either end, or to the
        place it holds, leaves the order as it is and writes nothing. Raises StoreError for an issue without a place.
        """
        place = isinstance(where, int) and not isinstance(where, bool)
        if place and where < 1:
            raise StoreError(f"{where} isn't a place; the start order's places count from 1.")
        if not place and where not in ("up", "down", "top", "bottom"):
            raise StoreError(f"{where} isn't a move; the moves are up, down, top, bottom, and a place from 1.")
        with self.write():
            row = self._row(project, number, "issue")
            self._settle_order(project)
            numbers = [one["number"] for one in self.order(project)]
            if number not in numbers:
                raise StoreError(f"#{number} is {row['state']}, and only a queued or waiting issue, or one whose agent "
                                 "request waits, has a place in the start order.")
            was = numbers.index(number)
            to = min(where, len(numbers)) - 1 if place else \
                {"up": max(was - 1, 0), "down": min(was + 1, len(numbers) - 1), "top": 0,
                 "bottom": len(numbers) - 1}[where]
            if to == was:
                return was + 1
            numbers.insert(to, numbers.pop(was))
            for place, one in enumerate(numbers, start=1):
                self.db.execute("UPDATE items SET rank = ? WHERE project = ? AND number = ?", (place, project, one))
            self._event(project, number, "queue-moved", to=to + 1, was=was + 1)
        return to + 1

    def sort_order(self, project):
        """
        Rewrites a project's start order into lib/start_order.py's sorted order, the issues that can start now first,
        with one `queue-sorted` event naming the order before and after, and returns whether the order changed. An
        order already sorted writes nothing.
        """
        with self.write():
            self._settle_order(project)
            was = [one["number"] for one in self.order(project)]
            queue = [{"number": number, "labels": [{"name": name} for name in self._labels(project, number)]}
                     for number in was]
            rows = self.db.execute(
                "SELECT links.to_number, links.from_number FROM links JOIN items ON items.project = links.project"
                " AND items.number = links.from_number WHERE links.project = ? AND links.kind = 'blocks'"
                " AND items.state != 'closed'", (project,)).fetchall()
            blockers = {}
            for row in rows:
                blockers.setdefault(row["to_number"], set()).add(row["from_number"])
            working = [{"number": row["number"], "status": "in-progress",
                        "labels": [{"name": name} for name in self._labels(project, row["number"])]}
                       for row in self.db.execute("SELECT number FROM items WHERE project = ? AND kind = 'issue'"
                                                  " AND state = 'in-progress'", (project,)).fetchall()]
            numbers = sorted_order(queue, blockers, working)
            if numbers == was:
                return False
            for place, one in enumerate(numbers, start=1):
                self.db.execute("UPDATE items SET rank = ? WHERE project = ? AND number = ?", (place, project, one))
            self._event(project, None, "queue-sorted", order=numbers, was=was)
        return True
