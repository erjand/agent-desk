"""Prints what failed in a local branch check's log, the lines that say why, for the agent that fixes the branch and
for the board:

    python3 failures.py excerpt <n>              prints what failed in each failed local check of review n's head, for
                                                 lib/fix.sh
    python3 failures.py cause <n>                prints `base` when a failed check of review n's head was a re-check
                                                 after its base moved, `own` when it failed on its own, and nothing
                                                 when none failed
    python3 failures.py log <file>               prints what failed in a local branch check's log, as lib/checks.py
                                                 writes it
    python3 failures.py first <file>             prints the one line of such a log that a board row quotes

An excerpt quotes the log lines that say what failed, each but a compiler's with the lines after it, which hold a failed
test's expected and actual values. A summary, which lib/merges.py gives a review that leaves the queue for failed
checks, names the first failing tests. A board row quotes the first line that names a failed test, or the excerpt's
first line when the log names none.
"""

import json
import re
import sys
from pathlib import Path

import review_checks
import store
from store_checks import check_fields

# How many lines follow each failing line, and how many an excerpt quotes in all.
CONTEXT = 4
MAX_LINES = 60
# Log lines that say what failed; a count of no failures or errors, as a passing test summary or build prints; and the
# lines a recipe runner prints about a failed step, which don't say why.
FAILURE_LINE = re.compile(r"\berror\b|exception|panic|traceback|\bfail(s|ed|ure)?\b|\bassert", re.I)
PASSING_LINE = re.compile(r"\bfail(ed|ures?)?:?\s+0\b|\b0\s+(errors?\b|error\(s\)|fail(ed|ures?)?\b)", re.I)
RUNNER_LINE = re.compile(r"^error: recipe `[^`]*` failed", re.I)
# A compiler's error at a file's line and column, which the lines after it, from a parallel build, don't explain.
COMPILER_LINE = re.compile(r"[(:]\d+[,:]\d+\)?:\s*(error|warning)\b", re.I)
# A warning, such as Python's `ResourceWarning: …`, a tool's `warning: …`, or a compiler's at a file's line and column,
# and the tracemalloc hint Python prints after an unclosed resource's warning. A failure word after it doesn't count.
WARNING = re.compile(r"\b\w*warning:|[(:]\d+[,:]\d+\)?:\s*warning\b|\benable tracemalloc\b", re.I)
# The `level` of a JSON log line, in lowercase, that puts the line below an error.
BELOW_ERROR = {"trace", "debug", "info", "notice", "warn", "warning"}
# A path or a file name, such as `Content/Audio/UI/error.wav` or `exception_handler.py`, which a failure word inside
# doesn't make a failure line.
PATH = re.compile(r"\S*[/\\]\S*|[\w.-]*\.[a-z0-9]{1,4}")
TOKEN_END = ":,;)]}'\"`"
# A command's flag, such as `--error-on-warnings` or `--on-panic=abort`, in a command a recipe echoes before it runs.
FLAG = re.compile(r"--?\w[\w.-]*(?:=.*)?")
# cargo's lines about a package it builds, fetches, or locks, or a command or doc tests it runs, such as
# `Checking quick-error v2.0.1`, `Compiling panic_abort v0.0.0 (/usr/lib/…)`, and `Doc-tests panic_log`; and git's
# `HEAD is now at <sha> <subject>` and `Previous HEAD position was <sha> <subject>`. The names and subjects in them can
# hold a failure word.
PROGRESS_LINE = re.compile(
    r"^\s*(?:(?:Compiling|Checking|Documenting|Fresh|Dirty|Scraping|Downloading|Downloaded|Unpacking|Installing|"
    r"Adding|Locking|Updating|Upgrading|Downgrading|Removing)\s+\S+ v\d+\.\d+\.\d+\S*(?: (?:\(|->).*)?$"
    r"|Running `.*`$|Doc-tests \S+$|(?:HEAD is now at|Previous HEAD position was) [0-9a-f]{7,64}\b)")
# A local check's worktree, and the lines lib/checks.py writes around each step's output.
SCRATCH = re.compile(r"[^\s\"'(]*/agent-desk/checks/[^/\s]+/")
CHECK_LINE = re.compile(r"^== |^Check \d+ of |^It runs in check slot \d+|^Seconds by step: |^The check \w+\.$")


def clean_local(line):
    """A local check's log line without the check's own step lines and its worktree's path."""
    return "" if CHECK_LINE.match(line) else SCRATCH.sub("", line).rstrip()


