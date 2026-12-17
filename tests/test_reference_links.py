"""Checks the links into docs/reference.md against its headings, so renaming or removing a heading fails the tests
instead of quietly breaking the links that point at it."""

import re
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REFERENCE = "docs/reference.md"
FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})")
HEADING = re.compile(r"^ {0,3}(#{1,6})[ \t]+(.*?)(?:[ \t]+#+)?[ \t]*$")
INLINE_LINK = re.compile(r"\[([^\]]*)\]\([^)]*\)")
SLUG_DROP = re.compile(r"[^\w\- ]")
# A link's target in Markdown, or a bare path in prose or a comment, into the reference doc.
OWN_LINK = re.compile(r"\]\(#([^)\s]+)\)")
INTO_LINK = re.compile(r"reference\.md#([\w\-]+)")


def unfenced(text):
    """The lines of `text` with the lines of fenced code blocks, fences included, blanked out, so line numbers stay
    the same."""
    lines = []
    fence = None
    for line in text.splitlines():
        match = FENCE.match(line)
        if fence is None:
            if match:
                fence = match.group(1)
                line = ""
        else:
            if match and match.group(1)[0] == fence[0] and len(match.group(1)) >= len(fence) \
                    and not line.strip()[len(match.group(1)):].strip():
                fence = None
            line = ""
        lines.append(line)
    return lines


def slug(heading):
    """The anchor GitHub gives a heading's text: its links reduced to their text, lowercased, with characters other
    than letters, digits, `_`, `-`, and spaces dropped, and each space turned into `-`."""
    text = INLINE_LINK.sub(r"\1", heading).lower()
    return SLUG_DROP.sub("", text).replace(" ", "-")


def anchors(text):
    """Each heading anchor in the Markdown `text`. A repeated slug gets `-1`, `-2`, and on, the way GitHub numbers
    them."""
    found = set()
    counts = {}
    for line in unfenced(text):
        match = HEADING.match(line)
        if not match:
            continue
        base = slug(match.group(2))
        count = counts.get(base, 0)
        counts[base] = count + 1
        found.add(base if count == 0 else f"{base}-{count}")
    return found


def broken(name, text, pattern, known):
    """A problem for each link in the file `name`, with contents `text`, whose anchor `pattern` captures and `known`
    lacks."""
    return [f"{name}:{number}: #{anchor} names no heading in {REFERENCE}"
            for number, line in enumerate(unfenced(text), 1)
            for anchor in pattern.findall(line) if anchor not in known]


def tracked():
    """The tracked files that exist in the tree. The hosted test workflow swaps the checkout for the published tree
    and keeps .git, so a tracked file can be missing."""
    out = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, text=True, check=True).stdout
    return [name for name in out.split("\0") if name and (ROOT / name).is_file()]


class SlugTest(unittest.TestCase):
    def test_it_lowercases_and_turns_spaces_into_hyphens(self):
        self.assertEqual(slug("Backup and restore"), "backup-and-restore")

    def test_it_drops_punctuation_and_keeps_underscores_and_hyphens(self):
        self.assertEqual(slug("Auto, Manual, and Hold"), "auto-manual-and-hold")
        self.assertEqual(slug("The `agent-desk` command's my_flag"), "the-agent-desk-commands-my_flag")

    def test_a_link_in_a_heading_keeps_only_its_text(self):
        self.assertEqual(slug("See [the config](#the-config)"), "see-the-config")


class AnchorsTest(unittest.TestCase):
    def test_a_repeated_heading_gets_a_number(self):
        self.assertEqual(anchors("## Notes\n\n## Notes\n\n### Notes\n"), {"notes", "notes-1", "notes-2"})

    def test_a_heading_in_a_fenced_block_is_skipped(self):
        text = "## Real\n\n```bash\n# not a heading\n```\n\n~~~\n## Also not\n~~~\n"
        self.assertEqual(anchors(text), {"real"})

    def test_a_shorter_fence_inside_a_block_does_not_close_it(self):
        text = "````md\n```\n## Inside\n```\n````\n## After\n"
        self.assertEqual(anchors(text), {"after"})

    def test_closing_hashes_are_not_part_of_the_heading(self):
        self.assertEqual(anchors("## Releasing ##\n"), {"releasing"})


class BrokenTest(unittest.TestCase):
    def test_a_link_to_a_missing_heading_is_reported_and_one_to_a_heading_is_not(self):
        text = "## Issue lifecycle\n\nSee [How work flows](#issue-lifecycle) and [gone](#gone-heading).\n"
        self.assertEqual(broken("doc.md", text, OWN_LINK, anchors(text)),
                         [f"doc.md:3: #gone-heading names no heading in {REFERENCE}"])

    def test_a_link_from_another_file_is_checked_by_its_anchor(self):
        text = "Read [the\nconfig](docs/reference.md#the-config) and [this](docs/reference.md#no-such-thing).\n"
        self.assertEqual(broken("README.md", text, INTO_LINK, {"the-config"}),
                         [f"README.md:2: #no-such-thing names no heading in {REFERENCE}"])

    def test_a_link_in_a_fenced_block_is_skipped(self):
        text = "```markdown\n[x](docs/reference.md#missing)\n[y](#missing)\n```\n"
        self.assertEqual(broken("a.md", text, INTO_LINK, set()), [])
        self.assertEqual(broken("a.md", text, OWN_LINK, set()), [])


class RepositoryTest(unittest.TestCase):
    def test_every_link_into_the_reference_names_a_heading(self):
        text = (ROOT / REFERENCE).read_text(encoding="utf-8")
        known = anchors(text)
        found = broken(REFERENCE, text, OWN_LINK, known)
        here = Path(__file__).resolve().relative_to(ROOT).as_posix()
        for name in tracked():
            if name == here:
                continue
            try:
                other = (ROOT / name).read_text(encoding="utf-8")
            except UnicodeDecodeError:
                continue
            found += broken(name, other, INTO_LINK, known)
        if found:
            self.fail("These links name a heading the reference doc doesn't have. Point them at a heading it has, "
                      "or rename the heading back:\n" + "\n".join(found))


if __name__ == "__main__":
    unittest.main()
