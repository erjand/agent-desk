# Contributing

agent-desk is developed in a private repository. Agents work its issues through agent-desk itself, and the maintainer
reviews and merges their work. Each release reaches the public repository as one snapshot commit, as
[Releasing](docs/reference.md#releasing) describes.

## Outside pull requests

Open pull requests against the public repository. The maintainer ports accepted pull requests into the private
repository by hand, and the change reaches the public repository in the next release's snapshot. Don't report a security
problem in a pull request. Report it privately, as [SECURITY.md](SECURITY.md) describes.

## How a change reaches main

1. **Issue.** A change starts as an issue in agent-desk's local store, with a Problem, a Done When list, and Notes.
   Agents file issues with the `/agent-desk:create-issue` skill, and the maintainer triages them.
2. **Agent run.** The maintainer labels the issue `agent-ready`. An agent works on it in `../agent-desk-issue-<n>` on
   `agent/issue-<n>` with the `/agent-desk:work-issue` skill. It opens a draft review at its first commit.
3. **Check.** The agent marks the review ready when it's done. The desk's branch check then runs `just test` on the
   branch merged with `main`, and a failed check starts a fix run.
4. **Review.** The maintainer reads the review, then either sends the agent back with comments or presses Merge.
5. **Merge.** The merge queue tests the review merged with the newest `main` and lands it as a merge commit named
   `Merge review #<n> from <branch>`.

## Development setup

Clone the repository and run `./install.sh` from the clone, without the marketplace plugin. The script links
`agent-desk` on PATH to the clone. It also adds the clone's `inbox` folder to `CLAUDE_CODE_PLUGIN_DIRS`, so the pane and
the skills load from the code you edit. That makes the clone live: the command, the systemd units, and the pane in every
Claude Code session run from it. Make your changes in a worktree beside the clone, such as one from
`agent-desk worktree <slug>`, and keep the clone on `main`.

Code run from a worktree can't create or migrate the live store. Before you run `bin/agent-desk` from a worktree,
set `XDG_STATE_HOME` to a new temporary folder, so it uses a store of its own.

To see a change to the web page, run `just demo [port]`. It serves made-up cards across three demo projects on port
7481, or on the port you give. The demo runs from a new temporary folder with its own store and projects file. Take
screenshots from the demo or from agent-desk's own project. Never take them from a copy of the live store, which holds
every project's issues.

## Tests

Run the full test suite from a checkout:

```bash
just test
```

The `test` recipe runs three suites inside one temp folder, as [Temp folders](#temp-folders) describes:

- The Python tests in `tests/`, through `python3 -B scripts/run_tests.py`.
- The pane's tests, through `claude plugin test inbox`.
- The web page's tests, through `node --test web/*.test.ts`.

Then it runs two more checks. `just shellcheck` checks `bin/agent-desk` and `lib/*.sh` with `shellcheck`, which you need
installed. `just gitleaks` fails when `gitleaks git` finds a secret in the history or `gitleaks dir` finds one in the
tree, and it prints the findings with their values redacted. If `gitleaks` isn't installed, `just gitleaks` says so and
skips the scan. When `.gitleaks.toml` and `.gitleaksignore` exist, they allowlist false positives.

`scripts/run_tests.py` splits the Python tests into one part per test class, and splits a large class further. It runs
the parts in worker processes, one per CPU up to 8, or as many as `--jobs N` sets. A passing module prints one line, and
a failing part prints the full `unittest` output. The run ends with the number of tests run and the wall time.

Tests run beside each other in separate processes, so give each test its own temporary folder and port instead of a
fixed path under `/tmp` or a fixed port. Each part runs with `TMPDIR` set to its own folder, named after its module, and
fails if it leaves anything there. To run one or more modules, or a single test, by hand:

```bash
python3 -B scripts/run_tests.py test_store test_board
python3 -B -m unittest discover -s tests -p test_store.py
python3 -B -m unittest discover -s tests -p test_serial.py -k test_a_closed_issue_stays_closed
```

Add tests beside the ones for the module you change:

- `tests/test_<module>.py` for the scripts in `lib/`.
- The pane's tests in `inbox/hooks/`: `inbox.test.tsx` and `buttons.test.tsx`, which share the fixtures in
  `pane.fixtures.ts`, and the board's logic in `board.test.ts`, `queued.test.ts`, `moves.test.ts`, `actions.test.ts`,
  `notes.test.ts`, `units.test.ts`, and `load.test.ts`, which share the store and host in `board.fixtures.ts`.
- `web/<module>.test.ts` for the web page and its server.

### Temp folders

`just test` runs its suites through `scripts/test_tmp.py`. The script makes an `agent-desk-tests-<random>` folder in the
temp folder and sets `TMPDIR` to it, so Python's `tempfile`, Node's `os.tmpdir()`, and `mktemp` write inside it. It
removes the folder when the suites end, however they end. A run killed before then leaves its folder behind. The next
run removes such a folder unless a live process works in it, holds a file open in it, or has it as its `TMPDIR`.

The run fails if the tests leave an entry in that folder. It also fails if an entry appears beside the folder, in the
temp folder, that no live process holds, such as one a test made under a hardcoded `/tmp` path. The failure message
names the entries, along with the test files whose source contains the entry's name before its random part. Give each
temp folder its own prefix, such as `mkdtempSync(join(tmpdir(), 'agent-desk-route-'))`, so a leftover points to its
test. Remove the folder in `t.after`, `after`, `addCleanup`, or a `with` block, since those run when the test fails too.
A test that starts a server removes the server's folder only after the server and the programs it started have exited.

The desk's branch checks run `just test` on `agent/*` branches, as the `test` key in `.agent-desk.json` sets. The public
repository runs the same suites on GitHub-hosted runners for every pull request and every push to `main`. It runs them
through `public/.github/workflows/test.yml`, which each release's snapshot carries there with the rest of `public/`.

The private repository's `test-hosted` workflow runs those steps on a GitHub-hosted runner in two cases: when the public
publish starts it at a release's tag, and when you press its Run workflow button. It runs only then because hosted
minutes on a private repository count against a monthly allowance. The workflow first swaps the checkout for the tree
the release publishes, so it tests what the public repository receives. The hosted workflows leave out `gitleaks`, so
the secret scan runs in `just test` and the branch checks. `tests/test_ci.py` checks that the two workflows run the same
steps apart from that swap. It also checks that `just test` runs their `shellcheck` command and the `gitleaks` scan.
Change their steps together.

## Conventions

- **Script shape.** Every executable script in `lib/`, and `bin/agent-desk`, keeps its work in a `<name>_main` function
  and calls it as `<name>_main "$@"; exit`. That way a running job doesn't read a file replaced under it.
- **Changelog.** When a pull request changes a command, the pane, the web page, the config, or a skill's behavior, add a
  file to `changelog.d/` named after the branch slug, such as `changelog.d/issue-52.md` for `agent/issue-52`. Use the
  format [`changelog.d/README.md`](changelog.d/README.md) describes. Mark an item with `**Breaking**:` when it breaks a
  command, config key, or label that users rely on. A pull request that changes only tests, refactors, or docs doesn't
  need a file. The release folds these files into `CHANGELOG.md`, so don't edit that file.
- **Docs.** [`README.md`](README.md) takes a new user from install to a first review.
  [`docs/reference.md`](docs/reference.md) describes how the parts work. When your change makes one of its statements
  wrong, update that statement. Each skill's `SKILL.md` under `inbox/skills/` is its own spec. Write in the present
  tense, with concrete facts and active verbs.
- **Commits.** Write the subject as one imperative sentence that names the change, capitalized, with no type prefix and
  no trailing period.