def in_path_or_flag(line, match):
    """
    Whether a failure word FAILURE_LINE matched lies in a path, a file name, or an unquoted flag, the line's word
    around it. A quoted flag still counts, since a tool quotes the one it refuses.
    """
    start = max(line.rfind(" ", 0, match.start()), line.rfind("\t", 0, match.start())) + 1
    token = line[start:].split(None, 1)[0].rstrip(TOKEN_END)
    return bool(FLAG.fullmatch(token) or PATH.fullmatch(token.lstrip("\"'`([{")))


def logged_below_error(line):
    """Whether a line is a JSON object, as an app's structured log prints, whose `level` is one of BELOW_ERROR."""
    if not line.lstrip().startswith("{"):
        return False
    try:
        level = json.loads(line).get("level")
    except ValueError:
        return False
    return isinstance(level, str) and level.lower() in BELOW_ERROR


def says_what_failed(line):
    """
    Whether a log line says what failed: it names a failed test, or it holds a failure word outside a path, a file
    name, or a command's flag, and before any warning. A JSON log line with a level below error doesn't, whatever words
    it holds.
    """
    if test_name(line):
        return True
    warning = WARNING.search(line)
    head = line[:warning.start()] if warning else line
    if all(in_path_or_flag(line, match) for match in FAILURE_LINE.finditer(head)):
        return False
    return not logged_below_error(line)


def failure_excerpt(log, context=CONTEXT, limit=MAX_LINES):
    """
    The log lines that say what failed, in the log's order, each but a compiler's error with the `context` lines after
    it, and how many more such lines the excerpt leaves out past `limit`. The lines that name a failed test stay in
    ahead of the others. When no line says what failed, the last line before each of the recipe runner's lines about a
    failed step does, since that step's output ends with why it failed; a log without those lines gives its last lines.
    Lines about tests that didn't fail, and the PROGRESS_LINE ones, are left out of all of these.
    """
    lines, before_runner = [], set()
    for one in map(clean_local, log.splitlines()):
        if not one.strip() or (not test_name(one) and (
                PASSING_LINE.search(one) or PROGRESS_LINE.match(one) or names_unfailed_test(one))):
            continue
        if RUNNER_LINE.match(one.strip()):
            if lines:
                before_runner.add(len(lines) - 1)
            continue
        lines.append(one)
    failing = [index for index, line in enumerate(lines) if says_what_failed(line)] or sorted(before_runner)
    keep = set()
    for index in failing:
        after = 0 if COMPILER_LINE.search(lines[index]) else context
        keep.update(range(index, min(index + after + 1, len(lines))))
    chosen = [lines[index] for index in sorted(keep)] if keep else lines[-limit:]
    seen, excerpt = set(), []
    for line in chosen:
        if line not in seen:
            seen.add(line)
            excerpt.append(line)
    if len(excerpt) <= limit:
        return excerpt, 0
    first = sorted(range(len(excerpt)), key=lambda index: test_name(excerpt[index]) is None)[:limit]
    return [excerpt[index] for index in sorted(first)], len(excerpt) - limit


def log_excerpt(path, context=CONTEXT, limit=MAX_LINES):
    """failure_excerpt of a local check's log file, as lib/checks.py writes it."""
    return failure_excerpt(Path(path).read_text(encoding="utf-8", errors="replace"), context, limit)


# How a brief says each way a check can fail ended.
ENDED = {"failed": "failed", "timed-out": "timed out", "lost": "was lost"}


def brief(check, excerpt, more):
    """
    A failed local check's name, how it ended, its log's path, and the log lines that say what failed, as lib/fix.sh
    tells its agent. `check` is a row of the store's `checks`.
    """
    log = check.get("log_path")
    ended = ENDED.get(check["status"], check["status"])
    if not log:
        return f"{check['name']} {ended} before it wrote a log."
    quoted = "\n".join(excerpt) or "The check's log shows no lines."
    tail = f"\n({more} more lines in {log}.)" if more else ""
    return f"{check['name']} {ended}: {log}\n\n{quoted}{tail}"


def telling_attempt(desk, check):
    """
    The attempt of a failed check whose log says what failed: `check` itself, or the first attempt when `check` is a
    second one that ran out of time and the first one failed. Both are rows of the store's `checks`.
    """
    if check["attempt"] == 1 or not ran_out_of_time(check):
        return check
    ended = desk.ended_checks(check["project"], check["branch"], check["head_sha"])
    first = next((row for row in ended if row["id"] < check["id"]), None)
    if first and first["attempt"] == 1 and first["status"] in review_checks.FAILED and not ran_out_of_time(first):
        return first
    return check


