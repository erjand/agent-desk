"""Checks that no skill names a tool that desk_claude_run in lib/common.sh forbids with --disallowedTools, since a
headless agent that follows such a skill tries the tool and fails."""

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKILLS = sorted([*ROOT.glob("inbox/skills/*/SKILL.md"), *ROOT.glob(".agent-skills/*/SKILL.md")])


def disallowed_tools():
    """The tool names desk_claude_run passes to --disallowedTools."""
    found = re.findall(r"--disallowedTools (\S+)", (ROOT / "lib/common.sh").read_text())
    return [tool for value in found for tool in value.split(",")]


class SkillToolsTest(unittest.TestCase):
    def test_the_run_forbids_some_tools(self):
        self.assertIn("Monitor", disallowed_tools())

    def test_no_skill_names_a_forbidden_tool(self):
        self.assertTrue(SKILLS)
        tools = disallowed_tools()
        for skill in SKILLS:
            text = skill.read_text()
            for tool in tools:
                with self.subTest(skill=str(skill.relative_to(ROOT)), tool=tool):
                    self.assertNotRegex(text, rf"\b{re.escape(tool)}\b")


if __name__ == "__main__":
    unittest.main()
