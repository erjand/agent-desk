"""Reads a project's .agent-desk.json for the shell scripts, which have no JSON parser of their own.

    python3 config.py <file> <key.path> [default]   prints a string or number, each item of a list on its own line,
                                                    or each entry of an object as KEY=VALUE on its own line
    python3 config.py <file> --chores               prints each chore as "<skill> <days> <seconds>", sorted by
                                                    name, with " paused" after a chore listed in chores.paused, and
                                                    skips a chore whose days aren't a number above 0, with a warning
    python3 config.py <file> --scaled <key.path> <factor> <default>
                                                    prints the number at the path, or the default where it is missing
                                                    or isn't a number of 0 or more, times the factor and rounded to a
                                                    whole number, so bash arithmetic can use it
    python3 config.py <file> --issue-label <skill>  prints the label a chore files its issues under, from
                                                    chores.issueLabels over CHORE_ISSUE_LABELS, failing for a chore
                                                    that files none
    python3 config.py <file> --env                  prints each variable of the project's env as KEY=VALUE, each
                                                    ended by a NUL byte, with a leading ~/ read as the home folder
"""

import json
import math
import sys
from pathlib import Path

# The label each shared chore files its issues under, which the chore timer counts to hold the chore back. A project's
# chores.issueLabels adds to these or changes them.
CHORE_ISSUE_LABELS = {"audit": "audit", "audit-security": "security", "audit-ux": "ux"}


def read(checkout):
    """A checkout's .agent-desk.json as an object, or an empty one when it is missing or isn't an object."""
    try:
        with open(Path(checkout) / ".agent-desk.json", encoding="utf-8") as handle:
            config = json.load(handle)
    except (OSError, ValueError):
        return {}
    return config if isinstance(config, dict) else {}


def lookup(config, path):
    """The value at a dotted path, or None where any part is missing."""
    value = config
    for part in path.split("."):
        if not isinstance(value, dict) or part not in value:
            return None
        value = value[part]
    return value


def issue_label(config, skill):
    """The label a chore files its issues under, from chores.issueLabels over CHORE_ISSUE_LABELS, or None for a chore
    that opens reviews instead."""
    labels = lookup(config, "chores.issueLabels")
    labels = {**CHORE_ISSUE_LABELS, **(labels if isinstance(labels, dict) else {})}
    label = labels.get(skill)
    return label if isinstance(label, str) and label.strip() else None


def run_env(config):
    """The environment the project's `env` gives its runs and worktrees, with a leading ~/ read as the home folder."""
    pairs = lookup(config, "env")
    if not isinstance(pairs, dict):
        return {}
    home = str(Path.home())
    return {str(key): (f"{home}/{value[2:]}" if str(value).startswith("~/") else str(value))
            for key, value in pairs.items()}


def number(value):
    """Whether a JSON value is a finite number of 0 or more; JSON's true and false don't count."""
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and value >= 0


def render(value):
    """The lines a value prints as: one per list item, one KEY=VALUE per object entry, or the value itself."""
    if isinstance(value, list):
        return [str(item) for item in value]
    if isinstance(value, dict):
        return [f"{key}={item}" for key, item in value.items()]
    if isinstance(value, bool):
        return ["true" if value else "false"]
    return [str(value)]


def main(argv):
    if len(argv) < 3:
        print(__doc__.strip(), file=sys.stderr)
        return 2
    with open(argv[1], encoding="utf-8") as handle:
        config = json.load(handle)
    if argv[2] == "--chores":
        paused = lookup(config, "chores.paused")
        paused = set(paused) if isinstance(paused, list) else set()
        for skill, days in sorted((lookup(config, "chores.every") or {}).items()):
            if not number(days) or days <= 0:
                print(f"Warning: chores.every.{skill} isn't a number of days above 0, so the chore timer skips it.",
                      file=sys.stderr)
                continue
            print(skill, f"{days:g}", round(days * 86400), *(["paused"] if skill in paused else []))
        return 0
    if argv[2] == "--scaled":
        if len(argv) < 6:
            print(__doc__.strip(), file=sys.stderr)
            return 2
        path, factor, default = argv[3], float(argv[4]), float(argv[5])
        value = lookup(config, path)
        if value is not None and not number(value):
            print(f"Warning: {path} isn't a number of 0 or more, so the chore timer uses {argv[5]}.", file=sys.stderr)
        print(round((value if number(value) else default) * factor))
        return 0
    if argv[2] == "--env":
        sys.stdout.write("".join(f"{key}={value}\0" for key, value in run_env(config).items()))
        return 0
    if argv[2] == "--issue-label":
        label = issue_label(config, argv[3]) if len(argv) > 3 else None
        if label is None:
            return 1
        print(label)
        return 0
    value = lookup(config, argv[2])
    if value is None:
        if len(argv) > 3:
            print(argv[3])
            return 0
        return 1
    print("\n".join(render(value)))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
