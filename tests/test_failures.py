"""Tests for agent-desk/lib/failures.py, which prints what failed in a local branch check's log."""

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))

import failures  # noqa: E402
import store  # noqa: E402

class ExcerptTest(unittest.TestCase):
    def test_failing_lines_keep_the_lines_after_them_once_without_passing_summaries(self):
        log = "\n".join([
            "Building...",
            "Passed!  - Failed:     0, Passed:    96",
            "Game/A.cs(1,2): error CS1: bad",
            "Game/A.cs(1,2): error CS1: bad",
            "  Failed Game.Tests.Walks [3 ms]",
            "  Error Message:",
            "   Assert.Equal() Failure",
            "Expected: 3",
            "Actual:   4",
            "  Stack Trace:",
            "unrelated",
            "error: recipe `test` failed on line 3 with exit code 1",
        ])
        excerpt, more = failures.failure_excerpt(log, context=2)
        self.assertEqual(excerpt, ["Game/A.cs(1,2): error CS1: bad", "  Failed Game.Tests.Walks [3 ms]",
                                   "  Error Message:", "   Assert.Equal() Failure", "Expected: 3", "Actual:   4"])
        self.assertEqual(more, 0)

    def test_a_compiler_error_keeps_no_lines_after_it(self):
        log = "\n".join(["Game/A.cs(41,9): error CS0103: bad", "  Host.Tests -> Host.dll",
                                              "src/b.rs:3:7: error[E0425]: bad", "Compiling c"])
        self.assertEqual(failures.failure_excerpt(log)[0],
                         ["Game/A.cs(41,9): error CS0103: bad", "src/b.rs:3:7: error[E0425]: bad"])

    def test_a_long_excerpt_says_how_many_lines_it_leaves_out(self):
        excerpt, more = failures.failure_excerpt("\n".join(f"error {n}" for n in range(10)), limit=4)
        self.assertEqual(excerpt, ["error 0", "error 1", "error 2", "error 3"])
        self.assertEqual(more, 6)

    def test_a_log_with_no_failing_line_gives_its_last_lines(self):
        self.assertEqual(failures.failure_excerpt("\n".join("abc"), limit=2), (["b", "c"], 0))

    def test_a_log_of_warnings_only_gives_its_last_lines(self):
        log = "\n".join([
            "<frozen importlib._bootstrap_external>:511: ResourceWarning: unclosed database in <sqlite3.Connection>",
            "ResourceWarning: Enable tracemalloc to get the object allocation traceback",
            "Enable tracemalloc to get the object allocation traceback",
            "a.py:3: DeprecationWarning: failure_hook is deprecated",
            "MESA-EGL: warning: egl: failed to create dri2 screen",
            "done",
        ])
        self.assertEqual(failures.failure_excerpt(log, limit=2),
                         (["MESA-EGL: warning: egl: failed to create dri2 screen", "done"], 0))

    def test_a_compiler_warning_is_dropped_and_its_error_still_shows(self):
        log = "\n".join([
            "Game/A.cs(41,9): warning CS0168: The variable 'error' is declared but never used",
            "src/b.c:3:7: warning: unused variable 'failed'",
            "Compiling c",
            "src/b.rs:3:7: error[E0425]: bad",
        ])
        self.assertEqual(failures.failure_excerpt(log)[0], ["src/b.rs:3:7: error[E0425]: bad"])

    def test_a_json_log_line_below_error_is_no_failure(self):
        failed = "FAIL failed check: Page.wait_for_function: Timeout 10000ms exceeded."
        for line in (
            '{"level": "WARNING", "logger": "app.error", "message": "Health check failed: no answer"}',
            '{"time": "2026-11-15T15:29:39", "level": "INFO", "message": "Traceback", "context": {"error": "x"}}',
            '  {"message":"a panic, then an exception","level":"warn"}',
            '{"level": "debug", "message": "retrying after an error"}',
        ):
            with self.subTest(line=line):
                self.assertEqual(failures.failure_excerpt(f"{line}\na passing check\n{failed}"), ([failed], 0))
                self.assertEqual(failures.summary(f"{line}\nerror: broke"), "error: broke")

    def test_a_json_log_line_at_error_or_without_a_named_level_still_counts(self):
        for line in (
            '{"level": "ERROR", "message": "Health check failed: no answer"}',
            '{"level": "CRITICAL", "message": "the job failed"}',
            '{"level": "error", "message": "no answer"}',
            '{"message": "the job failed"}',
            '{"level": 50, "message": "the job failed"}',
            '{"level": null, "message": "the job failed"}',
            '{"level": "INFO", "message": "the job failed',
            '{"message": "the job failed", "context": {"level": "INFO"}}',
        ):
            with self.subTest(line=line):
                self.assertEqual(failures.failure_excerpt(f"starting\n{line}\ndone", context=0), ([line], 0))

    def test_a_failure_word_in_a_path_or_file_name_is_no_failure(self):
        log = "\n".join([
            "  Content/Audio/UI/error.wav",
            "Building 'exception_handler.py'",
            "Reading C:\\game\\panic\\x",
            "Summary: 0 error(s)",
            "    0 Error(s)",
            "panic: index out of range",
        ])
        self.assertEqual(failures.failure_excerpt(log, context=0)[0], ["panic: index out of range"])

    def test_without_a_failing_line_the_line_before_the_runners_says_what_failed(self):
        log = "\n".join([
            "+/build:Textures/a.png",
            "... 1151 more diff lines",
            "",
            "Content/Content.mgcb is stale. Run `just content-manifest` and commit the result.",
            "error: recipe `check-content-manifest` failed on line 224 with exit code 1",
            "error: recipe `ci` failed on line 171 with exit code 1",
        ])
        self.assertEqual(failures.failure_excerpt(log), (
            ["Content/Content.mgcb is stale. Run `just content-manifest` and commit the result."], 0))


