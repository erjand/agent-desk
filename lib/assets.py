"""
Keeps the pictures `agent-desk shots` saves for reviews and the web page's Markdown boxes take from a paste, in the
state folder and the store's `assets` table.

    python3 assets.py save [--repo <owner/repo>] [--review <n>] <picture>...   prints each picture's hash, in order
    python3 assets.py prune [--days 30] [--keep <hash>]...                     prints how many pictures it deleted

`save` shrinks each picture through `magick` to a JPEG at most 2560 pixels wide, copies it to
`assets/<owner>__<repo>/<hash>.jpg` in agent-desk's state folder, named by the SHA-256 of its content, and records its
hash, project, review, and path in `assets`. A pasted picture has no review: its issue may not exist yet. The web
server serves each one at `/api/asset/<hash>`. A picture saved again keeps its file, and the row moves to the newer
review, whose comment is the newer one to show it. A picture saved once without a review keeps no review.

`agent-desk issue view` and `review view` list the pictures an item's description and comments link to through
`linked`, with each one's file, so an agent can open them.

`prune` deletes the files and rows of every project's pictures whose review closed more than `--days` days ago, except
the ones `--keep` names, such as those `agent-desk shots` saved in the same call for a review closed long ago, and the
ones the description or a comment of an open issue or review still shows. It never deletes a picture without a review.
"""

import argparse
import hashlib
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import store

ASSETS = store.STATE / "assets"
DAYS = 30
# A link to a picture the web server serves by its hash, as `agent-desk shots` and a paste write one.
LINK = re.compile(r"/api/asset/([0-9a-f]{64})(?![0-9a-f])")


def folder(project, root=None):
    """The folder that holds a project's pictures."""
    return (Path(root) if root else ASSETS) / store.project_key(project)


def shrink(pictures, folder):
    """
    Converts each picture through `magick` to a JPEG at most 2560 pixels wide, at quality 85, in `folder`, and returns
    the JPEGs' paths in order. Each picture goes to magick as an absolute path, so a name such as `-help.png` reads as a
    file, not an option.
    """
    jpegs = []
    for picture in map(Path, pictures):
        jpeg = Path(folder) / f"{len(jpegs)}.jpg"
        done = subprocess.run(["magick", str(picture.absolute()), "-flatten", "-resize", "2560x>", "-quality", "85",
                               str(jpeg)], capture_output=True, text=True)
        if done.returncode != 0:
            raise store.StoreError(f"magick couldn't read {picture.name} as a picture.")
        jpegs.append(jpeg)
    return jpegs


def save(desk, project, number, pictures, root=None):
    """
    Copies each picture into the project's folder, records it against review `number`, or against no review when
    `number` is None, and returns their hashes.
    """
    if number is not None:
        desk.item(project, number, "review")
    place = folder(project, root)
    place.mkdir(parents=True, exist_ok=True)
    saved = []
    for picture in map(Path, pictures):
        digest = hashlib.sha256(picture.read_bytes()).hexdigest()
        target = place / f"{digest}{picture.suffix.lower()}"
        if not target.exists():
            # Through a temporary name in the same folder, so the server never reads half a picture.
            partial = target.with_name(f".{target.name}.partial")
            shutil.copyfile(picture, partial)
            partial.replace(target)
        saved.append((digest, str(target)))
    with desk.write():
        desk.db.executemany(
            "INSERT INTO assets (hash, project, number, path) VALUES (?, ?, ?, ?) ON CONFLICT (hash) DO UPDATE"
            " SET project = excluded.project, path = excluded.path, number = CASE WHEN assets.number IS NULL"
            " THEN NULL ELSE excluded.number END",
            [(digest, project, number, path) for digest, path in saved])
    return [digest for digest, _ in saved]


def linked(desk, texts):
    """
    Each picture the texts link to at `/api/asset/<hash>`, once, in the order the links first appear, as its hash and
    the path the `assets` table holds for it. The path is None when the table doesn't hold the hash or its file is
    gone.
    """
    found = []
    for digest in dict.fromkeys(match for text in texts for match in LINK.findall(text or "")):
        row = desk.db.execute("SELECT path FROM assets WHERE hash = ?", (digest,)).fetchone()
        found.append({"hash": digest, "path": row["path"] if row and Path(row["path"]).is_file() else None})
    return found