def telling_checks(desk, repo, branch, head, checks):
    """
    `checks`, as the store's newest_checks gives those of `head` on `branch`, with the telling_attempt in place of one
    that timed out.
    """
    if not any(check["status"] == "timed-out" for check in checks):
        return checks
    # A check that timed out stands while a later one waits or runs, so it's the newest that ended.
    return [check_fields(telling_attempt(desk, desk.ended_checks(repo, branch, head)[0]))]


def failed_on_head(desk, repo, head):
    """
    The newest check of each name on commit `head` that failed, timed out, or was lost, each as its telling_attempt,
    as rows of the store's `checks`.
    """
    failed = [row for row in desk.head_checks(repo, head) if row["status"] in review_checks.FAILED] if head else []
    # A first attempt whose setup failed is the newest check named `setup` as well as the second attempt's telling one.
    return list({row["id"]: row for row in (telling_attempt(desk, check) for check in failed)}.values())


def failed_checks(desk, repo, number, checkout):
    """
    failed_on_head of review `number`'s head, the commit the review's branch points at in the main checkout, as
    lib/review_checks.py finds it.
    """
    _, head = review_checks.head_of(desk, repo, number, checkout)
    return failed_on_head(desk, repo, head)


def check_brief(check):
    """brief of a failed check, quoting no lines when its log is gone."""
    try:
        excerpt, more = log_excerpt(check["log_path"]) if check.get("log_path") else ([], 0)
    except OSError:
        excerpt, more = [], 0
    return brief(check, excerpt, more)


def failure_cause(desk, repo, number, checkout):
    """
    Why review `number`'s head fails its checks: "base" when a failed check is a re-check after its base moved, "own"
    when the head's own check failed, and "" when none failed.
    """
    failed = failed_checks(desk, repo, number, checkout)
    if not failed:
        return ""
    return "base" if any(row.get("recheck") for row in failed) else "own"


def excerpt_review(desk, repo, number, checkout):
    """The briefs of each failed check on review `number`'s head, read from the local store and git."""
    return "\n\n".join(check_brief(check) for check in failed_checks(desk, repo, number, checkout))


# How cargo-nextest marks a test that failed, crashed, or left a process running, and the shorter marks it gives a try
# of a test it retries. SIGTERM and SIGKILL aren't here, since a stop, such as a check's time limit, ends tests with the
# first and then, when a test ignores it, the second.
NEXTEST_FAILED = (r"FAIL|TIMEOUT|TMT|XFAIL|LEAK-FAIL|LKFAIL|FAIL \+ LEAK|FL\+LK|FLKY-FL \d+/\d+|(?:ABORT )?SIG \d+|"
                  r"(?:SIG)?(?:ILL|TRAP|ABRT|BUS|FPE|SEGV|PIPE|ALRM)")
NEXTEST_TIME = r"\s+\[\s*[\d.]+m?s\]\s+"
# The lines that name a failed test, each with the name as its first group, or as its second for unittest's, whose first
# is the test method: cargo-nextest's `FAIL [ 3.054s] (113/241) crate::binary test` or `TRY 2 FAIL [ …`, libtest's
# `test a::b ... FAILED`, unittest's `FAIL: test_x (module.Case.test_x)`, pytest's `FAILED tests/a.py::test_b - …`, go's
# `--- FAIL: TestX`, dotnet's `Failed Name(a: 3) [9 ms]`, `[< 1 ms]`, or `[1 m 3 s]`, bun's `(fail) name [1.2ms]`,
# node's and jest's `✖ name (1.2ms)`, and a runner's `FAIL name: why`. A try that cargo-nextest follows with another
# doesn't match: its count is dashes, such as `TRY 2 FAIL [ 0.002s] (───) …`, or it's the first try.
TEST_LINES = (
    re.compile(rf"^\s*(?:TRY (?!1 )\d+ )?(?:{NEXTEST_FAILED}){NEXTEST_TIME}"
               r"(?:\(\s*\d+/\d+\)\s+)?(?!\s*\(─)(.+?)\s*$"),
    re.compile(r"^\s*test (\S+) \.\.\. FAILED\s*$"),
    re.compile(r"^(?:FAIL|ERROR): (\w+) \(([\w.]+)\)"),
    re.compile(r"^FAILED (\S+::\S+)"),
    re.compile(r"^\s*--- FAIL: (\S+)"),
    re.compile(r"^\s*Failed (\S.*) \[(?:< )?[\d.]+ (?:ms|[smhd])(?: \d+ (?:ms|[smhd]))*\]\s*$"),
    re.compile(r"^\s*\(fail\) (.+?)(?: \[[\d.]+m?s\])?\s*$"),
    re.compile(r"^\s*[✖✕] (.+?) \([\d.]+ ?m?s\)\s*$"),
    re.compile(r"^FAIL ([^:\[\s][^:\[]*?): "),
)
# cargo-nextest's lines, apart from those TEST_LINES matches, about a test that hasn't failed for good: a try that
# passed, that another try follows, or that a stop ended, a test that passed after a failed try, and a test that a stop
# ended. libtest's own line inside such a test's output can still say FAILED.
NOT_FAILED = re.compile(rf"^\s*(?:TRY \d+ [A-Z][A-Z\d+ ]*|FLAKY \d+/\d+|SIGTERM|SIGKILL){NEXTEST_TIME}"
                        r"(?:\((?:\s*\d+/\d+|─+)\)\s+)?(.+?)\s*$")