class PassingTestLinesTest(unittest.TestCase):
    """Logs where tests with a failure word in their names pass before the one that fails."""

    def test_a_passing_tests_name_with_a_failure_word_is_no_failure(self):
        log = "\n".join([
            "        PASS [   0.002s] (1/9) gpu a_lost_device_panics",
            "        SLOW [> 60.000s] (─────────) gpu an_error_shows",
            "        PASS [   0.002s] (3/9) gpu a_failed_load_retries",
            "        FAIL [   3.054s] (4/9) game::reload a_session_reloads",
            "        PASS [   0.002s] (5/9) gpu draws",
            "  stdout ───",
            "    a line the test printed",
        ])
        self.assertEqual(failures.failure_excerpt(log), ([
            "        FAIL [   3.054s] (4/9) game::reload a_session_reloads",
            "  stdout ───",
            "    a line the test printed",
        ], 0))

    def test_each_runners_lines_for_tests_that_did_not_fail_are_left_out(self):
        for line in (
            "        PASS [   0.002s] (1/9) gpu a_lost_device_panics",
            "        SLOW [>120.000s] (─────────) gpu a_lost_device_panics",
            "        LEAK [   0.102s] (1/9) gpu a_lost_device_panics",
            "  TRY 2 PASS [   0.002s] (1/9) gpu a_lost_device_panics",
            "   FLAKY 2/3 [   0.002s] (1/9) gpu a_lost_device_panics",
            "test gpu::a_lost_device_panics ... ok",
            "test gpu::a_lost_device - should panic ... ok",
            "test gpu::a_lost_device_panics ... ignored, needs a GPU",
            "    test gpu::a_lost_device_panics has been running for over 60 seconds",
            "test_error (test_gpu.LostTest.test_error) ... ok",
            "A lost device raises an error ... ok",
            "test_error (test_gpu.LostTest.test_error) ... skipped 'no error without a GPU'",
            "tests/test_gpu.py::test_it[a failed load] PASSED                  [ 10%]",
            "PASSED tests/test_gpu.py::test_it[a failed load]",
            "=== RUN   TestPanics",
            "    --- PASS: TestPanics/on_error (0.00s)",
            "  Passed Game.Tests.Loads(text: \"an error\") [< 1 ms]",
            "(pass) board > shows what failed [0.45ms]",
            "(skip) board > shows what failed",
            "✔ a failed command logs the error (1.2ms)",
            "  ✓ a failed command logs the error (3 ms)",
            "▶ a panic",
            "﹣ a failed command logs the error (0.1ms) # SKIP",
            "ok   failed session start",
        ):
            with self.subTest(line=line):
                self.assertEqual(failures.failure_excerpt(f"{line}\nerror: broke\n{line}"), (["error: broke"], 0))
                self.assertEqual(failures.failed_tests(line), [])

    def test_a_failed_test_stays_in_behind_more_passing_lines_than_the_limit(self):
        passing = [f"        PASS [   0.002s] ({n}/99) gpu case_{n}_panics" for n in range(70)]
        failed = "        FAIL [   3.054s] (71/99) game::reload a_session_reloads"
        self.assertEqual(failures.failure_excerpt("\n".join([*passing, failed])), ([failed], 0))

    def test_a_cut_excerpt_keeps_the_failed_tests_in_the_logs_order(self):
        noise = [f"error {n}" for n in range(70)]
        log = "\n".join([*noise[:65], "--- FAIL: TestA (0.00s)", *noise[65:], "✖ names the pane (1.2ms)"])
        excerpt, more = failures.failure_excerpt(log)
        self.assertEqual(excerpt, [*noise[:58], "--- FAIL: TestA (0.00s)", "✖ names the pane (1.2ms)"])
        self.assertEqual(more, 12)

    def test_a_node_log_quotes_the_failed_test_and_its_error(self):
        failed = "✖ the account control sits beside the mode buttons (1.251371ms)"
        log = "\n".join([
            " 189 pass",
            " 0 fail",
            "✔ a key the script refuses logs the failed command (134.921662ms)",
            failed,
            "✔ an error shows in the pane (0.2ms)",
            "ℹ tests 3",
            "ℹ fail 1",
            "",
            "✖ failing tests:",
            "",
            "test at web/app.test.ts:370:1",
            failed,
            "  AssertionError [ERR_ASSERTION]: 1 == 2",
        ])
        excerpt, more = failures.failure_excerpt(log, context=1)
        self.assertEqual(excerpt, [failed, "ℹ tests 3", "ℹ fail 1", "✖ failing tests:",
                                   "  AssertionError [ERR_ASSERTION]: 1 == 2"])
        self.assertEqual(more, 0)

    def test_a_failed_test_counts_whatever_its_name_says(self):
        for line in ("✖ prints 0 errors (1.2ms)", "(fail) sorts after a warning: none [1.20ms]",
                     "--- FAIL: TestA/0_failed (0.00s)"):
            with self.subTest(line=line):
                self.assertEqual(failures.failure_excerpt(f"start\n{line}"), ([line], 0))

    def test_buns_count_of_no_failures_is_no_failure(self):
        self.assertEqual(failures.failure_excerpt(" 189 pass\n 0 fail\nerror: broke"), (["error: broke"], 0))
        self.assertEqual(failures.failure_excerpt(" 179 pass\n 10 fail"), ([" 10 fail"], 0))

    def test_a_step_that_ends_in_passing_tests_gives_the_line_before_them(self):
        log = "\n".join(["notes.md is stale", "✔ shows an error (1.2ms)",
                         "error: recipe `ci` failed on line 171 with exit code 1"])
        self.assertEqual(failures.failure_excerpt(log), (["notes.md is stale"], 0))


