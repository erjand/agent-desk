"""Tests for agent-desk/lib/seeds.py, which counts lib/seed.sh's copies of each project's seeds and writes the
dispatcher's startup note about seeds whose every copy writes all of them."""

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))

import seeds  # noqa: E402

NOW = 1_000_000


class SeedNoteTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.checkout = self.root / "game"
        (self.checkout / "target").mkdir(parents=True)
        (self.checkout / "target" / "app").write_bytes(b"x" * 8192)
        (self.checkout / ".agent-desk.json").write_text(json.dumps({"worktree": {"seeds": ["target", "missing"]}}))
        self.log = self.root / "seed-copies.log"
        target = self.checkout / "target"
        self.log.write_text(f"{NOW - seeds.DAY - 1}\t{target}\n{NOW - 60}\t{target}\n{NOW - 30}\t{target}/\n"
                            f"{NOW - 10}\t{self.root}/other/target\nnot a line\n")
        self.projects = [("org/game", str(self.checkout))]

    def notes(self, shares=False, minimum=1):
        with mock.patch.object(seeds, "shares_blocks", return_value=shares), \
                mock.patch.object(seeds, "filesystem", return_value="ext2/ext3"):
            return seeds.notes(self.projects, NOW, self.log, minimum)

    def test_a_large_seed_on_a_filesystem_without_shared_blocks_gets_a_note_with_its_copies_of_the_last_day(self):
        [note] = self.notes()
        size = seeds.size_of(self.checkout / "target")
        self.assertEqual(note, f"org/game: the seed target holds {size / 10**9:.1f} GB in {self.checkout}, on a "
                               "ext2/ext3 filesystem that can't share blocks between copies, so each worktree's copy "
                               "writes all of it. The desk copied it 2 times in the last day.")

    def test_a_seed_on_a_filesystem_that_shares_blocks_or_under_the_size_gets_none(self):
        self.assertEqual(self.notes(shares=True), [])
        self.assertEqual(self.notes(minimum=10**12), [])

    def test_the_probe_copies_in_the_checkouts_git_folder_and_leaves_nothing(self):
        (self.checkout / ".git").mkdir()
        self.assertEqual(seeds.probe_folder(self.checkout), self.checkout / ".git")
        self.assertIn(seeds.shares_blocks(self.checkout / ".git"), (True, False))
        self.assertEqual(list((self.checkout / ".git").iterdir()), [])
        self.assertFalse(seeds.shares_blocks(self.root / "nowhere"))

    def test_the_note_says_each_line_then_keeps_only_the_last_days_copies(self):
        said = []
        with mock.patch.object(seeds, "shares_blocks", return_value=False), \
                mock.patch.object(seeds, "NOTE_BYTES", 1):
            seeds.note(self.projects, said.append, NOW, self.log)
        self.assertEqual(len(said), 1)
        self.assertEqual(len(self.log.read_text().splitlines()), 3)
        seeds.note([], said.append, NOW + seeds.DAY, self.log)
        self.assertEqual(self.log.read_text(), "")

    def test_a_missing_log_counts_no_copies_and_stays_missing(self):
        self.log.unlink()
        self.assertIn("copied it 0 times", self.notes()[0])
        seeds.note([], print, NOW, self.log)
        self.assertFalse(self.log.exists())


if __name__ == "__main__":
    unittest.main()