# The lines that name a test that passed, was skipped, or still runs, whose name can hold a failure word:
# cargo-nextest's `PASS [ 0.002s] (1/9) crate::binary test` and `SLOW [> 60.000s] (───) crate::binary test`, libtest's
# and unittest's `… ... ok`, pytest's `tests/a.py::test_b PASSED`, go's `--- PASS: TestX` and `=== RUN   TestX`,
# dotnet's `Passed Name [9 ms]`, bun's `(pass) name`, node's and jest's `✔ name (1.2ms)`, node's `▶ suite`, and a
# runner's `ok   name`.
UNFAILED_TEST_LINES = (
    re.compile(r"^\s*(?:TRY \d+ )?(?:PASS|SLOW|LEAK|SKIP|FLAKY \d+/\d+)\s+\[[^\]]*\]"),
    re.compile(r"^\s*test \S.* has been running for over \d+ seconds$"),
    re.compile(r"\s\.\.\. (?:ok|ignored(?:, .*)?|skipped ['\"].*|expected failure)\s*$"),
    re.compile(r"^\S+::.+ (?:PASSED|SKIPPED|XFAIL|XPASS)\b(?: \(.*\))?(?:\s+\[\s*\d+%\])?\s*$"),
    re.compile(r"^(?:PASSED|SKIPPED|XFAIL|XPASS) \S"),
    re.compile(r"^\s*(?:--- (?:PASS|SKIP): |=== (?:RUN|PAUSE|CONT|NAME)\s)"),
    re.compile(r"^\s*(?:Passed|Skipped) \S.* \[[^\]]*\d m?s\]\s*$"),
    re.compile(r"^\s*\((?:pass|skip|todo)\) "),
    re.compile(r"^\s*[✔✓﹣○✎▶] "),
    re.compile(r"^\s*ok\s+\S"),
)
# How many characters of test names a summary shows before it counts the rest.
SUMMARY_WIDTH = 52


def test_name(line):
    """The failed test a log line names, or None."""
    for pattern in TEST_LINES:
        match = pattern.match(line)
        if not match:
            continue
        if match.lastindex == 2:
            method, where = match.groups()
            return where if where.endswith(f".{method}") else f"{where}.{method}"
        return match.group(1)
    return None


def names_unfailed_test(line):
    """Whether a log line names a test that passed, was skipped, or still runs."""
    return any(pattern.search(line) for pattern in UNFAILED_TEST_LINES)


def same_test(one, other):
    """Whether `other` names `one` in short, as libtest's line inside nextest's output names the test nextest did."""
    return one == other or any(one.endswith(f"{mark}{other}") for mark in (" ", ":", "."))


def failed_tests(log):
    """
    The tests a check's log names as failed, in the order it first names them, each once: a runner that names a test
    twice, as nextest and libtest do together, or in a summary at the end, adds no second name. A test is left out when
    nextest's last line about it is one of NOT_FAILED's.
    """
    names, spared = [], set()
    for line in map(clean_local, log.splitlines()):
        name = test_name(line)
        if name is None:
            match = NOT_FAILED.match(line)
            if match:
                spared.add(match.group(1))
                names = [known for known in names if not same_test(match.group(1), known)]
            continue
        # nextest names a spared test in full when its last try fails, and libtest names it in short inside each try.
        spared.discard(name)
        if any(same_test(known, name) for known in [*names, *spared]):
            continue
        names = [known for known in names if not same_test(name, known)] + [name]
    return names


def first_failure(log):
    """
    The line of a check's log that a board row quotes: the first that names one of failed_tests, or, when the log names
    none, the first line failure_excerpt picks; None when the log says nothing.
    """
    names = failed_tests(log)
    for line in map(clean_local, log.splitlines()):
        name = test_name(line)
        if name is not None and any(same_test(known, name) for known in names):
            return line
    excerpt, _ = failure_excerpt(log)
    return excerpt[0] if excerpt else None