class ProgressLinesTest(unittest.TestCase):
    """Logs where a build or setup line, or an echoed command, holds a failure word before the line that failed."""

    def test_a_line_of_cargo_or_git_about_its_progress_is_left_out(self):
        for line in (
            "    Checking quick-error v2.0.1",
            "Checking quick-error v2.0.1",
            "   Compiling panic_abort v0.0.0 (/usr/lib/rustlib/src/rust/library/panic_abort)",
            "  Downloaded quick-error v2.0.1",
            "      Adding quick-error v1.2.3 (available: v2.0.1)",
            "    Updating quick-error v1.2.3 -> v2.0.1",
            "     Running `rustc --crate-name quick_error -C panic=abort src/lib.rs`",
            "   Doc-tests panic",
            "HEAD is now at 01840f3 Show an error when a card fails: FAILED",
            "Previous HEAD position was 01840f3 Keep the session running when one fails",
        ):
            with self.subTest(line=line):
                # It's left out after the failure too, where the lines that follow one are quoted.
                self.assertEqual(failures.failure_excerpt(f"{line}\nerror: broke\n{line}\nwhy"),
                                 (["error: broke", "why"], 0))

    def test_an_echoed_commands_flag_is_no_failure(self):
        for line in (
            "npx --yes --loglevel=warn @biomejs/biome@2.6.7 ci --error-on-warnings",
            "cargo build --on-panic=abort",
            "g++ -fno-exceptions a.cpp",
        ):
            with self.subTest(line=line):
                self.assertEqual(failures.failure_excerpt(f"{line}\nerror: broke"), (["error: broke"], 0))

    def test_a_command_that_failed_without_output_is_still_quoted(self):
        log = "\n".join(["collecting", "biome ci --error-on-warnings",
                         "error: recipe `lint` failed on line 4 with exit code 1"])
        self.assertEqual(failures.failure_excerpt(log), (["biome ci --error-on-warnings"], 0))

    def test_a_real_error_still_counts(self):
        for line in (
            "error: could not compile `quick-error` (lib) due to 1 previous error",
            "error[E0432]: unresolved import `os`",
            "src/b.rs:3:7: error[E0425]: bad",
            "error: unexpected argument '--error-on-warnings' found",
            "biome: unknown option '--error-on-warnings'",
            "biome ci --error-on-warnings failed",
            "Checking the cards failed",
            "fatal: failed to resolve HEAD",
        ):
            with self.subTest(line=line):
                log = f"    Checking quick-error v2.0.1\n{line}\ndone"
                self.assertEqual(failures.failure_excerpt(log, context=0), ([line], 0))

    def test_a_failed_test_behind_progress_lines_comes_first(self):
        failed = "        FAIL [   3.054s] (3/9) game::reload a_session_reloads"
        log = "\n".join(["    Checking quick-error v2.0.1", "    Checking slab v0.4.12", failed])
        self.assertEqual(failures.failure_excerpt(log), ([failed], 0))


