"""Tests for agent-desk/lib/config.py, which the shell scripts read .agent-desk.json through."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

CONFIG = Path(__file__).resolve().parents[1] / "lib" / "config.py"

SETTINGS = {
    "test": "just test",
    "env": {"WINE": "~/.wine", "MODE": "ci"},
    "worktree": {"seeds": [".godot/imported", "art/audio"], "setup": "just build"},
    "sync": {"skipWhile": []},
    "chores": {"every": {"audit": 3, "singleshot-untested-one": 4}, "gapHours": 18},
}


def read(*args, settings=SETTINGS):
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as handle:
        json.dump(settings, handle)
    try:
        result = subprocess.run([sys.executable, str(CONFIG), handle.name, *args], capture_output=True, text=True)
    finally:
        Path(handle.name).unlink()
    return result.returncode, result.stdout


class ConfigTest(unittest.TestCase):
    def test_a_string_prints_as_is(self):
        self.assertEqual(read("test"), (0, "just test\n"))

    def test_a_list_prints_one_item_per_line(self):
        self.assertEqual(read("worktree.seeds"), (0, ".godot/imported\nart/audio\n"))

    def test_an_object_prints_one_pair_per_line(self):
        self.assertEqual(read("env"), (0, "WINE=~/.wine\nMODE=ci\n"))

    def test_env_prints_each_variable_ended_by_a_nul_with_home_for_a_leading_tilde(self):
        self.assertEqual(read("--env"), (0, f"WINE={Path.home()}/.wine\0MODE=ci\0"))
        self.assertEqual(read("--env", settings={"env": ["MODE=ci"]}), (0, ""))
        self.assertEqual(read("--env", settings={}), (0, ""))

    def test_an_empty_list_prints_nothing(self):
        self.assertEqual(read("sync.skipWhile"), (0, "\n"))

    def test_a_missing_key_takes_the_default(self):
        self.assertEqual(read("sync.run", ""), (0, "\n"))
        self.assertEqual(read("chores.maxAuditIssues", "5"), (0, "5\n"))

    def test_a_missing_key_without_a_default_fails(self):
        self.assertEqual(read("sync.run")[0], 1)

    def test_chores_print_in_order_with_their_days_and_seconds(self):
        self.assertEqual(read("--chores"), (0, "audit 3 259200\nsingleshot-untested-one 4 345600\n"))

    def test_chores_print_sorted_by_name_whatever_order_the_config_lists_them(self):
        settings = {"chores": {"every": {"trim-comments": 7, "audit": 1, "refactor": 7, "add-tests": 1}}}
        self.assertEqual(read("--chores", settings=settings),
                         (0, "add-tests 1 86400\naudit 1 86400\nrefactor 7 604800\ntrim-comments 7 604800\n"))

    def test_a_fraction_of_a_day_prints_in_whole_seconds(self):
        settings = {"chores": {"every": {"audit": 0.5, "tidy": 2.0, "lint": 1 / 3}}}
        self.assertEqual(read("--chores", settings=settings),
                         (0, "audit 0.5 43200\nlint 0.333333 28800\ntidy 2 172800\n"))

    def test_a_chore_whose_days_arent_a_number_above_0_is_skipped_with_a_warning(self):
        settings = {"chores": {"every": {"audit": 0, "tidy": "3", "lint": True, "ok": 1}}}
        result = subprocess.run([sys.executable, str(CONFIG), "/dev/stdin", "--chores"], input=json.dumps(settings),
                                capture_output=True, text=True)
        self.assertEqual((result.returncode, result.stdout), (0, "ok 1 86400\n"))
        self.assertEqual(result.stderr.splitlines(), [
            f"Warning: chores.every.{skill} isn't a number of days above 0, so the chore timer skips it."
            for skill in ("audit", "lint", "tidy")])

    def test_scaled_prints_the_value_times_the_factor_in_a_whole_number(self):
        settings = {"chores": {"gapHours": 0.5, "minFreeGB": 12}}
        self.assertEqual(read("--scaled", "chores.gapHours", "3600", "18", settings=settings), (0, "1800\n"))
        self.assertEqual(read("--scaled", "chores.minFreeGB", "1048576", "3", settings=settings),
                         (0, "12582912\n"))

    def test_scaled_takes_the_default_for_a_missing_or_unusable_value(self):
        self.assertEqual(read("--scaled", "chores.minFreeGB", "1048576", "12"), (0, "12582912\n"))
        for value in ("18", -1, True):
            settings = {"chores": {"gapHours": value}}
            self.assertEqual(read("--scaled", "chores.gapHours", "3600", "18", settings=settings), (0, "64800\n"))

    def test_a_paused_chore_keeps_its_days_and_says_paused(self):
        settings = {"chores": {"every": {"audit": 3, "singleshot-untested-one": 4}, "paused": ["audit"]}}
        self.assertEqual(read("--chores", settings=settings),
                         (0, "audit 3 259200 paused\nsingleshot-untested-one 4 345600\n"))

    def test_a_paused_name_missing_from_every_is_ignored(self):
        settings = {"chores": {"every": {"audit": 3}, "paused": ["singleshot-untested-one"]}}
        self.assertEqual(read("--chores", settings=settings), (0, "audit 3 259200\n"))

    def test_paused_that_is_not_a_list_pauses_nothing(self):
        settings = {"chores": {"every": {"audit": 3}, "paused": "audit"}}
        self.assertEqual(read("--chores", settings=settings), (0, "audit 3 259200\n"))

    def test_the_shared_chores_file_issues_under_their_labels_by_default(self):
        self.assertEqual(read("--issue-label", "audit"), (0, "audit\n"))
        self.assertEqual(read("--issue-label", "audit-security"), (0, "security\n"))
        self.assertEqual(read("--issue-label", "audit-ux"), (0, "ux\n"))

    def test_a_chore_without_an_issue_label_fails(self):
        self.assertEqual(read("--issue-label", "singleshot-untested-one"), (1, ""))
        self.assertEqual(read("--issue-label")[0], 1)

    def test_issue_labels_add_to_and_change_the_defaults(self):
        settings = {"chores": {"issueLabels": {"triage": "bug", "audit-security": "sec", "audit": ""}}}
        self.assertEqual(read("--issue-label", "triage", settings=settings), (0, "bug\n"))
        self.assertEqual(read("--issue-label", "audit-security", settings=settings), (0, "sec\n"))
        # An empty label takes a default away, so the chore waits on its review instead.
        self.assertEqual(read("--issue-label", "audit", settings=settings), (1, ""))


if __name__ == "__main__":
    unittest.main()