def clip(text, width):
    return text if len(text) <= width else text[:width - 1].rstrip() + "…"


def shown_tests(names, width=SUMMARY_WIDTH):
    """The first of `names` that fit in `width` characters, the first clipped to fit, and how many more there are."""
    shown = [clip(names[0], width)]
    for name in names[1:]:
        if len(", ".join(shown + [name])) > width:
            break
        shown.append(name)
    more = len(names) - len(shown)
    return ", ".join(shown) + (f" and {more} more" if more else "")


def summary(log):
    """
    What failed in a check's log, in a line for the merge queue's note: the first failing tests by name, or, when the
    log names none, the first line failure_excerpt picks; None when the log says nothing.
    """
    names = failed_tests(log)
    if names:
        return shown_tests(names)
    excerpt, _ = failure_excerpt(log, context=0, limit=1)
    return clip(excerpt[0].strip(), SUMMARY_WIDTH) if excerpt and excerpt[0].strip() else None


def check_summary(check):
    """
    summary of a failed check's log, or None when its log is gone or says nothing, or the check ran out of time before
    a test failed. `check` is a row of the store's `checks`.
    """
    if ran_out_of_time(check):
        return None
    try:
        return summary(Path(check["log_path"]).read_text(encoding="utf-8", errors="replace")) \
            if check.get("log_path") else None
    except OSError:
        return None


def what_failed(desk, repo, head):
    """
    What failed on `head`, for the note of a review that leaves for failed checks: the first failing tests, as
    check_summary reads them from the log of the newest failed check, or of its first attempt when only that one
    failed a test, after a colon, and that check's number, such as `: gameplay::reload a_session… and 1 more (check
    2025)`; empty when no check of the head failed.
    """
    failed = failed_on_head(desk, repo, head)
    if not failed:
        return ""
    newest = max(failed, key=lambda row: row["id"])
    said = check_summary(newest)
    return f": {said} (check {newest['id']})" if said else f" (check {newest['id']})"


def ran_out_of_time(check):
    """
    Whether a check reached its time limit before any test failed: it timed out, and failed_tests finds none in its log,
    which leaves out the tests the limit stopped. `check` is a row of the store's `checks`.
    """
    if check.get("status") != "timed-out":
        return False
    try:
        log = Path(check["log_path"]).read_text(encoding="utf-8", errors="replace") if check.get("log_path") else ""
    except OSError:
        log = ""
    return not failed_tests(log)


def timeouts(desk, project, branch, head):
    """
    How many of the newest checks of `head` on `branch` ran out of time in a row, or 0 when an attempt of the newest
    check ended another way, as when one attempt failed a test and the other timed out.
    """
    ended = desk.ended_checks(project, branch, head) if head else []
    count = 0
    for check in ended:
        if not ran_out_of_time(check):
            break
        count += 1
    return count if ended and count >= ended[0]["attempt"] else 0


# How a note, and the reason a review leaves the merge queue, say that checks reached their time limit.
RAN_OUT = "ran out of time"


def ran_out(found):
    """
    How often the checks in `found`, each with its `timeouts` when it has any, ran out of time, such as `ran out of
    time twice`; None when none did.
    """
    late = max((one.get("timeouts", 0) for one in found), default=0)
    return f"{RAN_OUT} {({1: 'once', 2: 'twice'}).get(late, f'{late} times')}" if late else None


def main(argv):
    of_log = argv[1:2] in (["log"], ["first"])
    if len(argv) != 3 or argv[1] not in ("excerpt", "cause", "log", "first") or of_log == argv[2].isdigit():
        print(__doc__.strip(), file=sys.stderr)
        return 2
    if argv[1] == "log":
        excerpt, more = log_excerpt(argv[2])
        print("\n".join(excerpt + ([f"({more} more lines in {argv[2]}.)"] if more else [])))
        return 0
    if argv[1] == "first":
        print(first_failure(Path(argv[2]).read_text(encoding="utf-8", errors="replace")) or "")
        return 0
    try:
        repo = store.repo_here()
        desk = store.Store()
        try:
            read = failure_cause if argv[1] == "cause" else excerpt_review
            text = read(desk, repo, int(argv[2]), store.checkout_of(repo) or ".")
        finally:
            desk.close()
    except store.StoreError as error:
        print(f"agent-desk: {error}", file=sys.stderr)
        return 1
    if text:
        print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