class LocalLogTest(unittest.TestCase):
    """A local branch check's log, as lib/checks.py writes it."""

    LOG = "\n".join([
        "Check 3 of agent/issue-5 at abc123 merged with main, attempt 1.",
        "",
        "== Make a scratch worktree at abc123",
        "Preparing worktree (detached HEAD abc123)",
        "== Merge main",
        "Already up to date.",
        "== Test: just test",
        "python3 -B -m unittest discover -s tests",
        ".F",
        "FAIL: test_widget (tests.test_widget.WidgetTest.test_widget)",
        "Traceback (most recent call last):",
        '  File "/home/u/.cache/agent-desk/checks/org__game-3/tests/test_widget.py", line 5, in test_widget',
        "AssertionError: 1 != 2",
        "Ran 2 tests in 0.001s",
        "FAILED (failures=1)",
        "error: Recipe `test` failed on line 3 with exit code 1",
        "",
        "The check failed.",
    ])

    def test_a_check_log_gives_what_failed_without_its_steps_or_scratch_paths(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "3.log"
            path.write_text(self.LOG)
            excerpt, more = failures.log_excerpt(path)
        self.assertEqual(excerpt, [
            "FAIL: test_widget (tests.test_widget.WidgetTest.test_widget)",
            "Traceback (most recent call last):",
            '  File "tests/test_widget.py", line 5, in test_widget',
            "AssertionError: 1 != 2",
            "Ran 2 tests in 0.001s",
            "FAILED (failures=1)",
        ])
        self.assertEqual(more, 0)

    def test_the_log_of_a_check_that_failed_in_a_temporary_repository_names_its_failure(self):
        import checks
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            env = {"GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1"}
            git = lambda *args: subprocess.run(["git", "-C", str(root / "game"), *args], check=True,
                                               capture_output=True, text=True).stdout.strip()
            with mock.patch.dict("os.environ", env), mock.patch.object(checks, "WORK", root / "work"):
                (root / "game").mkdir()
                git("init", "-q", "-b", "main")
                (root / "game" / "a.txt").write_text("base\n")
                git("add", "a.txt")
                git("-c", "user.name=T", "-c", "user.email=t@example.com", "commit", "-q", "-m", "Base")
                git("branch", "agent/issue-5")
                row = {"id": 4, "project": "org/game", "branch": "agent/issue-5", "attempt": 1,
                       "head_sha": git("rev-parse", "agent/issue-5")}
                config = {"test": "echo 'collecting'; echo 'AssertionError: widget broke' >&2; exit 1"}
                with open(root / "4.log", "w", encoding="utf-8") as log:
                    self.assertEqual(checks.run_check(row, root / "game", config, log), ("failed", "test"))
            self.assertEqual(failures.log_excerpt(root / "4.log"), (["AssertionError: widget broke"], 0))
            # The check's slot keeps its worktree for the next check.
            self.assertIn(str(root / "work" / "org__game-slot-1"), git("worktree", "list"))

    def test_a_failing_test_after_resource_warnings_comes_first(self):
        log = "\n".join([
            "== Test: just test",
            "......<frozen importlib._bootstrap_external>:511: ResourceWarning: unclosed database in "
            "<sqlite3.Connection object at 0x7f0d7685fd30>",
            "ResourceWarning: Enable tracemalloc to get the object allocation traceback",
            "<frozen importlib._bootstrap_external>:511: ResourceWarning: unclosed database in "
            "<sqlite3.Connection object at 0x7f0d7685ff10>",
            "ResourceWarning: Enable tracemalloc to get the object allocation traceback",
            "......",
            "======================================================================",
            "FAIL: test_each_reading_command_leaves_an_older_database_unchanged (test_store.ReadOnlyTest."
            "test_each_reading_command_leaves_an_older_database_unchanged) (argv=['review', 'checks', '2'])",
            "----------------------------------------------------------------------",
            "Traceback (most recent call last):",
            '  File "/home/u/.cache/agent-desk/checks/erjand__agent-desk-14/tests/test_store.py", line 253, in '
            "test_each_reading_command_leaves_an_older_database_unchanged",
            "    self.assertEqual(command(argv), 0, err.getvalue())",
            "AssertionError: 8 != 0 :",
            "",
            "----------------------------------------------------------------------",
            "Ran 833 tests in 87.358s",
            "",
            "FAILED (failures=1)",
            "error: recipe `test` failed on line 7 with exit code 1",
            "",
            "The check failed.",
        ])
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "14.log"
            path.write_text(log)
            with mock.patch("builtins.print") as printed:
                self.assertEqual(failures.main(["failures.py", "log", str(path)]), 0)
        printed_lines = printed.call_args.args[0].split("\n")
        self.assertTrue(printed_lines[0].startswith("FAIL: test_each_reading_command_leaves_an_older_database"))
        self.assertEqual(printed_lines[2:6], [
            "Traceback (most recent call last):",
            '  File "tests/test_store.py", line 253, in test_each_reading_command_leaves_an_older_database_unchanged',
            "    self.assertEqual(command(argv), 0, err.getvalue())",
            "AssertionError: 8 != 0 :",
        ])
        self.assertNotIn("ResourceWarning", printed.call_args.args[0])

    def test_log_mode_prints_the_excerpt(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "3.log"
            path.write_text(self.LOG)
            with mock.patch("builtins.print") as printed:
                self.assertEqual(failures.main(["failures.py", "log", str(path)]), 0)
        self.assertTrue(printed.call_args.args[0].startswith("FAIL: test_widget"))


class ExcerptModeTest(unittest.TestCase):
    """`excerpt <n>` against a temporary store and main checkout, with a gh that fails if anything calls it."""

    REPO = "o/r"
    BRANCH = "agent/issue-5"

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.main = self.root / "desk"
        self.main.mkdir()

        def git(*args):
            return subprocess.run(["git", "-C", str(self.main), *args], check=True, capture_output=True,
                                  text=True).stdout.strip()

        git("init", "-q", "-b", "main")
        git("-c", "user.name=T", "-c", "user.email=t@example.com", "commit", "-q", "--allow-empty", "-m", "Base")
        git("branch", self.BRANCH)
        self.head = git("rev-parse", self.BRANCH)
        self.database = self.root / "state" / "desk.sqlite"
        self.desk = store.Store(self.database)
        self.addCleanup(self.desk.close)
        self.number = self.desk.create(self.REPO, "review", "Change", branch=self.BRANCH)

    def check(self, status, log=None, head=None, name=None):
        """A check of the review's head, or of `head`, that ended `status` with `log` as its log's text."""
        number = self.desk.check_queue(self.REPO, self.BRANCH, head or self.head)
        path = self.root / f"{number}.log"
        if log is not None:
            path.write_text(log)
            self.desk.check_started(number, path)
        self.desk.check_ended(number, status, name)
        return path

    def excerpt(self):
        printed = []
        with mock.patch.dict("os.environ", {"GH_REPO": self.REPO}), \
                mock.patch.object(store, "DATABASE", self.database), \
                mock.patch.object(store, "PROJECTS", self.root / "projects"), \
                mock.patch("builtins.print", side_effect=printed.append):
            (self.root / "projects").write_text(f"{self.REPO} {self.main}\n")
            self.assertEqual(failures.main(["failures.py", "excerpt", str(self.number)]), 0)
        return printed

    def test_a_brief_names_the_check_and_its_log_and_quotes_what_failed(self):
        failed = {"name": "test", "status": "failed", "log_path": "/s/4.log"}
        self.assertEqual(failures.brief(failed, ["A.cs(1,2): error CS1061: no CountOf"], 0),
                         "test failed: /s/4.log\n\nA.cs(1,2): error CS1061: no CountOf")
        self.assertTrue(failures.brief(failed, ["bad"], 3).endswith("\n(3 more lines in /s/4.log.)"))
        self.assertTrue(failures.brief({**failed, "status": "timed-out"}, [], 0).startswith(
            "test timed out: /s/4.log\n\nThe check's log shows no lines."))
        self.assertEqual(failures.brief({"name": "test", "status": "lost", "log_path": None}, [], 0),
                         "test was lost before it wrote a log.")

    def test_excerpt_prints_each_failed_check_on_the_review_head_from_its_log(self):
        log = self.check("failed", "== Run test\nA.cs(1,2): error CS1501: BuildTimeline takes 4 arguments\n")
        self.check("failed", "error: an older head\n", head="0" * 40)
        merge = self.check("failed", "CONFLICT (content): Merge conflict in notes.txt\n", name="merge")
        self.assertEqual(self.excerpt(), [
            f"test failed: {log}\n\nA.cs(1,2): error CS1501: BuildTimeline takes 4 arguments\n\n"
            f"merge failed: {merge}\n\nCONFLICT (content): Merge conflict in notes.txt"])

    def test_the_newest_check_of_a_name_counts_so_a_passed_retry_prints_nothing(self):
        self.check("failed", "error: flaky\n")
        self.check("passed", "ok\n")
        self.assertEqual(self.excerpt(), [])

    def test_a_timed_out_check_and_a_lost_one_without_a_log_print_too(self):
        log = self.check("timed-out", "still waiting\n")
        self.check("lost", name="build")
        self.assertEqual(self.excerpt(), [f"test timed out: {log}\n\nstill waiting\n\n"
                                          "build was lost before it wrote a log."])

    def test_a_check_ran_out_of_time_when_its_log_names_no_failed_test_but_the_ones_the_limit_stopped(self):
        stopped = "    test a_sign_moves ... FAILED\n     SIGTERM [  24.001s] (3/9) game::edit a_sign_moves\n"
        failed = "        FAIL [   3.054s] ( 2/9) game::reload a_session_reloads\n"
        for status, text, late in (("timed-out", "still waiting\n", True), ("timed-out", stopped, True),
                                   ("timed-out", stopped + failed, False), ("failed", "still waiting\n", False),
                                   ("timed-out", None, True)):
            log = self.folder_log(text)
            check = {"status": status, "log_path": log}
            self.assertIs(failures.ran_out_of_time(check), late, (status, text))
            if late:
                self.assertIsNone(failures.check_summary(check))

    def test_a_timed_out_check_whose_log_names_a_failed_test_did_not_run_out_of_time(self):
        for line in ("  Failed Probe.Quick1 [< 1 ms]", "  Failed Probe.Adds(a: 3, b: 4) [3 ms]",
                     "     SIGSEGV [   0.039s] (3/4) probe segfaults", "     SIGABRT [   0.039s] (2/4) probe aborts",
                     "  TRY 2 FAIL [   0.002s] (1/4) probe plain_fail",
                     "  TRY 2 SEGV [   0.035s] (2/4) probe segfaults",
                     "  TRY 2 ABRT [   0.035s] (3/4) probe aborts"):
            with self.subTest(line=line):
                _, log = self.pair(("timed-out", f"{line}\n"), ("timed-out", f"{line}\n"))
                self.assertFalse(failures.ran_out_of_time({"status": "timed-out", "log_path": str(log)}))
                self.assertEqual(failures.timeouts(self.desk, self.REPO, self.BRANCH, self.head), 0)
                self.assertIn(failures.test_name(line), failures.what_failed(self.desk, self.REPO, self.head))
        flaky = "  TRY 1 FAIL [   0.004s] (───) probe flaky\n    test flaky ... FAILED\n" \
                "  TRY 2 PASS [   0.002s] (1/4) probe flaky\n"
        self.pair(("timed-out", flaky), ("timed-out", flaky))
        self.assertEqual(failures.timeouts(self.desk, self.REPO, self.BRANCH, self.head), 2)

    def pair(self, *ends):
        """A check's two attempts, each ended as (status, log) or (status, log, name), and their logs' paths."""
        self.desk.check_queue(self.REPO, self.BRANCH, self.head)
        paths = []
        for status, log, *name in ends:
            [waiting] = self.desk.checks(("queued",))
            path = self.root / f"{waiting['id']}.log"
            path.write_text(log)
            self.desk.check_started(waiting["id"], path)
            self.desk.check_ended(waiting["id"], status, *name, rerun=True)
            paths.append(path)
        return paths

    def test_a_pair_quotes_the_attempt_that_failed_a_test_over_the_one_that_ran_out_of_time(self):
        late = ("timed-out", "still waiting\n")
        failed = ("failed", "        FAIL [   3.054s] ( 2/9) game::reload a_session_reloads\n")
        for ends, quoted in (((failed, late), 0), ((late, failed), 1), ((("timed-out", failed[1]), late), 0),
                             ((failed, failed), 1), ((failed, ("timed-out", failed[1])), 1)):
            with self.subTest(ends=[status for status, _ in ends], quoted=quoted):
                log = self.pair(*ends)[quoted]
                ended = failures.ENDED[ends[quoted][0]]
                self.assertEqual(self.excerpt(), [f"test {ended}: {log}\n\n{failed[1].rstrip()}"])

    def test_a_pair_that_ran_out_of_time_twice_quotes_the_newest_whatever_an_earlier_pair_failed(self):
        self.pair(("failed", "--- FAIL: TestA\n"), ("failed", "--- FAIL: TestA\n"))
        _, log = self.pair(("timed-out", "first\n"), ("timed-out", "second\n"))
        self.assertEqual(self.excerpt(), [f"test timed out: {log}\n\nsecond"])

    def test_a_failed_setup_before_an_attempt_that_ran_out_of_time_prints_once(self):
        log, _ = self.pair(("failed", "error: no linker\n", "setup"), ("timed-out", "still waiting\n"))
        self.assertEqual(self.excerpt(), [f"setup failed: {log}\n\nerror: no linker"])

    def folder_log(self, text):
        """A log that holds `text`, or the path of one that is gone for None."""
        path = self.root / "late.log"
        path.unlink(missing_ok=True)
        if text is not None:
            path.write_text(text)
        return str(path)

    def test_a_log_removed_since_quotes_no_lines(self):
        log = self.check("failed", "error: gone\n")
        log.unlink()
        self.assertEqual(self.excerpt(), [f"test failed: {log}\n\nThe check's log shows no lines."])

    def test_a_review_the_store_lacks_fails(self):
        with mock.patch.dict("os.environ", {"GH_REPO": self.REPO}), \
                mock.patch.object(store, "DATABASE", self.database), \
                mock.patch("sys.stderr") as stderr:
            self.assertEqual(failures.main(["failures.py", "excerpt", "40"]), 1)
        self.assertIn("has no review #40", "".join(call.args[0] for call in stderr.write.call_args_list))


if __name__ == "__main__":
    unittest.main()


class FailedTestsTest(unittest.TestCase):
    def test_each_runner_names_its_failed_tests(self):
        lines = {
            "        FAIL [   3.054s] (113/241) gameplay::reload a_session_reloads": "gameplay::reload a_session_reloads",
            "        TIMEOUT [  60.001s] gpu::frame draws": "gpu::frame draws",
            "test compare::one_run ... FAILED": "compare::one_run",
            "FAIL: test_x (test_doctor.ProjectTest.test_x)": "test_doctor.ProjectTest.test_x",
            "ERROR: test_y (test_doctor.ProjectTest)": "test_doctor.ProjectTest.test_y",
            "FAILED tests/test_a.py::test_b[one] - AssertionError: 1 != 2": "tests/test_a.py::test_b[one]",
            "    --- FAIL: TestParse (0.00s)": "TestParse",
            "     SIGSEGV [   0.039s] (3/4) probe segfaults": "probe segfaults",
            "     SIGABRT [   0.039s] (2/4) probe aborts": "probe aborts",
            "ABORT SIG 10 [   0.003s] ( 7/13) probe ends_itself": "probe ends_itself",
            " FAIL + LEAK [   0.208s] (11/13) probe leaks": "probe leaks",
            "  TRY 2 FAIL [   0.002s] (1/4) probe plain_fail": "probe plain_fail",
            "  TRY 2 SEGV [   0.035s] (2/4) probe segfaults": "probe segfaults",
            "  TRY 2 ABRT [   0.035s] (3/4) probe aborts": "probe aborts",
            "   TRY 3 TMT [   1.002s] (12/13) probe hangs": "probe hangs",
            " FLKY-FL 2/2 [   0.002s] (1/2) probe flaky": "probe flaky",
            "  Failed Game.Tests.FileLengthLimitTests.Docs [9 ms]": "Game.Tests.FileLengthLimitTests.Docs",
            "  Failed Probe.Quick1 [< 1 ms]": "Probe.Quick1",
            "  Failed Probe.Second [1 s]": "Probe.Second",
            "  Failed Probe.Slow [1 m 3 s]": "Probe.Slow",
            "  Failed Probe.Adds(a: 3, b: 4) [3 ms]": "Probe.Adds(a: 3, b: 4)",
            '  Failed Probe.Text(s: "a [9 ms] b") [< 1 ms]': 'Probe.Text(s: "a [9 ms] b")',
            "(fail) board > sorts the rows [1.20ms]": "board > sorts the rows",
            "✖ the pane shows a stop (3.1ms)": "the pane shows a stop",
            "FAIL report a problem: waited 10s for the note": "report a problem",
        }
        for line, name in lines.items():
            self.assertEqual(failures.failed_tests(line), [name], line)

    def test_lines_that_name_no_failed_test_give_none(self):
        log = "\n".join(["        PASS [   0.002s] (1/9) gpu fails_cleanly", "FAILED (failures=1)", "✖ failing tests:",
                         "test result: FAILED. 0 passed; 1 failed", "error: test run failed"])
        self.assertEqual(failures.failed_tests(log), [])

    def test_a_retried_test_counts_by_its_last_try(self):
        first = ["  TRY 1 FAIL [   0.004s] (─────) probe tests::flaky", "    test tests::flaky ... FAILED"]
        second = ["  TRY 2 FAIL [   0.004s] (─────) probe tests::flaky", "    test tests::flaky ... FAILED"]
        crash = ["  TRY 1 ABRT [   0.034s] (─────) probe tests::flaky"]
        for tries, names in (
                (first + ["  TRY 2 PASS [   0.002s] ( 5/13) probe tests::flaky"], []),
                (first + second + ["  TRY 3 PASS [   0.002s] ( 5/13) probe tests::flaky",
                                   "   FLAKY 3/3 [   0.002s] ( 5/13) probe tests::flaky"], []),
                (crash + ["  TRY 2 PASS [   0.002s] ( 8/13) probe tests::flaky"], []),
                (first, []),
                (first + second, []),
                (first + ["  TRY 2 TERM [   5.920s] (2/4) probe tests::flaky"], []),
                (first + ["  TRY 2 FAIL [   0.002s] ( 3/13) probe tests::flaky", "    test tests::flaky ... FAILED"],
                 ["probe tests::flaky"]),
                # Without counts, as older versions of nextest print them.
                (["  TRY 1 FAIL [   0.004s] probe tests::flaky", "  TRY 2 FAIL [   0.004s] probe tests::flaky"],
                 ["probe tests::flaky"]),
                (["  TRY 2 FAIL [   0.004s] probe tests::flaky", "    test tests::flaky ... FAILED",
                  "  TRY 3 PASS [   0.004s] probe tests::flaky"], [])):
            with self.subTest(tries=tries):
                self.assertEqual(failures.failed_tests("\n".join(tries)), names)
                other = "        FAIL [   0.003s] ( 1/13) probe tests::plain_fail"
                self.assertEqual(failures.failed_tests("\n".join([other, *tries])), ["probe tests::plain_fail", *names])

    def test_a_test_a_stop_ended_does_not_count(self):
        for line in ("     SIGTERM [   5.546s] (3/4) probe tests::hangs",
                     "  TRY 1 TERM [   5.922s] (───) probe tests::hangs",
                     "     SIGKILL [  15.548s] (4/4) probe tests::hangs",
                     "  TRY 1 KILL [  15.923s] (───) probe tests::hangs"):
            for log in (line, f"    test tests::hangs ... FAILED\n{line}", f"{line}\n    test tests::hangs ... FAILED"):
                self.assertEqual(failures.failed_tests(log), [], log)

    def test_a_test_named_twice_or_in_short_counts_once(self):
        log = "\n".join([
            "        FAIL [   3.054s] (113/241) gameplay::reload a_session_reloads",
            "    test a_session_reloads ... FAILED",
            "        FAIL [   3.161s] (114/241) gameplay::reload a_watch",
            "     Summary [  10.935s] 144/241 tests run: 142 passed, 2 failed",
            "        FAIL [   3.054s] (113/241) gameplay::reload a_session_reloads",
        ])
        self.assertEqual(failures.failed_tests(log), ["gameplay::reload a_session_reloads", "gameplay::reload a_watch"])
        self.assertEqual(failures.failed_tests("test a::b ... FAILED\nFAIL [ 1.0s] (1/2) crate::bin a::b"),
                         ["crate::bin a::b"])


class FirstFailureTest(unittest.TestCase):
    PROSE = "The client reads structured output, fails on refusals, and records usage."
    FAILED = "FAIL failed check: Page.wait_for_function: Timeout 10000ms exceeded."

    def test_the_first_line_naming_a_failed_test_comes_before_an_earlier_failure_word(self):
        log = "\n".join([self.PROSE, self.FAILED, "FAIL later check: no card"])
        self.assertEqual(failures.first_failure(log), self.FAILED)
        # The excerpt a fix run's agent gets keeps the log's order.
        self.assertEqual(failures.failure_excerpt(log)[0], log.split("\n"))

    def test_a_log_naming_no_failed_test_gives_the_excerpts_first_line(self):
        for log in (f"start\n{self.PROSE}\nerror: broke",
                    "start\nnotes.md is stale\nerror: recipe `ci` failed on line 3",
                    "one\ntwo"):
            with self.subTest(log=log):
                self.assertEqual(failures.first_failure(log), failures.failure_excerpt(log)[0][0])
        self.assertIsNone(failures.first_failure(""))

    def test_a_test_that_passed_on_a_later_try_gives_way_to_one_that_failed(self):
        failed = "        FAIL [   0.003s] ( 2/13) probe tests::plain_fail"
        log = "\n".join(["  TRY 1 FAIL [   0.004s] (─────) probe tests::flaky", "    test tests::flaky ... FAILED",
                         "  TRY 2 PASS [   0.002s] ( 1/13) probe tests::flaky", failed])
        self.assertEqual(failures.first_failure(log), failed)

    def test_first_mode_prints_the_line_without_the_scratch_path(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "3.log"
            for log, printed_line in ((f"== Test: just test\n{self.PROSE}\n{self.FAILED}\n", self.FAILED),
                                      ("/home/u/.cache/agent-desk/checks/o__r-3/a.rs:3:7: error: bad\n",
                                       "a.rs:3:7: error: bad"), ("", "")):
                path.write_text(log)
                with self.subTest(log=log), mock.patch("builtins.print") as printed:
                    self.assertEqual(failures.main(["failures.py", "first", str(path)]), 0)
                    printed.assert_called_once_with(printed_line)


class SummaryTest(unittest.TestCase):
    def test_the_first_tests_show_while_they_fit_and_the_rest_are_counted(self):
        self.assertEqual(failures.summary("--- FAIL: TestA\n--- FAIL: TestB\n--- FAIL: TestC\n"),
                         "TestA, TestB, TestC")
        long = "test gameplay::reload::a_session_reads_changed_data_again_and_keeps_the_last ... FAILED"
        self.assertEqual(failures.summary(f"{long}\n--- FAIL: TestB\n"),
                         "gameplay::reload::a_session_reads_changed_data_agai… and 1 more")
        self.assertEqual(len(failures.summary(long)), failures.SUMMARY_WIDTH)

    def test_a_log_naming_no_test_gives_its_first_failing_line_or_none(self):
        self.assertEqual(failures.summary("ok\nerror[E0425]: cannot find value `x`\n"),
                         "error[E0425]: cannot find value `x`")
        self.assertIsNone(failures.summary(""))

    def test_a_check_whose_log_is_gone_gives_none(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "7.log"
            path.write_text("== Test: just test\n--- FAIL: TestA (0.00s)\nThe check failed.\n")
            self.assertEqual(failures.check_summary({"id": 7, "log_path": str(path)}), "TestA")
            self.assertIsNone(failures.check_summary({"id": 7, "log_path": str(Path(folder) / "gone.log")}))
            self.assertIsNone(failures.check_summary({"id": 7, "log_path": None}))
