"""
Tests for agent-desk/lib/assets.py and lib/shots.sh, which keep a review's screenshots and the web page's pasted
pictures in the state folder.
"""

import hashlib
import os
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import contextmanager
from pathlib import Path

LIB = Path(__file__).resolve().parents[1] / "lib"
sys.path.insert(0, str(LIB))

import assets  # noqa: E402
import store  # noqa: E402

REPO = "org/game"
DAY = 86400


class AssetsCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.desk = store.Store(self.root / "state" / "agent-desk" / "desk.sqlite")
        self.addCleanup(self.desk.close)
        self.assets = self.root / "state" / "agent-desk" / "assets"

    def picture(self, name, content):
        path = self.root / name
        path.write_bytes(content)
        return path

    def review(self, title="Paint the fence"):
        return self.desk.create(REPO, "review", title, branch=f"agent/{title.replace(' ', '-')}")

    def rows(self):
        return [tuple(row) for row in
                self.desk.db.execute("SELECT hash, project, number, path FROM assets ORDER BY path")]

    def close(self, number, days_ago):
        self.desk.set_state(REPO, number, "closed")
        stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - days_ago * DAY))
        self.desk.db.execute("UPDATE items SET closed_at = ? WHERE project = ? AND number = ?", (stamp, REPO, number))

    def test_save_names_each_picture_by_its_hash_and_records_it_against_the_review(self):
        number = self.review()
        near, wide = self.picture("near.jpg", b"near"), self.picture("wide.JPG", b"wide")
        hashes = assets.save(self.desk, REPO, number, [near, wide], self.assets)
        self.assertEqual(hashes, [hashlib.sha256(b"near").hexdigest(), hashlib.sha256(b"wide").hexdigest()])
        folder = self.assets / "org__game"
        self.assertEqual((folder / f"{hashes[0]}.jpg").read_bytes(), b"near")
        self.assertEqual(sorted(path.name for path in folder.iterdir()), sorted(f"{one}.jpg" for one in hashes))
        self.assertEqual(sorted(self.rows()), sorted((one, REPO, number, str(folder / f"{one}.jpg")) for one in hashes))

    def test_a_picture_saved_again_keeps_its_file_and_moves_to_the_newer_review(self):
        first, second = self.review(), self.review("Fix the gate")
        same = self.picture("shot.jpg", b"same")
        [digest] = assets.save(self.desk, REPO, first, [same], self.assets)
        assets.save(self.desk, REPO, second, [same], self.assets)
        self.assertEqual(self.rows(), [(digest, REPO, second, str(self.assets / "org__game" / f"{digest}.jpg"))])

    def test_save_refuses_a_number_that_is_no_review(self):
        issue = self.desk.create(REPO, "issue", "Paint the fence")
        with self.assertRaises(store.StoreError):
            assets.save(self.desk, REPO, issue, [self.picture("shot.jpg", b"x")], self.assets)
        self.assertEqual(self.rows(), [])
        self.assertFalse(self.assets.exists())

    def test_prune_deletes_only_the_pictures_of_reviews_closed_over_thirty_days_ago(self):
        old, recent, still_open = self.review("Old"), self.review("Recent"), self.review("Open")
        saved = {number: assets.save(self.desk, REPO, number, [self.picture(f"{number}.jpg", str(number).encode())],
                                     self.assets)[0] for number in (old, recent, still_open)}
        self.close(old, 31)
        self.close(recent, 29)
        self.assertEqual(assets.prune(self.desk), 1)
        folder = self.assets / "org__game"
        self.assertFalse((folder / f"{saved[old]}.jpg").exists())
        self.assertEqual(sorted(row[2] for row in self.rows()), [recent, still_open])
        self.assertTrue((folder / f"{saved[recent]}.jpg").exists())
        self.assertEqual(assets.prune(self.desk), 0)

    def test_save_without_a_review_records_a_picture_with_no_number(self):
        [digest] = assets.save(self.desk, REPO, None, [self.picture("pasted.jpg", b"pasted")], self.assets)
        self.assertEqual(self.rows(), [(digest, REPO, None, str(self.assets / "org__game" / f"{digest}.jpg"))])

    def test_a_pasted_picture_saved_again_for_a_review_keeps_no_number(self):
        number = self.review()
        pasted = self.picture("pasted.jpg", b"pasted")
        [digest] = assets.save(self.desk, REPO, None, [pasted], self.assets)
        assets.save(self.desk, REPO, number, [pasted], self.assets)
        self.assertEqual([row[2] for row in self.rows()], [None])
        self.close(number, 31)
        self.assertEqual(assets.prune(self.desk), 0)
        self.assertEqual([row[0] for row in self.rows()], [digest])

    def test_prune_never_deletes_a_picture_without_a_review(self):
        old = self.review("Old")
        [shot] = assets.save(self.desk, REPO, old, [self.picture("shot.jpg", b"shot")], self.assets)
        [pasted] = assets.save(self.desk, REPO, None, [self.picture("pasted.jpg", b"pasted")], self.assets)
        self.close(old, 31)
        self.assertEqual(assets.prune(self.desk, days=0), 1)
        self.assertEqual([row[0] for row in self.rows()], [pasted])
        self.assertTrue((self.assets / "org__game" / f"{pasted}.jpg").exists())
        self.assertFalse((self.assets / "org__game" / f"{shot}.jpg").exists())

    def test_prune_keeps_a_picture_an_open_item_still_shows(self):
        old = self.review("Old")
        in_body, in_comment, on_closed = (
            assets.save(self.desk, REPO, old, [self.picture(f"{name}.jpg", name.encode())], self.assets)[0]
            for name in ("body", "comment", "closed"))
        self.close(old, 31)
        self.desk.create("org/other", "issue", "Mend the fence", body=f"See ![fence](/api/asset/{in_body}).")
        issue = self.desk.create(REPO, "issue", "Paint the gate")
        self.desk.comment(REPO, issue, f"![gate](/api/asset/{in_comment})")
        gone = self.desk.create(REPO, "issue", "Old gate", body=f"![old](/api/asset/{on_closed})")
        self.desk.set_state(REPO, gone, "closed")
        self.assertEqual(assets.prune(self.desk), 1)
        self.assertEqual(sorted(row[0] for row in self.rows()), sorted([in_body, in_comment]))
        self.desk.set_state(REPO, issue, "closed")
        self.assertEqual(assets.prune(self.desk), 1)
        self.assertEqual([row[0] for row in self.rows()], [in_body])

    def test_prune_keeps_the_pictures_it_is_told_to_keep(self):
        old = self.review("Old")
        kept, dropped = (assets.save(self.desk, REPO, old, [self.picture(f"{name}.jpg", name.encode())],
                                     self.assets)[0] for name in ("kept", "dropped"))
        self.close(old, 31)
        self.assertEqual(assets.prune(self.desk, keep=[kept]), 1)
        self.assertEqual([row[0] for row in self.rows()], [kept])

    def test_prune_rechecks_inside_the_lock_what_changed_after_it_looked(self):
        old = self.review("Old")
        commented, reopened, imported, dropped = (
            assets.save(self.desk, REPO, old, [self.picture(f"{name}.jpg", name.encode())], self.assets)[0]
            for name in ("commented", "reopened", "imported", "dropped"))
        other_review = self.review("Other")
        [reopened] = assets.save(self.desk, REPO, other_review, [self.picture("reopened.jpg", b"reopened")],
                                 self.assets)
        for number in (old, other_review):
            self.close(number, 31)
        issue = self.desk.create(REPO, "issue", "Paint the gate")
        quiet = self.desk.create(REPO, "issue", "Mend the gate")
        other = store.Store(self.desk.path)
        self.addCleanup(other.close)
        looked = self.desk.write

        @contextmanager
        def write():
            # Another process changes the store between prune's read and its write lock.
            other.comment(REPO, issue, f"![gate](/api/asset/{commented})")
            other.set_state(REPO, other_review, "open")
            with other.write():
                other.db.execute("UPDATE items SET body = ? WHERE project = ? AND number = ?",
                                 (f"![gate](/api/asset/{imported})", REPO, quiet))
                other._event(REPO, None, "imported", host="github")
            with looked():
                yield self.desk

        self.desk.write = write
        self.assertEqual(assets.prune(self.desk), 1)
        self.assertEqual(sorted(row[0] for row in self.rows()), sorted([commented, reopened, imported]))
        self.assertFalse((self.assets / "org__game" / f"{dropped}.jpg").exists())

    def test_prune_holds_the_write_lock_briefly_on_a_store_the_live_ones_size(self):
        reviews, issues, comments, filler = 3200, 3300, 13700, "Paint the fence along the north field. " * 40
        stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 40 * DAY))
        hashes = [hashlib.sha256(str(number).encode()).hexdigest() for number in range(reviews)]
        # Each review closed 40 days ago with one picture. Every other issue is open, and every fifth open issue's
        # description and every fiftieth comment on an open issue links a picture, so those pictures stay.
        opened = range(reviews + 2, reviews + issues + 1, 2)
        in_body = {number: hashes[index] for index, number in enumerate(opened) if index % 5 == 0}
        in_comment = {index: hashes[-1 - index // 50] for index in range(0, comments, 50)}
        rows = [(REPO, number, "review", filler, "closed", stamp) for number in range(1, reviews + 1)]
        rows += [(REPO, number, "issue", filler + (f"![x](/api/asset/{in_body[number]})" if number in in_body else ""),
                  "open" if number in opened else "closed", None) for number in range(reviews + 1, reviews + issues + 1)]
        with self.desk.write():
            self.desk.db.executemany("INSERT INTO items (project, number, kind, title, body, state, created_at,"
                                     " updated_at, closed_at) VALUES (?, ?, ?, 'Fix', ?, ?, ?, ?, ?)",
                                     [(*row[:5], stamp, stamp, row[5]) for row in rows])
            self.desk.db.executemany(
                "INSERT INTO comments (project, number, author, body, created_at) VALUES (?, ?, 'you', ?, ?)",
                [(REPO, opened[index % len(opened)], filler[:400] + (f"![x](/api/asset/{in_comment[index]})"
                                                                      if index in in_comment else ""), stamp)
                 for index in range(comments)])
            self.desk.db.executemany("INSERT INTO assets (hash, project, number, path) VALUES (?, ?, ?, ?)",
                                     [(digest, REPO, number, str(self.root / f"{digest}.jpg"))
                                      for number, digest in enumerate(hashes, 1)])
        looked, held = self.desk.write, []

        @contextmanager
        def write():
            start = time.monotonic()
            with looked():
                yield self.desk
            held.append(time.monotonic() - start)

        self.desk.write = write
        kept = set(in_body.values()) | set(in_comment.values())
        self.assertEqual(assets.prune(self.desk), reviews - len(kept))
        self.assertEqual(sorted(row[0] for row in self.rows()), sorted(kept))
        self.assertEqual(len(held), 1)
        self.assertLess(held[0], 1)

class ShotsCase(unittest.TestCase):
    """Runs lib/shots.sh with a magick that copies its input, against a store in a temporary state folder."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        fakes = self.root / "bin"
        fakes.mkdir()
        # The real magick writes a JPEG; this one records its arguments, each ended by a NUL, and copies the picture
        # to the last argument.
        magick = fakes / "magick"
        magick.write_text(f'#!/usr/bin/env bash\nprintf "%s\\0" "$@" >"{self.root}/magick-args"\n'
                          'cp -- "$1" "${!#}"\n')
        magick.chmod(0o755)
        for name in ("gh", "git"):
            refused = fakes / name
            refused.write_text(f'#!/usr/bin/env bash\necho "{name} $*" >>"{self.root}/refused"\nexit 1\n')
            refused.chmod(0o755)
        self.env = {key: value for key, value in os.environ.items()
                    if key not in ("AGENT_DESK_RUN", "AGENT_DESK_AUTHOR", "AGENT_DESK_UNIT")}
        self.env.update({"PATH": f"{fakes}:{os.environ['PATH']}", "GH_REPO": REPO,
                         "XDG_STATE_HOME": str(self.root / "state"), "XDG_CONFIG_HOME": str(self.root / "config")})
        self.database = self.root / "state" / "agent-desk" / "desk.sqlite"
        desk = store.Store(self.database)
        self.review = desk.create(REPO, "review", "Paint the fence", branch="agent/issue-4")
        desk.close()
        self.near = self.root / "filter_near.png"
        self.near.write_bytes(b"near")

    def shots(self, *args):
        return subprocess.run(["bash", str(LIB / "shots.sh"), *args], cwd=self.root, env=self.env,
                              capture_output=True, text=True)

    def magick_args(self):
        return (self.root / "magick-args").read_text().split("\0")[:-1]

    def query(self, sql):
        with sqlite3.connect(self.database) as db:
            return db.execute(sql).fetchall()

    def test_shots_prints_markdown_that_shows_each_picture_from_the_page(self):
        done = self.shots(str(self.review), str(self.near))
        self.assertEqual(done.returncode, 0, done.stderr)
        digest = hashlib.sha256(b"near").hexdigest()
        self.assertEqual(done.stdout, f"![filter_near](/api/asset/{digest})\n")
        path = self.root / "state" / "agent-desk" / "assets" / "org__game" / f"{digest}.jpg"
        self.assertEqual(path.read_bytes(), b"near")
        self.assertEqual(self.query("SELECT hash, project, number, path FROM assets"),
                         [(digest, REPO, self.review, str(path))])
        self.assertEqual(self.query("SELECT COUNT(*) FROM comments"), [(0,)])
        self.assertFalse((self.root / "refused").exists())

    def test_shots_comment_adds_the_markdown_to_the_review(self):
        done = self.shots("--comment", str(self.review), str(self.near))
        self.assertEqual(done.returncode, 0, done.stderr)
        digest = hashlib.sha256(b"near").hexdigest()
        self.assertEqual(done.stdout, f"![filter_near](/api/asset/{digest})\nCommented on #{self.review}.\n")
        body = f"![filter_near](/api/asset/{digest})\n\n\n<sub>Posted by agent-desk</sub>\n"
        self.assertEqual(self.query("SELECT number, author, body FROM comments"), [(self.review, "you", body)])
        self.assertFalse((self.root / "refused").exists())

    def test_a_picture_named_like_an_option_or_markdown_reads_as_a_file_with_plain_alt_text(self):
        odd = self.root / "-help]x\n[y\\.png"
        odd.write_bytes(b"odd")
        done = self.shots(str(self.review), odd.name)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(done.stdout, f"![-helpxy](/api/asset/{hashlib.sha256(b'odd').hexdigest()})\n")
        self.assertEqual(self.magick_args()[0], str(odd))

    def test_shots_shrinks_a_picture_to_2560_pixels_wide_and_never_enlarges_one(self):
        done = self.shots(str(self.review), str(self.near))
        self.assertEqual(done.returncode, 0, done.stderr)
        args = self.magick_args()
        self.assertEqual(args[args.index("-resize") + 1], "2560x>")

    def test_shots_keeps_the_pictures_it_saves_for_a_review_closed_long_ago(self):
        desk = store.Store(self.database)
        desk.set_state(REPO, self.review, "closed")
        desk.db.execute("UPDATE items SET closed_at = '2020-01-01T00:00:00Z'")
        desk.close()
        done = self.shots(str(self.review), str(self.near))
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertNotIn("Deleted", done.stderr)
        self.assertEqual(self.query("SELECT hash FROM assets"), [(hashlib.sha256(b"near").hexdigest(),)])

    def test_save_without_a_review_shrinks_a_picture_and_records_no_number(self):
        done = subprocess.run([sys.executable, "-B", str(LIB / "assets.py"), "save", "--repo", REPO, str(self.near)],
                              cwd=self.root, env=self.env, capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stderr)
        digest = hashlib.sha256(b"near").hexdigest()
        self.assertEqual(done.stdout, f"{digest}\n")
        self.assertEqual(self.query("SELECT hash, number FROM assets"), [(digest, None)])
        args = self.magick_args()
        self.assertEqual(args[:2], [str(self.near), "-flatten"])
        self.assertEqual(args[args.index("-quality") + 1], "85")

    def test_save_names_a_picture_magick_cannot_read(self):
        (self.root / "bin" / "magick").write_text("#!/usr/bin/env bash\nexit 1\n")
        done = subprocess.run([sys.executable, "-B", str(LIB / "assets.py"), "save", "--repo", REPO, str(self.near)],
                              cwd=self.root, env=self.env, capture_output=True, text=True)
        self.assertEqual(done.returncode, 1)
        self.assertEqual(done.stderr, "agent-desk: magick couldn't read filter_near.png as a picture.\n")
        self.assertEqual(self.query("SELECT COUNT(*) FROM assets"), [(0,)])

    def test_shots_refuses_a_review_the_store_does_not_hold(self):
        done = self.shots("99", str(self.near))
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("no review #99", done.stderr)
        self.assertEqual(self.query("SELECT COUNT(*) FROM assets"), [(0,)])


if __name__ == "__main__":
    unittest.main()