def shown(desk, items=None):
    """
    The hashes of the pictures that an open item's description or comment links to, in any project, from one pass
    over the bodies. With `items`, a list of (project, number) pairs, it reads only those items and their comments.
    """
    where = "items.state != 'closed' AND instr({0}.body, '/api/asset/') > 0"
    bodies = (f"SELECT body FROM items WHERE {where.format('items')}",
              f"SELECT comments.body FROM comments JOIN items ON items.project = comments.project"
              f" AND items.number = comments.number WHERE {where.format('comments')}")
    if items is None:
        rows = [row for sql in bodies for row in desk.db.execute(sql)]
    else:
        one = " AND items.project = ? AND items.number = ?"
        rows = [row for pair in items for sql in bodies for row in desk.db.execute(sql + one, pair)]
    return {match for row in rows for match in LINK.findall(row["body"])}


def prune(desk, days=DAYS, now=None, keep=()):
    """
    Deletes the pictures of reviews closed more than `days` days ago, except those whose hashes `keep` holds and those
    an open item's description or comment links to in any project, and returns how many it deleted. A picture without
    a review joins no item, so it stays.

    It finds the pictures outside the write lock, since a reader in WAL mode holds up no writer. Inside the lock it
    rereads only the items that the events since then name, or every open item after an import, which writes no
    event of its own for each item, and it deletes a picture only while its review is still closed past the cutoff.
    """
    cutoff = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime((now or time.time()) - days * 86400))
    # Every change up to the mark shows in the reads below, so the events after it name each item that changed since.
    mark = desk.last_event()
    old = [row["hash"] for row in desk.db.execute(
        "SELECT assets.hash FROM assets JOIN items ON items.project = assets.project AND items.number = assets.number"
        " WHERE items.kind = 'review' AND items.state = 'closed' AND items.closed_at < ?", (cutoff,))
        if row["hash"] not in keep]
    if old:
        linked_now = shown(desk)
        old = [digest for digest in old if digest not in linked_now]
    if not old:
        return 0
    paths = []
    with desk.write():
        changed = desk.db.execute("SELECT DISTINCT project, number, type FROM events WHERE id > ?", (mark,)).fetchall()
        if any(row["type"] == "imported" for row in changed):
            relinked = shown(desk)
        else:
            relinked = shown(desk, sorted({(row["project"], row["number"]) for row in changed
                                           if row["number"] is not None}))
        for digest in old:
            if digest not in relinked:
                paths += [row["path"] for row in desk.db.execute(
                    "DELETE FROM assets WHERE hash = ? AND EXISTS (SELECT 1 FROM items WHERE items.project ="
                    " assets.project AND items.number = assets.number AND items.kind = 'review'"
                    " AND items.state = 'closed' AND items.closed_at < ?) RETURNING path", (digest, cutoff))]
    for path in paths:
        Path(path).unlink(missing_ok=True)
    return len(paths)


def main(argv):
    top = argparse.ArgumentParser(prog="assets.py", description="Pictures the desk keeps for reviews and pastes.")
    verbs = top.add_subparsers(dest="verb", required=True)
    saving = verbs.add_parser("save")
    saving.add_argument("--repo", "-R")
    saving.add_argument("--review", type=int)
    saving.add_argument("pictures", nargs="+")
    pruning = verbs.add_parser("prune")
    pruning.add_argument("--days", type=int, default=DAYS)
    pruning.add_argument("--keep", action="append", default=[])
    args = top.parse_args(argv)
    try:
        desk = store.Store()
        try:
            if args.verb == "save":
                with tempfile.TemporaryDirectory(prefix="agent-desk-shrink-") as folder:
                    jpegs = shrink(args.pictures, folder)
                    print("\n".join(save(desk, args.repo or store.repo_here(), args.review, jpegs)))
            else:
                print(prune(desk, args.days, keep=args.keep))
        finally:
            desk.close()
    except store.StoreError as problem:
        print(f"agent-desk: {problem}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
