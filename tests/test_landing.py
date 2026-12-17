"""Tests for agent-desk/lib/landing.py, which restarts the desk's services and starts the sync in a unit of its own once
the merge queue moved main in the main checkout. Each landing runs git against a temporary main checkout, with
lib/merges.py's git helpers, and fakes systemd-run."""

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))

import landing  # noqa: E402
import merges  # noqa: E402

LIB = Path(__file__).resolve().parents[1] / "lib"
NOW = 1_800_000_000
REPO = "owner/repo"


def git(where, *args):
    return subprocess.run(["git", "-C", str(where), *args], check=True, capture_output=True, text=True).stdout.strip()


class LandingCase(unittest.TestCase):
    """A main checkout with a file on main."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        (self.root / "gitconfig").write_text("[user]\n\tname = Tester\n\temail = t@example.com\n"
                                             "[init]\n\tdefaultBranch = main\n[commit]\n\tgpgsign = false\n")
        patcher = mock.patch.dict(os.environ, {"GIT_CONFIG_GLOBAL": str(self.root / "gitconfig"),
                                               "GIT_CONFIG_NOSYSTEM": "1"})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.main = self.root / "repo"
        subprocess.run(["git", "init", "-q", str(self.main)], check=True)
        self.commit(self.main, {"shared.txt": "one\ntwo\nthree\n"}, "start")
        self.said = []
        self.started = []

    def commit(self, where, files, message):
        for name, text in files.items():
            (Path(where) / name).write_text(text)
            git(where, "add", name)
        git(where, "commit", "-q", "-m", message)
        return git(where, "rev-parse", "HEAD")

    def head(self, branch):
        return git(self.main, "rev-parse", f"refs/heads/{branch}")

    def systemd_run(self, args, **_):
        """systemd-run, which records the unit it would start."""
        self.started.append(args)
        return subprocess.CompletedProcess(args, 0, "", "")

    def land(self, landed, **options):
        """
        Runs after_landing on the main checkout for `landed`, as lib/merges.py's main does once a tick moved main, then
        the sync's unit, if it started one, as systemd would once the tick lets go of the sync's lock.
        """
        self.started.clear()
        options.setdefault("start", lambda *args: landing.start_sync(*args, run=self.systemd_run))
        landing.after_landing(self.main, landed, self.said.append, merges.names, merges.worktree_of,
                              merges.lock_path(self.main), REPO, **options)
        for args in self.started:
            self.assertEqual(args[args.index("--") + 4:], ["sync", str(self.main.resolve()),
                                                            str(merges.lock_path(self.main))])
            landing.run_unit_sync(args[-2], args[-1], self.said.append)


class AfterLandingTest(LandingCase):
    def test_a_landing_on_the_main_checkout_runs_the_sync_unless_a_program_runs_there(self):
        (self.main / ".agent-desk.json").write_text('{"sync": {"run": "touch synced", "skipWhile": ["nothing-here"]}}')
        landed = [("main", "a", "b")]
        self.land(landed, desk_root=self.root)
        self.assertTrue((self.main / "synced").exists())
        (self.main / "synced").unlink()
        with mock.patch.object(landing, "running_in", return_value="godot"):
            self.land(landed, desk_root=self.root)
        self.assertFalse((self.main / "synced").exists())
        self.assertIn(f"Skipped the sync: godot is running in {self.main.resolve()}.", self.said)

    def test_a_landing_runs_the_prune_after_the_sync_and_skips_both_while_a_program_runs_there(self):
        config = {"sync": {"run": "echo sync >>order"}, "worktree": {"prune": "echo prune >>order; exit 2"}}
        (self.main / ".agent-desk.json").write_text(json.dumps(config))
        landed = [("main", "a", "b")]
        self.land(landed, desk_root=self.root)
        self.assertEqual((self.main / "order").read_text(), "sync\nprune\n")
        self.assertEqual(self.said[-2:], [f"Ran the sync in {self.main.resolve()}.",
                                          f"The prune in {self.main.resolve()} failed."])
        with mock.patch.object(landing, "running_in", return_value="godot"):
            self.land(landed, desk_root=self.root)
        self.assertEqual((self.main / "order").read_text(), "sync\nprune\n")
        # A project with a prune and no sync still prunes.
        (self.main / ".agent-desk.json").write_text(json.dumps({"worktree": {"prune": "echo prune >>order"}}))
        self.land(landed, desk_root=self.root)
        self.assertEqual((self.main / "order").read_text(), "sync\nprune\nprune\n")
        self.assertEqual(self.said[-1], f"Pruned the seeds in {self.main.resolve()}.")

    def test_a_failed_sync_holds_until_a_later_one_passes_and_names_its_command_and_log(self):
        (self.main / ".agent-desk.json").write_text('{"sync": {"run": "test -e fixed"}}')
        landed = [("main", "a", "b")]
        unit = landing.sync_unit(REPO)
        with mock.patch.object(landing, "own_unit", return_value=unit):
            self.land(landed, desk_root=self.root)
        hold = landing.sync_hold(self.main)
        self.assertEqual((hold["state"], hold["command"], hold["code"]), ("failed", "test -e fixed", 1))
        self.assertTrue(hold["log"].startswith(f"journalctl --user -u {unit} --since '"), hold["log"])
        said = landing.hold_said(hold)
        self.assertTrue(said.startswith("merge queue held: the sync `test -e fixed` failed with exit code 1 at "), said)
        self.assertIn(f"Its output: {hold['log']}.", said)
        self.assertIn("`agent-desk merges sync`", said)
        (self.main / "fixed").touch()
        self.land(landed, desk_root=self.root)
        self.assertIsNone(landing.sync_hold(self.main))

    def test_a_sync_holds_while_it_runs_and_one_stopped_part_way_holds_as_failed(self):
        self.assertIsNone(landing.sync_hold(self.main))
        # A tester takes the lock shared, so another tester meanwhile sees no sync.
        with open(landing.sync_files(self.main)[0], "a", encoding="utf-8") as tester:
            landing.fcntl.flock(tester, landing.fcntl.LOCK_SH)
            self.assertIsNone(landing.sync_hold(self.main))
        claim = landing.claim_sync(self.main)
        try:
            self.assertEqual(landing.sync_hold(self.main), {"state": "running"})
            self.assertIsNone(landing.claim_sync(self.main, wait=False))
            landing.note_sync(self.main, {"state": "running", "command": "just atlas", "at": NOW})
            self.assertEqual(landing.sync_hold(self.main), {"state": "running", "command": "just atlas", "at": NOW})
            said = landing.hold_said(landing.sync_hold(self.main))
            self.assertIn("`just atlas` runs in the main checkout since ", said)
        finally:
            claim.close()
        hold = landing.sync_hold(self.main)
        self.assertEqual((hold["state"], hold["stopped"]), ("failed", True))
        self.assertIn("the sync `just atlas` stopped before it ended", landing.hold_said(hold))

    def test_a_landing_starts_the_sync_in_a_unit_of_its_own_and_returns_before_it_runs(self):
        (self.main / ".agent-desk.json").write_text('{"sync": {"run": "touch synced"}}')
        checkout = self.main.resolve()
        claim = landing.claim_sync(self.main)
        try:
            landing.after_landing(self.main, [("main", "a", "b")], self.said.append, merges.names,
                                  merges.worktree_of, merges.lock_path(self.main), REPO, desk_root=self.root,
                                  start=lambda *args: landing.start_sync(*args, run=self.systemd_run,
                                                                         now=lambda: NOW))
        finally:
            claim.close()
        unit = "agent-desk-sync-owner__repo.service"
        self.assertEqual(landing.sync_unit(REPO), unit)
        [args] = self.started
        self.assertEqual(args[:4], ["systemd-run", "--user", "--unit", unit])
        self.assertIn(landing.SLICE, args)
        self.assertIn(f"GH_REPO={REPO}", args)
        self.assertEqual(args[args.index("--working-directory") + 1], str(checkout))
        self.assertEqual(args[args.index("--") + 1:], [sys.executable, "-B", str(LIB / "landing.py"), "sync",
                                                        str(checkout), str(merges.lock_path(self.main))])
        self.assertIn(f"Started the sync of {REPO} in {unit}.", self.said)
        self.assertFalse((self.main / "synced").exists())
        # The tick let go of the lock and the unit hasn't taken it yet: the note holds as a running sync, up to
        # START_WAIT, and after it as one that stopped, naming the unit's journal.
        self.assertEqual(landing.sync_hold(self.main, now=lambda: NOW + 5),
                         {"state": "running", "command": "touch synced", "at": NOW})
        stopped = landing.sync_hold(self.main, now=lambda: NOW + landing.START_WAIT)
        self.assertEqual((stopped["state"], stopped["stopped"]), ("failed", True))
        self.assertTrue(stopped["log"].startswith(f"journalctl --user -u {unit} --since '"), stopped["log"])
        # The unit runs the sync once it holds the lock, and a passing sync ends the hold.
        self.assertEqual(landing.run_unit_sync(self.main, merges.lock_path(self.main), self.said.append), 0)
        self.assertTrue((self.main / "synced").exists())
        self.assertIsNone(landing.sync_hold(self.main))

    def test_the_sync_unit_waits_for_the_tick_to_let_go_and_holds_while_it_runs(self):
        (self.main / ".agent-desk.json").write_text('{"sync": {"run": "sleep 0.3; touch synced"}}')
        lock = merges.lock_path(self.main)
        claim = landing.claim_sync(self.main)
        landing.start_sync(self.main.resolve(), REPO, landing.sync_commands(landing.read_config(self.main)), lock,
                           self.said.append, run=self.systemd_run)
        unit = subprocess.Popen([sys.executable, "-B", str(LIB / "landing.py"), "sync", str(self.main), str(lock)],
                                stdout=subprocess.DEVNULL)
        self.addCleanup(unit.wait)
        try:
            self.assertFalse((self.main / "synced").exists())
        finally:
            claim.close()
        self.assertEqual(landing.sync_hold(self.main)["state"], "running")
        self.assertEqual(unit.wait(timeout=30), 0)
        self.assertTrue((self.main / "synced").exists())
        self.assertIsNone(landing.sync_hold(self.main))

    def test_a_sync_unit_that_cannot_start_holds_as_a_failed_sync_and_a_prune_alone_holds_nothing(self):
        failing = lambda args, **_: subprocess.CompletedProcess(args, 1, "", "Unit already exists.\n")
        lock = merges.lock_path(self.main)
        commands = [("sync.run", "just atlas"), ("worktree.prune", "just prune")]
        self.assertIsNone(landing.start_sync(self.main, REPO, commands, lock, self.said.append, run=failing))
        hold = landing.sync_hold(self.main)
        self.assertEqual((hold["state"], hold["unstarted"]), ("failed", "Unit already exists."))
        self.assertIn("the sync `just atlas` couldn't start: Unit already exists.", landing.hold_said(hold))
        self.assertEqual(self.said[-1], f"Couldn't start the sync of {REPO} in {landing.sync_unit(REPO)}: "
                                        "Unit already exists.")
        landing.start_sync(self.main, REPO, commands[1:], lock, self.said.append, run=failing)
        self.assertIsNone(landing.sync_hold(self.main))

    def test_a_sync_unit_runs_nothing_once_another_sync_took_its_place(self):
        (self.main / ".agent-desk.json").write_text('{"sync": {"run": "touch synced"}}')
        self.assertEqual(landing.run_unit_sync(self.main, merges.lock_path(self.main), self.said.append), 0)
        self.assertFalse((self.main / "synced").exists())
        self.assertEqual(self.said, [f"Another sync ran in {self.main.resolve()} meanwhile, so this one runs nothing."])

    def test_merges_sync_runs_the_sync_again_and_resume_ends_the_hold_without_it(self):
        (self.main / ".agent-desk.json").write_text('{"sync": {"run": "echo run >>order; test -e fixed"}}')
        queue_lock = self.root / "queue.lock"
        landing.note_sync(self.main, {"state": "failed", "command": "old", "at": NOW, "code": 2})
        retry = lambda mode: landing.retry(mode, self.main, queue_lock, merges.lock_path(self.main), self.said.append)
        self.assertEqual(retry("sync"), 1)
        self.assertEqual(landing.sync_hold(self.main)["command"], "echo run >>order; test -e fixed")
        self.assertEqual(retry("resume"), 0)
        self.assertIsNone(landing.sync_hold(self.main))
        self.assertEqual((self.main / "order").read_text(), "run\n")
        claim = landing.claim_sync(self.main)
        try:
            self.assertEqual(retry("sync"), 1)
        finally:
            claim.close()
        self.assertEqual(self.said[-1], f"A sync runs in {self.main.resolve()} already.")
        (self.main / "fixed").touch()
        self.assertEqual(retry("sync"), 0)
        self.assertIsNone(landing.sync_hold(self.main))

    def test_the_sync_log_names_the_service_it_ran_in_or_the_terminal(self):
        cgroup = self.root / "cgroup"
        cgroup.write_text("0::/user.slice/user-1000.slice/user@1000.service/app.slice/agent-desk-merges.service\n")
        self.assertEqual(landing.own_unit(cgroup), "agent-desk-merges.service")
        cgroup.write_text("0::/user.slice/user-1000.slice/user@1000.service/app.slice/app-konsole-12.scope\n")
        self.assertIsNone(landing.own_unit(cgroup))
        self.assertEqual(landing.log_of(None, NOW), "the terminal of the agent-desk command that ran it")

    def test_a_landing_on_another_branch_runs_nothing(self):
        (self.main / ".agent-desk.json").write_text('{"sync": {"run": "touch synced"}}')
        git(self.main, "branch", "local-desk")
        self.land([("local-desk", "a", "b")], desk_root=self.root)
        self.assertFalse((self.main / "synced").exists())

    def test_a_landing_that_changes_the_dispatcher_restarts_it_in_the_desks_own_checkout(self):
        before = self.head("main")
        (self.main / "lib").mkdir()
        after = self.commit(self.main, {"lib/dispatch.py": "x\n"}, "change the dispatcher")
        calls = []

        def run(args, **_):
            calls.append(args)
            return subprocess.CompletedProcess(args, 0)

        self.land([("main", before, after)], desk_root=self.main, run=run)
        self.assertIn(["systemctl", "--user", "restart", landing.DISPATCH_UNIT], calls)
        self.assertNotIn(["systemctl", "--user", "restart", landing.WEB_UNIT], calls)
        calls.clear()
        self.land([("main", before, after)], desk_root=self.root, run=run)
        self.assertEqual(calls, [])

    def test_a_landing_that_changes_the_web_pages_code_restarts_its_server_when_it_runs(self):
        before = self.head("main")
        (self.main / "inbox" / "hooks").mkdir(parents=True)
        after = self.commit(self.main, {"inbox/hooks/board.ts": "x\n"}, "change the board")
        calls, active = [], {"code": 0}

        def run(args, **_):
            calls.append(args)
            return subprocess.CompletedProcess(args, active["code"] if "is-active" in args else 0)

        self.land([("main", before, after)], desk_root=self.main, run=run)
        self.assertIn(["systemctl", "--user", "restart", landing.WEB_UNIT], calls)
        self.assertNotIn(["systemctl", "--user", "restart", landing.DISPATCH_UNIT], calls)
        self.assertIn(f"Restarted {landing.WEB_UNIT}.", self.said)
        calls.clear()
        active["code"] = 3
        self.land([("main", before, after)], desk_root=self.main, run=run)
        self.assertEqual([args for args in calls if args[0] == "systemctl"],
                         [["systemctl", "--user", "--quiet", "is-active", landing.WEB_UNIT]])

    def landing_in_lib(self, files, mtime=None):
        """
        Lands a commit of `files` under lib/ on main, in agent-desk's own checkout, with systemctl faked. `mtime` sets
        the files' modification time, since compileall takes bytecode recorded in the same second as current.
        """
        before = self.head("main")
        (self.main / "lib").mkdir(exist_ok=True)
        after = self.commit(self.main, {f"lib/{name}": text for name, text in files.items()}, "change lib")
        for name in files if mtime else ():
            os.utime(self.main / "lib" / name, (mtime, mtime))

        def run(args, **options):
            if args[0] == "systemctl":
                return subprocess.CompletedProcess(args, 3)
            return subprocess.run(args, **options)

        self.land([("main", before, after)], desk_root=self.main, run=run)

    def cached(self, name):
        return Path(importlib.util.cache_from_source(str(self.main / "lib" / name)))

    def test_a_landing_in_the_desks_own_checkout_writes_current_bytecode_for_each_lib_module(self):
        (self.main / ".agent-desk.json").write_text('{"sync": {"run": "touch synced"}}')
        self.landing_in_lib({"dispatch.py": "import store\n", "store.py": "X = 1\n"})
        for name in ("dispatch.py", "store.py"):
            self.assertTrue(self.cached(name).is_file(), name)
        stale = self.cached("store.py").read_bytes()
        self.landing_in_lib({"store.py": "X = 2\n"}, mtime=NOW)
        self.assertNotEqual(self.cached("store.py").read_bytes(), stale)
        self.assertTrue((self.main / "synced").exists())
        self.assertEqual([line for line in self.said if "compile" in line], [])

    def test_a_failed_compile_says_one_line_and_the_sync_still_runs(self):
        (self.main / ".agent-desk.json").write_text('{"sync": {"run": "touch synced"}}')
        self.landing_in_lib({"dispatch.py": "X = 1\n", "broken.py": "def (\n"})
        failed = [line for line in self.said if line.startswith("Couldn't compile")]
        self.assertEqual(len(failed), 1, self.said)
        self.assertIn("broken.py", failed[0])
        self.assertTrue(self.cached("dispatch.py").is_file())
        self.assertTrue((self.main / "synced").exists())

    def test_a_compile_that_cannot_start_says_why_and_the_sync_still_runs(self):
        (self.main / ".agent-desk.json").write_text('{"sync": {"run": "touch synced"}}')
        before = self.head("main")
        after = self.commit(self.main, {"shared.txt": "four\n"}, "change a file")

        def run(args, **options):
            if args[0] == sys.executable:
                raise subprocess.TimeoutExpired(args, landing.COMPILE_WAIT)
            return subprocess.run(args, **options)

        self.land([("main", before, after)], desk_root=self.main, run=run)
        self.assertEqual(len([line for line in self.said if line.startswith("Couldn't compile")]), 1, self.said)
        self.assertTrue((self.main / "synced").exists())

    def test_the_web_pages_code_is_everything_under_web_and_the_pane_hooks(self):
        self.assertTrue(landing.runs_from({"README.md", "web/server.ts"}, landing.WEB_CODE))
        self.assertTrue(landing.runs_from({"inbox/hooks/board.ts"}, landing.WEB_CODE))
        self.assertTrue(landing.runs_from({"web/vendor/preact-htm.js"}, landing.WEB_CODE))
        self.assertFalse(landing.runs_from({"inbox/skills/work-issue/SKILL.md", "lib/web.sh", "webby/x"},
                                           landing.WEB_CODE))
        code = landing.dispatcher_code(LIB.parent)
        self.assertTrue(landing.runs_from({"lib/store.py"}, code))
        self.assertFalse(landing.runs_from({"lib/store.pyc", "lib/storage.py"}, code))

    def test_the_dispatchers_code_is_dispatch_py_and_every_lib_module_it_imports_directly_or_through_another(self):
        lib = self.root / "walk" / "lib"
        lib.mkdir(parents=True)
        files = {
            "dispatch.py": "import os\nimport hold, store  # noqa\nfrom run_units import x\n",
            "hold.py": "from . import nothing\n",
            "store.py": "import json\n\n\ndef later():\n    import review_checks\n",
            "review_checks.py": "from checks.part import y\n",
            "checks.py": "import store\n",
            "run_units.py": "this is not python(\n",
            "web_only.py": "import dispatch\n",
        }
        for name, text in files.items():
            (lib / name).write_text(text)
        self.assertEqual(landing.dispatcher_code(lib.parent), tuple(sorted(
            f"lib/{name}.py" for name in ("dispatch", "hold", "store", "review_checks", "checks", "run_units"))))
        self.assertEqual(landing.dispatcher_code(self.root / "empty"), ("lib/dispatch.py",))

    def test_a_change_to_any_lib_module_the_dispatcher_loads_restarts_it(self):
        with tempfile.TemporaryDirectory() as state:
            loaded = subprocess.run(
                [sys.executable, "-I", "-c", "import os, sys\nsys.path.insert(0, sys.argv[1])\nimport dispatch\n"
                 "print('\\n'.join(sorted(name for name, module in list(sys.modules.items())\n"
                 "    if os.path.dirname(os.path.abspath(getattr(module, '__file__', None) or '')) == sys.argv[1])))",
                 str(LIB)], capture_output=True, text=True, env={**os.environ, "XDG_STATE_HOME": state}, check=True)
        modules = loaded.stdout.split()
        self.assertIn("dispatch", modules)
        self.assertIn("checks", modules)
        code = landing.dispatcher_code(LIB.parent)
        for name in modules:
            self.assertTrue(landing.runs_from({f"lib/{name}.py"}, code), f"a change to lib/{name}.py restarts nothing")

    def test_a_landing_that_changes_a_module_the_dispatcher_imports_restarts_it(self):
        (self.main / "lib").mkdir()
        self.commit(self.main, {"lib/dispatch.py": "import run_units\n", "lib/run_units.py": "import branch_watch\n"},
                    "add the dispatcher")
        calls = []

        def run(args, **_):
            calls.append(args)
            return subprocess.CompletedProcess(args, 0)

        for name, restarts in (("lib/branch_watch.py", True), ("lib/web_only.py", False), ("lib/run_units.py", True)):
            calls.clear()
            before = self.head("main")
            after = self.commit(self.main, {name: "x\n"}, f"change {name}")
            self.land([("main", before, after)], desk_root=self.main, run=run)
            self.assertEqual(["systemctl", "--user", "restart", landing.DISPATCH_UNIT] in calls, restarts, name)


if __name__ == "__main__":
    unittest.main()
