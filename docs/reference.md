# agent-desk reference

This document describes how each part of agent-desk works, for when you need more than the
[README](../README.md) gives. [CONTRIBUTING.md](../CONTRIBUTING.md) covers the tests and how a change lands, and
[SECURITY.md](../SECURITY.md) covers who can start a run and what an agent can reach.

## Contents

- [Commands](#commands)
- [The config](#the-config)
- [Installing and upgrading](#installing-and-upgrading)
- [Issue lifecycle](#issue-lifecycle), with [the worktree pool](#the-worktree-pool) and [Branch mode](#branch-mode)
- [Auto, Manual, and Hold](#auto-manual-and-hold), with [the weekly usage limit](#the-weekly-usage-limit) and
  [the account](#the-account)
- [Merge queue](#merge-queue), with [pushing main](#pushing-main)
- [Conflict fixes](#conflict-fixes)
- [Chores](#chores) and [chore history](#chore-history)
- [Memory](#memory) and [GPU slots](#gpu-slots)
- [The pane](#the-pane)
- [The web page](#the-web-page)
- [The local store](#the-local-store), with [importing from GitHub](#importing-from-github), [cutover](#cutover),
  [renaming a project](#renaming-a-project), and [the board's read](#the-boards-read)
- [The dispatcher](#the-dispatcher), with [discussion runs](#discussion-runs), [parent checks](#parent-checks), and
  [branch checks](#branch-checks)
- [Backup and restore](#backup-and-restore)
- [Releasing](#releasing)


## Commands

Run `agent-desk <command>` from a checkout of the project. The runs and the pane run `agent-desk` from PATH, which
`./install.sh` links to this checkout's `bin/agent-desk` (see [Install](../README.md#install)):

| Command | What it does |
| --- | --- |
| `--version` | Prints the version in the checkout's `VERSION` file |
| `install [<owner/repo>]` | Writes a starter config, records the main checkout in `~/.config/agent-desk/projects`, and registers the project in the local store. When the config's `host` is `none`, it registers the project under the name you give |
| `doctor` | Checks the machine and the current project for what agent-desk needs, says how to fix each problem, and exits non-zero when a check fails |
| `work-issue <n>` | Works issue n with a headless agent, as the dispatcher does |
| `discuss-idea <n>` | Has a headless agent answer the newest comment on idea n from a throwaway worktree of `main`, as the dispatcher's discussion run does. The agent doesn't change any code |
| `work-pr <pr>` | Sends a headless agent back to a review of an `agent/<slug>` branch that doesn't belong to an issue, as the dispatcher does. The `REQUEST` environment variable holds the request |
| `start <n>` | Claims issue n for an interactive session, readies a worktree on its branch from the [pool](#the-worktree-pool), prints its path, and posts the session for the pane |
| `serial claim <n>`, `serial release` | Takes the slot that `serial` issues share, or gives it up |
| `worktree <slug> [base]` | Creates `../<repo>-<slug>` on `agent/<slug>` from the local `<base>` branch, or from `main` without one, then seeds it and runs its setup |
| `worktree --pool <slug> [base]` | Readies `agent/<slug>` as a run does, in the worktree that has it checked out or in a free one from the [pool](#the-worktree-pool), and holds a pooled one while the calling shell lives |
| `clean <agent/slug> <merged>` | Cleans up after an agent review merges or closes, as the dispatcher does |
| `sweep` | Removes finished agent worktrees and local `agent/*` branches that no run, review, or person still needs, as the dispatcher does once an hour |
| `release <n> <cancelled\|failure> [--discussion]` | Hands issue n back after its run ended without a report, as the dispatcher's exit handler does. With `--discussion`, for a discussion of an idea, it only says how the run ended |
| `chores [status]`, `chores tick` | Shows the project's chores, or starts the most overdue one |
| `chores on`, `chores off`, `chores tick-all`, `chores merges-all` | Turns the chore and merge timers on or off. `tick-all` ticks the chores of every project, and `merges-all` ticks every project's merge and push queues |
| `chores rename <old> <new> [-R <owner/repo> \| --all]` | Moves a chore's runs and ledger to a new skill name, and renames the chore in `.agent-desk.json` through the schedule review. It prints the review's number. It works in the current project, in the one named, or with `--all` in each project whose config names the chore, as [Chores](#chores) describes |
| `fixes [status]`, `fixes tick` | Shows the reviews that conflict with `main` and what holds up each one's fix, or asks for the fixes that are due |
| `merges [status]`, `merges add <n>...`, `merges remove <n>...`, `merges move <n> --before\|--after <m>`, `merges tick` | Shows, adds to, takes reviews out of, or reorders the merge queue, or moves the queue along and pushes `main` |
| `pushes [status]`, `pushes tick` | Shows how far `main` is ahead of `origin`, or pushes `main` and the agent branches that moved |
| `fix <n>` | Merges review n's base into it and has a headless agent resolve the conflicts, as a `fix` run does |
| `chore <skill> [n \| forever \| stop]` | Asks the dispatcher for a chore run now. With `n` or `forever`, the chore runs again each time a run ends, until a run fails, times out, is stopped, or is lost, or you pass `stop` |
| `auto`, `manual`, `hold` [`<owner/repo>`] | `auto` starts each new run. `manual` starts agent, fix, and chore runs only when you press Start. `hold` doesn't start any new agent or chore run. Each one applies to every project, or to the one named |
| `unpick <n> [<owner/repo>]`, `unpick --all [<owner/repo>]` | Drops issue n's Manual pick in the current project or the one named, so the issue waits for you to press Start again. Exits 1 when the issue doesn't have a pick. With `--all`, drops the picks of every project, or of the one named, as [Auto, Manual, and Hold](#auto-manual-and-hold) describes |
| `pause <n>`, `unpause <n>` [`-R <owner/repo>`] | `pause` stops the agent run on issue n and puts the issue on hold. `unpause` queues an issue on hold again, at the top of the start order. [The dispatcher](#the-dispatcher) describes both |
| `stop-command <n>` [`-R <owner/repo>`] | Ends the command that issue n's agent run is waiting on, and leaves the run going, as [Issue lifecycle](#issue-lifecycle) describes after the stall mark. Exits 1 without changing anything when the run isn't waiting on a command |
| `resume` | Goes back to Auto or Manual, whichever the desk was in before Hold. Acts only on Hold: in Auto or Manual, it exits 1 and leaves the mode and the picks as they are |
| `slots [<owner/repo>] [<kind>=<n>... \| worktree=worktrees\|branch \| --reset [<kind>...]]` | Prints the [slots](#the-config) of each project, or of the one named: each kind's count, the count its config sets, and whether an override sets it, then its [worktree mode](#branch-mode) the same way. With `<kind>=<n>`, overrides that kind's count in the current project or the one named, and with `worktree=<mode>`, its worktree mode. With `--reset`, drops the project's overrides, or only those of the kinds named, where `worktree` names the mode |
| `usage-limit [<0-100> \| on \| off]` | Shows the [weekly usage limit](#the-weekly-usage-limit) and the last reading of the plan's usage. With a percentage, sets the limit and turns it on. With `on` or `off`, turns the limit on or off. The limit covers every project on the machine |
| `account [subscription \| api]` | Prints what the Claude processes the desk starts bill, and whether an API key is set, showing only the key's last four characters. With `subscription` or `api`, switches between the Claude plan and the key for every project on the machine, as [the account](#the-account) describes. `api` refuses until a key is set |
| `account key [--clear]` | Saves the desk's Anthropic API key. It reads the key from a prompt that doesn't echo, or from standard input when that isn't a terminal, and refuses an empty key. `--clear` removes the key and moves an `api` account back to `subscription` |
| `shots [--comment] <review> <picture>...` | Saves screenshots for a review in the state folder and prints the Markdown that shows them on the web page. With `--comment`, it also adds the Markdown to the review as a comment |
| `gpu [--exclusive] -- <command> [args...]` | Runs a command while holding one of the machine's [GPU slots](#gpu-slots), or all of them with `--exclusive`, and exits with the command's status |
| `gpu slots [<n>] [--min-free-vram <GB>]` | Prints the machine's [GPU slot](#gpu-slots) count, the free VRAM needed to take a slot past the first, and who holds each slot. With `<n>` or `--min-free-vram`, sets the count or the VRAM for later `gpu` calls |
| `gpu status [--hours <n>] [--json]` | Prints what `gpu slots` prints, then the last day's waits for a GPU slot and the time the slots were held, by checkout and by project |
| `issue create`, `view`, `list`, `comment`, `edit`, `close`, `reopen`, `delete` | Files and changes issues in the [local store](#the-local-store), with the flags `gh issue` takes. `comment <n> --edit <comment> --body-file <file> [--note <text>]` replaces the body of a comment you wrote, found by the id `view` prints, and adds the note on what changed. An agent's edit needs the note. `delete <n>` prints what [deleting](#the-local-store) an issue filed by mistake removes, and `delete <n> --yes` deletes it |
| `review create`, `view`, `list`, `comment`, `edit`, `checks`, `ready`, `close`, `reopen`, `merge` | Opens and changes reviews of a branch in the local store, with the flags `gh pr` takes. `comment <n> --edit <comment>` edits a comment you wrote, as on `issue`. `checks --watch` waits for the local checks of the branch's newest commit |
| `label edit <name> --color <hex>`, `label list`, `label delete <name>` | Sets the color the pane and the page draw a label in, in the local store, lists the labels' colors, or removes a label from the project's list. `delete` refuses a label an issue or review still carries, open or closed. `label create` does the same as `edit`, under the name `gh label create` uses |
| `list order [<n> --before <m> \| --after <m> \| --top \| --bottom \| --reset <n>...]` | Prints the [list order](#the-local-store) the board uses for Open, Blocked, Needs Design, Backlog, and Ideas, one issue a line with its place, number, status, and title. `--before` and `--after` move issue n right above or below issue m, and `--top` and `--bottom` move it first or last. `--reset` deals the places of the issues named back out among them, the highest number first |
| `board [--json]` | Prints the project's open issues and reviews as the inbox's board shows them, without asking GitHub. With `--json`, prints everything the pane and the page build their rows from |
| `cutover [--dry-run] [--issues-off] <owner/repo>`, `cutover --all` | Makes the local store the tracker of a project, or of every project with `--all`. It imports the project one last time, then disables its workflows and closes its PRs on GitHub. It leaves the project's Issues on unless you pass `--issues-off`. See [Cutover](#cutover) |
| `cutover --undo [--dry-run] <owner/repo>` | Turns a project's Issues, workflows, and PRs back on, and lists what was filed in the store since its cutover |
| `project list [--json]` | Prints each project in the projects file with its main checkout, one `<owner/repo> <checkout>` a line, in the file's order. With `--json`, prints a list of objects with `repo` and `checkout`. When the file is missing or empty, it prints nothing, or `[]` with `--json` |
| `project rename [--dry-run] <owner/repo> <new owner/repo>` | Moves a project that's on Hold to a new name in the store, the state folder, its check worktrees, the projects file, its checkout's `origin`, and the backup repository. See [Renaming a project](#renaming-a-project) |
| `project remove [--dry-run] <owner/repo>` | Takes a project that's on Hold off this machine's desk. It removes the project's rows in the store, its files in the state folder, its check worktrees, its mode, its line in the projects file, and its backup folder. It leaves the project's checkout and worktrees. See [Removing a project](#removing-a-project) |
| `import <owner/repo>` | Copies a GitHub project's issues, PRs, comments, labels and their colors, sub-issues, and blockers into the [local store](#the-local-store) with their numbers. On a rerun, it copies only what changed |
| `backup`, `backup snapshot`, `backup install` | Commits every item in the local store to the [backup repository](#backup-and-restore), copies the database to a dated snapshot, or turns on the timer that does both |
| `restore --from <repository \| snapshot> --to <state folder>` | Rebuilds the store's database from the backup repository or a snapshot, in a state folder that doesn't hold a database yet |
| `dispatch [install \| off \| status \| serve]` | Turns the [dispatcher](#the-dispatcher) on or off, or runs it in the terminal. The dispatcher is the systemd user service that starts requested runs as their own units in `agentdesk.slice` |
| `request <agent\|chore\|fix> <target> [--benchmark]` | Asks the dispatcher for a run of issue n, PR `pr-<n>`, a discussion of idea `idea-<n>`, a fix of a PR, or a chore skill, and prints the request's id |
| `web [on \| off \| status \| run [<owner/repo>...]]` | Serves the inbox of every registered project to a browser, as a systemd user service or, with `run`, in the terminal. `run` can name the projects to serve |

## The config

`.agent-desk.json` in the main checkout:

```json
{
  "title": "Lantern Game",
  "host": "github",
  "test": "just test",
  "testMinutes": 30,
  "checkCPUs": 16,
  "checkMemoryGB": 16,
  "limitMinutes": { "agent": 240, "benchmark": 360 },
  "env": { "GODOT": "~/bin/godot" },
  "worktree": {
    "seeds": [".godot/imported", "art/audio"],
    "setup": "just build && { just import || just import; }",
    "teardown": "just drop-db"
  },
  "sync": { "run": "just build && just import >/dev/null 2>&1", "skipWhile": ["godot"] },
  "chores": {
    "every": { "audit": 3, "add-tests": 3 },
    "gapHours": 18,
    "maxAuditIssues": 5,
    "minFreeGB": 12
  },
  "resources": {
    "reserveGB": 8,
    "needGB": { "agent": 6, "chore": 3, "fix": 3 },
    "labelGB": { "assets": 14 },
    "labelCapGB": { "documentation": 3 },
    "maxMemoryPressure": 5,
    "fixMemoryPressure": 15,
    "maxWaitMinutes": 120,
    "shrinkClaims": true
  },
  "presence": "desktop"
}
```

- `title` names the project in the pane's `/agent-desk` command. Without it, the pane uses the folder's name.
- `host` names where the project's releases publish. It is `github`, which `agent-desk install` writes into a new
  config, or `none` for a project without a remote host. agent-desk's own `just release publish` reads it, as
  [Releasing](#releasing) describes, and uses `github` when the key is missing. A project whose `host` is `none` may
  have an origin that is a path on disk, or no remote, and `agent-desk install <owner>/<repo>` gives it its name.
- `test` is the command that tests a branch, such as `just test`. The dispatcher's [branch checks](#branch-checks) run
  it on the newest head of each `agent/*` branch. `agent-desk install` writes `""`, which turns the checks off. The
  project's reviews then merge untested, and `agent-desk doctor` warns about it. The command runs with `bash -c`, so
  one line can chain steps with `&&`.
- `testMinutes` is a check's time limit in whole minutes, by default 15. The limit covers the whole check, which copies
  `worktree.seeds` and runs `worktree.setup` and `test`.
- `checkCPUs` caps the CPU time a check's processes use together, in whole CPU threads, as the `CPUQuota` of its
  unit. `16` lets a check use at most 16 threads' time at once, so a long build runs slower at a steady load instead
  of filling every core. Without it, a check may use every core.
- `checkMemoryGB` sets the `MemoryHigh` of a check's unit, in whole GB. Without it, a check gets an agent run's ceiling,
  as the [Memory](#memory) section's table gives. A project whose tests run many at once can raise it, since the kernel
  slows every process in a check that passes its ceiling. `agentdesk.slice`'s `MemoryHigh` still caps all runs and
  checks together. `agent-desk doctor` reports a value that isn't a whole number of GB above 0.
- `testOnBaseMove`, by default `false`, makes the [branch checks](#branch-checks) check a ready review again when its
  base moves. A review that another merge broke then shows as failing before you press Merge. Each re-check costs a
  run of `test`, so a project with slow checks may leave it off. `agent-desk doctor` reports a value that isn't `true`
  or `false`.
- `docsPaths` lists git pathspecs, such as `"*.txt"` or `"notes/"`, that count as docs beside `*.md` and `docs/`. A
  [branch check](#branch-checks) whose tree differs from a passed check's only in docs takes that check's result.
  In a pathspec, `*` matches across folders. `agent-desk doctor` reports a value that isn't a list of pathspecs.
- `limitMinutes` sets the time limit of each kind of run in whole minutes, which becomes the `RuntimeMaxSec` of its
  unit. Its keys are `agent`, by default 180, `benchmark`, by default 300, `chore`, by default 120, and `fix`, by
  default 90. The `benchmark` limit applies to an agent run of an issue labelled `benchmark`. A key left out keeps its
  default. A discussion of an idea keeps its own limit of 30 minutes.
- `env` maps the environment variables the project's builds need to their values. A value can use `~/` for the home
  folder. The dispatcher passes them to the project's runs and branch checks, and `agent-desk start` and
  `agent-desk worktree` make a worktree, seed it, and run its setup and teardown with them. `agent-desk doctor` fails a
  config that sets `runners`, and says to move `runners.env` here.
- `slots` caps how many runs of each kind the [dispatcher](#the-dispatcher) runs at once in the project. The defaults
  are `{"agent": 3, "chore": 1, "fix": 1, "check": 2}`. `benchmark`, by default 2, caps how many of the agent runs may
  work on `benchmark` issues. `gpu` caps how many may work on issues labelled `gpu`, such as those whose Done When
  needs the game on the GPU. When `gpu` is unset, only `agent` caps those runs. Set it to match the machine's
  [GPU slots](#gpu-slots), and runs that would queue for the GPU don't hold agent slots while issues without the label
  wait. With a count of 0, the dispatcher doesn't start any run of that kind.
  `agent-desk slots <owner/repo> agent=1` overrides a kind's count on this machine, above or below the config's,
  without editing the config. `lib/hold.py` keeps the override in `hold.json` under `slots`, and mode changes and
  Resume leave it there. The dispatcher, the [branch checks](#branch-checks), and the board read the override at the
  next pass. A lower count doesn't stop a run. The runs past it keep working, and the dispatcher doesn't start another
  run of that kind until its busy count drops below the count. Setting a count equal to the config's drops that kind's
  override, and `agent-desk slots --reset` drops all of the project's overrides. The memory gate still holds back a run
  when the machine lacks the memory for it.
- `worktree.pool`, true unless set to `false`, has the project's runs take turns in a
  [pool of kept worktrees](#the-worktree-pool). With `false`, each issue and chore gets its own `../<repo>-<slug>`,
  seeded and set up when made.
- `worktree.mode` is `worktrees`, the default, or `branch`, which runs the project's agent, chore, and fix runs one at
  a time in one checkout, as [Branch mode](#branch-mode) describes. `agent-desk slots <owner/repo> worktree=branch`
  overrides it on this machine, and the Runners sidebar's switch does the same. `lib/hold.py` keeps the override in
  `hold.json` with the slot overrides, under `slots.<owner/repo>.worktree`, and `--reset worktree` drops it.
- `worktree.seeds` lists paths copied from the main checkout into each new worktree, such as caches and generated or
  downloaded folders git ignores. `worktree.setup` runs in the new worktree, and in a pooled worktree each time a run
  checks its branch out there. The copy uses `cp --reflink=auto`. On a
  filesystem that can share blocks, such as btrfs or XFS, the copy shares the seed's blocks. On one that can't, such
  as ext4, the copy writes the whole seed again.
  `lib/seed.sh` logs each copy in `~/.local/state/agent-desk/seed-copies.log`. At startup, the dispatcher's log names
  each seed of 10 GB or more on a filesystem that can't share blocks, with its size and the copies of the last day,
  such as `org/game: the seed target holds 66.0 GB in /home/me/game, on a ext2/ext3 filesystem that can't share
  blocks between copies, so each worktree's copy writes all of it. The desk copied it 41 times in the last day.`
  A build in the main checkout can delete, rename, and write files in a seed while `lib/seed.sh` copies it. `cp` then
  meets files that no longer exist, or refuses to hard-link a new folder that took the inode of a file it copied. When
  a pass fails with only those errors, `lib/seed.sh` copies again over the first pass, up to three passes. If the third
  pass still meets them, the seed goes without the files the build had in flight, and the setup completes it.
  When a seed copy fails for another reason, such as a full disk, or the setup fails, agent-desk removes the new
  worktree and the branch the run made, so the next run seeds and sets up again. The run's comment names the step that
  failed: the seed with its path and the copy's last error, or the setup command.
  A run on a review's branch that existed before it goes on after a failed setup instead: a fix run, an `@agent` run
  on a review of a branch other than `agent/issue-<n>`, and an issue run that returns to its open review. Those
  branches can stop building after a merge of their base that git finished without conflicts. The run keeps the
  worktree with the branch checked out, in the pool or as `../<repo>-<slug>`, and starts the agent. Its prompt names
  the setup command and quotes the setup's last 200 lines, which the run also keeps in a file in its temp folder, so
  the agent can make the branch build again. A run that cuts a new branch from its base, and a chore or
  `agent-desk start`, still stops, since the base itself doesn't build. The setup's output reaches the run's log as it
  comes, with its standard error on standard output.
- `worktree.teardown` runs with `bash -c` in a worktree just before agent-desk removes it, and in a pooled worktree
  before a run reuses it. It lets the project remove what the setup or its tools made outside the worktree, such as a
  local database named after the checkout. It runs when an issue run, a chore, or the cleanup after a review ends
  removes an agent worktree. agent-desk removes one only when no process is working in it and git shows it has no
  uncommitted changes or unpushed commits. When a process keeps the worktree, the run's log names the first one found,
  with its PID, command line, and the last part of its cgroup path, such as `Kept /path: a process is working in it: 123
  git status (app-dev.zed.Zed@1.service).` Before a run removes or reuses its worktree, it ends the processes its own
  unit left there, such as a compiler server a build started. It sends TERM, and KILL 3 seconds later, or after
  `AGENT_DESK_LEFTOVER_GRACE` seconds when tests set it. The teardown also runs when agent-desk removes the worktree of
  a failed `worktree.setup`, after each [branch check](#branch-checks) in the check's kept worktree, and when agent-desk
  removes the `chore-schedule` worktree after a chore schedule change on the [web page](#the-web-page) fails. When a
  teardown fails, or runs past 60 seconds and is stopped, agent-desk prints its output and the reason, and removes the
  worktree anyway. A worktree you remove by hand with `git worktree remove` skips the teardown. Run `agent-desk worktree
  --teardown <slug>` first to run it in `../<repo>-<slug>`.
- `sync.run` runs in the main checkout after the merge queue fast-forwards it, and `worktree.prune` runs there next,
  in a systemd unit of their own. Both are skipped while a program in `sync.skipWhile` runs there. The queue, the
  project's checks, and its runs that copy seeds wait while the sync runs, and after a `sync.run` that failed, as
  [The sync's hold](#the-syncs-hold) describes. `worktree.prune` deletes what the project's build
  leaves stale in its seeds, such as old incremental data in a Rust `target`, so each worktree's copy is smaller. It
  also runs after the test in each [branch check](#branch-checks)'s kept worktree, and in each
  [pooled worktree](#the-worktree-pool) a run takes, before `worktree.setup`. A prune that fails says so in the log
  and doesn't block anything.
- `worktree.recover` runs with `bash -c` in a [branch check](#branch-checks)'s kept worktree when the slot's previous
  check was stopped part way, such as when a newer head replaced it, and in a [pooled worktree](#the-worktree-pool)
  whose last run its unit stopped. It runs before the next check or run resets the worktree. It deletes what a build stopped mid-run can leave broken in the seeds, such as
  `rm -rf target/debug/incremental` for Rust. A stopped `cargo build` can leave incremental data that makes later
  builds fail to link with `undefined hidden symbol` errors. After a check that runs to its end, the recovery doesn't
  run, so the next build stays incremental. A recovery that fails says so in the log and the check goes on.
- `chores.every` maps each chore skill to the days between its runs, any number above 0, such as `0.5` for twice a
  day. `agent-desk chores status`, the pane, and the web page list the chores by name. Install a chore skill as [Chores](#chores) describes. At most one chore starts in `gapHours`, any number of
  hours from 0 up. A chore that files issues waits while `maxAuditIssues` of those issues are open, a whole number. The
  timer doesn't start a chore while the machine has less than `minFreeGB` of memory available, any number from 0 up, by
  default 18.75% of the machine's memory, as [Memory](#memory) describes. `agent-desk doctor` reports a value outside
  these. The timer skips a chore whose days it can't use and takes the default for a `gapHours` or `minFreeGB` it
  can't use.
- `chores.issueLabels` maps a chore that files issues, instead of opening a review, to the label its issues carry. The
  timer counts the issues with that label against `maxAuditIssues`. The defaults map `audit` to `audit`,
  `audit-security` to `security`, and `audit-ux` to `ux`. Your map adds to the defaults or changes them, such as `{"triage": "bug"}`. A chore
  mapped to `""` drops its default and waits on its open review like any other chore. `agent-desk doctor` reports a
  value that isn't a string.
- `chores.paused` lists chore skills from `chores.every` that the timer doesn't start, such as `["add-tests"]`. A
  paused chore keeps its days and its row in `agent-desk chores status`, the pane, and the web page, which show
  `paused` as its next run. `agent-desk chore <skill>` or the Run button still starts it. Take it off the list to
  resume it. A name missing from `chores.every` is ignored. The web page's Edit, Pause, and Resume buttons change
  `chores.every` and `chores.paused` through a PR.
- `fixes` tunes the conflict fixes. `auto` (default `true`) lets the inbox and the timer start them. `maxTries`
  (default 2) is how many fixes one PR head gets.
- `resources` keeps agent, chore, and fix runs from piling onto a machine short of memory, as [Memory](#memory)
  describes. Each key falls back to the default shown, except `reserveGB`, which defaults to 12.5% of the machine's
  memory. `maxMemoryPressure` is a limit, in percent, on the memory pressure your apps feel. Above it, runs don't
  start. agent-desk reads the pressure from the `app.slice` and `session.slice` cgroups, as the **Pressure** check
  describes. `fixMemoryPressure`, by default 15, is the higher limit for a conflict fix, which the merge queue waits
  on. `shrinkClaims`, by default `true`, lets a run's claim shrink once the run is past its settle time. With `false`,
  a claim stays in full for the run's whole life. `agent-desk doctor` reports a `shrinkClaims` that isn't `true` or
  `false`.
- `presence` says when chores and conflict fixes may start. `"desktop"`, the default, starts them only while your
  desktop session is unlocked, so they don't start on a machine without a Wayland or X11 session.
  `"always"` starts them whether or not anyone is at the machine, as on a headless server. The chore timer is a
  systemd user timer. On a machine you don't stay logged in to, it runs only with lingering enabled, which
  `sudo loginctl enable-linger $USER` turns on. `agent-desk doctor` warns when lingering is off.
- `issueRunner` chooses the CLI for headless issue work, review follow-ups, conflict fixes, chores, discussions,
  and parent checks. The default is `"claude"`. With `"codex"`, install Codex CLI on the dispatcher's PATH and sign
  it in as the Linux user that runs the desk. Use `codex login` for a ChatGPT account or `codex login --with-api-key`
  to read an OpenAI API key from standard input. Codex uses its own sign-in and model settings. Agent Desk starts
  it with `codex exec --approve-for-me`. Claude's usage limit and API budget don't apply to it. Web Chat uses
  its own Claude session and account settings. The [account control](#the-account-control) can override the
  project setting for future runs.
- Set `issueRunner` to `"local"` to use Codex CLI with a local model. Set `localRunner.provider` to `"ollama"` or
  `"lmstudio"` and `localRunner.model` to the name of a model installed in that provider. The **Local** choice in the
  [account control](#the-account-control) uses the same settings. Start the provider before Agent Desk runs the issue.
  Fresh runs and resumed sessions both use the project's provider and model. Local runs are outside Claude's usage
  limits and API budget. Codex uses the `workspace-write` sandbox and declines approval requests. If the worktree's
  shared Git metadata or the Agent Desk store needs writes outside the worktree, grant those paths in Codex's
  `[sandbox_workspace_write]` `writable_roots`. The run log shows provider errors and the command for taking over.
- `models` picks the Claude model and effort each run uses, through `lib/models.py`. A run starts from its kind's
  setting: `agent`, `chore`, or `fix`. A chore's own entry under `chores`, by its skill's name, overrides that
  setting. So does the entry under `labels` for any of an agent issue's labels. Efforts are `low`, `medium`, `high`,
  `xhigh`, and `max`. agent-desk's own defaults run agents on Opus at high effort, chores on Opus at medium, the
  `trim-comments` chore on Sonnet, `add-tests` on Opus, the `audit` on Opus at high effort, and fixes on Sonnet at
  medium. The three chore defaults apply only to a project that installs and lists those chores, as [Chores](#chores)
  describes. Whatever stays unset falls back to your own Claude Code settings. A model picked in the web page's
  [account control](#the-account-control) overrides these models for the project's Claude runs. Each run's effort
  still comes from `models`. `hold.json` keeps that override in `issueModels`. A run reads it as it starts, so the
  run's `Model:` log line names the override. Branch checks run the `test` command and don't start Claude. For
  example:

  ```json
  "models": {
    "agent": { "model": "opus" },
    "chores": { "add-tests": { "effort": "high" } },
    "labels": { "needs-design": { "effort": "max" } }
  }
  ```

## Installing and upgrading

agent-desk comes in two parts. The Claude Code plugin in `inbox/` holds the pane and the `/agent-desk:*` skills. The
`agent-desk` command, the scripts in `lib/` it runs, and the web page come from a clone of this repository. The
systemd user units need a fixed path to them, and Claude Code's plugin cache keeps each plugin version in a separate
folder. The README's [Install](../README.md#install) gives the commands.

The repository's `.claude-plugin/marketplace.json` lists the `agent-desk` plugin with its source at `./inbox`, and the
plugin's `inbox/.claude-plugin/plugin.json` carries the release's version. Keep the plugin and the clone at the same
release. `agent-desk doctor` warns when the plugin's version differs from the clone's `VERSION`.

The agents commit their work with the account's git identity. `agent-desk doctor` reads `user.name` and `user.email`
from the account's and the system's git config, outside any repository. When either is empty, the check fails in
doctor's Machine section and prints the `git config --global` commands that set them. An identity that only one
project's `.git/config` sets doesn't count, since the check runs before doctor knows the project.

`./install.sh` links `~/.local/bin/agent-desk` to the checkout's `bin/agent-desk` and moves anything else at that path
into `~/.local/state/agent-desk/backups/`. It tells you when `~/.local/bin` is missing from PATH. When
`~/.claude/settings.json` enables the marketplace plugin, it leaves `CLAUDE_CODE_PLUGIN_DIRS` alone. Otherwise it adds
the checkout's `inbox` folder to `CLAUDE_CODE_PLUGIN_DIRS` in that file. That loads the pane and the `/agent-desk:*`
skills in every Claude Code session, as a development clone needs. It edits the file as JSON, through a symlink if
there is one, and leaves its other settings alone. When an entry names another checkout's `inbox`, it puts the folder
in that entry's place, since two copies of the plugin can't load together. When the marketplace plugin is enabled too,
it says so and names the entry to remove or the plugin to uninstall. If the systemd user units that
`agent-desk chores on` and `agent-desk web on` write exist, it points them at the checkout and keeps their port and
whether they are on. It restarts the web page if the page is running. Run it again after you move the checkout. When
nothing needs to change, it doesn't change anything.

The dispatcher and the chore timer find the main checkout through `~/.config/agent-desk/projects`, so moving a
checkout means running `install` again from its new place. `install` warns when the `agent-desk` on PATH runs a
different checkout from the one `install` came from, and when the dispatcher isn't running.

agent-desk numbers its releases in `VERSION`, which `agent-desk --version` prints and the plugin's
`inbox/.claude-plugin/plugin.json` matches. `CHANGELOG.md` lists what each release changed. It marks with
**Breaking** the entries that break a command, config key, or label you rely on. Changes merged since the last release
sit in `changelog.d/`, one file per pull request. The next release folds them into `CHANGELOG.md`. The README's
[Upgrade](../README.md#upgrade) gives the steps.

The timers and the runs they start run the checkout itself, so a pull reaches them at once. The dispatcher and the
web page's server load their code when they start. When the [merge queue](#merge-queue) lands a change to that code in
agent-desk's own checkout, it restarts whichever of these services is running. After a pull, restart them yourself
with `agent-desk dispatch install` and `agent-desk web on`. Stop a server started with `agent-desk web run` and start
it again. Its page's header says when it runs older code than the checkout holds. A Claude Code session keeps the pane
code it opened with, so open a new session to load a new pane. The store migrates its database to the new schema on
the first command from this checkout that opens it.

A desk set up when agent-desk worked through GitHub needs two more steps. Remove `runners` from each project's
`.agent-desk.json`, and move its `runners.env` to a top-level `env`. Until you do, `agent-desk doctor` fails the
project, and runs don't get those variables. Then delete the GitHub API budget queue, the GitHub response cache, and
the failure write-ups' ledger. `agent-desk doctor` lists them with the `rm -r` command that deletes them.

## Issue lifecycle

1. You label an issue `agent-ready`, and the [dispatcher](#the-dispatcher) on this machine starts
   `agent-desk work-issue <n>` as a systemd unit once these gates are clear: the desk's mode allows it, no open issue
   blocks the issue, no other issue holds its serial slot, the project has a free agent slot, and the machine has the
   memory. The request doesn't take a slot until then. The label starts a run wherever you add it. The Agent-ready
   button asks for the run. When you add the label another way, such as with `agent-desk issue edit <n> --add-label
   agent-ready`, the dispatcher sees the issue move to `queued` and asks for the run itself. Either way, one label
   starts one run. Until its run starts, the issue stays in Queued, as `queued`, or as `waiting` while a blocker or its
   serial slot holds it back. Until then, Move to Open on its row sends it back. That cancels the issue's pending
   requests, sets it `open`, and drops its Manual pick, so it doesn't start until you label it again.
   The project's queued and waiting issues share one start order. An issue joins the end of the order when it enters
   Queued. An issue in another state holds a place too while an agent run waits for it, unless it is `in-progress` or
   `on-hold`. A follow-up that a comment sent to the agent asked for on the issue joins at the top, and the
   discussion of an idea joins at the end. The issue leaves the order once its request starts or ends, and goes back
   to the group its state puts it in, such as Needs Design or Ideas. When a free agent slot or serial slot could go to
   several issues, the dispatcher gives it to the first one in that order whose gates are clear. To change an issue's
   place, use Move Up, Move Down, Move to Top, or Move to
   Bottom on its row, drag its card on the web page, or run
   `agent-desk queue order <n> --up | --down | --top | --bottom | --to <place>`. `agent-desk queue order --sort` sorts
   the whole order as the [start order](#the-local-store) describes, and `agent-desk queue order` prints it.
2. The run moves the issue to `in-progress` in the local store. The agent works on `agent/issue-<n>`, in a worktree
   from the project's [pool](#the-worktree-pool), with the `/agent-desk:work-issue` skill. Every headless run's prompt, for an issue, a fix, a
   chore, a review sent back, a discussion, or a parent check, opens with the same text from `desk_unattended` in
   `lib/common.sh`. It says that nobody can answer a question during the run, so where the agent would ask, it stops and
   says why in a comment on the issue or review it works, and it names the command that posts the comment. A chore's
   prompt leaves the place to the text after it. With Claude Code, the opener follows a skill's slash command, which
   Claude Code expands only at the start of a prompt. The agent opens a review whose description starts with a
   plain-language summary of what the review changes for you and why. In a project without a review template, a table
   follows that lists each changed file with what its change does and why, and then what the agent checked. The agent
   runs the test files or test names that cover the code it changed. It leaves the full suite, and any whole crate's or
   package's suite, to the [branch check](#branch-checks) of its commit. When it can't tell which tests cover the
   change, it runs the full suite. In a project without a `test` command, it runs the project's tests. It runs a
   pre-push check such as `just prepush` once before it waits for the branch check, and again only when a later fix
   touched what it checks.
   Before it opens the review, and each time before it waits for a check, it merges the local base into its branch if
   the base has commits the branch lacks. It resolves any conflict and runs the tests that cover the files both sides
   changed, so a check doesn't spend its turn on a conflict. It merges and never rebases or force-pushes. It doesn't fetch.
   When it first edits a file the project's Agent desk section lists as serial and the issue lacks that serial label,
   it adds the label at once. From then on, another issue of the group waits for this one. `agent-desk work-issue`
   reads the issue, its labels, its comments, and its review from the [local store](#the-local-store), and writes its
   notes and state changes there. It posts a note when the agent starts, with the command that resumes its session.
   When the agent finishes, it posts a note naming the review on both the issue and the review. A run that ends without
   a review moves the issue back to `open` and gives up its worktree. When the run can't read the branch's reviews, its
   note says so, the issue stays `in-progress`, and the worktree and branch stay.
3. A comment on the review that mentions `@agent` sends the agent back to the same branch, and the run's notes go on
   the review as well as the issue.
4. When the review merges or closes, the dispatcher sees its event in the store and runs `agent-desk clean` in a
   unit of its own. The cleanup works in this order:
   1. It stops each unfinished agent run on the issue, after posting a note on the issue that the agent stopped. Then
      it waits up to two minutes for the runs to leave the worktree.
   2. For a review closed without merging, it pushes the branch to `origin` the way the
      [push queue](#pushing-main) would, so commits made since the queue's last tick count as saved. A merged branch
      skips the push, since the cleanup deletes it on `origin`.
   3. It removes the worktree and then the local branch. It keeps both when a process is working in the worktree, the
      worktree holds uncommitted changes, or git can't read its changes. It keeps the local branch when its commits are
      on neither `origin` nor the review's base, since the branch then holds the only copy of the work. That happens
      when `origin` was out of reach for the push.

   A merge into `main` closes the issue with a "Landed on main" note, and closes the issues of reviews stacked on it.
   The [merge queue](#merge-queue) moved the main checkout and ran the project's sync command when it merged the
   review. Any other merge or close moves the issue from `in-progress` back to `open`. A merge into another agent
   branch is the exception: it keeps the issue in progress.

Chores, conflict fixes, and discussions of ideas start the same way, so every agent, chore, fix, and discussion run
is a unit on this machine. A run's notes name its unit, and `journalctl --user -u <unit>` prints its log. Turn the
dispatcher on with `agent-desk dispatch install`.

An issue labelled `base:<branch>`, such as `base:local-desk`, works from that branch in place of `main`. Its worktree
branches from the main checkout's local `<branch>`, and a later run merges the local `<branch>` into it. Its PR targets
the branch, and the merge queue and conflict fixes merge into it. Runs read only local branches and don't fetch, so
they start even when origin is out of reach. Use the label to gather a larger change on a branch before it lands on
`main`. Create the label in the project when its first issue needs it, since `agent-desk install` doesn't create any
base labels. The run stops with a comment naming the problem when the main checkout has no local branch for the base,
or when the issue has two base labels. A review closes the issues it fixes only when it merges into `main`. An issue
whose review merges into another base moves back to `open` and stays open until you close it, such as when the base
branch lands on `main`.

An agent that needs a decision labels the issue `needs-design` and asks on the issue under a `## Decisions Needed`
heading. The `/agent-desk:work-issue` and `/agent-desk:create-issue` skills put that heading on any issue, PR, or
comment that needs your answer. Each decision is a numbered question heading, such as
`### 1. Should the banner pause combat?`, over lettered options, with the agent's pick marked ✅. You can answer in
words or with a short reply such as `1B`, `1: B`, or `1 B, 2 A`. A decision in a review's description ends with an
`**On this branch:**` line naming the option the branch implements, or `none`, so you can tell whether your answer
needs another run. The agent records each answer in the issue's Notes and removes that decision. The decisions left
keep their numbers. A run that stops for a decision without opening a review cleans up after itself. It removes its
worktree unless the worktree holds uncommitted changes. It removes its local branch unless the branch holds commits
that aren't on origin, and it removes the branch's copy on `origin` as [Pushing main](#pushing-main) describes. The
run after your answer makes the worktree again from the branch the first run kept, or makes a new one. Once you settle
the decisions, press Designed on the issue's Needs Design card, in the pane or on the page. It takes the label off and
moves the issue to Open. A run that claims the issue also takes `needs-design` off, so answering with an `@agent`
comment, or labelling the issue `agent-ready` without pressing Designed, lets the run end like any other. Labelling a
parent issue that has open sub-issues doesn't start an agent. agent-desk moves it back to Open and lists the open
sub-issues to label instead. Labelling a parent whose sub-issues have all closed starts a
[parent check](#parent-checks) in place of a full run. An agent checks the parent's Done When against its closed
sub-issues and closes the parent, or asks what is left under `## Decisions Needed` and moves it to `needs-design`. An
`@agent` comment on a parent still starts a full run, to change the split. Issues labelled `serial` work one at a
time. The rest wait in the `waiting` state and start on their own when the one ahead finishes. A label
`serial:<group>`, such as `serial:audio` or `serial:terrain`, puts an issue in a separate serial group. Issues of one
group work one at a time. Issues of different groups, and plain `serial` ones, work side by side. An issue with
several such labels waits until every one of its groups is free. Create each group's label in the project when its
first issue needs it. When you mark an issue blocked by another, you can label it `agent-ready` before its blocker is
done. The dispatcher holds its request and moves the issue to `waiting` with a note. The issue starts on its own once
its blockers close, from a `main` that has their work.

The dispatcher reads blockers and serial groups from the local store. A `blocks` link names an issue's blocker, and
the labels name its groups. An issue holds its groups' slots while it is `in-progress`, which lasts until its review
merges or closes. An issue whose run the dispatcher has started holds them from the start, before the run claims it.
When the dispatcher or `agent-desk serial release` picks which waiting issues start, a `queued` issue holds its groups
too, since it is on its way to the slot. The exception is a project in Manual where nobody picked the issue, as
[Manual](#auto-manual-and-hold) describes.
Closing a blocker, or a serial holder leaving `in-progress`, writes a `state-changed` event. On that event the
dispatcher tries the requests it holds again, without a timer, in this order:

1. The merge queue's fixes.
2. The follow-ups on reviews, oldest request first. A follow-up is a run that a comment sent to the agent asked for,
   on an issue or review an agent already worked. Any request for an `in-progress` issue, such as the resume of a run
   that timed out or a follow-up on it, goes in with them.
3. The requests whose issues hold a place in the project's start order, in that order: the fresh starts of queued and
   waiting issues, the follow-ups on issues outside `in-progress`, and the discussions of ideas. A follow-up joins the
   order at the top, so by default it still goes ahead of the queued issues, and a discussion joins at the end. Moving
   either one's card changes when it starts, whenever it was asked for.
4. Any other request, by request time.

So a review you send back to its agent, or a timed-out run's resume, takes the next free agent slot ahead of new
issues. It still has to clear the other gates, its slot limit included. A serial group's slot goes to the group's
first issue in the start order whose run can go, which may not be the issue with the lowest number. Some waiting
issues have no request behind them, such as one `agent-desk start` found blocked, or one whose parked request the
dispatcher couldn't start. The dispatcher gives such an issue a request once its blockers have closed and its serial
slot is free, taking the first of each serial group in the start order. It checks on that same event, when an agent
run ends, and on its 30-second reconcile. The dispatcher leaves an issue that is `on-hold` or in `needs-design` in
that state while it holds the issue's request. Label an issue `on-hold` to park it until you take the label off. No
agent run starts on an issue on hold until it leaves that state, including a run that a comment sent to the agent asks
for.

An agent run ends at its agent's result, the final message `claude -p` reports when the agent's last turn finishes.
A task the agent left running in the background, such as a Bash command waiting on checks, keeps `claude -p` alive
past that point. The run then keeps its slot and its memory claim. So `lib/agent_run.py`, which every agent, fix,
chore, and discussion run goes through, waits up to 30 seconds for `claude -p` to exit. Then it ends `claude -p` and
every process it started, with TERM first and KILL 10 seconds later. It adopts any process whose parent exits during
the run, so that process stays among the ones it ends. It reaps each adopted process once it exits, so a run doesn't
leave a zombie behind for a test that checks a killed process is gone. A run it ends this way has stopped early, with
its task unfinished. Its log names the newest background task still running, such as the Bash command. The run fails
when the result's `is_error` says the agent failed. Otherwise it exits with status 75, which the store records as
`stopped`. An agent run on an issue then posts on the issue, and on its review if there is one, that the agent stopped
early and which command the run stopped. It keeps its worktree and leaves the issue in progress, so Needs You shows it
as stopped, with Take Over and Continue. The next run on the issue takes up the same session, as after a time limit.
Its prompt tells the agent to run that command again in the foreground and to end its turn only once the command
returns. A fix, a chore, an agent sent back to a review, a parent check, or a discussion that stopped early says so the
same way on its review or issue. A chore that stopped early doesn't ask for a queued next run. Runs forbid scheduled
wakeups, cron jobs, and the `Monitor` tool, which would keep the agent waiting past its last turn the same way.

A run's journal and an issue's Agent Log tab give each message and tool call one line, through `lib/agent_log.py`. A
tool call's line names its tool and what it does. For a command, that is its description, when it has one, and its
first line. A command that opens with a heredoc and has no description shows the first line after the heredoc that
runs a program. A call that ran 10 seconds or longer, or failed, logs a second line when its result arrives, with how
long it took. For a failure, the line also shows the first line of the error: the first line of the command's output
that starts `error:` or `fatal:`, or else its last line. A quick call that succeeds doesn't log a second line.

```text
14:02:11 → Bash: Run the GPU tests · cargo test -p gpu --lib
14:16:40 ← Bash 14 min, failed: error: test failed, to rerun pass `-p gpu --lib`
```

A run's journal shows what a quiet run waits on. When `claude -p` writes only heartbeats for 5 minutes, as when the
agent waits on a long foreground command, `lib/agent_run.py` logs a beat line. It logs another every 5 minutes while
the silence lasts. `claude -p` writes a heartbeat, a `tool_progress` event marked `heartbeat`, every 30 seconds while a
tool call runs, and the beat counts heartbeats as silence. Any other event, such as an assistant message, a tool
result, or a background task starting or ending, ends the silence:

```text
Still in Bash for 12 min: timeout 7000 bash -c 'until grep -q … · background: just bank-fill algebra-1 … · busy: claude -p ×3 (85% CPU), python -m quiz.bank_fill (4%)
```

The line names the newest tool call still waiting on its result and how long it has run. It lists each background
task still running. It also names the three commands under the run that used the most CPU since the line before,
grouped by command, or says `busy: nothing`. `python -m <module>` and `uv run …` are named by what they run. A line
that starts `Quiet for` means no tool call is waiting. Each beat also goes to
`~/.local/state/agent-desk/beats/<session id>`, which stays with the session, as a JSON line with `type` `beat`, a UTC
`timestamp`, and its `text`. `AGENT_DESK_BEAT` sets the interval in seconds.

When a process under the run dumps core, the run's journal gets one line,
`A process under the run crashed: gpu-aa4bea58f34 (SIGSEGV)`. `lib/agent_run.py` reads it from the journal entry
systemd-coredump writes for the run's unit, and adds it to the session's beats file as type `crash`. The run's soft
limit on core files is 0, so systemd-coredump doesn't keep a core or put a stack trace in the journal. It writes only
its own one-line notice. A command that needs the core to debug the crash raises the limit first with
`ulimit -c unlimited`.

The board marks a run stalled once the newest tool call it waits on has waited 5 minutes and the processes under the
run used under 1% of one CPU over the last 2 minutes. A test binary deadlocked in a futex wait is an example. The
run's Working card, in the pane and on the web page, leads its note with `stalled 12 min in Bash: cargo test …`,
counting from when the call started. The web page draws that note in the warning tone. The run's journal logs a
`Stalled:` line, and a desktop notification goes out through `notify-send` the first time each call stalls.
`lib/run_stall.py` samples the processes every 12 seconds and applies these rules:

- The CPU that `claude -p`'s own process uses doesn't count. A process's CPU includes the CPU of the children it
  reaped.
- A call to the `Agent` tool waits on a subagent and never stalls.
- A run with an `agent-desk` command among its processes is waiting on the desk and never stalls. Examples are
  `agent-desk gpu` waiting on the GPU lock or holding a slot for a game or a render that leaves the CPU idle, and
  `agent-desk review checks --watch` waiting on a branch check. A run waiting for a slot has no unit yet, so it never
  stalls either.
- While the run is stalled, the watch records the stall in `~/.local/state/agent-desk/stalls/<run id>.json`, and
  `agent-desk board --json` adds it to the running run as `stalled`. The watch removes the file once the call returns,
  the commands use the CPU again, or the run ends.

`agent-desk stop-command <n>`, which runs `lib/dispatch.py stop-command <n>`, ends the one command the agent run on
issue n is waiting on and leaves the run going. Stop Command on a stalled agent's card in Working does the same. The
button asks you to confirm in the pane's header note or in the web page's confirm popover, naming the command and how
long it has run, such as `Stop Bash: cargo test … after 14 min?`. On the web page, `!` presses the button.
`lib/run_stop.py` carries out these steps:

1. The command writes an ask to `~/.local/state/agent-desk/stops/<run id>-<token>.ask`. The run's `agent_run.py`
   checks for one every half second and answers in a `.json` file beside it. If no answer comes within 20 seconds, the
   command gives up and takes the ask back. That happens with a run that started before agent-desk could stop a
   command.
2. The run finds the session Claude Code started for the newest tool call still waiting. That is the session leader
   whose arguments hold the Bash command, or, when no leader's arguments do, the newest session that started since the
   call. A background task an earlier call started runs in an older session, so it keeps running, as does
   `claude -p`. For Codex, the run requires one recent process under the Codex CLI that matches the waiting shell or
   the simple command that replaced it. The CLI and unrelated commands keep running.
3. It appends `agent-desk: the user stopped this command after 14 min, …` to the command's output file, sends TERM
   to the matching shell and its processes, and sends KILL to any left after 5 seconds.
   `AGENT_DESK_TERM_GRACE` sets the wait.
4. The CLI hands the agent the command's output with its failed status, and the agent goes on. The run's journal
   gets a line saying the user stopped the command and naming the processes it ended. The session's beats file gets
   the same line as type `stop`, which the Agent Log tab shows.

The command prints that line and exits 0. It exits 1 with a message and changes nothing when no agent run is working
the issue, the run isn't waiting on a command, or the Codex shell can't be identified. `agent-desk pause` stops the
whole run.

An agent can wait on one command in the foreground for up to 2 hours, such as a long benchmark or a full test suite.
Claude Code moves a command to the background when it reaches its timeout, and caps that timeout at 10 minutes unless
`BASH_MAX_TIMEOUT_MS` raises it. So `lib/common.sh` starts each run's `claude -p` with `BASH_MAX_TIMEOUT_MS` set to
7200000. It also sets `BASH_DEFAULT_TIMEOUT_MS`, the timeout of a command the agent doesn't give one, to 900000, which
is 15 minutes, in place of Claude Code's 2. A test suite then runs to its end in the foreground, instead of in the
background behind a wait loop the agent writes. If you export either variable, your value stays. A value in the `env`
block of Claude Code's settings replaces both yours and agent-desk's.

An agent run also ends at its unit's time limit. The limit is 3 hours, or 5 for an issue labelled `benchmark`, whose
timed runs wait to have the GPU to themselves. A project changes these limits, and those of chores and fixes, with
[`limitMinutes`](#the-config). The project's `slots.benchmark`, by default 2, caps how many agent runs work `benchmark`
issues at once, so their long runs leave the other slots free for short issues. Agents open a draft review at their
first commit. Later commits reach it through the repository the worktrees share, so work survives the limit. When a run
is cut off or stops early, the next run on the issue, from Continue, Agent-ready, or `@agent`, takes up the previous
session when the project still uses the same runner. Claude Code session IDs appear in the notes on the issue and its
review. The Codex run's journal gives the `codex resume` command. A run that continues a worktree an earlier run left
first merges the local `main`, or its base, into it, so the agent goes on from what landed since. When the worktree has
uncommitted changes, git can't read them, or the merge conflicts, the run leaves it unmerged and says so. A project that
keeps its ideas in issues labels them `idea`, which keeps them out of agent runs until you press Move to Open on one.
That button takes the label off and moves the issue to Open, where Agent-ready queues it like any other. Until then you
can talk an idea over with an agent. Send to Agent in its comment box, or a comment that mentions `@agent`, starts a
discussion run. The run reads the idea, your comment, and the code, and answers on the issue with research, options, or
a sharper scope. It doesn't make a branch, commit, or review, and the issue stays in Ideas.

Maintenance chores are skills you install, such as the optional `refactor`, `add-tests`, and `trim-comments` skills,
or a project's own `audit` that [Chores](#chores) describes. They run in separate chore slots while you work. A
systemd user timer starts the most overdue one when your screen is unlocked, a chore slot is free, and the machine has
memory to spare.

The web page shows running chores in Working from the time they start. A chore card names its skill and elapsed time.

A comment that mentions `@agent` on a review of any other `agent/<slug>` branch, such as a chore's
`agent/chore-<name>-<time>` or one an interactive session named, sends an agent back to that branch with the comment,
in the worktree that has it checked out or else in one from the [pool](#the-worktree-pool). It runs through `agent-desk work-pr <pr>`, which reads the branch from the
review in the local store and posts its notes there. The agent reads the review with `agent-desk review view` and
answers with `agent-desk review comment`. A run on a chore's PR uses that chore's model and memory need. A run on any
other PR runs as an agent run. The run stops when someone works in the worktree. The Fix button posts such a comment.

The same timer resolves conflicts with main before you reach them. When a review of an `agent/<slug>` branch
conflicts with main, the timer asks the dispatcher for a fix run. The fix run merges main into the branch and has an
agent resolve the conflicts, as [Conflict fixes](#conflict-fixes) describes.

### The worktree pool

Each project keeps a pool of worktrees beside its main checkout, `../<repo>-agent-<k>`, that its agent, chore, and
fix runs and `agent-desk start` take turns in. A run checks its branch out in a worktree an earlier run built, so the
seeds aren't copied again and the build tool rebuilds only what changed. `lib/pool.sh` holds the pool's code, and its
lock files and marks sit in the main checkout's `.git/agent-desk-pool/`.

- **Size.** The pool holds at most the project's `agent`, `chore`, and `fix` [slots](#the-config) added up, with the
  overrides `agent-desk slots` sets, and at least 1. In [Branch mode](#branch-mode) it holds 1.
  [Branch checks](#branch-checks) keep their own worktrees.
- **Taking a worktree.** A run whose branch a worktree has checked out works there, so a return to a review whose
  worktree no other run took since takes up a cut-off session. It waits while an interactive session holds that
  worktree, as **A branch in use** below describes. Otherwise the run takes the first pooled worktree that is
  free: no run holds its lock, no interactive session holds it, no process works in it, and it has no uncommitted
  changes or commits on no branch. When git can't check for either, the worktree counts as taken. The run's log names
  each worktree it passes over and why. In the worktree it takes, it aborts a merge the last run left, runs
  `worktree.teardown`, and runs `worktree.recover` when the last run was stopped part way. Then it deletes the untracked
  files and the ignored files outside `worktree.seeds`, checks out its branch, cut from its base for a new issue or
  chore, runs `worktree.prune`, and runs `worktree.setup`. A run that works in the pooled worktree that has its branch
  checked out runs `worktree.prune` there too. The prune trims what earlier runs' builds left stale in the seeds, and a
  prune that fails says so in the run's log and the run goes on.
- **Making one.** With no pooled worktree free, the run makes the next one from the seeds while the pool holds fewer
  than its size. A pooled worktree that git doesn't recognize as a worktree anymore, or can't switch to the run's
  branch, is made again the same way. With the pool full, the run makes `../<repo>-<slug>` for itself, as with the pool
  off, except in [Branch mode](#branch-mode).
- **When the run ends.** The run ends the processes its unit left in the worktree, and the worktree stays in the pool
  with the branch checked out, so a review's worktree and build stay until another run takes it. A run that ends
  without a review, and the cleanup after a review merges or closes, take the branch out of the worktree and delete it
  under the usual guards. A run its unit stopped leaves the mark `<k>.running`, which tells the next run to recover.
- **A worktree git can't read.** When `git status` or the check for commits on no branch fails in a worktree, as after
  a power cut damages its index file, agent-desk can't tell whether it holds edits. Runs, the sweep, and the cleanup
  keep the worktree and its branch, and the log prints `git can't read its changes.` with git's error after it. To
  repair a damaged index, delete the file that `git rev-parse --git-path index` names in the worktree, and run
  `git reset -q` there. The edits in the files stay, and only what was staged needs staging again.
- **Interactive sessions.** `agent-desk start <n>` readies a worktree the same way and prints its path. The worktree
  stays the session's while the process `CLAUDE_PID` names, or else the shell that ran the command, lives. The hold
  records that process's PID, start time, and boot, so another process or a thread that gets the same PID later doesn't
  keep the worktree.
- **A branch in use.** Git checks a branch out in one worktree at a time. So an agent or fix run waits in Queued while
  an interactive session holds the pooled worktree that has the run's branch checked out, and its card reads `waiting
  for an interactive session (<process>) that holds <worktree>`. It also waits while the main checkout has the branch
  checked out, as after you switch to a review's branch there to try it, and its card says to switch the main checkout
  to another branch. The dispatcher checks again every 15 seconds, so the run starts once the session ends or the main
  checkout moves to another branch. A run that finds either anyway, such as when a session took the worktree after the
  check, stops and says why in its note. It leaves the worktree, the branch, and the issue's state as they were.
  `agent-desk start` and `agent-desk worktree --pool` stop for the same reasons, except that the process that holds a
  worktree can ready it again.
- **Playing an older review.** `agent-desk worktree --pool <slug>` readies `agent/<slug>` the same way, such as to
  play a review's build after another run took its worktree. It holds the worktree while the shell that ran it lives,
  or the process `AGENT_DESK_HOLDER` names.
- **Turning it off.** `"worktree": {"pool": false}` in `.agent-desk.json` gives each issue and chore its own
  `../<repo>-<slug>`, seeded and set up when made, and removed when its work ends.

### Branch mode

Each project runs in Worktrees mode or Branch mode. In Worktrees mode, the default, runs work side by side in the
pool. In Branch mode, the project has one agent checkout, `../<repo>-agent-1`, and its agent, chore, and fix runs take
turns in it, each checking its own branch out the way a person moves between feature branches. That saves the drive
writes of more worktrees and keeps the work single-threaded. `"worktree": {"mode": "branch"}` in `.agent-desk.json`
sets it, and `agent-desk slots <owner/repo> worktree=branch` or the switch beside the Runners sidebar's steppers
overrides the config on this machine, as [the config](#the-config) describes.

- **One slot.** The [dispatcher](#the-dispatcher) starts an agent, chore, or fix run of the project only while no run
  of those three kinds works in it. A waiting request's card reads `waiting for branch mode: <unit> holds the
  checkout`. The per-kind slots still apply first, so a kind at 0 never runs, and a bulk start of ten chores runs them
  one after another in the one checkout.
- **Checks stay apart.** [Branch checks](#branch-checks) keep their own worktrees and `check` slots, so a check never
  waits for an agent run, and an agent run never waits for a check.
- **Switching.** A switch applies to the runs that start next and doesn't stop a working run. After a switch to
  Branch mode, the [sweep](#the-dispatcher) removes each pooled worktree past the first once no run or session
  holds it, even one whose branch has an open review, and the branch's next run checks it out in the one checkout. A
  worktree whose issue is `in-progress`, `waiting`, or `on-hold` stays, so a paused session takes up where it was.
  Back in Worktrees mode, the pool grows again as runs need it.
- **Waiting for the checkout.** A run never makes a worktree of its own or copies the seeds in Branch mode. Before it
  starts an agent, chore, or fix run whose branch no worktree has checked out, the dispatcher checks the one checkout,
  as `lib/branch_mode.py` describes. The run waits in Queued while an interactive session or a process outside the
  dispatcher's runs holds the checkout or works in it, and while the checkout has uncommitted changes to tracked files
  or commits on no branch. Its card reads `waiting for branch mode: <checkout> has uncommitted changes to <files>`, or
  names the session or process. The run also waits while git can't check the checkout for either. Its card then reads
  `waiting for branch mode: git can't read the changes in <checkout>: <git's error>`, and [The worktree
  pool](#the-worktree-pool) says how to repair a damaged index. The dispatcher checks again every 15 seconds, so the run
  starts once the holder lets go or someone commits or removes the changes. A run that finds the checkout taken anyway,
  such as by a session that took it after the check or by a merge git couldn't abort, stops and says why in its note.
- **Interactive sessions.** `agent-desk start` takes the one checkout as a run does. While a session holds it, runs
  wait, including a run whose branch the checkout has checked out, whose card reads as [The worktree
  pool](#the-worktree-pool) describes under **A branch in use**. While a run holds it, `agent-desk start` stops and says
  so.

## Auto, Manual, and Hold

The page's header switches the desk between three modes, and so do `agent-desk auto`, `manual`, and `hold`. In Auto,
each run starts as soon as a slot frees up.

When the mode keeps a request from starting, the [dispatcher](#the-dispatcher) holds it. The dispatcher checks the mode
before any other gate and leaves the request waiting, so a held request doesn't take a slot or claim anything. It starts
as soon as the mode allows. The run scripts don't have a gate of their own, so a run doesn't wait or end at its start.

Each project can have a mode of its own, such as Auto for one project while another stays in Manual. On a project's tab,
the header's buttons show and change that project's mode, as does `agent-desk auto <owner/repo>`. On All, they set every
project to one mode and drop each project's own mode. While the projects' modes differ, the header doesn't show any
button pressed. The pressed button takes its mode's color, the same color the project tabs use for that mode: green for
Auto, blue for Manual, and amber for Hold. Each project's tab names its mode at all times. The dispatcher, the chore
timer, and the merge queue's conflict fixes each follow their project's mode. Hold on All keeps each project's own mode.
Resume, beside it, or `agent-desk resume` gives the modes back. Its tooltip and the toast after it name the mode the
projects come back in while they share Auto or Manual, and otherwise say they go back to their modes before Hold. Beside
the mode buttons, the header shows [the account control](#the-account-control). It holds the weekly usage limit and the
API budget, two more reasons the desk holds new runs, and it reads and acts the same on every tab.

In Manual, an agent, fix, or chore run starts only after you press Start on its row in Queued, or `s` on the page,
whatever asked for the run. Agent-ready on an Open or Blocked issue, Retry, Continue on a stopped issue, a comment sent
to the agent, the Fix button, a chore's Start Now, and the merge queue's conflict fixes each ask for a run and don't
pick it. The dispatcher holds each request nobody picked, including one made before you switched, before it takes a
slot or claims anything. The request's row stays in Queued with a Start button and the note
`waiting for you to press Start`. A fresh start shows on the issue's row. A run that goes back to its review shows on
the review's row with `going back to its PR; waiting for you to press Start`, and a fix shows there with
`fixing conflicts; waiting for you to press Start`. A chore shows as `chore: <skill>`. On the web page, when a review
in the merge queue has a conflict fix waiting, its card stays in Merging and shows the fix's Start button. Only branch
checks, cleanups, and sweeps go on, since they don't take an agent slot or spend Claude tokens. The chore timer doesn't
start anything.

Start picks what its row shows, and only Start picks. On an issue's row, it picks the issue. The issue's fresh start
needs that pick, including a start that the dispatcher or `agent-desk serial release` makes later for a waiting issue.
It also moves the issue in the start order to just ahead of the first issue before it that has no pick, so the issues
you picked come first in Queued. On any row, it picks each request the row stands for, by its run id. So Start on a
review's row starts the runs going back to that review and no other issue. Two comments sent before Start both start
with one press, the second after the first. A request made after Start, such as a comment you send while the first run
works, waits for Start again. Move to Open on a queued or waiting issue's row in Queued, or `n` on the page, asks you to
confirm, then sends the issue back to Open and drops its pick. Its next Agent-ready waits for Start again. Once its run
has started, the button doesn't move the issue and says so. An issue's pick lasts until its run claims the issue. A
picked issue that waits on a blocker or a serial slot still starts when the gate clears. A run that fails after its
claim waits for Start again on Retry. A request's pick lasts until the request starts. Start drops the picks of
requests that no longer wait. Switching to Auto starts every run waiting for Start.

When you've picked a queued or waiting issue, its row's note says so first, such as
`you pressed Start; waiting for a free agent slot`, `you pressed Start; waiting on #506`, or on Hold
`you pressed Start; starts when you press Resume`. The row shows Unpick in place of Start, or `z` on the page. Unpick
asks you to confirm, then drops the issue's pick and the picks of its agent requests that still wait. The issue and its
request stay in Queued, and the row shows Start and the `waiting for you to press Start` note right away. When the
issue's run has claimed it since the board's last read, `lib/hold.py` refuses. The row goes back, and the next read
shows where the issue went. `agent-desk unpick <n>` does the same from a shell. `agent-desk unpick --all
[<owner/repo>]` drops every pick, or one project's. When a project goes to Auto, through Auto on its tab or on All, or
through a Resume into Auto, the desk drops the project's picks, since Auto starts every run anyway. This way, a Start
you pressed days ago can't start an issue the next time the project is in Manual. Manual and Hold keep the picks, so a
Start on Hold still starts its issue on a Resume into Manual.

In Manual, a serial group's slot goes to an issue you picked. A queued serial issue that waits for Start doesn't hold a
slot. The dispatcher and `agent-desk serial release` start a waiting serial issue only once you pick it, starting each
group's first picked issue in the start order first. That way, an issue nobody picked can't take the slot and then stop
at Start. A waiting serial issue nobody picked has a Start button in Queued. Its note names the issue ahead of it, such
as `waiting on #506, which waits for you to press Start`, or reads `waiting for you to press Start` when its group is
free. When a picked issue has taken the slot, Start on another queued issue leaves it waiting behind that one. Outside
the serial groups, and in Auto, waiting issues start the usual way.

Hold lets the agent, chore, and fix runs already working finish, and doesn't start new ones. A new request waits at the
dispatcher before it takes a slot or claims anything, and starts when you press Resume. The chore timer doesn't start
anything. On Hold, a [branch check](#branch-checks) still starts in the project's `check` slots when a working run is
on that branch, so a run waiting for its check can finish. A check of any other branch waits for Resume. A check
waiting this way doesn't hold back [a rename](#renaming-a-project) or [a removal](#removing-a-project), which wait only
for running checks.
On Hold, queued issues and requests nobody picked show Start too. Start then picks the issue or request but doesn't
start it. An issue's row reads `you pressed Start; starts when you press Resume`, and a request's row reads
`starts when you press Resume`. A Resume into Manual then starts what you picked. Resume returns the desk to Auto or
Manual, whichever it was in, and that mode starts the requests held in the meantime.
`lib/hold.py` keeps the state in `~/.local/state/agent-desk/hold.json`.

Hold before you suspend the machine. A suspend pauses the units. A run's time limit counts monotonic time, which stops
while the machine sleeps, so working runs carry on when it wakes. Claude Code retries a request that the suspend cut
off mid-response.

### The weekly usage limit

The weekly usage limit holds new runs while your Claude plan's 7-day usage is at or over a percentage you set. One
limit covers every project on the machine, whatever each project's mode.

```bash
agent-desk usage-limit        # whether the limit is on, its percentage, and the last reading with its reset time
agent-desk usage-limit 80     # hold new runs at 80% of the week's usage, and turn the limit on
agent-desk usage-limit off    # turn it off, keeping 80% for `on`
```

The web page's [account control](#the-account-control) shows the week's reading and sets the limit too.

While usage reads at or over the limit, the dispatcher holds requests that use Claude before they take a slot or
claim anything. The chore timer stops queuing Claude chores. Running jobs, Codex runs, and branch checks proceed. The
limit is one more reason to hold a request. Auto, Manual, and Hold work the same way with it, and Resume doesn't lift
it. Once a reading falls under the limit, such as after the weekly reset, the dispatcher starts the held requests by
itself, in the order it starts any waiting request.

`lib/usage.py` reads the usage from the same endpoint Claude Code's `/usage` reads, using the sign-in in
`~/.claude/.credentials.json`. The read doesn't spend tokens. It fetches only while the limit is on, at most once every
five minutes and once at the weekly reset. It keeps the reading in `usage.json` in the state folder, so the dispatcher,
the chore timer, and the command share one fetch. `lib/hold.py` keeps the limit in `hold.json` as `usageLimit`, which
`hold.py status` prints. The endpoint is undocumented. A fetch also fails offline or when the sign-in has expired.
After a failed fetch, the desk keeps the last reading, which can hold runs for up to an hour, or until its window
resets. After that, the limit lets runs start, and the command, the dispatcher's log, and `agent-desk doctor` say the
desk can't read usage.

The limit holds runs only while [the account](#the-account) is `subscription`, since the plan's usage says nothing
about what an API key spends. On `api`, the limit stays idle until the account is `subscription` again. It doesn't
fetch anything or hold any runs, and the command and the doctor say so.

### The account

The account decides what the Claude processes the desk starts bill. It is either `subscription`, the Claude plan Claude
Code is signed in to, or `api`, an Anthropic API key the desk keeps. It covers Claude issue runs, fixes, chores,
discussions, parent-check runs, and the web page's Chat, in every project on the machine. It starts as `subscription`.
It doesn't affect Claude Code sessions you start yourself, or the `claude --resume` command Take Over prints.

```bash
agent-desk account                # both accounts' usage, the one in use, and whether a key is set
agent-desk account key            # save the key, from a prompt that doesn't echo or from standard input
agent-desk account api            # bill the key; refused while no key is set
agent-desk account subscription   # bill the plan again
agent-desk account key --clear    # remove the key; on api, this moves the account back to subscription
```

`lib/hold.py` keeps the setting in `hold.json` as `account`. The key lives in
`~/.config/agent-desk/anthropic-api-key`, or under `XDG_CONFIG_HOME` when that is set, with mode 0600. It stays outside
the repository, the store, the backup, and `hold.json`. The command takes the key only from the prompt or standard
input, so it stays out of shell history and process lists.

When the dispatcher starts a run's unit, it reads the setting and records it in the run's `account` column, which
`lib/dispatch.py runs` prints. It passes the setting to the run as `AGENT_DESK_ACCOUNT`. A run keeps that account until
it ends. A switch changes only the runs and Chat turns that start after it. Runs from before the column read as
`subscription`. On `api`, two places add `--settings` with an `apiKeyHelper` that prints the key's file:
`desk_claude_run` in `lib/common.sh`, which starts each run's `claude -p`, and the Chat. Claude Code runs the helper to
read the key. The key doesn't appear in any argument, environment variable, unit property, or log, and the agent's
commands don't inherit it. Both places drop `ANTHROPIC_API_KEY` on either account, since Claude Code bills that
variable ahead of a helper and of the plan. The helper reads the file whenever Claude Code asks for the key, so
clearing the key also cuts off runs already working on `api`. A run that starts on `api` with no key fails before it
starts `claude`, and says why in its log.

`agent-desk doctor` reports the account. On `api`, it fails when the key's file is missing, empty, or readable by
anyone but its owner. A session started on one account resumes on the other, since Claude Code keeps sessions on this
machine.

`agent-desk account` prints both accounts, with `*` before the one in use. For the subscription, it shows the week from
the last reading [the weekly usage limit](#the-weekly-usage-limit) saved, such as `Week 41%, resets Wed 04:00`. For the
API key, it shows the month, such as `API $63.20 of $200.00 this month`, or the spend alone while the budget is off.

#### The account control

The header shows billing for the selected project's issue runner. On All, the header groups readings by runner. Claude
and Codex subscriptions show the percentage left in each available window, labeled Weekly or 5-hour. Codex uses the
CLI's signed-in account and labels any other windows by duration. Each reading expires at its own reset. Claude API
billing shows monthly spend and any active budget. Codex API-key and Local runs show their billing state. When the
weekly limit or the API budget holds runs, the Claude weekly quota or API spend turns the Hold button's amber.

The popover holds these items, each under its own heading:

- **Agent runner.** A project tab sets the runner for that project's headless issue runs. The Runner dropdown on All
  sets it for every project the page serves and shows **Mixed settings** when their saved choices differ. Choose
  **Use project default** to clear the overrides on the selected tab and follow each project's `issueRunner` setting
  again. Changes apply when queued runs start. Running jobs keep their runner.
- **Claude model.** While a shown project's runner is Claude Code, a dropdown beside the runner picks Fable, Opus,
  Sonnet, or Haiku for the project's Claude runs: agents, chores, conflict fixes, discussions, and parent checks. The
  runs pass the chosen model's alias to `claude --model`, in place of the models [`models`](#the-config) picks, and the
  chore list's model column shows it. On All it sets every project the page serves and shows **Mixed settings** when
  their saved choices differ. **Use project default** clears the override, so each run kind takes its own model again.
  The option names the model `models` gives the project's agents with no override, such as **Use project default
  (Opus)**, or reads **Claude Code setting** when `models` doesn't give one. On All it names the model only when every
  shown Claude Code project's agents default to the same one. A project on Codex or Local keeps its saved model, which
  those runs ignore. Changes apply when queued runs start, and running jobs keep their model.
- **Runner billing.** The selected runners' billing states, with quota windows and reset times when available.
- **Claude billing.** Subscription and API buttons, with the one in use pressed. Choosing the other asks you to
  confirm. Then the server switches the account by running `lib/account.py`, as the command does. While no key is set,
  API stays disabled, with a line saying to set a key first.
- **The key's row.** `No key set` or `Key ending in 4f2a`, with a Set Key button and, once a key is set, a Clear Key
  button that asks you to confirm. Set Key opens a password field outside any form, with autofill off and the common
  password managers' ignore attributes set. Save, or Enter, sends the key once in a POST and empties the field. The
  page doesn't keep any of it.
- **Claude subscription limit.** The weekly limit's switch and percentage, and the last reading for a selected
  subscription runner. The percentage field is disabled while the limit is off, and shows 80% until you set one.
- **Claude API budget.** The budget's switch and dollars, and the month's spend as of the server's last reading, such
  as `Last read $63.20 at Sun 14:02`. The dollars field is disabled while the budget is off, and shows $200 until you
  set one.

Each switch and field saves at once, as the command does. The popover refuses a percentage that isn't a whole number
from 0 to 100, and a budget that isn't a positive number of dollars with at most two decimals, before it saves.
Escape closes it and drops what you typed. A click outside saves a valid percentage or budget you typed and drops what
you typed in the key field.

The server passes the key to `lib/account.py key` on standard input. It takes the key only from a loopback address,
and refuses any other address with `the server takes an API key only from this machine` before it reads the request's
body. It doesn't log request bodies. Its replies and the page's state carry the account, the month's spend, the
budget, whether the budget holds runs, and the key as `{"set", "ending"}`. The server reads them through
`lib/account.py json`, which it runs at start, every 10 seconds while a page is open, whenever `hold.json` changes, and
after each change from the popover.
While the page is open and a project uses Claude with subscription billing, the server refreshes the quota windows
through the usage cache it shares with the dispatcher. For projects using Codex, the server reads the CLI account and
quota windows about once a minute, or after either window resets. The server holds the Codex readings in memory.

#### The API budget

The API budget holds new runs while the month's spend on the key is at or over an amount in dollars you set. One
budget covers every project on the machine, and it holds runs only while the account is `api`.

```bash
agent-desk account budget         # whether the budget is on, its amount, and the month's spend
agent-desk account budget 200     # hold new runs at $200 a month, and turn the budget on
agent-desk account budget off     # turn it off, keeping $200 for `on`
```

The month's spend sums what Claude Code reported each run and Chat turn cost, from the start of the calendar month in
local time. A run counts toward it by its row's `cost` when the run's `account` is `api` and it started this month. For
a resumed session, Claude Code reports the session's total so far. So each run's row records its session and the total
from its last `result` event, and `lib/run_log.py` records as the run's `cost` how much that total grew since the
session's last report. A run that takes up the session of a run that stopped early counts only its own spend. A run
that takes up a session cut off at its time limit counts the cut-off run's spend too. The Chat records each turn's
report in `chat-spend.jsonl` in the state folder and counts each turn the same way. `lib/budget.py` reads both and
doesn't call Anthropic, so the total leaves out what Claude Code didn't report and what the desk didn't run:

- a run cut off at its time limit that no later run takes up, and a Chat turn stopped before its reply ended, which
  don't report a cost;
- anything else that spends the key, such as your own sessions or another machine.

While the spend is at or over the budget, the dispatcher holds requests that use Claude, and the chore timer stops
queuing Claude chores. A held request's card in
Queued says why, such as `waits for the API budget: $201.40 of $200.00 this month`. Runs already working go on, and
branch checks start as usual. The Chat refuses a new turn and says why. The hold lifts on its own when the month turns,
the budget rises or turns off, or the account moves to `subscription`. `lib/hold.py` keeps the budget in `hold.json` as
`apiBudget`. `agent-desk board --json` carries the account, the month's spend, and the budget as `account`.
`agent-desk doctor` warns while the account is `api` with no budget on.

## Merge queue

A review's check tests its head merged with main as main stood when the check started. Two reviews that each pass
alone can still break main together. agent-desk keeps its own queue, which merges, tests, and lands reviews in local
git without calling GitHub. The Merge button in the pane or on the web page adds the review to the queue, as
`agent-desk merges add <n>` does from your terminal. `merges add` refuses inside an agent run, where `AGENT_DESK_RUN`
is set, so an agent can't queue its own review to merge. [SECURITY.md](../SECURITY.md) explains the stamp. The merge
timer runs `agent-desk merges tick` every minute while the queue holds reviews or a batch is under test, and the chore
timer runs it every 5 minutes. Refreshing the pane or the page doesn't run a tick. It shows the queue as the last tick
saved it. The tick reads each review's branch, draft flag, and checks from the [local store](#the-local-store), and each
branch's head from git in the main checkout. The checks are the [branch checks](#branch-checks) the dispatcher runs.
When a head has no check, the queue queues one itself.

A tick first tries a batch. When the oldest queued reviews, up to four, each passed their own checks and merge
cleanly, the tick merges them in queue order onto a `merge-queue/` branch cut from main. It merges with
`git merge-tree`, which doesn't write a worktree, and queues a check of the branch's head:

- Once that check passes, the tick fast-forwards main to the branch in one step, so the reviews land exactly as
  tested. The store records each one merged with its own merge commit.
- A failed check halves the next batch, down to one review at a time, so the review that broke main ends up tested
  alone and leaves the queue as described below. Once a review merges or leaves, batches grow again.
- The tick ends a batch's check and starts the batch again when main moved, when reviews in the batch left the queue,
  when one of them closed or is gone from the store, or when one of its branches took a commit after the batch merged
  it. That way a review you close during the test doesn't merge, and a commit the batch didn't test can't be cleaned up
  as merged. When every review left the queue, the tick ends the batch's check and starts nothing, even while
  [a sync holds the queue](#the-syncs-hold). The tick deletes a batch's branch when the batch ends.

Otherwise the tick works the oldest queued review alone:

- When the review's head lacks main's newest commit, the tick merges main into the branch. It merges inside the
  branch's worktree when the branch has one, and with `git merge-tree` when it doesn't. It queues a check of the new
  head and waits for it. When the worktree can't take the merge, as with uncommitted changes or an untracked file
  where main adds one, the review waits with a note that names the cause. The tick goes on to the reviews behind it,
  and tries the review again on the next tick. When the merge conflicts in the worktree while `git merge-tree` finds
  no conflict, the review waits the same way, with a note naming the conflicting files, such as "main conflicts in
  notes.md".
- Once a check of a head that holds main passes, the tick fast-forwards main to a merge commit of the review, named
  `Merge review #<n> from <branch>`. The merge commit's files match the tested head. The store records the review
  merged with that commit, and the tick goes on to the next review, which then needs main merged in too.
- A project without a `test` command has no checks, so its reviews merge once they hold main, one at a time.
- When a head's check fails, retry included, the review leaves the queue, unless main broke it as the item after next
  describes.
- When a head's check [runs out of time](#branch-checks), retry included, and no test failed in either attempt, the
  review doesn't wait for an auto-fix, since an agent has nothing to fix. It leaves the queue with a reason such as
  `checks ran out of time twice, and no test failed (check 4554)`, so the reviews behind it move up. While the second
  attempt waits or runs, the review's note reads `ran out of time once; checks running`. Merge queues the review again,
  and the queue then asks for a fresh check of a head whose checks ran out of time before.
- When a head's [re-check](#branch-checks) after main moved fails, retry included, the review holds the queue while an
  auto-fix adapts it to main, as a review whose checks main broke does below. The queue doesn't merge main into it
  meanwhile.
- When the tick merges main into a review, it notes whether the review's checks had passed. A review whose re-check
  waits or runs counts as passed, since only a head that passed gets one. A review whose first check waits or runs
  doesn't. When a review from an `agent/<slug>` branch passed its checks then and fails them on the merge, it holds the
  queue while an auto-fix adapts it to what main changed, as [Conflict fixes](#conflict-fixes) describes. The review's
  check runs again on the head the fix makes, and the tick merges that head once the check passes. The review leaves the
  queue with a note that the auto-fix couldn't make its checks pass when a fix fails, when `fixes.maxTries` fixes tried
  the head, after an hour without a fix, or when the fix's head fails too. A review whose checks had failed before main
  merged in leaves with `checks failed`, and so does a review from another branch or any review in a project with
  `fixes.auto` off.
- A review from an `agent/<slug>` branch that conflicts with main holds the queue while an auto-fix resolves its
  conflicts, described under [Conflict fixes](#conflict-fixes), so main stays where the fix merged it. The review
  leaves the queue once a fix tries this head against main's current commit and fails, once `fixes.maxTries` fixes
  tried this head, or after an hour without a fix. A review from another branch, or any review in a project with
  `fixes.auto` off, leaves at once. The tick notes whether the conflicting head's checks had passed. The fix merges
  main the way the tick's own merge would. So when the fix's head fails a check that passed before the conflict, main
  broke it, and the review holds the queue for a fix of what main broke, as the item above describes.
- When a review leaves for failed checks, its note names what failed in the newest failed check of its head. It gives
  the first failing tests, as `lib/failures.py` reads them from the check's log, and the check's number, such as
  `checks failed: gameplay::reload a_session_reads_changed_data_again… and 1 more (check 2025)`. When the log doesn't
  name a test, the note gives the log's first line that says what failed.
- When a review leaves the queue, as above or because it becomes a draft, closes, or loses its branch, the tick adds a
  note that says why. Needs You shows the reason for a day, or until the review's branch moves. Pressing Merge queues
  it again.

The tick holds the main checkout's lock, `.git/agent-desk-main.lock`, for each fast-forward. A release takes the same
lock. When a worktree has the base branch checked out, as the main checkout has `main`, the tick moves it with
`git merge --ff-only`, which leaves your uncommitted changes to other files in place. When the checkout holds
uncommitted changes to a tracked file the merge changes, or an untracked file where the merge adds one, the queue stops
until you commit, stash, or undo them. The review stays first, and the board shows a warning. Needs You starts with a
row in the warning tone, which the web page shows among its header's notices, such as `demo: merge queue stopped: the
main checkout has uncommitted changes to README.md, which #275 changes. Commit, stash, or undo them.` The review's
card in Merging reads `Stopped` beside its timer, with a note in the warning tone that starts with the files, such as
`README.md uncommitted in the main checkout`.
The project's tab counts the warning row with its Needs You cards. The warning lasts until a tick finds the queue can
move.

Before it decides anything for a review, the tick checks whether the review's base already holds its head. That
happens when a tick moved `main` and stopped before it saved the queue, or when the store couldn't record the merge.
In that case the tick records the review merged with the commit already there, so a review can't merge twice.

Once `main` moves in agent-desk's own main checkout, the tick writes current bytecode for each `lib/` module to
`lib/__pycache__` with `python3 -m compileall`. It does this because every script starts Python as `python3 -B`, which
reads bytecode but doesn't write it. A failed compile logs one line and the tick goes on. When `main` moves in
agent-desk's own main checkout, the tick also restarts each of agent-desk's services whose code changed, if that
service is running. It restarts the dispatcher when the merge changed `lib/dispatch.py` or a `lib/` module it imports,
directly or through other `lib/` modules. It restarts the web page's service when the merge changed anything under
`web/` or `inbox/hooks/`. In any project, once `main` moves in the main checkout, the tick then starts the sync in a
transient unit of its own, `agent-desk-sync-<owner>__<repo>.service`, unless a program in `sync.skipWhile` runs there,
and goes on without waiting for it. The unit runs the config's `sync.run` in the main checkout, and then its
`worktree.prune`, and its output goes to that unit's journal. Other projects' queues and pushes tick on meanwhile.
While the sync runs, and after one that failed, the queue and the project's checks wait, as
[The sync's hold](#the-syncs-hold) describes.

The web page lists the queue in Merging, above Needs You, and the pane lists it under Needs You. When the
[dispatcher](#the-dispatcher) holds a review's auto-fix run or branch check, the review's note names the gate that
holds it, in place of `auto-fix resolving` or `checks starting`, such as `conflicts with main; auto-fix waiting for a
free fix slot`. In Manual, an auto-fix nobody picked reads `auto-fix waiting for you to press Start`, and on Hold a
held check reads `check waiting for you to press Resume`.

Each review in Merging shows its place in the order its project's queue merges, with a timer. `Merging 4m` counts from
when the queue began to work on the review, alone or in a batch, and `Waiting 12m` from when you pressed Merge. A review
whose worktree can't take main comes after those that go past it. Under its title, a review shows what it waits on and
how its checks go, such as `290/412 tests (18m)`, or `checks running (18m)` when their log gives no count. A failed check gets a second
try, which the note names. The bar beside it shows the share of the tests run, or of the project's usual check time, the
median of its 20 newest passed checks. Checks past that time take the warning tone. A check without a slot reads
`waiting for a check slot`, with its place when other checks wait too, as `waiting for a check slot, 2nd in line`.

While the queue holds reviews, `agent-desk merges` starts with lines for the project's checks:

- When `main` last moved, and by what: a batch or a review the queue merged, or a direct commit with its subject.
- A line for each of the project's check slots, with what its check tests, whether it's the review's
  `own check` or a `merge check` the queue asked for, and how long it has run, such as `check slot 1:
  #1449 own check, running 21 min, past its usual 12 min, 2294/3442 tests`. A slot with no check reads `free`.
- A line for each check that waits for a slot, in the order the dispatcher starts them, with when it was asked for.

So a batch of queued reviews takes one run of its checks, and every review lands on a main its checks saw. The queue
lives in `~/.local/state/agent-desk/merges/<owner>__<repo>.json`. `agent-desk merges` lists it, and
`agent-desk merges remove <n>` takes a review out.

Reviews merge in the order you pressed Merge until you change it. Drag a review in Merging on the web page, use its Move
Up, Move Down, Move to Top, and Move to Bottom there or in the pane, or run `agent-desk merges move <n> --before <m>` or
`--after <m>`, which also refuses inside an agent run. A review moved ahead of the one the queue works on goes first from
the next tick, and the other waits its turn again: a batch starts over, and a review tested alone takes main in and runs
its checks again if main moved. A review set aside on its own worktree merges after the rest, so it has no moves.

The queue changes the order itself in two cases, so a review whose own checks run is at the top. In both, the queue
leaves that review's branch alone until its checks end, and a review you put first yourself stays first.

- **The first review needs a check, and the project has no free `check` slot.** A queued review whose own checks run goes
  ahead of it. If they pass, it goes on as the first. If they fail, it goes right behind the next review.
- **A run fixes the first review's conflicts, or what main broke in it, or waits to.** A queued review whose own checks
  run goes ahead of it, and the fix carries on. The review under the fix keeps its note, such as `conflicts with main;
  auto-fix resolving`. Once the checks end, passed or failed, the review that went ahead goes back behind it, so main
  stays where the fix merged it.

Each review lands on its own base, which is `main` for most. For a
review that targets another branch, as an issue labelled `base:<branch>` asks, the queue compares it with that
branch, merges that branch into it, and lands it there.

### The sync's hold

A sync can rebuild what every check and run reads, such as a terrain atlas that takes half an hour. So while it runs,
and after it fails, the queue lands nothing and the dispatcher starts no [branch check](#branch-checks) of the project,
and no agent, chore, or fix run of a project with `worktree.seeds`:

- In a project with a `sync.run` or `worktree.prune`, the tick takes the sync's lock,
  `.git/agent-desk-sync.lock` in the main checkout, just before it moves `main`. It ends after that first landing.
  Before it lets go of the lock, it starts the sync's unit and records in `.git/agent-desk-sync.json` that the sync
  starts. The unit takes the lock as soon as the tick lets go and keeps it until the sync ends. Until then, for up to
  two minutes, that record holds the queue, the checks, and the runs as a running sync does. A tick that finds the lock
  held, or the sync starting, changes nothing, except that it ends a batch whose reviews all left the queue.
  `agent-desk merges` starts with a line such as `` `just world atlas-refresh` runs in the main checkout since 10:03,
  so the merge queue and the checks wait for it ``, and the first review's note reads `waiting for main checkout sync`.
- When `sync.run` exits non-zero, its unit stops it part way or never takes the lock, or systemd can't start the
  unit, `.git/agent-desk-sync.json` records the command, when it started, and its exit code or why it didn't start.
  The hold stays until a later sync passes or you end it. Needs You starts with a row in the warning tone, which names
  the command and where its output went, such as `journalctl --user -u agent-desk-sync-owner__repo.service --since
  '2026-12-12 10:03:00'`. The first review's note reads `held: the sync failed`.
- `agent-desk merges sync` runs `sync.run` and `worktree.prune` again in the main checkout, in the foreground of the
  terminal that runs it, even while a program in `sync.skipWhile` runs there, and ends the hold when the sync passes. `agent-desk merges resume` ends the hold without
  a sync, once you've put the main checkout right by hand.

A queued check's line, and a held run's Queued card, say it waits for `main checkout sync`, or for
`the failed main checkout sync`. A run holds in every project with `worktree.seeds`, even when the
[pool](#the-worktree-pool) would hand it a worktree that copies nothing, since the dispatcher can't tell before the run
starts whether the pool reuses a worktree or makes one from the seeds. A run in a project without seeds doesn't wait,
and neither does a discussion of an idea, which reads `main` in a worktree without seeds. Such a worktree takes its
files from the `main` branch in git, which the sync doesn't change. `agent-desk start` doesn't wait either. A check or
run that already runs when the sync starts goes on. It copied its seeds from the main checkout when it started, and
agent-desk reads nothing else there for it but `.agent-desk.json`. A project whose own test
command reads files in the main checkout can see the sync's half-built files in such a check. A sync that `sync.skipWhile` skips holds nothing, so
checks can run on seeds older than `main` until the next sync. A failed `worktree.prune` holds nothing either.

### Pushing main

Only the desk writes `main` on `origin`, so `main` moves on this machine first and `origin` follows. agent-desk
doesn't push a project whose `host` is `none`. After each merges tick, and every minute from the merge timer,
`agent-desk pushes tick` looks for commits on `main` that `origin`'s `main` lacked when last fetched. When it finds
some, it fetches `origin`'s `main` and pushes `main` if it is still ahead, with a `git push` that doesn't force. Git
runs without a password or ssh passphrase prompt and with a time limit on each fetch and push, so the timer can't
hang. A push's limit is two minutes, plus a second for each 500 KB of Git LFS objects its commits point to that
`origin`'s refs lack, so the pre-push hook has time to upload them. A push that runs out of time records that it took
longer than its limit. When a fetch or push fails for a network or server reason, as while GitHub is down, the tick
waits 30 seconds before the next try. The wait doubles after each failure, up to 30 minutes, so an outage delays the
push and nothing else. When `origin`'s `main` holds commits `main` lacks, or a hook there refuses the push, the tick stops, and Merging
shows the notice until `main` moves. Merge `origin`'s commits into `main` by hand, and the next tick pushes. The queue
doesn't pull or rebase. A push that brings a change of `VERSION` to `origin` from agent-desk's own main checkout
publishes the release, as [Releasing](#releasing) describes.

After `main`, the tick pushes each `agent/*` branch whose head differs from `origin`'s copy, in one push that doesn't
force. It skips a branch whose head the local `main` holds, as a run's branch does until its agent commits, so only
branches that hold work reach `origin`. A branch whose push fails stays in the notice and doesn't block anything. A
chore or issue run that ends without a review, after it removes the local branch, deletes the branch's copy on
`origin` when `origin`'s `main` holds that copy's head. The run leaves the copy on `origin` when it holds commits
`main` lacks, when the branch has a review in any state, whose comments may point at the copy, or while `origin` is
out of reach. While `main`'s push fails or waits for a retry, the tick holds the branches back too.
`agent-desk merges --json` and `agent-desk pushes --json` print `ahead`, `push`, and `agentBranches`. `ahead` counts
the commits `main` holds that `origin`'s `main` lacks. `push` gives the push queue's state, with when `main` last went
to `origin`. `agentBranches` counts the agent branches that match `origin`'s copy and the ones waiting, with when a
push last sent one and git's reason for the ones that failed. When Git LFS's pre-push hook stops a push, the reason
is Git LFS's line, such as `Git LFS upload failed:` with the first missing object. Merging in the pane and on the page
shows `main is N commits ahead of origin` while N is above zero, with what holds the push back. The web page's GitHub
sidebar and the pane's GitHub group show the same state at all times. The state lives in
`~/.local/state/agent-desk/pushes/<owner>__<repo>.json`.

## Conflict fixes

On each chore timer tick, every 5 minutes, `agent-desk fixes tick` checks each project for ready reviews from
`agent/<slug>` branches, whether an issue's, a chore's, or an interactive session's. It looks for reviews that conflict
with their base as the dispatcher last tried them, reviews whose head the [merge queue](#merge-queue) notes as one whose
checks main broke, reviews whose [re-check](#branch-checks) after their base moved failed, and reviews outside the queue
whose own check of their head failed. It reads the reviews and the runs from the [local store](#the-local-store) and
each branch's head from git in the main checkout. Each merge moves main and can bring back the conflicts of a review
fixed before it. So the tick asks for a fix, with `agent-desk request fix <n>`, only for the merge queue's oldest
review, which holds the queue until its fix lands. That way each review gets fixed once, against the main it merges
onto. The queue goes past a review set aside because its worktree can't take main, so while the oldest review is set
aside, the fix goes to the oldest review that isn't. A review whose re-check failed gets its fix without waiting for
you to press Merge or for its turn in the queue, so the fix starts before you press Merge. So does a review whose own
check failed, as when its work run marked it ready without waiting for the check. Only a check that failed or timed out
in its tests counts, after its retry, and not one that couldn't merge the base or whose unit was lost. A check that
[ran out of time](#branch-checks) with no failed test in either attempt doesn't count either, in the queue or outside
it. A conflicting review outside the queue waits until you press Merge, and one behind others in the queue waits for
its turn. The Fix button in Needs You resolves a review's conflicts sooner, as when you want to review the resolution.
Like the chores, fixes start only while the desk runs new work and your screen is unlocked. With the config's
`presence` set to `"always"`, they start whenever the desk runs new work.
`lib/fixes.py` also holds the oldest review's fix back while:

- a run works the review or its issue, or waits to, as the store's `runs` table lists them;
- a process works in the review's worktree, such as a session you resumed there;
- an interactive session holds the review's worktree, as one that ran `agent-desk start` does while it lives, or the
  main checkout has the review's branch checked out;
- a fix already tried this head against the current commit of the review's base, main or the branch a
  `base:<branch>` label set, or `fixes.maxTries` fixes tried this head.

`~/.local/state/agent-desk/fixes/<owner>__<repo>.tsv` notes each start by the review's head and its base's commit. A fix
that works moves the head, which starts the count over. The file marks a fix of a review's own failed check as `checks`.
That fix tries each head once, and `fixes.maxTries` heads in all for one review, so fixes that commit but don't make the
check pass stop there. Once the tries run out, the review stays in Needs You with its Fix button. `agent-desk fixes
status` lists each review due a fix and what its fix waits on. The review's row in Needs You shows the same, such as
`auto-fix on Merge`. `--json` prints the list for the board.

The dispatcher starts the `fix <n>` run as `agent-desk fix <n>`. The run shares its review's target with `@agent`
requests. For an issue's review, it takes the issue's lock and stops when another run holds it, so it can't work on a
branch while that branch's agent does. It also stops when the review's worktree can't take it: an interactive session
holds it, it's the main checkout, a process works there, a merge is in progress, a tracked file has uncommitted changes,
or git can't read the changes. It posts the reason on the review, since Needs You counts the stopped fix as tried.
Untracked files, such as screenshots a work run left, don't stop it, and the agent stages only the files it changed. A
run cancelled or stopped at its time limit mid-merge aborts the merge, so the next fix finds the worktree as this one
did. It reads the review's branch, base, and state from the [local store](#the-local-store) and posts its notes there. A
trial merge of the local `<base>` into the local `<branch>` with `git merge-tree`, which doesn't write a worktree, tells
whether the two conflict. For a conflict, the run checks the branch out in the review's worktree, making it again when
it's gone, and merges the local `<base>`. The run reads and moves only local branches and doesn't fetch, so it works
while `origin` is out of reach. [The push queue](#pushing-main) publishes the branch later. When the merge has nothing
left to resolve, as when the base moved since the trial, the run commits it at once. Otherwise an agent resolves the
conflicts, runs the tests that cover any code it changed, and commits the merge, which reaches the review without a
push. It doesn't run tests when the resolution touches only docs, and it leaves the full suite to the branch check of
its commit. When `worktree.setup` fails on the review's branch, the agent still starts and gets the setup's output, as
[the config](#the-config) describes under `worktree.seeds`, so a branch that stopped building can be fixed without a
human edit. The agent reads the review with `agent-desk review view` and comments on it with `agent-desk review
comment`. It never rebases or force-pushes. When a conflict needs a decision neither side settles, it aborts the merge
and says why on the review. The run counts as a success only when the branch holds the base.

A review that merges cleanly gets a fix only when local checks fail on its head. `lib/failures.py excerpt <n>` reads the
review from the local store, finds its head as `agent-desk review checks` does, and takes the newest check of each name
on that head from the store. When a check's second attempt [ran out of time](#branch-checks) and its first one failed,
it takes the first attempt, whose log names the failed test.
The run gives the agent the name, log path, and error lines of each check that failed,
timed out, or was lost, quoted from its log as `lib/failures.py log` picks them. It also tells the agent that the checks
passed until main merged in. When the merge queue notes that they fail since an earlier fix resolved the review's
conflicts with main, the run says instead that the conflict is resolved and the tests fail. Outside the queue,
`lib/failures.py cause <n>` tells a failed re-check from the head's own failed check. For the latter, the run tells
the agent that the review's own change fails its checks, and asks it to fix the change and keep the review's goal. A
line counts as saying what failed when it names a failed test, such as node's `✖ name (1.2ms)`, or when a word such as
`error`, `FAIL`, or `Traceback` appears in it outside a path or file name, such as `Audio/error.wav`, outside a
command's flag, such as `--error-on-warnings`, and before any warning. A log line that is a JSON object with a `level`
below error, such as `INFO` or `WARNING`, doesn't count, whatever words its other fields hold. The excerpt keeps the
four lines after each line that counts, where a failed test prints its expected and actual values. It holds up to 60
lines, and the lines that name failed tests stay in when it's cut. It leaves out a line that reports zero errors or
failures, and one that names a test that passed, was skipped, or still runs, such as cargo-nextest's `PASS` and `SLOW`
lines, whatever words the test's name holds. It also leaves out cargo's progress lines, such as
`Checking quick-error v2.0.1`, and git's `HEAD is now at` line. When no line says what failed, the excerpt uses the line
before ``error: recipe `ci` failed``. A log without that line gives its last lines. The agent reads the commits on main
that changed the code the errors name, adapts the review's change to them, runs the project's tests, and commits, which
moves the branch and runs the checks again. When it can't make them pass, it doesn't commit. It says why on the review,
and its changes stay in the worktree. That run counts as a success only when the agent committed. The inbox shows a fix
the way it shows an agent sent back to its review, in Queued while it waits and in Runners while it works.

## Chores

A chore is a skill or command listed in the project's `chores.every`. `agent-desk run-chore <name>` invokes
`/<name>` with Claude Code. With Codex, the prompt points to the installed skill or command file when the desk
finds one. Otherwise Codex looks for the skill among its available skills. agent-desk doesn't ship any chore skills.

The examples use the `refactor`, `add-tests`, and `trim-comments` skills. They're optional chores kept in
[erjand/agents](https://github.com/erjand/agents), and they're forks of Jordan Byron's `singleshot-*` skills, which are
published under the MIT license in the `productivity/` folder of
[jordanbyron/agent-skills](https://github.com/jordanbyron/agent-skills):

- `refactor`, from `singleshot-refactor-one`, finds one behavior-preserving refactor, makes it, and opens a PR.
- `add-tests`, from `singleshot-untested-one`, finds the source file that most needs tests, writes them, and opens a PR.
- `trim-comments`, from `singleshot-comment-one`, trims or rewrites the comments in one file and opens a PR.

The refactor and test skills began as Mike Whittemore's. Install the ones you want by cloning either repository and
linking each skill's folder into `~/.claude/skills/`, as its README shows. agent-desk links to them instead of shipping
them in its plugin. Each skill writes the lessons it learns from a rejected PR into its own folder, and Claude Code
keeps a plugin's skills in a cache that it replaces on update. agent-desk names a chore by its skill's name as written.
That name appears in the chore's branches, `agent/chore-<skill>-<time>`, and in its rows, logs, memory history, and
model settings. agent-desk holds a chore back while its last PR is open. Some chores file issues instead: `audit` under
the label `audit`, `audit-security` under `security`, `audit-ux` under `ux`, and any other chore that `chores.issueLabels` names. agent-desk
holds such a chore back while `chores.maxAuditIssues` issues with its label are open, and `agent-desk chores status`
shows that count as the reason it's waiting.

`agent-desk chores rename <old> <new>` carries a chore over to a skill's new name, such as `singleshot-refactor-one` to
`refactor`, without losing its schedule. It refuses when `<new>` already has runs or a config entry in the project, or
when `<old>` has neither, and says which. Otherwise it renames `<old>` in `.agent-desk.json`'s `chores.every`,
`chores.paused`, and `models.chores`. It makes that change through the review on `agent/chore-schedule` that the web
page's schedule controls use, and prints the review's number. It doesn't change any file in the main checkout. Then it
gives the project's runs of `<old>` in the store the new name in one transaction, with a `chore-renamed` event. It also
moves the chore's ledger. `agent-desk chores status`, the pane, and the web page show the old runs under the new name,
and the schedule counts from the newest of them. Until the review merges, the main checkout's config still lists
`<old>`. In that time, `lib/dispatch.py chore-runs` uses the event to report `<new>`'s newest run for `<old>` too, so
the timer doesn't start `<old>` as a chore that never ran. `-R <owner/repo>` names the project. `--all` renames the
chore in the registered projects whose config names `<old>`, and prints a line for each project it skips. The renamed
chore's earlier reviews keep their old branch names. As a result, the chore's brief and its hold on an open PR start
again from the new name's branches, and its memory history starts again from its first runs under the new name.

agent-desk doesn't ship an `audit` skill either. For an audit, a project needs its own skill named `audit` that files
what it finds as issues labelled `audit`. The timer holds it back while `chores.maxAuditIssues` of them are open. The
shared `audit-security` and `audit-ux` skills from the same repository file issues labelled `security` and `ux`, and
the timer holds each back the same way, counting its own label's issues.
agent-desk's own audit runs the shared `audit` skill from [erjand/agents](https://github.com/erjand/agents), installed
in `~/.claude/skills/audit`. Its profile and lessons are in `.agent-skills/audit/`. The profile names the source the
audit reads, its critical paths, how it verifies a finding without touching the live desk, and the docs and skill
specs it checks for drift. Its `audit-security` chore runs the shared `audit-security` skill every 7 days, with the
profile and lessons in `.agent-skills/audit-security/`. The profile names its trust boundaries: the web server, the
state folder, imported GitHub text, and the text that reaches headless agents. It also has the audit check the code
against [`SECURITY.md`](../SECURITY.md). The store creates the `security` label on the first issue that carries it.
Its `audit-ux` chore runs the shared `audit-ux` skill on the web page, with the profile and lessons in
`.agent-skills/audit-ux/`. The profile has the audit look at the page through `just demo`, and leaves out the pane.

`lib/models.py` holds default models for the `trim-comments`, `add-tests`, and `audit` chores, which apply only to a
project that installs and lists those chores. Through `lib/chore_skills.py`, `agent-desk chores status` warns on stderr
about each chore in `chores.every` whose skill Claude Code can't find. It looks in the project's `.claude/skills/` and
`.claude/commands/`, the same folders under `~/.claude` or `$CLAUDE_CONFIG_DIR`, and the plugins in
`CLAUDE_CODE_PLUGIN_DIRS` or installed for you or the project. On the web page, a chore's row opens the skill file
found there and the project's `.agent-skills/<name>/PROFILE.md`, or shows the same warning, as
[The web page](#the-web-page) describes.

The config's `presence` decides when chores may start. At `"desktop"`, the default, a chore starts only while you're at
the machine. A tick skips while your screen is locked or while you don't have a Wayland or X11 session open, and says
which reason applies. On a machine without a desktop, such as a headless server, chores and fixes never start at
`"desktop"`. `agent-desk chores status` warns about that on stderr. There, set `"presence": "always"` to start them
whenever they're due. Also enable lingering with `sudo loginctl enable-linger $USER`, since the chore timer is a
systemd user timer and stops when your last session ends.

`agent-desk chore <skill>` asks the [dispatcher](#the-dispatcher) for a `chore <skill>` run, and the dispatcher runs
`agent-desk run-chore <skill>` in a unit of its own. Where the skill would open a PR, the run tells the agent to open
its review in the local store with `agent-desk review create`, and to lay out its description the way the
`/agent-desk:work-issue` skill does when the project has no review template. After the agent finishes, the run finds the chore's open
review with `agent-desk review list --head`. A run that doesn't open a review deletes its local branch and puts its
worktree back in the [pool](#the-worktree-pool) without it,
and the branch's copy on `origin` goes as [Pushing main](#pushing-main) describes. A run that can't read the branch's
reviews says so in its log and keeps the worktree and the branch. When you queue a chore with a count
or `forever`, each run that ends without failing asks the dispatcher for the next run. The dispatcher starts it once
the ending run lets go of the chore. The script writes that request as agent-desk's own, since the dispatcher ignores a
request an agent wrote. A run that times out, is stopped, or is lost never reaches that step, so the run's exit handler
or the dispatcher ends the chore's queue instead.

The chore timer's `agent-desk chores tick` asks the dispatcher for the most overdue chore the same way. The schedule
reads each chore's newest run from the store's `runs` table through `lib/dispatch.py chore-runs`, so a chore you start
by hand counts too. `agent-desk chores status` shows it queued and then running, and a tick doesn't ask for it again
while it's queued or running. Once it ends, its row shows how it ended, and its next run falls due `chores.every` days
after it started.

## Chore history

Each chore run starts from `main`. Before the agent starts, `run-chore.sh` uses `lib/chore_ledger.py` to tell it what
the chore's earlier runs did:

- leads earlier runs left for later in the last 30 days, to take up first;
- the chore's open reviews, whose files the run leaves alone so each review stands alone;
- files changed by the chore's reviews merged in the last 30 days, to leave alone unless the run finds something new;
- reviews from the chore that you closed without merging in the last 90 days, whose changes it doesn't propose again;
- files that earlier runs in the last 60 days examined and passed over, to skip until they change on `main`.

The agent ends its final message with a `chore-report` block. The block lists the files the agent passed over, the
leads it found, and the brief's leads it settled. `run-chore.sh` adds the block to
`~/.local/state/agent-desk/chores/<owner>__<repo>/<skill>.jsonl`. A lead leaves the brief once a newer run settles it.
The run settles a lead by filing it as an issue or by finding that it no longer holds, and copies the lead's note into
`settled`. A lead also leaves once every file it names has changed on `main` since that run, or in a merged review of
the chore. A lead that doesn't name any files stays until a run settles it or it turns 30 days old. The ledger keeps a
chore's newest 200 runs of the last 90 days. The brief holds at most 40 files and 10 leads a list, and 6,000 characters
in all, about 1,500 tokens, however long the chore has run. The brief draws on the chore's newest 100 reviews, the ones
on an `agent/chore-<name>-` branch, from the [local store](#the-local-store). A review you merge or close counts at
once. It reads each review's changed files from git in the main checkout, over the same span that
`agent-desk review diff` reads. A rebase-merged review lists the files of all its commits.

The web page's chore stats and the History column's costs come from the store's `runs` table, which began with the
store. `python3 lib/run_log.py import [<path>]` copies the runs that agent-desk logged before the table existed into it
as finished runs. It reads `~/.local/state/agent-desk/runs.jsonl` by default. A run that exited 0 counts as succeeded,
and any other as failed. Each chore goes under its skill from the project's `.agent-desk.json`, or under the name
`agent-desk chores rename` has given it since. The log named chores without a `singleshot-` prefix, and the import
still reads those names. Sometimes the dispatcher also recorded a line's run. The import then picks the dispatcher's
run of the same target that ended closest to the line, within two minutes, and fills in what that run's row lacks
instead of adding a run. An import writes one `imported` event for each project it changed, so the page reads those
projects' boards again. Running the import a second time doesn't change anything. The chore readers order runs by time,
since the imported ones have newer ids than the runs the dispatcher recorded first.

## Memory

Each agent, chore, and fix run checks the machine itself before its heavy work. `work-issue`, `work-pr`,
`run-chore`, and `fix` call `desk_memory_start`, which runs `lib/memory.py`:

1. It estimates the run's need in GB. For a project's first runs, it takes `resources.needGB` for the kind of run
   (`agent`, `chore`, or `fix`), raised by `resources.labelGB` for any of the issue's labels. Once the history holds
   five runs of the same kind in the project (an agent run, or a run of one chore skill), the need becomes the 90th
   percentile of the peaks of the kind's newest 30 runs, plus a fifth. Any label with three runs of its own raises it
   with a figure learned from that label's newest 30 runs. A spike the project has since fixed stops setting the need
   once 30 lighter runs follow it. Last, `resources.labelCapGB`, by default `{}`, lowers the need to the smallest cap
   among the issue's labels, overriding the raises above. A run on a `documentation` issue capped at 3 GB waits for
   3 GB, however heavy the kind's other runs are. Once a capped label has three runs of the kind, its cap becomes the
   90th percentile of the peaks of its newest 30 runs, plus a fifth. The learned cap never goes above the need without
   the cap.
2. While either of two checks holds the run back, it waits and keeps its slot. Once a minute, it says in the run's log
   which check holds it, such as `memory pressure is 12%, over 5%`. After `resources.maxWaitMinutes` it starts anyway,
   whatever held it.
   - **Pressure.** The memory pressure your apps feel is above `resources.maxMemoryPressure`, by default 5. A pressure
     above 5 means some of their tasks stalled waiting for memory in more than 5% of the last minute. Under pressure,
     the kernel swaps your apps out. That raises `MemAvailable`, so the memory check alone would let more runs start.
     The check reads the larger `some avg60` of the `memory.pressure` files of `app.slice` and `session.slice` under
     your systemd user manager's cgroup, `/sys/fs/cgroup/user.slice/user-<uid>.slice/user@<uid>.service/`. Runs live
     in the sibling `agentdesk.slice`, so when the kernel stalls a run at its own `MemoryHigh`, that doesn't hold back
     another run. When neither file exists, as without a systemd user manager or cgroup v2, the check reads the
     machine's `/proc/pressure/memory`. A kernel without that file counts as not under pressure. Swap in use doesn't
     count, since it stays high long after the pressure ends.
   - **Memory.** The memory available, less what running runs claimed and haven't taken up yet, falls short of the
     need plus `resources.reserveGB` kept free for you.
   - **A fix goes first.** The merge queue stops at a review that's waiting for its conflict fix. So a `fix` run waits
     only for pressure above `resources.fixMemoryPressure`, by default 15. It counts the memory available without
     subtracting the part of other runs' claims they haven't taken up yet. `agentdesk.slice`'s `MemoryHigh` holds
     those runs back as they grow. The reserve still stays free for you.
3. It claims the need, so runs that start together don't count the same free memory twice. The claim lasts until the
   run ends, since a run may take half an hour to reach its peak. It counts only the part of the need that the run's
   cgroup hasn't allocated yet. A run that never reaches its need keeps the rest claimed until it passes its settle
   time, so fewer runs start at once.
4. While the run works, it samples the anonymous memory of its unit's cgroup every 5 seconds. That's the memory the
   run's programs allocated, without the file cache the kernel takes back under pressure. It keeps the peak so far and
   the minutes from the start of sampling to that peak. When the run ends, it writes both to
   `~/.local/state/agent-desk/usage.tsv`, which the next estimate learns from. Rows written before the history kept the
   minutes don't have them. They count toward the need but not toward the settle time.
5. Once the history holds 20 runs of the same kind in the project with their minutes to peak, a run gets a settle
   time. The settle time is the 95th percentile of those minutes, times 1.5, and never more than 45 minutes. Any of the
   run's labels with 10 such runs of its own can lengthen it. Past it, nearly every earlier run of its kind had reached
   its peak, or the kind peaks so late that a longer wait would keep the claim in full for most of the run. After that,
   the run's claim counts as the larger of 1.5 times its peak so far and its peak so far plus 2 GB, capped at what it
   claimed. A run that spiked and fell back keeps its spike in that peak. If a run grows past its shrunk claim,
   `agentdesk.slice`'s `MemoryHigh` and the pressure gate hold it back. As before, the memory the run holds counts
   against the memory available, and the claim counts only for the rest. Before the settle time, or without one, the
   claim counts in full. The run's log says when its claim may shrink. The dispatcher's log says when it does, with the
   claim before and after, the peak so far, and the settle time. `resources.shrinkClaims: false` turns this off for a
   project.

`python3 lib/memory.py claims` prints each live claim as JSON. Each entry has the unit that holds the claim's process,
what it claimed, what it counts for, the peak so far when it shrank, its settle time, the memory the run's programs
hold, and what the claim holds back beyond them. The held figures add up to the claims the memory gate counts. The
command only reads. It leaves the claims of runs that ended for the next memory check to delete. The web page's
[Resources view](#the-web-page) shows its figures.

Every unit the [dispatcher](#the-dispatcher) starts runs inside `agentdesk.slice`, whether for an agent run, a
discussion, a chore, a fix, a check, or a cleanup. `agent-desk dispatch install` writes the slice to
`~/.config/systemd/user`. The slice sets `MemoryHigh=50%`, which systemd reads as half of the machine's physical
memory. It also sets `CPUWeight=20` and `IOWeight=20`, and each unit carries those weights too, with `Nice=10`. Once
the runs together pass half of memory, the kernel slows them and reclaims memory from them, before it pushes your apps
to swap. Each unit also has its own `MemoryHigh`, so one run can't take the whole slice. That's 18.75% of the machine's
memory for an agent run or a branch check, unless the config's `checkMemoryGB` sets a check's, and 12.5% for a
chore or fix run. The slice doesn't set `MemoryMax`, so the kernel doesn't kill a run's processes for growing. Its name
doesn't have a dash, since systemd reads each dash in a slice's name as a level. That way `agentdesk.slice` sits beside
`app.slice`, where its weights compete with your apps. `agent-desk doctor` warns when the file is missing or differs
from what `agent-desk dispatch install` writes. See the slice and its runs with `systemctl --user status
agentdesk.slice`.

The defaults that guard the machine scale with its total memory, `MemTotal` in `/proc/meminfo`. Each default rounds up
to whole GB, since `MemTotal` falls a few GB short of the memory installed. A project's config overrides the first two.

| Default | Share | 16 GB | 64 GB | 128 GB |
| --- | --- | --- | --- | --- |
| `resources.reserveGB` | 12.5% | 2 | 8 | 16 |
| `chores.minFreeGB` | 18.75% | 3 | 12 | 24 |
| Agent runs' and branch checks' `MemoryHigh`, unless `checkMemoryGB` sets a check's | 18.75% | 3G | 12G | 24G |
| Chore and fix runs' `MemoryHigh` | 12.5% | 2G | 8G | 16G |
| `agentdesk.slice`'s `MemoryHigh` | 50% | 8G | 32G | 64G |

systemd works out the slice's share itself from the memory the kernel reports, without rounding, so a 64 GB machine
with 60 GB in `MemTotal` caps the slice at 30G. `resources.needGB` stays fixed, since a run's size depends on its
project rather than the machine.

## GPU slots

Agent runs in different projects render on one GPU. Two hidden game renders can hold the GPU at 100%, and three at once
have made the NVIDIA driver fail its allocations. `agent-desk gpu` makes GPU work take turns across the projects and
checkouts on the machine:

```bash
agent-desk gpu -- tools/run_hidden.sh godot-mono --path . res://scenes/tools/place_shots.tscn
agent-desk gpu --exclusive -- tools/run_hidden.sh godot-mono --path . res://scenes/tools/benchmark.tscn
```

Route a project's GPU launches through it, such as the script that starts a hidden render. Its agents then wait for the
GPU instead of rendering beside another project's. The dispatcher still starts a run at once, and the run waits only
when it renders.

- The machine has one slot until `agent-desk gpu slots <n>` sets another count, for a GPU that can take more than one
  render. The command writes the count to `gpu-slots` in agent-desk's state folder. Each `agent-desk gpu` call reads
  that file as it starts, so the change reaches each project, unit, and shell at its next call. `AGENT_DESK_GPU_SLOTS`
  overrides the file, for tests.
- A shared call takes a slot past the first only while the NVIDIA card has enough VRAM free. That way two renders can't
  fill the card beside your own game. `agent-desk gpu slots --min-free-vram <GB>` sets the threshold, which is 7 GB
  unless set. The setting lives in `gpu-min-free-vram` beside `gpu-slots`. `0` turns the check off, such as for a card
  without `nvidia-smi`. Free VRAM is the total less the used memory that `nvidia-smi` reports for the NVIDIA card with
  the most memory. It counts in GB of 1000 MiB, so a 16303 MiB card has 16.3 GB.
- Below the threshold, the call waits as if each slot were held. It takes slot 1 when that slot frees, or another slot
  once the VRAM frees. It reads the VRAM again every three seconds. Slot 1 never waits for VRAM, so the machine keeps
  making progress, and `--exclusive` ignores VRAM. When `nvidia-smi` is missing, fails, or prints something
  unreadable, shared calls use slot 1 only. While all the open slots are held, a waiting shared call tries the next slot
  each second. `AGENT_DESK_GPU_POLL` sets another number of seconds for both waits and the check for games, for tests.
- `agent-desk gpu slots` prints the count and where it came from, then the VRAM threshold with the VRAM free now. Then
  it prints each slot with the checkout that holds it, or `free`. A held slot shows whether the hold is exclusive or
  shared and how long it has lasted, such as `slot 1: game-issue-12, exclusive, 18m`. An exclusive hold past 45
  minutes, or a shared one past 30, is marked long, such as `slot 1: game-issue-12, exclusive, 52m, long`. An
  exclusive call that is still taking its slots shows its checkout alone.
- The command waits for a free slot, runs, and frees the slot when it exits. `agent-desk gpu` exits with the command's
  status.
- `--exclusive` holds all the slots, for a timed benchmark that must have the GPU alone. It takes slots 1 to the count
  and any other `gpu.slot<n>` lock file in the lock folder. That way a caller that started under a higher count can't
  render beside the benchmark.
- While you play a game, `--exclusive` waits before it takes its slots, so your game keeps the card and the
  benchmark's numbers don't count its frames. A shared call doesn't wait for games. A game is a process that
  `nvidia-smi --query-compute-apps` lists on the card under a `steamapps/common/` or `Program Files` path, as Wine and
  Proton games show there, or a process whose name matches a line of `gpu-games` in agent-desk's state folder, such as
  `Wow.exe`. That list matches in any case and skips blank lines and lines that start with `#`. Launchers and stores,
  such as `Battle.net.exe` and `steam.exe`, don't count from the card's list. `lib/gpu_games.py` holds them.
- The waiting call says once what it waits on, such as `agent-desk gpu: waiting for Wow.exe to exit`, and again with
  the wait's length every 15 minutes, as a wait for a slot does. It checks every 10 seconds. It holds neither the
  queue nor a slot while it waits for a game, so shared calls run meanwhile. A game that starts while it waits for
  its slots sends it back to wait once it has them. `agent-desk gpu slots` ends with a line for each such call, such as
  `bench-issue-12 waits for Wow.exe to exit, 12m`, and its record names the game as what held it up.
  `AGENT_DESK_GPU_GAMES` names a file that stands in for the machine's processes, one command per line, for tests.
- Each command passes through a queue lock to reach the slots, and keeps it until it holds its slots. So commands that
  start while an exclusive one waits line up behind it, and a stream of short renders can't starve a benchmark.
- While a call waits, it prints one line to stderr. The line says what the call waits for and which checkouts hold the
  slots, by the folder each holder runs in, such as `agent-desk gpu: waiting for the GPU slot, held by: game-issue-12`.
  A call that waits for VRAM says so and gives the VRAM free, such as `agent-desk gpu: waiting for VRAM, 6.3 GB free
  of the 7 GB a second slot needs, or for slot 1, held by: game-issue-12`.
- After 15 minutes of waiting, and every 15 minutes after that, it prints one more line that names each holder with its
  hold time, such as `agent-desk gpu: still waiting for the GPU slot after 15m, held by: game-issue-12, exclusive,
  52m, long`. `AGENT_DESK_GPU_LONG_WAIT` sets another number of seconds, for tests.
- The locks are the files `gpu.queue` and `gpu.slot<n>` in `$XDG_RUNTIME_DIR/agent-desk/`. A call that holds its
  slots writes `gpu.held.<pid>` beside them, with when it took the slots and whether it is exclusive. It removes the
  file as it exits. When a call is killed outright, the next call to take a slot removes its file.
- The command runs without the locks' descriptors, so a daemon it leaves behind doesn't keep a slot. Killing
  `agent-desk gpu` itself frees its slot while the command runs on, so stop the command and not its wrapper.

Each call leaves a record in the `gpu_calls` table of the [local store](#the-local-store), which `lib/gpu_log.py`
writes. The record holds the run that `AGENT_DESK_RUN` names, or none outside a run, and the folder the call ran in. It
also holds whether the call was exclusive, which checkouts held the slots when it had to wait, and when it asked for
its slots, got them, and released them.

- As a call ends, it adds the minutes it queued and held to its run's row, in `gpu_queued` and `gpu_held`, with a
  `gpu-used` event. So a run that is still working shows them. The board's row for a working run notes them, such as
  `Held GPU for 12 mins, waited 9 mins for it`. The web page's History adds up the minutes of the runs behind the PRs it
  lists, in its totals line. Each PR's Cost shows that PR's minutes when the pointer rests on it.
- `agent-desk gpu status` prints what `agent-desk gpu slots` prints. Then it prints each checkout's waits over the
  last day: how many there were, the time they queued, and the longest one with who held the slots then.
- Under the waits it prints the time the slots were held in the same day, by checkout, the longest first. Each line
  gives the calls, the time held, its share of the total time held, and how much of it was exclusive. A hold that
  began before the day or is still going counts only its part inside the day.
- A summary groups the checkouts by the project whose code they hold, whichever project's run called the GPU. So
  `engine-issue-*` falls under `engine`, and `game-*` under `game`. A folder belongs to the project whose main
  checkout's folder name begins the folder's name, or whose `<owner>__<repo>` begins it for a branch check. The longest
  such name wins. Without a match, the folder belongs to its run's project, and without that, to itself. Each project's
  line gives its checkouts, the time held, and its share. It also gives the time its calls queued while each project's
  calls held a slot, its own included.
- `--hours <n>` sets the window for both tables. `--json` prints both as one object in place of the slot lines, with
  times in seconds.
- The wrapper records the release as it exits, and on SIGTERM, SIGINT, or SIGHUP too. A call killed with SIGKILL leaves
  its record without a release, and totals and waits don't count it. `gpu status` tells a call that still holds its
  slots apart from such a record by the `gpu.held.<pid>` files of running processes. It counts a call that is still
  held up to now, and marks it `still held`.
- When the store refuses a record, such as from a checkout whose code may not open the live database, the wrapper skips
  the record silently and the command runs as before.

## The pane

The agent-desk pane is a Claude Code mod in `inbox/`. Claude Code loads it in each session, from the marketplace
plugin or from `CLAUDE_CODE_PLUGIN_DIRS` in `~/.claude/settings.json` as `./install.sh` sets it. It turns on in a
project with a `.agent-desk.json`. Each session decides for itself. Run `/agent-desk` in a session, and the pane docks
beside the chat there, reads the board from the [local store](#the-local-store), and opens again when that session
resumes. Each second it reads the store's newest event id from `desk.sqlite-event`, which takes one small file read and
doesn't start a process. When the id has moved, it reads the board again. So a change made anywhere, by a button, a
command in a terminal, or a run, shows within a second. When a read fails, the pane doesn't mark the id as seen, so it
tries again the next second. After a minute without an event it reads the board anyway. That refreshes the rows' times,
and the merge queue, the automatic fixes, the desk's mode, and the chores table, which their commands save in files of
their own. Its header doesn't show a read time. The pane runs `agent-desk` from PATH, and the scripts in `lib/` from
the checkout that command links into. With `AGENT_DESK_HOME` set, it runs both from that checkout instead. When it
finds neither, it shows how to install the command in place of the board.
Its header shows the machine's free RAM and swap and its CPU use, sampled every 10 seconds. Its Report button runs
`/agent-desk:resource-report` in the session as if you typed it. The skill reports what uses the machine's memory and
CPU and what could be freed, and frees only what you name. On the web page, the Resources view's Audit with Claude
button runs the same skill in its Chat. Red always means act now. Free RAM turns yellow under 15% and red under 10%,
ahead of where an OOM guard such as earlyoom usually stops the biggest process. Free swap turns yellow under 10%. That
doesn't call for any action, but free RAM is then the only margin left. When you close the pane by hand, it stops in
that session until you run `/agent-desk` again. Sessions that never ran it don't show a pane, refresh anything, or raise
toasts.

The pane builds its rows from `agent-desk board --json`, [one read](#the-boards-read) that doesn't ask GitHub anything.
Each issue's column comes from its workflow state, and a PR's checks come from the [branch checks](#branch-checks) of
its head. Runners shows each run that the [dispatcher](#the-dispatcher) is working, under its kind, `agent`, `fix`, or
`chore`. An issue that a session on this machine started with `agent-desk start` shows there as `local` while that
session runs. Once the session ends without a ready PR, the issue shows in Needs You as stopped, with Take Over and
Continue buttons.

Needs You lists PRs to review. It marks a PR whose head doesn't merge with its base as `conflicts`, and a PR whose check
failed, timed out, or was lost as `failing`. A check's first failed attempt queues a second one, and the PR shows
failing while the second waits and runs, until it passes. A ready PR whose check passed merged with an older commit of
its base notes how far its base has moved since, such as `test passed, 2 merges behind`. Each PR from an agent branch
has a Fix button. After a confirm, Fix posts a comment that the store marks for the agent. The comment asks the agent to
merge the PR's base and resolve the conflicts, or to make the checks pass. A failing PR has Fix in place of Merge. A
conflicting PR has it beside Merge, since the merge queue has the conflicts fixed when the PR's turn comes. The comment
quotes the lines of the failed check's log that `lib/failures.py log` picks. A failing PR's row shows one line of that
log after the base commit the check merged, such as `test failed merged with main at 01840f3: Sprite.cs(12,5): error
CS0103: ...`. It's the line that `lib/failures.py first` picks: the first one that names a failed test, even when an
earlier line holds a word such as `fails`. When the log names no failed test, it's the first of the lines that the
comment quotes. A PR whose check [ran out of time](#branch-checks) with no failed test says so instead, such as `test ran
out of time twice with no failed test, merged with main at 01840f3`. It has Merge too, which has the queue check it
again. When only one attempt ran out of time and the other failed, the row and the comment quote the one that failed.
When an agent goes back to a PR, the PR leaves Needs You for Queued while the agent waits for a slot, and then moves to
Runners while the agent works.

Needs You lists an open review, ready or draft, once, however many of its runs failed. When an automatic fix or an
agent's run on the review or its issue fails, times out, or is lost, the review's row says so at the start of its note,
as `auto-fix failed`, `auto-fix timed out`, `agent run failed`, or `agent run timed out`. The review's own note
follows, such as `auto-fix failed: test failed merged with main at a5b238f: ...`. The row keeps the review's state and
buttons, and adds the run's Log. After an agent's run, it also adds Retry, which reads Continue when the run worked an
issue and timed out. A fix run doesn't add Retry, since Fix covers it. The row tells of the newest failure, and drops it
once any later agent or fix run on the review or its issue is asked for, once the review's branch moves after the run
ended, or after 24 hours. A failed run doesn't add a row while its review is in Merging, Queued, or Working. A draft
that Needs You wouldn't list otherwise, such as one a chore left, shows there as `draft` while such a failure stands.

Needs You also lists the other runs that failed, timed out, or were lost in the last 24 hours, which are chores,
discussions, and runs on an issue without an open review. It lists agents that stopped before their PR was ready, too. A
stopped issue is in progress with no agent at work. Its main button is Continue, which has the desk carry on the work
after a confirm. Continue asks the dispatcher again for the issue's newest failed agent run that no agent went on from,
as Retry does. Without such a run, it asks for a fresh start as Agent-ready does, and leaves the `agent-ready` label to
you. A stopped issue with such a run stands for the run too. Its row says how the run ended, such as
`stopped  <title>  (timed out)`, offers the run's Log, and counts its wait from the run's end. The run doesn't get a row
of its own, so Needs You lists the issue once. When the agent left an unfinished draft, the stopped row names it, as
`#<issue> → #<review>` on the web page, and stands for the draft too. Continue's run takes up the agent's own session
when the last one was cut off or stopped early, and otherwise starts a new session in the same worktree. Either way the
issue moves to Queued at once, and in Manual it waits there for Start. A stopped issue whose agent posted a session also
has Take Over. Take Over copies `cd <worktree> && claude --resume <session>` for you to run in a terminal.

An agent can finish a PR and leave it a draft, such as when its check fails for a reason outside the issue. Needs You
shows that PR as a draft to read, without a Take Over button. A draft whose check fails shows its first error and a Fix
button. Fix asks the agent to merge the PR's base and make the checks pass, as it does for a failing ready PR. A draft
whose head conflicts with its base names the base, as in `conflicts with main`, and shows only a Fix button. That Fix
asks the agent to merge the base and resolve the conflicts, and moves the row to Queued as `fixing conflicts`. When the
draft also fails a check, the row shows that check's error. A draft whose check passed and that merges cleanly shows a
Ready button. Ready asks you to confirm, runs `agent-desk review ready` on the PR, and shows the PR at once as a PR to
review and merge. This covers a PR whose check waited for a `check` slot until its agent finished. A draft whose check
is still waiting or running, or that doesn't have a check, shows neither button.

Merging lists the merge queue, described below, in the order its PRs merge, each with what it waits on. The review at
the head of the queue can wait on an auto-fix run or a branch check that the dispatcher holds. Its note then says why,
such as `conflicts with main; auto-fix waiting for memory: 5.3 GB free of 1 GB + 8 GB reserve` or `check waiting for a
free check slot`.

Open, Blocked, Needs Design, Backlog, and Ideas list their issues in the project's [list order](#the-local-store). An
issue takes the top place when it is filed or enters the section. Each issue's row in these sections ends with Move Up
and Move to Top unless it is first in its section, and with Move Down and Move to Bottom unless it is last. So a section
with one issue doesn't show these buttons. Issues in Blocked that wait on a stacked PR's base don't have them either,
and stay last. Move Up and Move Down trade the row with its neighbour, and Move to Top and Move to Bottom put it first
or last in the section. Each one runs `agent-desk list order <n> --before <m>` or `--after <m>` against the neighbour,
or against the section's first or last issue. It runs without a confirm and moves the row at once. When the store
refuses, such as for an issue that closed since the read, the button puts the row back with a message. While a section
holds two or more issues in the list order, its heading has a Sort button. Sort asks you to confirm, then runs
`agent-desk list order --reset` with those issues' numbers, which lists them highest number first. When the store
refuses a sort, the pane says so, and the list shows the store's order.

Open lists the issues in the `open` state. Each Open row has a Move to Backlog button beside Agent-ready. After a
confirm, it adds `backlog` in the store and moves the issue to the top of Backlog. Blocked lists the parked issues,
`on-hold` or blocked by an open issue, with why each one waits. After them it lists the issues that wait on a stacked
PR's base. An issue held only by open blockers has an Agent-ready button, which queues it to start once they close.
Queued then shows it waiting on them. Once they close, an issue outside any serial group doesn't have a note of its
own. Its row reads only why the dispatcher still holds its request, such as `waits for a free agent slot`. Each parked
issue also has an Unblock button. Unblock asks you to confirm, since it deletes links. Then it takes the issue off hold,
removes its "blocked by" links to open issues in the store, and moves the issue to the top of Open at once. Links to
closed blockers stay as history. A stacked issue waiting on its base PR doesn't have an Unblock button. An issue on
hold also has Resume, which queues it at the top of the start order, as [the dispatcher](#the-dispatcher) describes.

Ideas lists issues labelled `idea` that no agent was asked for. Their rows don't have an Agent-ready button. Each idea
has a Move to Open button instead. It asks you to confirm, then takes `idea` off in the store and moves the issue to the
top of Open. While an agent discusses an idea, the idea stays in Ideas, and Runners shows the discussion as an agent
run noted `discussion`. A discussion that failed or timed out shows in Needs You with Retry.

Backlog lists open issues labelled `backlog`, concrete work you plan to do later, without the Agent-ready button. A
backlog issue stays out of Open, Blocked, and Needs Design, and one that is also labelled `idea` shows in Ideas. Each
has a Move to Open button, which asks you to confirm, then takes `backlog` off and moves the issue to the top of Open.
An issue labelled `backlog` can get queued another way, such as with `agent-desk issue edit <n> --add-label
agent-ready`. It then leaves Backlog for Queued, as an idea leaves Ideas. A comment sent to the agent on a backlog
issue asks for a work run, as on any open issue.

Needs Design lists issues in the `needs-design` state, each with a Designed button that takes `needs-design` off and
moves the issue to Open.

Each row lines up in three columns: the number, the description, and the row's buttons. When a description is too long
for the pane, the description is cut and its note in parentheses stays, so you can always see why an issue waits. The
number is that of the item the row opens: an issue's number in plain text, a PR's in teal. When the issue holding a
serial issue's group has a PR waiting for review, the serial issue's row names that PR. Pressing a row opens its issue
or PR on the [web page](#the-web-page), at the page's address for it, such as `http://127.0.0.1:7480/#agent-desk:174`.
The port is the one that the board's read names as `web`. The pane first checks that something answers at that port.
When nothing does, it doesn't open anything. It says to run `agent-desk web on`, or to read the item in the terminal
with `agent-desk issue view <n>`, or `agent-desk review view <n>` for a PR.

The buttons do these things:

- Merge a ready PR after a confirm.
- Label an Open or Blocked issue `agent-ready` and ask the dispatcher for its run.
- Copy the command that takes over a stopped agent's session.
- With Log, copy the `journalctl --user -u <unit>` command that prints a failed or timed-out run's log.
- Retry a failed or timed-out run, and dismiss one that has a row of its own.
- Start a chore now.

A button that changes an issue, a run, or a review swaps itself for Confirm and Cancel, and acts only on Confirm. These
are Merge, Fix, Dismiss, Agent-ready, Start, Unpick, Retry, Continue, Designed, Move to Open, Move to Backlog, Unblock,
Ready, Cancel run, Pause, and Resume. Take Over, Log, and the start order's moves act at once.

A working run says how many minutes it has left once it is in the last 30 before its unit's time limit. A run that ran
past the limit shows as timed out, and a run cancelled by hand doesn't show. A timed-out agent's worktree and commits
stay on this machine. Retry asks the dispatcher for the run again. An agent then takes up its issue again from what the
last one left, and a chore does its work again. On an agent's timed-out run on an issue, the button reads Continue, as
on a stopped issue, since the run takes up the same session. The run leaves Needs You while it runs, and comes back if
it fails again. A failed or timed-out run's own row also leaves once a newer run of its target is asked for, or once its
issue closes. Dismiss hides the run after a confirm and doesn't start anything.

A Queued row for a waiting request, on its own or as an agent going back to its PR, has a Cancel run button. Cancel run
ends that one request with `agent-desk request --cancel`, and leaves alone the run that is working its target. A queued
or waiting issue's row has a Move to Open button instead. It sends the issue back to Open, as Move to Open does on an
idea. The pane leaves an issue's Close Issue to the web page.

Queued lists the agents sent back to a PR first, `going back to its PR` or `fixing conflicts`, oldest request first, in
the order the dispatcher starts them. Then it lists the issues in the project's start order: the queued and waiting
ones, and the ones whose follow-up or discussion waits, which show only in Queued until the request starts or ends.
Fix runs, chores, and requests without an issue row come last, in their own order. Each issue's row in the start order
has Move Up and Move to Top unless it is first among them, and Move Down and Move to Bottom unless it is last. Each one runs
`agent-desk queue order <n> --up`, `--down`, `--top`, or `--bottom` without a confirm, and moves the row at once. When
the store refuses, such as for an issue that started since the read, the button puts the row back.

On the web page, you can also drag one of those cards by its row to a new place among its own project's queued and
waiting issues. While you drag, a line on the card under the pointer shows where the card will land. The line doesn't
show over another project's card, or over a Queued card outside the order. The mousewheel scrolls the list mid-drag,
and holding the pointer near the list's top or bottom edge scrolls it toward that edge. Either way, the line moves to
the card that the scroll brings under the pointer. The drop runs `agent-desk queue order <n> --to <place>` the same
way. A drop at the card's own place, or outside any row, doesn't send anything. Escape cancels a drag. A click on a card
still selects it, and a drag doesn't.

While a project has two or more queued or waiting issues, Queued's heading has a Sort button beside it, in the pane and
on the web page. A sort replaces any order you set by hand, so Sort asks you to confirm. Then it runs `agent-desk queue
order --sort`. In the pane it runs for the pane's project. On the web page it runs with `-R <project>` for each project
the tab shows that has two or more. The list shows the sorted order after the next read. When the store refuses a
sort, the pane or page says so, as for a refused move, and the list shows the store's order. Pressing the heading
itself still collapses the section.

The dispatcher starts the queued issues' fresh starts in that order. A waiting serial issue's note names the first
queued issue of its group in that order. The dispatcher can hold a row's request for spare memory, the weekly usage
limit, or a free slot. The row then adds why after any note it has, such as `waiting on #506; waits for memory: 5.3 GB
free of 1 GB + 8 GB reserve` or `waits for a free agent slot`. So you can tell a held queue from a stuck one.

Merge puts the PR in the merge queue. A toast says when something new needs you. Each button shows its move at once,
and holds back the pane's reads while its command runs. Each button writes the store or the merge queue through
`agent-desk` before its command returns, so the read after it shows the move. When a command fails, the pane takes the
move back. After Fix, the PR shows in Queued from Fix's comment to the agent until the dispatcher answers it, and then
from the request for the agent's run.

Pressing a section's heading collapses or expands it, and the pane remembers collapsed sections across sessions. Open,
Blocked, Needs Design, Backlog, and Ideas show five issues at a time, with the count in the heading. Their ▲ and ▼
buttons page through the rest, and ⤒ and ⤓ jump to the first and last page. A move across a page's edge carries the
issue to the next or previous page, and the pane stays on the page it showed. Recently Merged shows the local date and
time each PR merged.

When an issue's PR merges into another agent branch, as a stacked PR does, the issue stays `in-progress` and waits
in Blocked on that branch's PR. A
review closes the issues it fixes only when it merges into `main`. So when that branch's PR merges there, `agent-desk
clean` closes the issue with a comment. Until it does, the issue shows in Needs You as merged.

GitHub, the pane's last section, has one row for each place the desk touches GitHub: `main`, the agent branches, and
the backup. The [web page](#the-web-page)'s GitHub sidebar describes these. A healthy row is dim, and a failing one is
in the warning color.

The plugin also ships the skills that agent-desk runs, in `inbox/skills/`: `work-issue`, `discuss-idea`,
`close-parent`, `create-issue`, and `resource-report`. Claude Code names a plugin's skills after the plugin. So
agent-desk and its prompts call them as `/agent-desk:work-issue` and the like, and loading the plugin brings them along.
A skill finds agent-desk's checkout three folders above its own base directory.

Test it with `claude plugin test inbox` from a checkout of this repository.

## The web page

`agent-desk web on` serves the agent-desk page at <http://127.0.0.1:7480> from a systemd user service that starts at
login. `agent-desk web off` stops it. Set `AGENT_DESK_WEB_PORT` before `on` for another port. To serve the page in a
terminal, use `agent-desk web run`, or `just run` from this folder. It needs Node 24 or newer, which runs
`web/server.ts` without a build step. The server runs `agent-desk` from its own checkout, or from `$AGENT_DESK_HOME`
when that is set, so its service doesn't need a PATH of its own.

The server loads its code from `web/` and `inbox/hooks/` once, when it starts. After the [merge queue](#merge-queue)
lands a change to those folders in agent-desk's own checkout, it restarts the service if the service is running. After
a pull, or in a server started with `agent-desk web run`, you restart it by hand. While the page is open, the server
checks its modules every ten seconds. Once they differ from what it started with, the header says "Restart the web
server to load the new code." in small text in the warning tone. The notice sits on a line of its own under the page's
name, at the bar's left. When the page comes from the service, the notice has a Restart button. A server in a terminal
says to stop it there and start it again.

The header's Server button opens a dialog about the server itself. When the page comes from the service, the dialog
shows the last 200 lines of the `agent-desk-web.service` journal. It reads the lines after them every two seconds while
it's open, and has a Restart button. Restart, there or on the notice, runs `systemctl --user restart --no-block
agent-desk-web.service`, so the restart outlives the request that asked for it. The header says "Restarting the web
server…" until a state comes from the new server, which the page's event stream reconnects to on its own. After a
minute without one, it says the server hasn't come back. The server reads `/proc/self/cgroup` when it starts to tell
whether it runs as the service. A server from `agent-desk web run` or `just run` runs in a terminal, which shows its
log, so its dialog says so and offers neither the log nor Restart. The page has no Stop button, since a stopped server
can't serve the page that would start it again.

The server logs each failure to its stderr, which the service sends to the journal: read it with
`journalctl --user -u agent-desk-web` or in the Server dialog. Each entry is a line that starts with `agent-desk-web:`
and a severity, `error:` for a failure and `warning:` for a write the server refused with a status under 500.

- A command the server runs that exits non-zero, is killed, or passes its time limit logs its exit code or signal, how
  long it ran, its working folder, and its argv. The last 20 lines of its stderr follow, indented, after a line that
  counts any earlier lines it dropped. That covers the board's and store's commands, `lib/hold.py` behind the mode,
  slot, runner, and model controls, `lib/account.py`, a schedule review's steps, a pasted picture's save, and a Chat
  turn's account and cost commands. A Chat turn's `claude` and the Codex usage reader run as long-lived processes and
  log no entry. A command whose failure answers a question the server asks in normal use logs nothing, such as
  `git merge-base --is-ancestor`, `ps -p` for an ended process, `git cat-file` for a picture or file that isn't at a
  ref, the store's `issue delete` without `--yes` refusing an issue with work behind it, or a missing `nvidia-smi`.
- A POST under `/api/` answered with an error logs its path, project, item number, card, status, and the error the page
  got. No entry holds a request's body, a comment's text, a picture, or the API key, which goes to `lib/account.py` on
  its standard input.
- A card action that fails logs the action, project, and card.
- A read the server falls back from logs what it skipped and the error. A project whose `.agent-desk.json` exists but
  can't be read or parsed is left off the page. A board read that throws shows an error on the page. A model table
  `lib/models.py` printed that isn't JSON leaves the last one in place. A config whose chore schedule doesn't parse,
  such as the schedule review's copy, shows no pending change. A missing file logs nothing. Each of these logs again
  only when its error changes or after the read works again, so a read that keeps failing the same way doesn't fill
  the journal.

A write's and a card action's entries end with the error of the last command that failed under them, as its stderr's
last line. What works writes nothing. A failed card action's toast, and the toast for a write the server failed with a
status from 500, end with "See journalctl --user -u agent-desk-web."

`agent-desk web run <owner/repo>...` serves only the registered projects it names, and exits when one isn't registered.
Start it beside the service with its own port and state folder, such as `AGENT_DESK_WEB_PORT=7481
XDG_STATE_HOME=$(mktemp -d) agent-desk web run erjand/agent-desk-demo`. Auto, Manual, and Hold on All still change the
mode of each registered project.

Screenshots show made-up cards or agent-desk's own, and never another project's. `just demo [port]`, from a checkout of
this repository, builds a demo desk in a new temporary folder with `web/demo.ts`. It serves the desk on port 7481 or
the one given. The desk has three made-up projects, with cards in Working, Needs You, Queued, Open, Needs Design, and
Ideas. They sit in a store and projects file of the demo's own, so pictures of tabs and of several projects don't read
anything from the live store. A stop sent to the recipe stops the server and removes the folder. The recipe sets `AGENT_DESK_DEMO_SERVICE=1`, so
its server acts as the service. The Server dialog reads a made-up journal from the demo's own `journalctl`, and Restart
runs the demo's `systemctl`, which does nothing. Orchard #2's Agent
Log tab shows a made-up session with beat lines, which the server reads from the demo's folder through
`AGENT_DESK_TRANSCRIPTS`. Orchard review #9 holds four drawn pictures across its description and comments, for the
picture viewer. A screenshot server never takes a copy of the live store, since that holds every project's
issues.

The header's bar reads, from the left, `agent-desk`, the Refresh button, the time the shown boards were last read, the
mode buttons, and the [account control](#the-account-control). Refresh shows a circular arrow. The arrow turns once a
second while a shown project's board is being read. Where the system asks for reduced motion, it dims and stays still
instead. Refresh reads the open tab's project, or each project on All.

The page shows the projects in `~/.config/agent-desk/projects`, ordered by title, each in a hue of its own. The first
six projects each take a different hue, and a seventh repeats the first's. The project tabs form a band under the
header's buttons, in larger text than the rows. The three bars stacked at the top each have a surface of their own:

- The header's buttons sit deepest, on a gray a step darker than the panels in light mode, and darker than the page in
  dark mode.
- The tab band sits on the panels' gray.
- The list's search bar sits on the page's ground, as the top of the list under it.

In light mode, the header's notices, gauges, and GitHub button's count use deeper warning, error, and healthy tones,
which keep AA contrast on its gray. All shows the work of all projects together. A project's tab shows that project's
own work, and counts its Needs you cards in the attention tone. The open tab takes its project's hue in its underline
and a light tint, and All takes Working's orange. The header's right end is one row. It holds the machine's gauges in a
pill, in groups split by dividers for memory, CPU, and GPU. Beside the pill come the New Issue, History, Runners, Chat,
GitHub, and Server buttons, then the `?` button. The pill is a button with a light fill, as tall as the others, and shows
whichever sidebar is open. Pressing it shows the Resources view. Each button shows pressed while its sidebar shows. On
a narrow window the row wraps as one unit under the header's other controls.

A Runners sidebar at the right lists each shown project's dispatcher slots, from its [`slots`](#the-config) over the
defaults, whether or not anything runs. The header's Runners button or `\` shows or hides it, and the X at the right end
of its head hides it. It takes the History column's place, so showing one hides the other. The page remembers which one
shows, or neither, across visits, and shows neither on a first visit. While the sidebar shows, the gauges stay in their
pill beside the History and Runners buttons, and the sidebar's head shows only its title and the X. Each sidebar's head
ends with an X like the card panel's, whose title names the sidebar's key, such as `Close (\)`. Under the head, one
table lists the slots, with a small, muted header row that names its columns: Project on All, Runner, Item, Title, and
Time. Each project's rows sit together in the page's order. On All, the project's chip fills the Project cell of its
group's first row, and the cells under it stay empty. A rule in the border color separates one project's group from the
next. The Project column stops at 12 characters, so a long project title leaves room for Title. A longer chip ends in an
ellipsis and shows the project's full title on hover. A project's tab leaves out the Project column and the rules, since
it shows one group.

Each slot gets a row with its kind under Runner. A busy slot's row then shows its item's number and title, and how long
it has worked. An idle slot shows a muted `free` under Title. A busy slot's kind shows in Working's orange. When all of
a kind's slots are busy, its Runner cells show in the attention tone, which tells you why a queued request waits. Each
kind's busy slots come first, in the order the board lists their runs. A check's row names its review. The board
counts each kind's busy runs without naming slots. So when a kind counts more busy runs than it has matching rows, it
shows the rest as `busy` without detail. A kind set to 0 is left out, except for `agent`, whose stepper stays.
`benchmark` shows while a benchmark run works, and a benchmark slot's rows are the agents working on issues labelled
`benchmark`. A busy agent slot whose issue is labelled `gpu` shows a small `GPU` mark beside `agent`, so the marks
count the `gpu` slots in use. Sessions started with `agent-desk start` don't take a slot. They're listed after their
project's slots, one row each, with `local` as their runner. A long title clips first, so Runner, Item, and Time keep
their room. Pressing a busy row, or its title by keyboard, selects its card. When the list doesn't have a card for it,
the press shows its issue or PR in the panel, as a link to an item does. A free row doesn't react. On a window narrower
than 1300 pixels the sidebar hides, as History does.

Each project's group starts with an `agent` row. Its − and + set the project's agent slots one at a time, through
`POST /api/slots` and `lib/hold.py`, as `agent-desk slots <owner/repo> agent=<n>` does. − stops at 0, and the server
refuses more than 20. When an override sets the count, the config's count shows beside it, as `1 of 3`, with a Reset
button. Reset drops the override, as `agent-desk slots <owner/repo> --reset agent` does. Stepping back to the config's
count drops it too. The server rereads the boards once `hold.json` changes, so a change from the page or a shell shows
on each open page without a reload. A project at 0 agent slots keeps its `agent` row. The agents still working are
listed under it, and it doesn't show free slots.

A `gpu` row under it steps the project's [`slots.gpu`](#the-config) the same way, as `agent-desk slots <owner/repo>
gpu=<n>` does. While an override sets it, the row shows `n of m` and Reset. Its count shows no higher than the agent
count, and an unset count shows as the agent count. + stops there, and the server refuses a count above it. The row
takes the attention tone when agent runs on `gpu` issues fill its count. Other kinds stay on the command line.

Under the project tabs, a list on the left holds one card per piece of work: an issue with its PR, runs, and runner.
`web/cards.ts` builds the cards from the board's rows. The cards fall in groups by stage:

1. Needs You, longest waiting first, with how long each has waited.
2. Merging, in the order the queue merges them, with each card's place and [timer](#merge-queue).
3. Working, with each card's runner.
4. Queued.
5. Open.
6. Blocked.
7. Needs Design.
8. Backlog.
9. Ideas.

Merging's cards move and drag as the cards below do, in the [merge queue's order](#merge-queue), with `agent-desk merges
move`.

Open cards have Move to Backlog, and Backlog cards have Move to Open, which work as the pane's buttons do. Open,
Blocked, Needs Design, Backlog, and Ideas list their cards in the order the board gives them, the list order. On All,
each project's cards stay together in project order. These cards have Move Up, Move Down, Move to Top, and Move to
Bottom where the pane's rows have them, and the moves work as the pane's do. A card with one of those moves can also be
dragged by its row to a new place among its own project's cards in the same group, as a queued card can in Queued. The
line, the scrolling, Escape, and the drops that don't send anything work the same way. The line doesn't show over a
card of another project or another group. The drop moves the card at once, and runs `agent-desk list order <n>
--before <m>` or `--after <m>` against the card it landed above or below. When the store refuses, the card goes back
and a toast says so. The server refuses a drop for a row that left its group since its read.

Queued's heading has a Sort button at its right end, which sorts the start order in the store, as
[The pane](#the-pane) describes. Each of the other five headings has a Sort button while a shown project has two or
more of its issues in the group. It asks `Sort <group> by number?` in the heading. Then it runs `agent-desk list order
--reset` with the numbers of each such project's issues in the group, which lists them highest number first. Pressing
the rest of a heading still collapses its group.

A card shows its project on All, and its numbers, in columns of their own, so titles line up. Its issue's
number is gray, and its PR's is green after an arrow when it has one, as `#348 → #349`. A chore's PR shows its own
number alone. An issue in Queued or Working that an agent works or waits to work names its open review. So when you
send a review to the agent, its card keeps the review in the panel. An issue whose review closed or merged doesn't
name a review. Then the card shows a state such as `review` or `failed` as a badge, its title, and its issue's labels
in their GitHub colors. It shows why it waits, such as `waiting on #295`, as a note. A queued or blocked card shows the
note at the row's right end. A note that names a label, such as `serial` or `on hold`, shows as that label.

Chores close the list. Each chore's row shows:

- The model and effort it runs with.
- When it last ran and when it runs next.
- How its newest ten finished runs went, from the store's `runs` table: their average length and what became of their
  PRs.
- A box for how many times to run it, with Run and Loop. Loop runs it again each time a run ends.

A chore with runs queued shows how many, or that it loops, and a Stop button. A run that fails, times out, is stopped,
or is lost stops its chore's queue. A click on a chore's row, outside its buttons and inputs, opens the chore in the
panel, as its card in Queued does. The panel shows its days between runs and its last run, and its skill's `description`
as a lead paragraph. Then it shows the rest of its `SKILL.md` or command file as Markdown, with the path it comes from.
When the checkout has the project's `.agent-skills/<name>/PROFILE.md`, the panel shows it under `This project's
profile`. `/api/chore-text` reads these files. It finds the skill through `lib/chore_skills.py`, as `agent-desk chores
status` does, and shows that command's warning for a skill that Claude Code can't find. It answers 404 for a name that
the project's `chores.every` doesn't list.

Edit changes a chore's days between runs, a whole number from 1 to 365. Pause or Resume adds the chore to
`chores.paused` or takes it off. Either one asks for a confirm, then commits the change to `.agent-desk.json` on
`agent/chore-schedule`. The commit goes in the `../<repo>-chore-schedule` worktree that `agent-desk worktree
chore-schedule` makes. Either one then opens a review with `agent-desk review create`, titled like `Change the chore
schedule: audit every 3 days`. Changes made while that review is open add commits to it, and retitle it with
`agent-desk review edit`. The commit changes only those values and keeps the rest of the file's text. The new
schedule takes effect once the PR merges and the sync updates the main checkout. Until then the row shows the pending
value with the PR's number, as `every 7d → 3d in #52`, which shows the schedule review in the panel. When a `git` or
`agent-desk` step fails, the row shows its error. The server then removes the worktree and branch that the change
made, after running `worktree.teardown` there, or puts an open PR's branch back where origin has it.

Pressing a group's heading, apart from its Sort button, collapses the group. Needs Design, Backlog, and Ideas start
collapsed. `-` collapses all the groups, Chores included, and shows the list from its top. `j` and `k` don't step to any
card until a group opens. `+`, or `=` without Shift, expands them all. The page remembers both as it does a heading's
fold. All and each project's tab keep their own folds, so `-` on one tab leaves the others as they were. The page
remembers which groups it knew, so a group added since you last opened it, as Backlog was, starts collapsed too.

A search box at the list's top, which `/` focuses, filters the list. It keeps the cards whose title, number, project,
labels, state, note, runner, or group hold each word you typed, and opens each group with a match. Enter selects the
first card, and Esc clears the search.

The Detailed button after the search box's `/` hint switches the list between Compact and Detailed. Compact draws each
card on one line, and leaves out whole any label that doesn't fit the row. Detailed moves a card's labels, run kind, and
note to a second line that starts under its title. So long titles keep more room, and notes show in a list too narrow
for the note column. On that line a long note clips before the labels do, so the labels stay in view. A card without any
of them keeps one line. The page remembers the choice in this browser, and starts in Compact when there isn't one.

When a card is added, moved, or dropped, the rest of the list stays where it was in the list's box. The row under the
pointer holds still, or else the first row in view does. A change above the list, such as the header growing, moves the
list without scrolling it. A group's heading, Chores' included, sticks under the search box while
its rows scroll under it, until the next group's heading pushes it out. A stuck heading doesn't hold a row still, since
it stays put whatever moves above it. When you collapse a group from its stuck heading, the heading stays where it
showed. The keys stop a card they select below the search box and any stuck heading. On a narrow window, where the page
scrolls as one, the search box and the headings scroll with the list.

A GitHub sidebar at the right lists each place the desk touches GitHub and how it last went. The header's GitHub button
or `g` shows or hides it in the Runners sidebar's place, and the X after the failing count hides it. It has the Runners
sidebar's look: one table with a Project column on All, then Push and Status, and each project's rows in a group with
its chip on the first row.

- Each project that pushes to a host has a `main` row. It reads `matches origin` with the time of the last push. Or it
  says how many commits `main` is ahead, and why the push waits: for the next tick, retrying after a failure with the
  time left, or refused by `origin`.
- The project's `agent branches` row counts the branches that match `origin`'s copy and those that wait, with the time
  a push last sent one. It names any branch the last push failed to send, with git's reason.
- A project whose `host` is `none` doesn't have either row.
- The `backup` row shows once, last, without a project, since the backup covers all projects. It shows the time of its
  newest commit and its last push. On a machine whose backup repository doesn't have a remote, it shows `no backup
  remote`. When the last push or backup failed, it shows the error.

A healthy row reads in the muted tone of the header's notices, and a failing one in their warning tone. Status wraps,
so an error reads whole. While any shown row fails, the sidebar's head and the header's GitHub button count the failing
rows in the warning tone. The button shows the count whether or not the sidebar shows. The values come from state files
or `git` on this machine, and none come from GitHub. So the sidebar shows with the network down, and updates with each
read of the board, on a store event or the minute's reread. The row under Merging for `main` ahead of `origin` reads
the same state. On a window narrower than 1300 pixels the sidebar hides, as Runners does.

A History column at the right lists the reviews the store holds as merged for the shown projects over a span. Each
review sits under its issue's number when an agent's branch worked one. Each shows what the runs behind it cost. For
each agent, fix, or chore run that opened or updated the review, Claude Code's final result reports what the run would
cost at API list prices, and the column shows the total. `lib/run_log.py` records it on the run's row in the store's
`runs` table. A subscription doesn't bill that amount, and a run cut off at its time limit doesn't report one.

A span picker offers the last 24 hours, which is the default, 3, 7, or 30 days, or a custom range of whole days up
to 90. A line totals the merges, their runs, and the cost. Each heading sorts by its column, newest or largest first,
and again the other way. A search box at the column's top keeps the span's rows whose title, issue or PR number, or
project holds each word. The totals line then counts and adds up only those rows. Escape clears the search. A second
`/`, typed while the list's search box is empty, moves to this box and selects its text. The column shows 30 rows a
page.

A Number column between Project and Item draws each row's numbers the way the list's cards do. The issue's number is
gray, then an arrow, and the PR's number is green, as `#12 → #58`. A PR without an issue behind it, such as a chore's,
shows the PR's number alone. Each number links to its item on the page and shows it in the panel. So either one stays a
press away after the issue closes and its card leaves the list, and the Item column holds only the title. Pressing
elsewhere on a row selects its card when the list shows one. Otherwise it shows the PR in the panel as a card of its
own, open at its Review tab. When an issue is behind the PR, that card carries the issue too, so its page has the
Issue and Agent Log tabs that the list's card for the issue's review has. The row whose card the panel shows, however it was picked, has the list's selected look: an accent tint and a bar
on its left. The page remembers the span and the sort. The header's History button or `h` shows or hides the column in
the Runners sidebar's place, and the X after the span hides it. A window under 1300 pixels wide leaves the column out.

A run that the dispatcher didn't start doesn't record anything. So a review whose runs ended before the store recorded
results doesn't show a cost. Each agent run's row also holds its issue's labels when it started, and why it started:
`new`, `resumed` after a time limit cut it off, or `feedback` on a returning request. Its review's state says whether it
merged, so you can compare models and efforts by label and outcome.

A Chat at the right talks with a Claude Code session about the desk. The header's Chat button or the backtick (`` ` ``)
shows or hides it in the Runners sidebar's place, and the X after Clear Chat hides it. You ask about issues, reviews,
runs, the merge queue, or the machine, and it answers from the desk's live state. It reads `agent-desk issue` and
`review`, `agent-desk board`, `python3 lib/dispatch.py runs`, and `agent-desk merges status`. It runs
`/agent-desk:resource-report` and `/agent-desk:create-issue`. It acts on what you ask: it labels, comments, closes,
cancels runs, queues merges, and frees memory or files. Before anything it can't undo, such as deleting files, stopping
processes, merging, or closing a review, it says what it will do and waits for your yes. It never edits a checkout, and
it files an issue for a change to code. Each message carries the card you have selected, with its project and its issue
or review number, so "this" means that card. When the card changes between messages, the chat shows a marker such as
"Now looking at #12 in Acme". Enter sends, and Shift+Enter starts a new line. The reply streams in as it comes, with
each tool call on one short line, as the Agent Log writes it. A turn that fails, such as when Claude Code isn't logged
in, shows Claude Code's error once, as a red note, and a reload shows it the same way. Stop ends the reply. The chat doesn't send anything more
until the reply ends.

`web/chat.ts` runs each message as one turn of `claude -p` with `--output-format stream-json`,
`--include-partial-messages`, and `--permission-mode auto`. The turn runs in `agent-desk/chat` under the state folder,
never in a project's checkout, with a system prompt that describes the desk and these rules. The server starts the
turn itself, outside the dispatcher, so the memory gate never holds it, just as it never holds your own sessions. The
session's id stays in `agent-desk/chat.json` under the state folder. After a reload or a server restart, the chat reads
the conversation back from the session's transcript under `~/.claude/projects`. The next message continues it with
`--resume`. Claude Code compacts a long session itself. Clear Chat, after a confirm, forgets the id, and the next
message starts a new session. The server finds `claude` at `AGENT_DESK_CLAUDE`, then on PATH, then at
`~/.local/bin/claude`, since the page's systemd service runs without your shell's PATH. The turn's tools run
`agent-desk` from the server's checkout. The chat's requests pass the same check of the page's own user as the page's
other requests. A window under 1300 pixels wide leaves the column out, as it does the others.

The panel on the right shows the selected card the way GitHub shows an issue or a PR. The page keeps GitHub's layout
with a palette of its own: one hue per group at a shared lightness, light or dark with the system. The card's title and
number come first, with its buttons. Then come its state as GitHub labels it, such as Open or Merged, and who opened
it, with a PR's branches. Once the header scrolls out of view, a compact bar stays at the panel's top, as on GitHub. The
bar holds the state, the title, that line, and the buttons. The panel's X, or Esc, closes the card and leaves the panel
blank until you pick another.

An issue and its review show as one page with a tab for each conversation, so you read the issue's discussion apart
from the review's. The store keeps them as two items, and the page joins them. The header shows the issue's title and
number. Then it shows the review's state, its number, and its `wants to merge … from <branch>` line, with one set of
buttons. Descriptions and comments by an agent, including comments on diff lines, show the model the run reported and
the Agent Desk version that launched the run. Anthropic and OpenAI models show their provider's mark. What agent-desk
posts itself, as the author `desk`, shows agent-desk's icon. Other posts without recorded model metadata keep their
usual author and avatar. Your avatar beside the comment box opens a field for your name, which the web server keeps in
`web.json`. Your posts still read `you`, and their avatars show the name's first letter in place of `Y`.

The Issue tab shows the issue's description and its comments, oldest first, and counts the issue's comments. The Review
tab shows the review's description and its comments, and counts the review's comments. Each tab ends in its own comment
box, which posts to that tab's item. The Issue tab's box has the issue's Close and Close with Comment buttons. While the
issue is open, the box also has Send to Agent. That button sends the box's text to the agent and asks for a run of the
issue, or a discussion of an idea. An open or draft review's box has Send to Agent, which sends its text with the
unsent line comments. Line comments stay on Files Changed, and a note above the Review tab's box counts the ones
waiting unsent. A merged or closed review's tab doesn't have a box. It ends in a line that points to the Issue tab. An
agent's notes, such as the one naming the review it finished, post to both items, so they show on both tabs.

A card opens on the tab where it waits on you. A card in Needs You or Merging with a review opens on Review. Other cards
open on Issue, whether you click the card, step to it with `j` and `k`, or follow a link to it. The sidebar's
Development section lists the issue and its reviews, newest first, each with its state. Pressing an earlier closed or
merged review shows its description and comments on the Review tab, with its files and checks, and switches to that
tab. Pressing it again goes back to the open review. Pressing the issue goes back and switches to the Issue tab. An
issue without a review shows the Issue tab and no Review tab. A review without an issue, such as a chore's, shows the
Review tab and no Issue tab.

While the page shows a review, the sidebar's Time Worked section, after Runner, says how long agents worked on it, such
as `1h 12m over 3 runs`. It adds up the wall time of each run that started: the agent runs on its issue, the fix runs
on the review, and the run that reported it, such as the chore run that opened a chore's review. A run still working
counts up to now. A review that no run worked on, such as one a person opened, leaves the section out.

An issue that the store would [delete](#the-local-store), one without any work behind it, ends its sidebar with Delete
Issue. Delete Issue opens a dialog that asks you to type the issue's number, `#<n>`, before its Delete Issue button
works, since nothing brings the issue back. A delete closes the panel, and the board drops the issue's card.

The tabs are Issue, Review, Dependencies, Files Changed, Checks, and Agent Log, each where it applies. Review, Files
Changed, and Checks show with a review, Issue with an issue, and Agent Log with an issue or a running chore. A running
chore's page opens on its Agent Log, beside the line that says the chore is running. The tabs stay in view under the
compact bar as you scroll down the card. A tab you pick there shows from its top. On a window narrower than 900 pixels
the page scrolls as one, and the bar and the tabs stay at the window's top.

Files Changed shows each file's diff in a box that folds. The diffs come from `git diff <base>...<branch>` in the main
checkout: the branch's changes since it left its base, as GitHub's PR page shows them. A merged review's diffs come
from its merge commit, so they show after its branch is deleted. An imported PR that GitHub rebase-merged shows all the
commits the merge wrote, which the import counts. A moved file shows its old path and its new one, and a binary file
says it doesn't have a diff. A review whose branch is gone from the main checkout shows its record and comments, and
says its diff is unavailable. An imported merged PR whose merge never reached the main checkout is one such review. A
large diff, past 20,000 rows or 300 files, lists each file with its counts. It leaves out the lines of the largest
files, with a note that says so. A diff past 200,000 changed lines, or one that git can't hand over whole, lists its
files without lines and says it is too large to read.

On Files Changed the sidebar steps aside for a folder tree of the changed files, left of the diffs, as on GitHub. The
tree lists folders first and then files, by name. A chain of folders that each hold only one folder is joined into one
row, such as `inbox/hooks`. Each folder folds with its caret. Each file carries a mark for its status from `git diff
--name-status`: added, deleted, renamed, or modified. A renamed file's row has its old path in its title.

A click on a file opens its diff and scrolls its heading to just below the files bar. The tree marks the file until you
scroll, even when the file sits too near the end to reach the bar. Otherwise the tree marks the file whose heading has
reached just below the files bar. It updates the mark after each scroll and each change that moves the diffs, such as
Expand All, a folded diff, or another review. Over the last screen of scroll, that line slides down to the panel's
bottom. So the last files, which can't reach the bar, each take the mark in turn, and the last file holds it at the
bottom. A folded folder takes the mark for a file inside it. When the mark moves to a row outside the tree's view, the
tree scrolls just enough to show it, and never scrolls the page. A filter box above the tree narrows it to the paths
that hold its text.

The files bar holds the file count and Expand All and Collapse All. It stays in view under the tabs as the diffs
scroll. Its Wrap Lines button wraps a line wider than the panel onto the next row, under the line's text past its `+`
or `−` sign. It starts on, and the page remembers it across reloads. Turned off, each line keeps one row and the diff
scrolls sideways. The tree stays in view below it, beside the diffs, and scrolls on its own when it is taller than the panel. A
button in the files bar hides or shows the tree, and the page remembers that across reloads. A panel narrower than
760px hides the tree, and the button shows it above the diffs.

Checks shows the newest branch check of the review's head from the store. When the check got a second attempt, the tab
lists both, the first one on top, each with its number, its result, and its log. Each check's log from
`~/.local/state/agent-desk/checks/` shows in a box under its row, in the Agent Log's style, as soon as the tab opens.
A row with a log is a button with a caret that points down while the log shows. Clicking the row folds the log, and the
caret points right; another click opens it again. A folded log stays folded while the page stays open, across the
review's rereads. A check without a log has no caret and doesn't fold. A log longer than 600 lines shows its last 600,
under a muted line that counts the lines it left out, and the box's Open Raw link opens the whole log in a new tab.
While the check is queued or running, the box shows a Live badge, reads the log every 5 seconds, and follows its newest
line until you scroll up. Scrolling back to the bottom follows it again. The review reads again on the same beat, so the row's state flips when the check
ends. The box then reads the log once more for its last lines, and after that once the last read is a minute old.

An issue's Agent Log tab shows the issue's latest recorded Claude Code or Codex session, by transcript modification
time. It looks in `../<repo>-issue-<n>` and in each worktree that the "An agent started" notes name, on the issue and
on the reviews that fix it. A run on a review's feedback posts its takeover note on the review. In a pooled worktree,
which holds the sessions of every issue that ran there, it counts the Claude Code sessions those notes name and the
Codex sessions written while the issue held the worktree. **Copy Take Over Command** copies the matching CLI command and session ID. The log shows local
timestamps, and refreshes every 5 seconds while the agent works. The session's beat lines come from its file under
`~/.local/state/agent-desk/beats/`. They go among the agent's own lines by time, muted. So a long wait on a tool call
reads as the beats that `lib/agent_run.py` logged during it. Its crash lines go among them too, not muted.

A running chore's Agent Log tab shows the session of the chore's run the same way, with a Live badge, and refreshes on
the same beat. The run works on `agent/chore-<skill>-<time>`, so the tab looks in the worktree that has such a branch
checked out, a pooled one or the chore's own, at the sessions written since the run started. It shows the session the
run's row in the store records, or the newest of them before the row records one.

Descriptions and comments render on this machine through `web/markdown.ts`, so the panel reads with the network down.
Their `#123` references link to the page itself, while a section number such as `#5.2` stays text. A click shows item
123 in the panel, as a card of its own without buttons when the list doesn't have a card for it. A click with Ctrl, or a
middle click, opens the page at the item in a new tab. The number beside the title and a review page's Development links work the same way.

The task-list boxes in an issue's description take clicks, as on GitHub. A click rewrites that item's `[ ]` or `[x]` in
the stored description through `agent-desk issue edit`. It counts task items the way `marked` reads them, so a marker in
a code block never counts. The page sends the version of the description it shows. When the description has changed
since, the server refuses the click, puts the box back, and says why. Boxes in comments and review
descriptions stay disabled.

A failed or timed-out run's card, or the card of the review it worked, names the `journalctl --user -u <unit>` command
that prints its unit's log, with a Copy button. When the run worked an issue, the card points to the Agent Log tab.

A box under each tab's conversation writes a comment to the store as `you`. It has a Preview tab that the server
renders the same way, and Ctrl+Enter posts. A comment that mentions `@agent` goes in marked for the agent. A comment
sent to the agent always mentions `@agent`. On an open issue or a review, Send to Agent adds `@agent ` to the front of a
text without the mention, and the page shows the comment as stored. The mention and the button write the same comment,
so Comment on a text that mentions `@agent` sends it too. The server refuses Send to Agent on a closed issue and says
why.

A `## Decisions Needed` section, in a description or a comment, shows an answer form right under it. So you answer
without scrolling to the box at the bottom. The server cuts the body at the section in `web/decisions.ts`, and sends
the section as data beside the body's HTML. Each piece goes through the same sanitizer, and `web/app-decisions.js` draws
it. A section in the numbered layout gets a row per decision. The row has a button per lettered option, labelled with
the option's letter and short label, and ✅ on the agent's pick. It also has an Other field. A second press on a picked
option takes the pick back, and the picked option shows highlighted in the section's text. A section in the older
layout gets one text box. Under the rows, a note box takes free text. The form has Comment, and it has Send to Agent
wherever the box at the bottom has it. On a review, the form's Send to Agent also sends the unsent line comments.
Neither button works until the form has a pick, Other text, or a note. A merged or closed review's conversation
doesn't have a box, so it doesn't have a form either. Ctrl+Enter, or Cmd+Enter, in the note or an Other field presses
Comment, as it does in the box at the bottom. The form keeps its own draft, apart from the bottom box's. The
draft stays in place through redraws and a board refresh, and clears once it posts. It posts a comment such as:

```markdown
Answers to the Decisions Needed in [the description](#issue-body):

- **1B.** Overlay it
- **2.** Keep the old color for now.

Note text, when given.
```

The first line links the section by its anchor: `#issue-body` or `#review-body` for a description, and
`#comment-<id>` for a comment. A second section in the same body adds `-2`. A click on that link scrolls the
conversation to the section. The server reads each comment's first line to tie an answer back to its section. Once the
newest answer covers each decision, the section shows a muted line under its heading, such as
`You answered 1B, 2 · 5m ago`. Pressing that line scrolls to the answer. The form folds behind Answer Again. When an
answer leaves a decision open, such as when the agent adds one, the form stays open under that line. The form only
answers. The agent removes answered decisions on its next run, as `work-issue` describes.

A review's page is where you review it. Pressing a line's number in Files Changed, or the + beside it, opens a comment
box under that line of the new file. Add Comment, or Ctrl+Enter, saves a line comment with its `path` and `line`, and
the `head_sha` of the commit the diff shows. The server refuses a line comment in these cases:

- The review is merged or closed.
- The review's diff doesn't change the file.
- The head isn't one of the review's commits, which its branch holds and its base doesn't.

Each comment shows under its line, marked Not sent until Send to Agent sends it, with a Reply button that opens the box
again. A line's comments and box fit the width the diff shows, up to 820 pixels. They stay in view while a long line
scrolls the diff sideways. A comment made on an earlier head shows under the same line, moved past the lines that later
commits added or removed above it, from `git diff -U0` between the two heads. A comment can sit on a line a later
commit changed, or on a head git no longer has. It then shows as outdated in a box above the diff, with the four lines
of the file it was made on, ending at its own. A comment on a line the diff leaves out shows there too.

Comments are saved at once and don't start anything. Send to Agent sits beside the Review tab's Comment button, and over
the files while any comments wait. It posts the box's text and the line comments not yet sent as one comment with
`to_agent` set, quoting each by its file and line. Then the [dispatcher](#the-dispatcher) starts the agent for it. A
line comment made on an earlier head names that head and the line it sits on now, or says that a commit since changed
its line. The same write records the comment's id as each quoted line comment's `sent_in`. So a line comment counts as
sent only once a Send to Agent carried it, and the store refuses a send that quotes one already sent. An `@agent`
comment or an agent's own comment doesn't send any line comments. On a review whose branch is outside `agent/`, Send to
Agent doesn't send anything and says that no agent works that branch.

Each conversation ends at its comment box. An open or draft review's header, and the bar that stays at the top of the
panel, show Close Without Merging after the card's Merge, Fix, and Ready buttons. It has the danger style of an issue's
Close Issue. Close Without Merging, or `l`, asks you to confirm and closes the review, which starts its cleanup. Send to
Agent and Close Without Merging are each disabled while their request runs. A toast then says how it went, or why the
server refused. A merged or closed review doesn't have either button.

On an issue that Close Issue can close, the Issue tab's box also has GitHub's close button. It reads Close with Comment
once the box has text, and posts the text as the closing comment, in the same store write as the close. Beside it is a
choice of closing as completed, not planned, or duplicate. Duplicate shows a field for the original's number. Beside the
field it shows the original's title once the page reads it, or what is wrong. The button stays off until the field names
another issue of the project. The server checks the number again before the store closes the issue, with a
`Duplicate of #<m>` comment ahead of the box's text. The closed issue's header then says it closed as a duplicate and
links the original. A queued or waiting issue in Queued has the button too, so its box closes a queued duplicate in one
step. Any close cancels the agent requests that still wait for the issue and drops its Manual pick, as `agent-desk issue
close` does.

An idea's comment box has Send to Agent beside Comment. It posts the box's text as a comment sent to the agent, and the
footer says it asks the agent to discuss the idea without changing any code. The server refuses that comment on an
issue that isn't an idea.

Edit, beside the title in the panel's header, turns the title into a field with Save and Cancel. Enter saves and Esc
cancels. On an issue's page it edits the issue's title, even beside its review. On a review without an issue, such as a
chore's, it edits the review's own title. Edit in a description's header, open or closed, swaps the description for a
box holding its Markdown. The box has the comment box's Write and Preview tabs, Ctrl+Enter to save, and Esc to cancel.
Save waits until the text differs from the stored description, and an empty description saves. Edit reads the stored
text and the description's version from `/api/source`. Save posts to `/api/edit`, which writes through the store as
`you`. The server refuses these, and the box keeps its text, with a toast that gives the reason after the project's
name:

- A description that changed since Edit read it.
- An empty title, or one over 256 characters.
- A description over 65,536 characters.

After a save, the panel reads the item again and the list shows the new title. While an agent works or waits to work
the issue, a line under Save says the agent read the description when it started and won't see the edit. The line also
says that Send to Agent tells it.

The Labels section of the panel's sidebar has Edit beside its title. Edit opens a picker under the labels. It shows the
project's labels in their colors, with the ones the item carries pressed, and a box that adds a label the project
doesn't have. It edits the same item as the title's Edit. Pressing a label adds it or takes it off at once. The page
posts it to `/api/edit`, which writes it through `issue edit --add-label` or `--remove-label` as `you`. So a label such
as `backlog` or `idea` moves the card as that command does. The picker never offers to add the labels that the store
keeps as an issue's state: `agent-ready`, `in-progress`, `waiting`, `needs-design`, and `on-hold`. The card's buttons
and the agent's runs move those, and the server refuses them. An issue in the `needs-design` state shows `needs-design`
among its labels, pressed in the picker. Pressing it there takes it off at once through the store command that Designed
runs. The issue moves to Open, or stays in Backlog or Ideas when it's labelled `backlog` or `idea`. The server also
refuses a typed name that isn't on one line, is over 50 characters, or holds a comma, with a 400 and the reason in a
toast. Done or Esc closes the picker.

Each comment you wrote that didn't go to the agent has Edit in its header. That covers a comment in a conversation, and
a line comment in Files Changed until Send to Agent carries it. Edit opens the description's edit box on the comment's
Markdown, which it reads from `/api/source?comment=<id>`. Save posts to `/api/comment-edit`, which writes through
`comment --edit` as `you`. Save waits until the text differs and holds more than spaces. The server refuses a comment
that changed since Edit read it. It also passes on the store's refusal of a comment by someone else or one sent to the
agent. Either way the reason shows in a toast. An edited comment shows a muted `edited` after its time, with the edit's
local date and 24-hour time on hover. A Decisions Needed answer you edit ties to the section that its new first line names.

The header's New Issue button, or `i`, files an issue without a terminal. Its form fills the panel in place of the
selected card, as GitHub's new-issue page fills its page. The form has a project picker, a title, a Markdown body with
the comment box's Write and Preview tabs, a label picker, Parent and Blocked By fields, an Agent-Ready box, Create, and
Cancel. The project picker starts on the open project's tab. On All, it starts on the selected card's project, or on
the first project when no card is selected. You can pick any project.

When the form opens with an empty body, the body starts from the project's task template. `GET
/api/issue-template?desk=<id>` reads `.github/ISSUE_TEMPLATE/task.md` in the project's main checkout, without its YAML
front matter and HTML comments. When the project doesn't have one, it serves the create-issue skill's `## Problem`,
`## Done When`, and `## Notes` headings. Picking another project swaps the body for that project's template only while
the body is empty or still holds the previous template untouched, so text you wrote stays.

The label picker shows the project's labels in their colors, and you pick one with a press. You can also type a new
label's name to add it. The picker never offers `agent-ready` or `in-progress`, which the Agent-Ready box and an
agent's run set. The Agent-Ready box starts unchecked each time the form opens. When checked, it files the issue with
`agent-ready`, so the dispatcher queues a run at once. Parent takes one issue number, and Blocked By takes several, as
`#12, #15` or `12 15`.

Create waits for a title, and Ctrl+Enter anywhere in the form presses it. It posts to `/api/issue-create`. That files
the issue, its body, its labels, and its links in one store write through `lib/store_cli.py issue create --parent <n>
--blocked-by <n>...` as `you`, and answers 201 with its number. The server refuses these with a 400 and the reason:

- An empty title, or one over 256 characters.
- A body over 65,536 characters.
- A label that isn't a name on one line of at most 50 characters without commas.
- A parent or blocker that isn't a positive integer.

It refuses an unknown project with a 404. When the store doesn't hold a parent or blocker, the store's refusal comes
back with a 409, and the store doesn't file anything. The form keeps its text, and a toast gives the reason after the
project's name. After a create, the page reads the project's board, and switches to its tab when another project's tab
shows. Then it selects the new issue's card on its Issue tab and clears the form. Cancel, Esc, or the form's X closes
the form. The draft stays until a create or a reload, so `i` shows it again. While the form shows, picking a card or
stepping with `j` and `k` shows that card in its place.

Close an audit finding you reject as not planned, with a comment that says why, and the next audit learns a rule from
it.

Authors show as the store names them, `you`, `agent`, or `desk`, or by the login an import kept for someone else. In
place of a picture, each author's circle shows the login's first letter or digit on one of eight colors. A hash of the
login picks the color, so an author keeps a color everywhere, and the comment box shows yours. A comment that sent work
to the agent, in the conversation or on a line of a review's diff, shows a 👀 once the dispatcher asks for its run. Its
tooltip names the run. While such a comment waits for that answer, the panel reads the item again each time the store
moves, so the 👀 shows without a reload.

A sidebar shows the card's project, status, runner, labels, and its issue and reviews. It stays in view as the
conversation scrolls. Its Status shows a failing card's note, the check's first error, in red after a failed icon. It
shows any other note muted. Below the note, a Needs You card says how long it has waited on you, after a clock, with
the time it entered Needs You on hover.

An issue with a parent, sub-issues, or blockers gets a Dependencies tab. The tab's count is its open sub-issues and
blockers. The tab lists the parent, the sub-issues with how many are done, the issues blocking it, and the issues it
blocks. Each row shows the issue's state, its group in the list, how many of its own sub-issues are done, and its open
blockers. A row's arrow opens it into its own sub-issues and open blockers, so you can follow the tree down. Its title
selects its card when the list shows one, and otherwise shows the issue in the panel. Hide closed issues leaves only the
work left. The sidebar sums it up: the parent, the sub-issues done, and what blocks the issue.

On an open issue, the sidebar's Dependencies section shows even without links, and has Edit beside its title. Edit
lists the issue's blockers, each with Remove, and a box that adds a blocker by its number. Under them it shows the
parent with Clear, and a box that sets the parent by number. Each change posts to `/api/links` at once, which writes it
through `issue edit --add-blocked-by`, `--remove-blocked-by`, `--parent`, or `--remove-parent` as `you`, and answers
with the issue's relations. The panel shows them, reads every other issue's relations again, and the list shows the
new blocked-by badges once the server reads the board after the write. The server refuses a number that isn't one of
the project's issues, a blocker that is the issue itself, and a parent that is the issue or sits under it among its
sub-issues, which would make a loop. It answers 400 with the reason, which shows in a toast. Done or Esc closes the
editor.

In the list, an issue
with sub-issues shows a ring beside its title. The ring fills as they close, with how many are done, such as 6/13.
Clicking it opens the Dependencies tab.

Resting the pointer on a `#123` reference opens a hovercard, as on GitHub. So does resting it on a GitHub link to an
issue or a PR in a project the page shows. The hovercard shows the project and date, the state, title, and number, the
start of the description, and the labels. The panel reads each item from the store whenever it shows it, and at most
once a minute while it stays open. The label colors are the ones the server last read from the store for the board.

`agent-desk shots <review> <picture>...` saves each picture as a JPEG in
`~/.local/state/agent-desk/assets/<owner>__<repo>/`, named by the SHA-256 of its content. It shrinks a picture wider
than 2560 pixels to that width and keeps a narrower one at its own width. It records the picture in the store's `assets`
table, and prints Markdown that shows it from `/api/asset/<hash>`. With `--comment` it also adds that
Markdown to the review as a comment. The server serves each picture under its hash with a cache lifetime of a year,
since a changed picture gets a new hash. It answers 404 for anything that isn't a 64-character hex hash the store
holds. Each run of the command also deletes the pictures of reviews closed more than 30 days ago, except the ones it
just saved and the ones an open issue's or review's description or comment still links to. The server serves a picture
only when its real path, with symlinks followed, lies inside the assets folder.

Pasting a picture into a Markdown box on the web page, such as the New Issue form's description, a comment, or a
description's Edit, saves it the same way. The box puts `![Uploading image…]()` at the cursor, one line for each
picture in the paste, and swaps each for `![image](/api/asset/<hash>)` once its upload ends. A failed upload takes its
line out, and a toast says why. The page posts the picture's bytes as base64 in JSON to `POST /api/upload`, which goes
through the same origin, content-type, and own-user checks as the other writes. It takes PNG, JPEG, GIF, and WebP up to
20 MB, told apart by their first bytes, and answers 413 for a larger one and 415 for any other type. It saves the
picture through `lib/assets.py`, the same converter `agent-desk shots` uses, with no review, since the issue may not
exist yet. The 30-day cleanup never deletes a picture saved without a review.
The command doesn't need the network: it doesn't call `gh` or push anything. Some descriptions and comments imported
from GitHub point at a repository's `pr-assets` branch, where the command kept pictures before. They still show those
pictures while the branch exists, since the server reads them from the main checkout's copy of `origin/pr-assets`.

Keys drive the list:

- `j` and `k`, or the up and down arrows, step through the cards.
- The left and right arrows step through the open card's tabs.
- `o` or Enter shows the selected card in the panel, and opens the panel when you closed it. On a failed or timed-out
  run's card, it shows the Agent Log tab when the run worked an issue.
- `m` merges, and `f` fixes a PR.
- `a` labels an issue Agent-Ready.
- `s` starts a queued issue in Manual, and `z` unpicks one you started.
- `r` copies a stopped issue's Take Over command, and `e` continues its agent.
- `t` retries a failed run or continues a timed-out agent's, and `d` dismisses one.
- `c` closes an issue as completed, as Close Issue does.
- `v` moves a Needs Design issue to Open.
- `n` moves an idea, a backlog issue, or a queued issue to Open, and `b` moves an Open issue to Backlog.
- `u` unblocks a Blocked issue.
- `p` marks a draft PR ready for review.
- `x` cancels a Queued run request that waits.
- `w` pauses an agent at work on an issue, and `!` stops the command a stalled agent waits on.
- `q` resumes an issue on hold.
- `[` moves a queued or waiting issue up the start order, or moves an issue in Open, Blocked, Needs Design, Backlog, or
  Ideas up its group in the list order. `]` moves it down, `{` moves it to the top, and `}` moves it to the bottom.
- `l` closes the review shown in the panel.
- `i` opens the New Issue form.
- `\` shows or hides the Runners sidebar. `h` shows or hides the History column, the backtick (`` ` ``) the Chat,
  and `g` the GitHub sidebar, each in the Runners sidebar's place.
- `1` through `9` pick a tab.

`?`, or the button at the header's right, lists the keys under the sections Move Around, Issues, Order, Runs, Reviews,
Panels, and Confirm and Cancel. The sections flow into as many columns as the window fits. The list opens as a dialog
that holds the page's keys until it closes, so reading a key doesn't press it. `?`, Escape, or a click anywhere closes
it. Confirm and Cancel also lists
Ctrl+Enter, which comments, saves, or creates from the text box it's pressed in. The letter keys work in either case,
so `M` with Shift or Caps Lock merges as `m` does. Close Issue shows on issues without an agent at work or an open PR.
Those are the issues in Open, Blocked, Backlog, Ideas, and Needs Design, the queued and waiting ones in Queued, and the
stopped ones in Needs You.

An action that changes an issue, a run, or a review asks you to confirm. These are Merge, Fix, Dismiss, Agent-Ready,
Start, Unpick, Retry, Continue, Designed, Move to Open, Move to Backlog, Unblock, Ready, Cancel Run, Pause, Resume,
Close Issue, and Close Without Merging. Its key or button swaps the button for Confirm and Cancel. Press the same key
again, `y`, Enter, or Confirm to act, and Escape or Cancel to back out. Move Up, Move Down, Move to Top, Move to Bottom,
and Take Over, which copies a command, act at once.

Each press moves its card at once, and the server holds back its reads of the project's board while the command runs.
When a command fails, the page takes the move back and raises a toast after the project's name, such as "Acme: Couldn't
close #12." A command that works doesn't raise a toast, since its card's move shows it. A review's buttons and a chore's
schedule show the server's answer on their own. A toast's left edge gives its tone: green for an action that worked,
such as creating an issue, red for one that failed or that the server refused, and blue for a notice, such as a new card
or a copied command. Each button writes the merge queue or the store before its command returns, so the read after it
shows the move, Fix's included, as in the pane. A chore shows as starting, and stays in Queued until a slot takes it.
The page remembers the tab, each tab's collapsed groups, and the selected card. A new Needs you or Needs design card
raises a toast on the page. In place of the pane's Report button, the Resources view's Audit with Claude button asks the
Chat for `/agent-desk:resource-report`. The page's header gauges, at the right, add the GPU's use and free memory to the
pane's. They come from `nvidia-smi` on a machine with an NVIDIA card, and use the color thresholds of the CPU and RAM
gauges.

Pressing the gauges pill, titled "Show what uses the machine's resources", shows the Resources view in the panel in
place of the card, as the New Issue form does. It opens the panel when the panel is closed. The pill shows pressed
while the view shows. Pressing the pill again, Esc, the view's close button, or selecting a card closes the view. The
view reads `GET /api/resources` when it opens and every 10 seconds while it shows, and gives the time of its last
reading under its title in the header's form, such as `Updated 09:50 -0700`. It lists:

- **Memory**: the total, the memory free as `MemAvailable` reads it, and the share the dispatcher keeps for you
  (`lib/memory.py`'s `reserveGB`, such as 8 GB on a 64 GB machine). Then come what is free for runs above that, what
  running runs claimed and haven't taken up yet (Claimed by runs), the memory free less those claims (Free after
  claims), and the swap free. Free after claims is the free figure that a waiting run's reason gives. It must cover
  the run's need and the share kept for you. Each tile's tip says what it counts.
- **Agent-desk runs**: each active `agent-desk-*` unit, largest first. Each row gives the unit's kind, its project, and
  its issue, PR, or chore, linked to its card when the board lists one. It gives the unit's memory, swap, and CPU time
  from `systemctl --user show`, which count all the processes the run started, and its claim. The dispatcher's own unit
  shows under `dispatch`. The Claimed column shows what a run's [memory claim](#memory) counts for now. Its tip shows
  what the run claimed at start, its settle time or that it doesn't have one yet, and what the claim holds back beyond
  the memory the run's programs hold. A unit without a claim, such as the dispatcher, shows a dash. The Memory column
  counts file cache the kernel can take back. A claim compares against the memory the run's programs allocated
  themselves (anonymous memory). So a run can show several GB in Memory and still hold back most of its claim.
- **Waiting for memory**: each run and branch check the dispatcher holds at its memory gate, in all projects, with the
  reason it recorded, such as `memory: 5.3 GB free of 3 GB + 8 GB reserve`.
- **Everything else**: the 15 processes outside agent-desk's units that use the most memory and swap, from `ps` and
  each process's `VmSwap`. They're grouped by the program their command line starts with, so a browser's tabs count
  with the browser.
- **Temp files**: what `/tmp` holds, from `df`, since it is a tmpfs that sits in RAM and swap.

The endpoint reads `systemctl`, `ps`, `df`, `/proc`, the store's runs and checks, and the claims. It reads the claims
through `lib/memory.py claims`, the code the dispatcher's memory gate runs, and doesn't change anything. Freeing memory
is left to the Chat's `/agent-desk:resource-report`, which the view's Audit with Claude button runs. The button shows
the Chat when it's hidden, and sends the skill with the view's last figures. These are the memory free, the share the
dispatcher keeps for you, what is free for runs, what running runs claimed, the swap free, and each run waiting for
memory with its reason. So the report starts from what you saw. The Chat lists what uses the machine and what could be
freed, and frees only the items you name in your next messages. The button is disabled while the Chat replies, and its
title says so.

The page draws itself with Preact and `htm` from `web/vendor/preact-htm.js`, `htm` 3.1.1's standalone build from npm,
which doesn't need a build step. `web/app.js` draws the list and the chores, and handles the keys and the event stream.
It imports the rest from the modules beside it:

- `web/app-state.js` holds what the page shows and the presses that change it.
- `web/app-parts.js` holds the project chips, icons, and labels that several of them draw.
- `web/app-merging.js` holds Merging's rows.
- `web/app-item.js` holds a card's row in the list, and the Detailed button that shows a second line under each row.
- `web/app-drag.js` drags a card to a new place in its group, and `web/app-order.js` holds the Sort buttons on the
  groups' headings.
- `web/app-anchor.js` holds the list's rows still across a redraw.
- `web/app-header.js` holds the header and its mode buttons.
- `web/app-server.js` holds the header's Server button and its dialog, with the service's log and Restart.
- `web/app-usage.js` holds the header's billing and its popover, which sets the runner, the Claude model, the
  account, the weekly limit, the API key, and the monthly budget.
- `web/app-runners.js` holds the Runners sidebar, and `web/app-github.js` the GitHub sidebar.
- `web/app-detail.js` holds the selected card's panel, `web/app-log.js` the Agent Log tab, and
  `web/app-chore.js` a chore's skill and profile in that panel.
- `web/app-edit.js` holds the Markdown box that the comment boxes and Edit share, Edit's title and description, and
  the Labels picker. `web/app-links.js` holds the Dependencies section's Edit.
- `web/app-review.js` holds a review's files, line comments, and buttons, and `web/app-checks.js` its Checks tab.
- `web/app-decisions.js` holds a body's Decisions Needed sections and their answer forms.
- `web/app-history.js` holds the History column, and `web/app-chat.js` the Chat.
- `web/app-new-issue.js` holds the New Issue form, and `web/app-delete.js` Delete Issue and its dialog.
- `web/app-resources.js` holds the Resources view.
- `web/app-hovercard.js` holds the hovercards, and `web/app-help.js` the keyboard shortcuts dialog.

No module imports `app.js`, so the imports don't form a cycle. `web/app.css` styles the page. `web/app-header.css`,
linked right after it, styles the header and its project tabs. `web/app-detail.css` styles the selected card's panel,
`web/app-diff.css`, linked right after it, a review's Files Changed tab, `web/app-merging.css` Merging's rows,
`web/app-chat.css` the Chat, and `web/app-resources.css` the Resources view. `server.ts` serves the page's files by
name, and its tests check that it serves each file the page links and each module it imports.

`web/server.ts` keeps the desks, the store follower, the event stream, and the request handler. It imports the rest
from the modules beside it:

- `web/server-writes.ts` holds the JSON write routes, each `POST` under `/api/` except `/api/upload`. The request
  handler sends a request there only after the request passes the peer and origin checks and its body parses.
- `web/store.ts` opens the store read-only with `node:sqlite`. It reads the newest event id, the merged reviews, the
  runs' results, and the items, labels, links, comments, reviews, and checks that the panel shows.
- `web/history.ts` builds the History column's rows.
- `web/agent-log.ts` reads an issue's newest Claude or Codex session for the panel's agent log. It formats the
  session through `lib/agent_log.py`, and marks the beats `lib/agent_run.py` writes while the agent waits on a quiet
  tool call.
- `web/review.ts` builds the panel's previews, hovercards, and relations from those. It also builds a review's files
  and its line comments' places from the main checkout's git, serves pictures from that git, and posts comments and
  line comments through `lib/store_cli.py`.
- `web/issue-create.ts` files the New Issue form's issue through `lib/store_cli.py`, and reads the project's task
  template.
- `web/item-edit.ts` and `web/comment-edit.ts` write the page's edits of a title, a description, labels, a task box,
  and a comment through `lib/store_cli.py`.
- `web/issue-links.ts` writes the Dependencies section's Edit of an issue's blockers and parent through
  `lib/store_cli.py`, after its checks.
- `web/issue-delete.ts` asks `lib/store_cli.py` whether an issue would delete, and deletes one.
- `web/hold.ts` runs the hold controls, the slots, and each project's runner and model through `lib/hold.py`, and
  reads the weekly usage limit and Claude's last usage reading.
- `web/account.ts` reads and changes which account the runs bill, the API key, and its monthly budget, through
  `lib/account.py`, the script `agent-desk account` runs.
- `web/codex-usage.ts` reads Codex's account and rate limits from the `codex` command's app server, at most once a
  minute, for the header's billing.
- `web/chores.ts` starts and stops chores, counts their stats, and opens the schedule reviews.
- `web/chore-rename.ts` renames a chore through the schedule review that the page's controls use. The server doesn't
  import it: `agent-desk chores rename` runs it as a script.
- `web/chore-text.ts` reads a chore's skill and profile for the panel.
- `web/card-actions.ts` carries out a card's buttons and a review page's buttons.
- `web/chat.ts` runs the Chat's turns and reads its transcript.
- `web/resources.ts` reads what uses the machine's memory, for the Resources view.
- `web/peer.ts` checks that a request comes from this user's own page.
- `web/code.ts` tells when the checkout's server code differs from the code the running server loaded, for the
  header's restart notice.
- `web/web-service.ts` tells whether the server runs as `agent-desk-web.service`, and reads that service's journal
  and restarts it for the Server dialog.
- `web/state.ts` holds what they share: the desks and the host that runs programs.
- `web/log.ts` writes the failure entries the server logs to its stderr.

`web/markdown.ts`, which `web/review.ts` calls for each body, renders GitHub-flavored Markdown with `marked` from
`web/vendor/marked.esm.js`. It cuts the HTML to an allow-list of tags, attributes, and `http`, `https`, and same-origin
addresses, since a body that ran script on the page could press its buttons. `web/decisions.ts` cuts a body at its
Decisions Needed sections through the same renderer, and reads an answer comment's first line. The server runs its
programs without `GH_REPO`, which a run sets to its own project. So each desk's commands read the project of the desk's
main checkout, even when an agent starts the server inside a run. It also runs them without `AGENT_DESK_RUN` and
`AGENT_DESK_AUTHOR`, so the store stamps what the page writes as `you`.

The server and the pane read the same board from `inbox/hooks/board.ts`, and share the modules beside it:

- `moves.ts` redraws the board the moment you press a button.
- `actions.ts` runs what the buttons do.
- `load.ts` reads the machine's load.
- `notes.ts` reads the notes agents post on an issue.
- `units.ts` draws the runs the dispatcher holds, and says how long a run has left.
- `run.ts` holds the store reader, and the helpers the others run programs with.

None of them imports Claude Code or Node. The server and the pane each pass a host that runs programs, tells the time,
and keeps a few values. Each row carries its text, which the pane draws, and the parts that the page draws.

While a page is open, the server samples the machine's load every 10 seconds, and reads the store's newest event id
every half second. When the id moves, the server reads the projects file again, and the boards of the projects whose
events came since its last read. It pushes them to the open pages over `/api/events`, so a press on the page or a
command in a terminal shows within a second. On the same tick it checks when `lib/hold.py` last saved `hold.json`.
When `agent-desk hold`, `agent-desk resume`, or `hold.py` changed the mode or the picks, it reads the boards again. So
each queued issue's Start button and note follow the mode the header shows. Once a minute it also reads the projects
file and the boards again, so a project you add shows, and a run's age and time left move without an event.

Each state the server sends carries the event id that its boards were read after, as its server-sent event `id`. The
page holds one stream. EventSource retries a dropped one with the last id it saw. Once it gives up, the page opens a
new one with `?after=<id>`. The server's boards may be older than the store, as they are in a server that just
started. Then the first state waits for them to catch up, so the page never draws a board older than one it showed.
Each move you make on the page reads its project's board at once. With no page open, the server doesn't read anything.
When a board couldn't be read, the server shows why above the projects. It says so there when it can't read the store,
and logs the first error of each streak. When another file replaces the store, the server opens it again and reads
that file's events from the first one. Each project's board is one read of the local store, which gives the label
colors and the chore PRs' states with it. Each label keeps the color that `agent-desk import` copied from GitHub or
that `agent-desk label edit` gave it. Other labels take a color hashed from their name. The server keeps the failed
runs you dismiss in `~/.local/state/agent-desk/web.json`, apart from the pane's.

The server queues merges, marks reviews ready, closes them, and writes comments to the store as you. Any page in your
browser can send requests to this machine. So the server listens on 127.0.0.1 only, and refuses these requests:

- A request whose Host header names anything but the server itself.
- A POST from any other origin.
- A POST that isn't JSON.

No other page may frame it. Any account on the machine can reach 127.0.0.1 and send those headers itself, so the server
answers only your own processes. When it accepts a connection, it finds the connecting socket in `/proc/net/tcp`. It
refuses each request on that connection with 403 when another uid owns the socket, or when the table doesn't list it.

The page doesn't load scripts from elsewhere, and loads pictures only from itself. It drops scripts, styles, and event
handlers from the HTML the server renders before showing it. A description or comment shows only the pictures the
server serves, such as the repository's own screenshots. Any other picture, such as an imported GitHub attachment,
shows as a link with its alt text, so opening an item doesn't fetch anything from another host. A click on a picture
the server serves opens it over the page at its natural size, shrunk to fit the window. Right and Left, or the arrow
button on each side, show the next and previous picture of the item's open tab. They go through its description and
comments in page order, around from the last picture to the first, and skip a picture in a closed `<details>`. A tab
with one picture shows no arrows. Escape, the close button, or a click beside the picture closes it, and the page
scrolls to the picture last shown. A Ctrl-click, Cmd-click, or middle-click opens a picture in a new tab instead. A
picture inside a link the author wrote follows that link.

## The local store

`lib/store.py` keeps issues, reviews, comments, runs, and events for all projects in one SQLite database,
`~/.local/state/agent-desk/desk.sqlite`. The [dispatcher](#the-dispatcher) reads it and records its runs there.
`agent-desk work-issue`, `agent-desk work-pr`, `agent-desk clean`, and `agent-desk release` read and write their issues,
reviews, and notes there. The pane and the page build their board from it, and the board's buttons act on the store
through `agent-desk`.

The `Store` class in `lib/store.py` inherits methods from these modules:

- `lib/store_import.py`: the import methods.
- `lib/store_checks.py`: the branch and check methods.
- `lib/store_runs.py`: the run methods.
- `lib/store_gpu.py`: the GPU call records.
- `lib/store_board.py`: the board read.

`lib/store_schema.py` holds the migrations, the values the status columns take, and the time format. `lib/store.py`
imports the names of these six modules back, so a caller imports only `store`.

`agent-desk issue` and `agent-desk review` read and write the store through `lib/store_cli.py`, the store's command
line. They take the verbs and flags that the scripts pass to `gh`:

```bash
agent-desk issue create --title "Add a store" --body-file body.md --label serial:web --blocked-by 12
agent-desk issue list --label agent-ready --json number,labels | jq '.[].number'
agent-desk issue list --state all --since 2026-11-12T09:30:00Z
agent-desk issue list --state all --search "merge queue in:title"
agent-desk issue edit 14 --add-label in-progress --remove-label agent-ready
agent-desk issue close 16 --duplicate-of 14 --comment "Same bug as the store's."
agent-desk review create --branch agent/issue-14 --title "Add a store" --draft --fixes 14
agent-desk review view agent/issue-14 --json number,isDraft,headRefOid
agent-desk review list --merged-since 2026-11-13T00:00:00Z --json number,mergedAt,additions,deletions,changedFiles
agent-desk review diff 15
agent-desk review checks 15 --watch
agent-desk review merge 15 --sha "$(git rev-parse main)"
```

`agent-desk issue list --search <text>` finds the issues with the text, as one phrase, in the title or the body. As in
GitHub's search, the words `in:title`, `in:body`, and `in:title,body` say where to look and aren't part of the phrase.

`agent-desk issue close <n>` closes an issue with `--reason completed`, the default, or `not-planned`. It posts
`--comment` or `--comment-file` in the same write. `--duplicate-of <m>` closes the issue with the reason `duplicate` and
posts `Duplicate of #<m>` before the comment. It also stores a `duplicate` link from the issue to `#<m>`, which the
issue's page reads to link the original. The command refuses and writes nothing when `#<m>` isn't an issue of the
project or is the issue itself. A close ends the agent requests that still wait for the issue as `cancelled`, through
`cancel_waiting` in `lib/run_control.py`, the function `unqueue` uses. Then it drops the issue's Manual pick, so a
reopened issue waits for Start again. A run that already works the issue keeps working. `agent-desk issue reopen <n>`
drops the `duplicate` link.

`agent-desk review list --merged-since <time>` lists the reviews merged at or after a time or a date. `--since` still
filters on creation. `--merged-since` lists merged reviews without `--state`, and refuses `--state open` or `closed`.
`mergedAt` is the time a review merged, or null for one that hasn't merged.

`agent-desk review diff <n>` prints a review's patch as `gh pr diff` does. `lib/review_diff.py` builds the patch from
git in the project's main checkout:

- For a merged review, the patch is its merge commit against its first parent, or the commits of a rebase-merge.
- For any other review, the patch is its branch since it left its base. Once the branch is gone, the patch uses the head
  the review recorded.

`--json additions,deletions,changedFiles` counts the same span. Only those fields run git, and each one is null when git
can't read the span.

`agent-desk label edit <name> --color <hex>` gives a label its color, such as a label created on this machine that would
otherwise take a hashed color. `agent-desk label list` prints the project's colors. The next import replaces a project's
colors with GitHub's, which drops the color of a label GitHub doesn't have.

`agent-desk label delete <name>` removes a label from the project's list, so the new-issue form and the label pickers
stop offering it. It refuses while an issue or review carries the label, open or closed, and names them. It takes
`--yes`, as `gh label delete` does, and deletes without asking either way. The store records a `label-deleted` event.
A project you reimport doesn't need it: the import drops a label deleted on GitHub.

`--json` takes a comma-separated list of fields and prints them under the names `gh` uses, such as `labels[].name`,
`comments[].body`, `headRefName`, and `closingIssuesReferences`. A script that passed `--jq` to `gh` pipes the output to
`jq` instead.

`issue view` and `review view` exit 4 for an item the store doesn't have, and 1 when the read fails, so a script can
tell the two apart.

The project is `--repo <owner/repo>`, or else `GH_REPO`. Without either, it's the project that the `origin` of the
command's checkout names, when `origin` is a host address. A checkout whose `origin` is a path, or that has no remote,
takes the project that `~/.config/agent-desk/projects` records at the checkout or at its main checkout. That's how a
worktree of such a project finds its project, and so do the pane and the web page, which run `agent-desk board` in the
project's checkout. A project renamed on GitHub needs `agent-desk project rename` to move what the store and the state
folder hold to the new name, as [Renaming a project](#renaming-a-project) describes.

The store follows these rules:

- **Numbers.** Issues and reviews share one sequence per project. An item created with a number keeps it. A new item
  takes the number after the highest the project ever held, so a deleted issue's number never names another item.
- **Deletes.** `issue delete <n> --yes` deletes an issue filed by mistake, in one write. It cancels the agent requests
  that wait for the issue, and removes its labels, its comments, and its links in both directions, such as another
  issue's `blocked by` or `parent`. It also removes the issue, writes an `item-deleted` event, which the dispatcher
  reads as it reads a link's removal, and drops the issue's Manual pick. Without `--yes`, the command prints what it
  would remove and doesn't change anything. The store refuses to delete an issue with work behind it, says why, and says
  to close the issue instead. An issue has work behind it when a review fixes it or is on its `agent/issue-<n>` branch,
  when the main checkout has its branch or worktree, when an agent run works it, or when it has sub-issues.
  `projects.next_number` stays, and so do the events from before the delete.
- **State.** An issue's workflow state is one value: `open`, `queued`, `in-progress`, `waiting`, `needs-design`,
  `on-hold`, or `closed`. `--json status` prints it, and the `state` field prints `OPEN`, `CLOSED`, or `MERGED` as `gh`
  does. The labels that name those states on GitHub still work in `--add-label`, `--remove-label`, and `--label`.
  `agent-ready` names `queued`, and the other states go by their own names. In those flags, the labels move or match the
  state, and they don't appear in `labels`. The labels that group work, such as `serial:web` and `benchmark`, stay
  labels.
- **Links.** `--parent` makes an issue a sub-issue, and `issue edit --remove-parent` takes it out from under its
  parent. `--blocked-by` and `--add-blocked-by` name its blockers, `--remove-blocked-by` drops one, and a review's
  `--fixes` names the issues its merge into main closes. A create files the item with its labels and links in one
  transaction, so a create whose link fails doesn't file anything, and an edit's changes and links share one
  transaction the same way. The store refuses a blocker or parent that isn't one of the project's issues, an issue
  that blocks itself or is its own parent, and a parent that sits under the issue among its sub-issues, since that
  makes a loop. A cycle of blockers between different issues passes, and the start order sorts its members by number.
  `agent-desk import` writes GitHub's links without these checks.
- **Checks.** `review checks` reads the `checks` rows of the commit that the review's branch points at in the main
  checkout, and counts the newest row of each name. It exits 0 when they passed, 1 when one failed, and 8 while one is
  queued or running or before any has started. With `--watch`, it prints each change and returns once no check waits. On
  an open draft whose head has no check, `--watch` first asks for one, as [Branch checks](#branch-checks) describes. It
  gives up after five minutes without a check. In a project whose `.agent-desk.json` doesn't set a `test` command, it
  returns 0 at once.
- **Events.** Every write appends rows to `events` in its own transaction, so a reader learns of a change by watching
  the newest event's id, as the web page's server does. An import is the exception, since it writes one event for the
  whole run. Once a write with events commits, it saves the newest id in `desk.sqlite-event` beside the database. That
  file serves a reader that doesn't open SQLite, such as [the pane](#the-pane). Each save reads the id and replaces the
  file under a lock on `desk.sqlite-event.lock`, so the file's id never goes back.
- **Run results.** When a run's agent finishes, `lib/run_log.py record` stores what the agent reported on the run's row,
  which `AGENT_DESK_RUN` names, with a `run-result` event. It stores the model and effort, and the minutes, turns, and
  cost from the stream's `result` event. It also stores the review the run opened or updated, an agent run's issue
  labels, and why the run started. As each of the run's [GPU calls](#gpu-slots) ends, the row's `gpu_queued` and
  `gpu_held` add the minutes the call queued and held. `lib/run_log.py import` copies the runs of the log kept before
  the store, as [Chore history](#chore-history) describes.
- **Privacy.** Opening the store creates the state folder with mode 0700. The folder is `~/.local/state/agent-desk`, or
  `agent-desk` under `XDG_STATE_HOME`. When group or others can enter the folder, opening the store narrows it to 0700.
  The folder's mode guards the database, check logs, snapshots, screenshots, and the rest of what's under it, so the
  files keep the umask's modes. Opening the store leaves the folders above it alone. `agent-desk doctor` warns about a
  state folder that group or others can enter.
- **Writes.** The database runs in WAL mode with a 5-second busy timeout. Each write opens with `BEGIN IMMEDIATE`, so
  concurrent writers wait for each other. A writer that holds the lock longer, such as a backup or a migration, makes
  a write give up with `database is locked`. Start's move of an issue up the start order and `lib/run_log.py`'s writes
  of a run's session and result try again through `store.retry_busy`, after 1, 2, and 4 seconds. When the last try
  fails, each writes one line to stderr naming the write it lost and the error. A run's scripts ignore the failure,
  so the run goes on.
- **Versions.** `PRAGMA user_version` holds the schema's version. A process whose code is older than the database reads
  it and refuses to write. Each write checks the version again, so a service that outlives an update stops writing.
- **Migrations.** The first process to open the database with newer code migrates it. When the database doesn't exist,
  that process creates it. For the live database, `~/.local/state/agent-desk/desk.sqlite` in the account's home, only
  the installed checkout's code does either. The installed checkout is the one that `agent-desk` on `PATH` links into,
  or the one that `AGENT_DESK_INSTALLED` names. `agent-desk dispatch install`, `web on`, `chores on`, and `backup
  install` write that variable into their units, since a unit's `PATH` may lack the command. `./install.sh` sets it in
  the units that exist, and the dispatcher passes it to the units it starts. Code from a worktree stops with an error
  that names the database, the checkout, and the fix. It doesn't stop when it runs with its own `XDG_STATE_HOME` or
  opens a database by its path, as the tests do.
- **Read-only commands.** These commands open the database with `mode=ro`:
  - `agent-desk board`.
  - `issue view`, `list`, and `delete` without `--yes`.
  - `review view`, `list`, `diff`, and `checks`.
  - `queue order` and `list order` without a move.
  - `lib/dispatch.py runs`, `chore-runs`, and `stop --dry-run`.

  They never create, migrate, or write the database, and they don't set a journal mode. They read an older database as
  far as its tables allow, and read a missing one as empty.
- **Start order.** A project's `queued` and `waiting` issues hold places in one start order, `items.rank`, and so does
  an issue in another state while its follow-up or discussion waits, as [the dispatcher](#the-dispatcher) describes.
  `agent-desk
  queue order` prints the order one issue a line, with each issue's place, number, status, and title. `issue view --json
  position` prints an issue's place counting from 1, or null for an issue outside the order. `queue order <n> --up`,
  `--down`, `--top`, `--bottom`, or `--to <place>` moves issue n and writes a `queue-moved` event. `--to` with a place
  past the end moves the issue last. The command refuses an issue without a place. The backup leaves ranks out, so a
  restored or imported queued issue without a rank joins the end, by number.
- **Sorted start order.** `queue order --sort` rewrites a project's start order in two tiers and prints it as `queue
  order` does. It writes one `queue-sorted` event, or nothing when the order is already sorted. It doesn't take an issue
  or a move.
  1. **Startable:** by number, the issues whose blockers, in the queue or outside it, have all closed. For each of an
     issue's serial groups, no other issue in progress holds the group, and no issue earlier in this tier is in the
     group.
  2. **Gated:** the other issues. Each one comes after the queued or waiting issues that block it, and they go by number
     where blockers don't decide. The members of a cycle of blockers sort by number among themselves.

  A sort sets each place once. An issue that enters `queued` or `waiting` later joins the end, and a move changes a
  place as before. `lib/start_order.py` holds the sort.
- **List order.** A project's issues also hold places in one list order, apart from the start order. It lives in
  `items.list_rank`, with the higher value first, and the board lists Open, Blocked, Needs Design, Backlog, and Ideas in
  it. `agent-desk list order` prints the open issues outside the start order in list order, as `queue order` prints.
  `board --json` gives each one its `listPosition`, counting from 1.

  An issue takes the top place when it is filed. It takes the top again whenever a write changes its workflow state,
  adds or removes its `backlog` or `idea` label, or adds or removes a `blocks` link onto it. So Move to Open, Move to
  Backlog, and Unblock put the issue first in the section it enters. An issue whose blocker closes keeps its place.

  The store doesn't know the sections. So `list order <n> --before <m>` or `--after <m>` moves issue n next to issue m,
  and `--top` or `--bottom` moves it first or last in the project. Each of these moves writes a `list-moved` event.
  `--reset <n>...` takes the places the named issues hold and deals them back out among those issues, highest number
  first, with a `list-reset` event. A change that leaves the order as it was doesn't write anything. Each command
  refuses a closed, queued, or waiting issue, a review, or a number that doesn't name anything.

  The migration gave each issue its number as its place. A read-only store on an older database lists by number, highest
  first. The backup leaves the list order out, so a restored issue takes its number.
- **Line comments.** `review comment --path <file> --line <n>` comments on line n of the file, on the review's new side.
  `--head-sha` names the commit the comment was made on, and defaults to the review's newest head. Issues don't take
  line comments.
- **Comment edits.** `issue comment <n> --edit <comment> --body-file <file>`, or the same on `review`, replaces a
  comment's body. It sets the comment's `edited_at`, which `--json comments` prints as `lastEditedAt`. It writes a
  `comment-edited` event, which doesn't start a run, even when the new body mentions `@agent`. `view` prints each
  comment's id beside its author. The store refuses to edit a comment whose author isn't the writer, as **Authors**
  names them, so you edit only your comments and an agent edits only the agent's. It also refuses a comment sent to the
  agent, on its own or quoted by a Send to Agent, since that comment records what the agent read. An edit by the agent
  or the desk needs `--note <what changed>`, and your edit can take one too. The store adds the note to the body as
  `**Edited <date> <time> UTC:** <note>`, above the closing lines that agent-desk signs a comment with. That way the
  comment itself says what changed. `--edit` doesn't take `--to-agent`, `--quotes`, `--path`, `--line`, or `--head-sha`.
- **Pictures.** `issue view` and `review view` end with a `Pictures:` section that lists each picture the description
  and comments link to at `/api/asset/<hash>`, once, in the order the links first appear. Each line holds the hash and
  the picture's file from the `assets` table, or `missing` when the table doesn't hold the hash or the file is gone.
  An agent opens the files with its Read tool. `--json pictures` prints the same list as `hash` and `path`, with a
  null `path` for a missing picture. An item without such links has no section and an empty list. Links to GitHub's
  `pr-assets` branch, as imported items carry, aren't listed.
- **Authors.** A comment or event written inside a run, where `AGENT_DESK_RUN` is set, carries the author `agent`. One
  from agent-desk's own scripts carries `desk`, and any other carries `you`. The scripts write through `desk_store` in
  `lib/common.sh`, which records `desk` even inside a run. So a note in the store doesn't need the hidden `<!--
  agent-desk -->` mark that agent-desk's GitHub comments carry.

### Importing from GitHub

`agent-desk import <owner/repo>` copies a GitHub project into the store, and each issue and PR keeps its number. The
[cutover](#cutover) uses it to import one last time before the desk stops reading GitHub. `lib/import_github.py` holds
all the GitHub names, so an importer for another host can sit beside it. The import copies:

- the issues and PRs, open and closed, with their titles, bodies, timestamps, and labels, and the color of each of the
  repository's labels, which the web page draws. A PR becomes a review with its head branch, base, head commit, draft
  flag, and merge commit. For a rebase-merge, the review also records how many commits the merge wrote onto the base.
  GitHub doesn't name the merge method, so a merge with one parent counts as a rebase when its commit repeats the
  message and author date of the PR's last commit, or is that commit. Rerun the import to count the rebase-merges of PRs
  imported before the import counted them.
- the workflow labels as the state: `agent-ready` as `queued`, and `in-progress`, `waiting`, `needs-design`, and
  `on-hold` as themselves. An open issue with several of these labels takes the first of `in-progress`, `needs-design`,
  `waiting`, `on-hold`, and `agent-ready`.
- issue and PR comments, review summaries, and review line comments, each with its GitHub id. A line comment keeps the
  line and commit that GitHub shows it at. Once later commits outdated it, it keeps the line and commit it was written
  on. A line comment counts as sent, since the agent read it on GitHub.
- sub-issues as `parent` links, blockers as `blocks` links, and the issues a PR closes as `fixes` links. Links to
  another repository's issues stay behind.

A comment that ends with agent-desk's mark takes the author `desk` when it opens the way the desk's own notes do, such
as "An agent started on". Otherwise it takes `agent`. Other text from your account takes `you`, and anyone else's keeps
their login. Only a comment from you that mentions `@agent` imports as sent to the agent, so another account's `@agent`
comment arrives as an ordinary comment. Pictures keep their GitHub URLs.

The import reads issues and PRs one GraphQL page at a time, and reads the repository's label colors and comments 100 to
a REST call. It writes each page as it arrives, without events, and then writes one `imported` event for the run. A
rerun adds what's new and updates what changed, and doesn't copy anything twice. When a read fails partway, the import
keeps what it wrote, prints what it added, and exits non-zero with GitHub's message. A full import of a project with
about 2,000 items and 3,300 comments takes under a minute. It costs about 64 GraphQL points of the 5,000 an hour, and 35
REST calls.

`review merge` records a merge that already happened. It doesn't run a git command.

### Cutover

`agent-desk cutover <owner/repo>` makes the local store a project's tracker for good. `agent-desk cutover --all` does it
for each project in `~/.config/agent-desk/projects`, one after another. The cutover takes each project's main checkout
from that file alone, and stops when the checkout's `origin` names another repository. `lib/cutover.py` refuses to start
unless the project is on Hold, with no run working and an empty merge queue, and says to run `agent-desk hold
<owner/repo>` first. Then it takes these steps in order and prints each one. It stops at the first failure and names the
step:

1. **import**: imports the project one last time, as `agent-desk import` does.
2. **reviews**: checks each open GitHub PR from one of the project's own `agent/` branches. The PR needs an open review
   in the store, and its branch in the main checkout must hold every commit of the PR's head. The step fetches a branch
   the checkout lacks. It stops with a list when a PR doesn't have an open review, or when GitHub holds commits the
   local branch lacks. The list gives the command that updates the branch, or the worktree to pull it in when the branch
   is checked out there.
3. **statuses**: checks that each open issue GitHub labels `in-progress`, `waiting`, `needs-design`, `on-hold`, or
   `agent-ready` has that state in the store, and prints how many open issues hold each state.
4. **record**: records the cutover in the store as a `cutover` event. The store is the project's tracker from here on.
5. **agents**: adds a line that names `agent-desk issue` and `agent-desk review` to the Agent desk section of the
   project's AGENTS.md, or its CLAUDE.md, and commits it in the main checkout. In some cases the step doesn't change
   anything and prints the line for you to add: when neither file has the section, when the file has uncommitted
   changes, or when the checkout is off `main`, has staged changes, or has a merge, rebase, cherry-pick, or revert in
   progress. The line wraps at 120 columns with a two-space hanging indent, the way agent-desk's own AGENTS.md wraps.
   When the commit fails, such as when a pre-commit hook rejects it, the step puts the file back as it was, prints the
   line for you to add, and goes on to the next step. A rerun skips the step once the section names `agent-desk issue`.
6. **workflows**: disables the agent, agent-cleanup, chores, fix, and test workflows on GitHub, leaving their files.
7. **pulls**: comments on each open GitHub PR from an `agent/` branch with the number of its open local review, and
   closes the PR. The branch stays. Other open PRs, such as a person's, a bot's, or a fork's, stay open on GitHub, and
   the summary lists them.
8. **issues**: leaves Issues as they are on GitHub, so the issues there stay readable and links to them keep working.
   The desk reads only the store from here on, so an issue filed on GitHub after the cutover doesn't reach a board. With
   `--issues-off`, the cutover turns Issues off on the GitHub repository. That hides the issues without deleting them,
   and links to them return a 404.

The GitHub changes come last, so a failure before them leaves GitHub as it was. A project whose `host` is `none` skips
the steps that read or change GitHub.

A rerun finishes a cutover that stopped partway. Once the cutover is recorded, a rerun skips the import and the checks.
Each later step skips what it finds done, so a disabled workflow stays disabled, Issues already off stay off, and a PR
that already has its pointer doesn't get a second one. Each GitHub change records its intent in the store before the
call and its result after it. So when a killed run made a change without recording its result, a rerun records the
change, and the undo reverses it too.

The import doesn't write `comment-added` events, so the dispatcher doesn't ask for a run for an imported comment that
mentions `@agent`. The cutover leaves `host` in `.agent-desk.json` alone, so a project that still pushes `main` to
GitHub keeps `github`.

`--dry-run` opens the store read-only. It refuses a store whose schema is older than the code's, since only the
installed agent-desk migrates it. It reads GitHub and the store, prints each step it would take, including why it would
refuse, and doesn't change anything.

After the last project, the cutover restarts the dispatcher when its service runs. It says how to restart the web page's
service and the backup timer on the new code, or how to turn on either one that is off. It leaves alone a web page you
run from a terminal. It ends with a summary of what changed on GitHub, what the store holds, and what's left for you.

On cutover day:

1. Run `agent-desk hold` and let the runs finish and the merge queues empty.
2. Tag `main` as `pre-local-desk`, and merge `local-desk` into `main`.
3. Run `agent-desk cutover --all --dry-run`, then `agent-desk cutover --all`.
4. Turn on the dispatcher and the backup timer with `agent-desk dispatch install` and `agent-desk backup install` if the
   summary says they are off, and run `agent-desk resume`.
5. Create, start, merge, and back up one issue as a check.

Rehearse first against a scratch project with a scratch remote.

`agent-desk cutover --undo <owner/repo>`, or `--rollback`, turns Issues back on when the cutover turned them off. It
enables the workflows the cutover disabled and reopens the PRs it closed. It also lists the issues and reviews filed in
the store since the cutover, which `agent-desk issue list --state all --since <time>` and `agent-desk review list
--state all --since <time>` print too. Refile them on GitHub by hand. A refiled item takes a new GitHub number, since
GitHub's counter stopped at the cutover. So note the new number on any item that a commit cites by its local number. The
undo records itself in the store, so a later cutover starts over with a fresh import. The workflows the undo enables
need self-hosted runners and an `agent-desk` command that calls them back, which this agent-desk lacks. So the undo says
to check out its `pre-local-desk` tag and install the runners with that version's `agent-desk runners install`.

### Renaming a project

`agent-desk project rename <owner/repo> <new owner/repo>` moves a project to a new name, such as after a rename on
GitHub. The project keeps its issues, reviews, comments, runs, checks, and state. `lib/rename.py` refuses to start
unless the project is on Hold, with no run working, no branch check running, and an empty merge queue. It also refuses
when the new name belongs to another project in the store or in `~/.config/agent-desk/projects`. A queued check moves
with the project and starts under the new name on Resume. Hold keeps such a check from starting once no run works, and
the `check` step names each one. Then the rename takes these steps in order and prints each one. It stops at the first
failure and names the step:

1. **store**: in one `BEGIN IMMEDIATE` transaction, rewrites the name in each table with a `project` column and in
   `projects.slug`. It moves each `checks.log_path` and `assets.path` in the project's `<owner>__<repo>` folder to the
   new folder, and writes a `project-renamed` event that names both names.
2. **files**: moves the project's `<owner>__<repo>` folders in `chores/`, `checks/`, and `assets/`, and its files and
   locks in `fixes/`, `merges/`, and `pushes/`.
3. **worktrees**: moves the project's kept check worktrees in `~/.cache/agent-desk/checks/`, named
   `<owner>__<repo>-slot-<n>`, to the new name, with their `.lock` and `.set-up` files. It runs `git worktree repair` in
   each one so git's record follows. The next check in the slot resets the worktree and keeps its copies of the seeds.
4. **hold**: renames the project's mode, its slot overrides, and its Manual picks in `hold.json`, and its queued chores
   in `chore-repeat.json`.
5. **projects**: changes the project's line in `~/.config/agent-desk/projects`.
6. **remote**: when the main checkout's `origin` is a host address that names the old name, points it at the new name
   with `git remote set-url`. That way the checkout and its worktrees resolve to the new name at once. An `origin` that
   is a path stays as it is, and so does a missing one.
7. **backup**: moves the backup repository's `<owner>/<repo>/` folder to the new name with `git mv` and commits the
   move. A file that a backup already wrote under the new name replaces the old one, since that backup read the renamed
   store.

`boards/` is keyed by the checkout's path and `claims/` by process, so they stay. The history in `usage.tsv` and
`runs.jsonl` keeps the name each line was written under. A rerun after a failure finishes what's left. Each step skips
what it finds done, and the `project-renamed` event tells the rerun that the new name in the store belongs to this
project. A file that differs under the two names stops the files step until you keep one of them. A check worktree under
both names stops the worktrees step the same way. `--dry-run` opens the store read-only, prints each step it would take,
including why it would refuse, and doesn't change anything.

Rename the repository on GitHub first. GitHub redirects the old name to the new one, but a remote that points at the new
name before GitHub has it fails to fetch and push. Run `agent-desk resume` once the rename finishes.

### Removing a project

`agent-desk project remove <owner/repo>` takes a project off this machine's desk, so the project leaves the dispatcher,
the timers, the pane, and the web page. `lib/remove.py` refuses to start unless the project is on Hold, with no run
working or waiting, no branch check running, and an empty merge queue. It names each reason with the commands that clear
it. A queued check goes with the project's rows. Hold keeps such a check from starting once no run works, and the
`check` step names each one. Then the removal takes these steps in order and prints each one. It stops at the first
failure and names the step:

1. **store**: in one `BEGIN IMMEDIATE` transaction, deletes the project's rows from each table with a `project` column,
   and its `projects` row. It writes a `project-removed` event. The event doesn't name a project, so every reader reads
   every board again.
2. **files**: deletes the project's `<owner>__<repo>` folders and files in the state folder, the ones a rename moves. It
   also deletes the files under its main checkout's path in `boards/`, where the pane once kept its board.
3. **worktrees**: deletes the project's kept check worktrees in `~/.cache/agent-desk/checks/`, named
   `<owner>__<repo>-slot-<n>`, with their `.lock` and `.set-up` files, and prunes git's record of them.
4. **hold**: drops the project's mode, its slot overrides, and its Manual picks from `hold.json`, and its queued chores
   from `chore-repeat.json`.
5. **projects**: drops the project's line from `~/.config/agent-desk/projects`.
6. **backup**: deletes the backup repository's `<owner>/<repo>/` folder with `git rm` and commits the deletion, so the
   backup's history still holds the project.

agent-desk never deletes your code. The command leaves the main checkout, its other worktrees, its branches, and its
remote as they are. It prints the worktrees that `git worktree list` shows besides the main checkout and the check
slots, so you can delete them. A rerun after a failure finishes what's left, since each step skips what it finds done.
Once the store doesn't hold any of the project, a project without a mode of its own left in `hold.json` counts as held.
The command exits 1 for a name that the store, the projects file, and the leftovers of a failed run don't hold.
`--dry-run` opens the store read-only, prints each step it would take, including why it would refuse, and doesn't change
anything. To put the project back on the desk with an empty store, run `agent-desk install` in the checkout again.

### The board's read

`agent-desk board --json`, which `lib/board.py` prints, is the one command that a refresh of the pane or the page runs.
It doesn't ask GitHub anything. It reads the store once, reads the files the timers saved, and prints these fields:

- `issues`: each open issue with its workflow state as `status`, its labels, its blockers with their states, and how
  many of its sub-issues closed. Each issue also carries its place in the start order as `position`, or in the list
  order as `listPosition`, counting from 1. An issue in progress carries its comments too, whose notes say whether its
  agent finished, stopped, or works in a session here. It also carries `landed`, the base its `agent/issue-<n>` branch
  last merged into, with that base's own review. `landed` tells a stacked issue that waits on its base from one that
  merged with it.
- `reviews`: each open review with its branch, base, head, draft flag, the checks of its head, and `mergeable`. The head
  is the branch's row in the `branches` table, or the head the review recorded when there's no row.

  The checks are the newest attempt of the head's [branch check](#branch-checks), leaving out superseded and cancelled
  ones. A failed first attempt stands while its second attempt waits and runs, so the review shows failing until the
  second one passes. The head's passed check stands while a re-check of a newer base waits and runs. Each check carries
  `base` and `baseSha`, the base it merged and that base's commit, and `recheck`. A ready review's passed check also
  carries `behind`, which `lib/board.py` counts with `git rev-list`. `baseHead` is the base's commit that the dispatcher
  last tried the head against, and `behind` counts the commits on the first-parent line of `baseHead` that the check's
  `baseSha` lacks.
  A check that ran out of time with no failed test carries `timeouts`, how many of the head's newest checks
  did in a row. When the second attempt ran out of time and the first one failed, the review carries the first attempt
  in its place, whose log says what failed.

  `mergeable` says whether the head merges with the review's base, as the dispatcher last tried it with `git
  merge-tree`. Before the dispatcher tries, it's `CONFLICTING` once a check couldn't merge main, `MERGEABLE` once a
  check got past the merge, and `UNKNOWN` before either. `agent-desk review view --json checks,mergeable` prints the
  same two fields. Fix reads them with `baseRefName`, the review's base.
- `merged`: the three newest merged reviews.
- `runs`: the runs that wait or work, and those that failed, timed out, or were lost in the last day, as
  `lib/dispatch.py runs` lists them.
- `asked`: the numbers of the open reviews with a comment sent to the agent that the dispatcher hasn't answered yet,
  such as the comments Fix posts. The board shows each such review from an agent branch in Queued, the way it shows a
  review whose agent run waits. The review stays there until the dispatcher's answer replaces the comment with the run's
  request, or with a note for a branch that no agent works.
- `checks`: the [branch checks](#branch-checks) running now, each with its branch, its review's number or null, the head
  it checks, and when it started.
- `slots`: the project's slots of each kind, as the [dispatcher](#the-dispatcher) reads them. The config's
  [`slots`](#the-config) apply over the defaults, and the overrides that `agent-desk slots` sets apply over both.
- `queue`: the [merge queue](#merge-queue) and the reviews that left it, as the last `agent-desk merges` tick saved it.
  When the store knows the project's main checkout, it also has `ahead` and `push` from the [push queue](#pushing-main).
  Each queued review has its `state`, `merging` or `waiting`, `since`, when that state began, and `check`, its check
  that runs or waits. While the queue holds reviews, it also has `slots`, `waiting`, and `moved`, the lines that start
  what `agent-desk merges` prints.
- `fixes`: what each conflicting PR's [automatic fix](#conflict-fixes) waits on, as the last `agent-desk fixes` status
  or tick saved it in `~/.local/state/agent-desk/fixes/<owner>__<repo>.plan.json`.
- `hold`: the desk's mode and the issues and requests picked for Manual, as `lib/hold.py status` prints them.
- `chores`: the table that the last `agent-desk chores status` saved in
  `~/.local/state/agent-desk/chores/<owner>__<repo>/status.txt`. The chore timer runs that command every 5 minutes.
- `account`: the [account](#the-account) that the desk's runs bill, with these fields:
  - `spent`: the month's spend on the API key across all projects.
  - `budget`: the [API budget](#the-api-budget) as `{"on", "dollars"}`, or null.
  - `held`: whether the budget holds new runs.
- `at` and `machine`: the time with its zone, and this machine's name, which a session's note names.
- `web`: the address the [web page](#the-web-page) serves at, which the issue, review, and merged rows link to. It's
  `http://127.0.0.1:<port>`. The port comes from `AGENT_DESK_WEB_PORT`, or else from the service that `agent-desk web
  on` installed, or else it's 7480.

Beyond that command, a refresh runs `lib/failures.py first` once for each failed check's log it hasn't read. It also
runs `ps` for each issue that a session on this machine claimed with `agent-desk start`. `tests/test_board.py` checks
the command's output against `inbox/hooks/board.golden.ts`, which the pane's tests build the board from, so a field
renamed on either side fails a suite.

Without `--json`, the command prints a line for each open issue and review.

## The dispatcher

`agent-desk-dispatch.service` is a systemd user service. It starts each run the store asks for as a transient systemd
unit inside [`agentdesk.slice`](#memory), with its own cgroup, journal log, and time limit.

```bash
agent-desk dispatch install            # write agentdesk.slice, and write, enable, and start the service
agent-desk request agent 12            # work issue 12
agent-desk request agent 12 --benchmark
agent-desk request agent pr-15         # go back to PR 15 from an agent/<slug> branch that works no issue
agent-desk request fix 15
agent-desk request chore audit
journalctl --user -u agent-desk-dispatch
```

`agent-desk request` adds a row to the store's `runs` table as `requested`, with a `run-requested` event, and prints the
run's id. `--env NAME=VALUE` passes `REPLY_PR`, `REQUEST`, or `EVENT` to the run. The dispatcher reads the newest event
id every 200 ms. It starts a request once all nine gates clear. It tries the gates in this order, so a request that the
mode or other issues hold never takes a slot:

1. **The mode.** The desk's [mode](#auto-manual-and-hold) for the project lets the request start. On Hold, requests wait
   in the store and start on Resume. In Manual, agent, fix, and chore requests wait until Start picks them. Start picks
   a fresh start by its issue or its run id. A fresh start is a request with `EVENT=issues` that Agent-ready, Retry,
   Continue, or the dispatcher's wake made. Start picks any other request by its run id, such as a comment's run, Fix, a
   chore, or a merge-queue fix. Branch checks pass this gate.
2. **The weekly usage limit.** While the [weekly usage limit](#the-weekly-usage-limit) is on, the Claude plan's 7-day
   usage reads under it. At or over the limit, requests that use Claude wait, with a note such as `weekly plan usage is
   81%, at the 80% limit; resets Wed 04:00`. The dispatcher retries every 15 seconds, and starts a request once a
   reading falls under the limit, such as after the weekly reset, without an event. Branch checks don't spend Claude
   tokens and don't wait on the limit.
3. **Hold.** For an agent request on an issue, the issue isn't `on-hold`. A request for an issue on hold, such as one
   that a comment sent to the agent asks for, waits until the issue leaves the state. Queued shows the request as
   waiting for `#<n> to resume`, with Resume beside Cancel run.
4. **Blockers.** For an agent request on an issue, with `EVENT=issues`, that a label, the dispatcher's wake, or
   `agent-desk serial release` made, no open issue blocks the issue through a `blocks` link in the store. A request from
   an `@agent` comment on an issue already worked goes on past its blockers.
5. **Serial groups.** For an agent request on an issue labelled `serial` or `serial:<group>`, no other issue in one of
   its groups is `in-progress` or worked by a running agent run, by `lib/serial_slots.py`'s `holder` rule.
6. **The sync.** For an agent, chore, or fix request in a project with `worktree.seeds`, no sync runs in the main
   checkout and no failed one holds it, as [The sync's hold](#the-syncs-hold) describes.
7. **A slot.** The project runs fewer runs of the kind than its [`slots`](#the-config) and their overrides allow. For a
   `--benchmark` request, it also runs fewer benchmark runs than `slots.benchmark`. For an agent request on an issue
   labelled `gpu`, with `slots.gpu` set, fewer agent runs work issues labelled `gpu` than `slots.gpu` allows. The
   dispatcher reads the labels of the issue and of each running run's issue when it decides, so a label that an agent
   adds counts from then on. An agent or fix request also waits here while an interactive session holds the worktree that
   has its branch checked out, or the main checkout has the branch, as [The worktree pool](#the-worktree-pool)
   describes. A request held here leaves the requests behind it free to start. So an issue without the
   label takes a free agent slot while a `gpu` issue ahead of it waits. In [Branch mode](#branch-mode), an agent,
   chore, or fix request also waits while any run of those three kinds works in the project. The `check` slots hold
   the [branch checks](#branch-checks).
8. **The target.** No other run holds the same target. An agent run on issue or PR n and a fix of PR n share one target,
   `agent-<n>`, and a chore holds `chores-<skill>`. A target's later requests wait behind its earliest, in the order
   they came.
9. **Memory.** `lib/memory.py` finds your apps out of memory pressure and enough [memory](#memory) spare for the run's
   need, as `desk_memory_start` does. The dispatcher claims the need under the unit's process, so the run's own memory
   check starts at once and adds the run's settle time and peak file to the claim. The dispatcher's note on a waiting
   request names the check that holds it. After `resources.maxWaitMinutes`, a request starts anyway. Every 30 seconds,
   the dispatcher logs one line for each run whose claim has shrunk since, as [Memory](#memory) describes. A fix that
   the [merge queue](#merge-queue) waits on passes this check more easily, as [Memory](#memory) also describes. While
   such a fix waits for memory, every other request in every project waits behind it, even one past
   `resources.maxWaitMinutes`. That way a slot or memory that frees goes to the fix first.

The dispatcher tries the waiting requests in this order:

1. The merge queue's fixes, unless an earlier request holds a fix's target.
2. The follow-ups on reviews, and the requests for `in-progress` issues.
3. The rest, oldest request first, except the requests whose issues hold a place in the project's start order: the
   fresh starts, the follow-ups on issues, and the discussions of ideas. Those trade places among themselves to follow
   the start order.

The store keeps one start order per project, in `items.rank`, which `agent-desk queue order` prints and moves. An issue
joins the end of the order when it enters `queued` or `waiting`, and keeps its place as it moves between them. It
leaves the order when it starts, closes, or goes back to `open`. An issue in another state, except `in-progress` and
`on-hold`, holds a place while an agent request waits for it: a follow-up that a comment sent to the agent asked for on
the issue joins at the top, and a discussion of an idea at the end. The issue keeps that place if it becomes queued
while the request waits, and otherwise leaves the order once no such request waits. So the next free slot goes to the
first issue in the order whose gates clear. Other requests, such as a follow-up on a review or a chore, keep their
place by request time. A move writes a `queue-moved` event and a sort writes a `queue-sorted` one, and either one
makes the dispatcher try its waiting requests again. The wake and `agent-desk serial release` hand a free serial slot to
the group's first waiting issue in the same order, through `lib/serial_slots.py`'s `release`.

`lib/dispatch.py runs` prints the project's waiting requests and working runs as JSON. `agent-desk board --json` carries
the same list, which the board reads on each refresh. The pane and the web page show a run within about a second of the
store event that moves it. A working run shows in Runners under its kind, `agent`, `fix`, or `chore`, with its issue or
PR. A waiting request's issue shows in Queued. A run that failed, timed out, or was lost shows in Needs You for a day,
or until a later run asks for its target or its issue or PR closes. One that worked an open review shows on the review's
row, and a later agent or fix run on the review or its issue, or a later move of its branch, answers it as well. The
list leaves out an answered run, except an agent's run on an issue, which it marks `answered` because Continue on a
stopped issue can still ask for that run again. Retry asks for the run again with `lib/dispatch.py
again <run>`. Continue on a stopped issue asks the dispatcher for the run again. `lib/dispatch.py chore-runs` prints
each chore's newest run for the [chore](#chores) schedule. For a request queued behind a working run, it prints the
working run.

A request that can't start waits, and starts when the gate clears. The dispatcher records the gate that holds it in the
store's `runs` row, as `wait_gate`, one of `mode`, `usage`, `hold`, `blocker`, `serial`, `slot`, `lock`, or `memory`.
Beside the gate, `wait_reason` holds a short reason that reads after "waits for", such as `memory: 5.3 GB free of 1 GB +
8 GB reserve`, `a free fix slot`, or `run 612 ahead of it`. The dispatcher doesn't write an event for them, so the board
picks them up on its next read. When the gate or reason changes, the dispatcher rewrites the record and says why in its
log. The exception is a memory reason whose GB free moved by less than half a GB, which stays as it was. The dispatcher
clears the record when the run starts or ends. `lib/dispatch.py runs` lists each waiting request's `gate` and `reason`,
and the board shows them on the cards in Merging and Queued. A queued branch check that Hold or a full `check` slot
holds records its gate and reason in its `checks` row the same way. `agent-desk board --json` lists those checks as
`waitingChecks`.

The first time a request waits on a blocker or a serial slot, the dispatcher moves its issue to `waiting` and says why
in a note on the issue. A `state-changed`, `label-added`, `label-removed`, `link-added`, or `link-removed` event makes
the dispatcher try the waiting requests again at once. So a blocker that closes, or a serial holder's review that
merges, starts the next issue without a timer.

On those events, at an agent run's end, and on each 30-second reconcile, the dispatcher also asks for runs:

- It asks for a run of each `queued` issue that no request waits for or works, and that no agent run was asked for since
  the issue last moved to `queued`. An `agent-ready` label added from the command line leaves an issue that way. The
  dispatcher asks with `EVENT=issues`, as the label's own request does, so Manual holds the request for Start. A queued
  issue whose request was cancelled or failed to start has had its request. So the dispatcher doesn't ask for it again
  until the issue moves to `queued` once more.
- Then it asks for a run of each `waiting` issue that doesn't have a request, once nothing blocks the issue and no issue
  or request holds its serial slot. In Manual, a request that waits for Start doesn't hold a slot, and a waiting serial
  issue gets a request only once it is picked. A pick wakes the dispatcher at once. The dispatcher moves the issue to
  `queued` first, so a run that fails to start again leaves the issue there.

Stopping a waiting request drops it and moves its issue from `waiting` back to the state it had before, or to `open`
when that state was `queued`. So the dispatcher never asks for it again.

The dispatcher ignores a request whose event an agent wrote, where `AGENT_DESK_RUN` was set, and ends it as `ignored`.
It also ends a request as `ignored` when its target already has one waiting with the same benchmark limit and
environment, and says so in its log. So two presses of a button queue one run. A request behind a working run of its
target still waits, since it may carry a new comment or review. The exception is a fresh start with `EVENT=issues` that
repeats a working run, one that works the same issue and was asked for since the issue last moved to `queued`. The
Agent-ready button labels the issue and then asks for its run. Between the two, the label's event may wake the
dispatcher, which asks for a run too. The dispatcher ends the second request as `ignored`, whether the first still waits
or works, so one press starts one run. A failed run that `agent-desk release` queues again was asked for before the
issue moved back to `queued`, so the new request waits behind it.

A comment with `to_agent` set asks for an agent run. The page's Send to Agent, the pane's Fix, and a page comment that
mentions `@agent` post such comments. Such a comment always mentions `@agent`, since `store.comment` puts `@agent ` in
front of a body sent to the agent without the mention. That way a reader of the conversation sees which comments went to
the agent. What the comment asks for depends on where it lands:

- On an idea, it requests `agent idea-<n>`, a discussion run, which `agent-desk discuss-idea` works as the Discussion
  runs section below describes. An idea is an open issue labelled `idea` that isn't in an agent state, the way Ideas
  shows it.
- On any other issue, it requests `agent <n>` with `EVENT=issue_comment`.
- On a review from `agent/issue-<n>`, it requests `agent <n>` with `REPLY_PR` naming the review, so `work-issue` reads
  the review's comments and replies there.
- On a review from any other `agent/<slug>` branch, it requests `agent pr-<n>` with the comment in `REQUEST`, which
  `work-pr` reads.
- On a review from any other branch, the review gets a note that only agent branches take the request, and the comment
  doesn't start anything.

An issue or review labelled `benchmark` asks with `--benchmark`. The dispatcher reads the comment's author from the
store and ignores a comment an agent wrote. It records its answer to each comment as a `comment-answered` event that
names the comment's event, in the transaction that asks for the run. The answer can be a run it asked for, the note it
posted, or an agent's comment it ignored. On start, and every 30 seconds, the dispatcher answers the comments sent to
the agent since the newest answer, oldest first. So a comment posted while the dispatcher is down starts its run once
the dispatcher is back, and no comment asks for two runs. On a store without an answer yet, the first start records one
at the newest event, so old and imported comments don't ask for anything.

Each run starts through `systemd-run --user` as `agent-desk-<kind>-<owner>-<repo>-<target>-<id>.service`, in the
project's main checkout, running `agent-desk work-issue`, `discuss-idea`, `work-pr`, `fix`, or `run-chore`. The unit
carries:

- `RuntimeMaxSec` of 180 minutes for an agent run, 300 for a benchmark run, 30 for a discussion of an idea, 90 for a
  fix, and 120 for a chore.
- `Nice=10`, `CPUWeight=20`, `IOWeight=20`, and the `MemoryHigh` of the run's kind, inside `agentdesk.slice`, whose
  `MemoryHigh` caps the runs together, as [Memory](#memory) describes.
- `AGENT_DESK_RUN` set to the run's id, `AGENT_DESK_UNIT` to the unit's name, `GH_REPO` to the project, the dispatcher's
  `PATH`, and the project's `env`. The run's notes name the unit and the `journalctl --user -u <unit>` command that
  prints its log.
- `TMPDIR` set to the run's own temp folder, `/tmp/ad-run-<id>`, over any `TMPDIR` the project's `env` sets. The run's
  scripts, its agent's shell, and the tests it runs put their temp files there. An `ExecStartPre` makes the folder. A
  second `ExecStopPost`, after the handler, removes it however the run ends: a normal end, a timeout, a stop by hand, or
  a crash. The path is short because a project's tests may put a Unix socket two levels inside it, and a socket's path
  stops at 107 bytes.
- An `ExecStopPost` handler, `lib/dispatch.py stopped`. It records the run's end in `runs` with its exit status, as
  `succeeded`, `stopped` for status 75, `failed`, `cancelled`, or `timed-out`. When an agent run on an issue failed, was
  cancelled, or timed out, the handler first runs `agent-desk release`, quoting the unit's last log lines. The release
  posts how the run ended on the issue in the store. It moves the issue from `in-progress` back to `open` unless the
  issue's review is still open. When the agent never started, the release queues the issue once with a new request. The
  run holds its target until the release ends, so a run that the release requests waits for it. When a discussion of an
  idea failed, was cancelled, or timed out, the handler runs `agent-desk release --discussion`, which only posts how the
  run ended on the issue. When a fix was cancelled or timed out, the handler says so on the review in the store. It does
  the same for an agent run sent back to a review that doesn't work an issue.

`lib/dispatch.py stop <kind> <target>` stops the units of the runs working a target and drops the target's waiting
requests. After a review closes, the cleanup posts that the agent stopped and then calls it for the review's issue.

`agent-desk request --cancel <run>`, which runs `lib/dispatch.py cancel <run>`, ends one request that still waits as
`cancelled`. It leaves other runs alone, such as the run working the same target. It exits 1 with a message for a run
that is working or has ended. When no other request of the target waits or works, the request's issue moves from
`waiting` back to the state it had before, as with `stop`. Cancel on a Queued row of the pane or the web page calls it.
On a row for a request that waits on its own issue, Cancel cancels that request. On a row for an agent going back to its
PR, it cancels the newest request that waits on the issue.

`agent-desk pause <n>`, which runs `lib/dispatch.py pause <n>`, stops the agent run on issue n and holds the issue.
Pause on an agent's card in Working does the same after a confirm. In one write to the store, the pause moves the issue
to `on-hold`, ends the agent requests that wait for it as `cancelled`, and notes the pause on the issue. Then it stops
the unit of each agent run that works the issue. The run's exit handler finds the issue on hold and leaves it there, so
no run starts it again, and posts that the run was cancelled. The worktree, its commits, and the Claude session stay.
The run frees its agent slot, its memory claim, and its serial slot. The dispatcher hands the slot to the next request
in line, a waiting merge-queue fix first. When no agent run works the issue, the command exits 1 with a message and
doesn't change anything.

The paused issue shows in Blocked as `on hold`, with Resume. `agent-desk unpause <n>`, which runs `lib/dispatch.py
unpause <n>`, moves an issue on hold to `queued` at the top of its project's start order, and so does Resume. Then the
dispatcher's wake asks for its run. When a request waited at the hold gate while the issue was on hold, such as one that
a comment sent to the agent asks for, that request starts in place of the wake's. So Resume starts one run. The run
takes up the session that the paused run left, since the issue's last run note says the run was cancelled, as [How work
flows](#issue-lifecycle) describes. `agent-desk unpause` exits 1 and doesn't change anything for an issue that isn't on
hold. Resume works on any issue on hold, including one you labelled `on-hold` yourself.

`lib/dispatch.py unqueue <n>` sends a `queued` or `waiting` issue back to `open`. In one write to the store, it ends the
agent requests that wait for the issue as `cancelled` and sets the issue to `open`, so the wake never asks for it again.
Then it drops the issue's Manual pick. It exits 1 with a message and doesn't change anything while an agent run works
the issue, or once the issue has left both states. Move to Open on a queued or waiting issue's row in Queued, on the
pane or the web page, calls it.

When an `agent/*` review merges or closes, the dispatcher starts `agent-desk clean <branch> <merged>` as
`agent-desk-clean-<owner>-<repo>-<slug>-<event>.service`, in the project's main checkout, with a 15-minute limit. The
dispatcher learns of a merge from the review's `review-merged` event, and of a close without a merge, with any close
reason, from its `state-changed` event. The `state-changed` event that a merge writes about itself doesn't start
anything more. The dispatcher records each cleanup it starts as a `cleanup-started` event that names the review's end.
On start, and every 30 seconds, it starts the cleanups of the reviews that ended since the last one. So a review that
ended while the dispatcher was down, or whose cleanup failed to start, still gets its cleanup.

Each reconcile also starts `agent-desk sweep` for each project whose last sweep started an hour ago or more. The sweep
runs as `agent-desk-sweep-<owner>-<repo>.service`, in the project's main checkout, with a 15-minute limit. The
dispatcher records when each sweep started in `~/.local/state/agent-desk/sweeps.json`, so a restart doesn't start one
early. A sweep that is still running keeps its unit's name, so a second one never starts beside it. The sweep catches
what a run's end or a cleanup left behind, such as a worktree kept because a process worked in it at the time:

1. It removes issue worktrees, `../<repo>-issue-<n>` on `agent/issue-<n>`, and chore worktrees,
   `../<repo>-chore-<skill>-<time>`, and takes those branches out of [pooled worktrees](#the-worktree-pool), which
   stay in the pool. It does that once all of these hold:
   - No run of its issue or chore is running or queued, and no fix or review run of its branch's reviews is either.
   - Its branch doesn't have an open review.
   - Its issue isn't `in-progress`, `waiting`, or `on-hold`. An issue in one of those states has a next run that takes
     up its session there. When the sweep can't read the issue's state, it keeps the worktree and the branch.

   The removal has the same guards as the cleanup's. It keeps a worktree with a process in it or uncommitted changes, or
   whose changes git can't read, and it keeps a branch with commits that neither `origin` nor the newest review's base,
   or `main`, holds.
2. It removes a worktree made by hand, such as one from `agent-desk worktree <slug>` or `git worktree add`, once all
   of these hold:
   - It sits beside the main checkout, on an `agent/*` branch.
   - Its branch has had a review, and none of the branch's reviews is open.
   - No fix or review run of its branch's reviews is running or queued.
   - `origin` or the local `main` holds each of its commits.

   The removal has the guards of item 1, and runs `worktree.teardown` first. The sweep leaves a worktree on any other
   branch, or on an `agent/*` branch that never had a review, until you remove it.
3. It deletes each local `agent/*` branch that doesn't have a worktree or an open review, and whose commits `origin` or
   the local `main` holds. An issue's or a chore's branch also has the same run and issue guards.
4. It removes a pooled worktree numbered past the pool's size, as after a lower slot count or a switch to
   [Branch mode](#branch-mode), once nothing holds it. When the worktree has a branch checked out that items 1 and 2
   keep only for its open review, it takes the branch out first, and the branch's next run checks it out in the pool.
5. It deletes each of the project's [check slots](#branch-checks) numbered above its check count, as after you lower
   the count with `agent-desk slots`, once no check holds the slot's lock. It deletes the slot's worktree, lock file,
   and set-up mark, and prunes git's record of the worktree. When a stopped check left the slot set up, it runs
   `worktree.teardown` there first. A slot a check holds stays for a later sweep.

The sweep prints one line for each worktree, branch, and check slot it removes or keeps, with the reason for each one
it keeps.
`journalctl --user -u agent-desk-sweep-<owner>-<repo>.service` shows the lines.

A dispatcher restart leaves running units alone. The dispatcher rebuilds its view from `runs` and `systemctl --user
list-units 'agent-desk-*'`, and ends a running run whose unit is gone as `lost`. It checks the same every 30 seconds. It
reads `PRAGMA user_version` on each wake, and doesn't start anything while the store's schema is newer than its code.
When a merge into agent-desk's own main changes `lib/dispatch.py` or any `lib/` module it imports, directly or through
other `lib/` modules, as the merged source names them, the merge queue restarts the service once it fast-forwards the
main checkout. `./install.sh` restarts the service when it points it at another checkout.

### Discussion runs

A discussion run, `agent idea-<n>`, talks an idea over with an agent before you plan it. The dispatcher asks for one
when a comment sent to the agent lands on an idea, from the idea's Send to Agent on the web page or from a comment that
mentions `@agent`. The run takes one of the project's `agent` slots and holds the issue's `agent-<n>` target. So two
discussions of one idea, or a discussion and a `work-issue` run of the issue, never run at once, and a comment sent
while one works waits behind it. The issue's serial and blocking links don't hold a discussion back. Whatever the
issue's labels, a discussion has its own 30-minute limit and memory need, `resources.needGB.discuss`, which is 2 GB
unless the project sets one.

`agent-desk discuss-idea <n>` posts a start note and makes a detached worktree of the local `main` at
`~/.cache/agent-desk/ideas/<owner>__<repo>/<n>`. Then it runs the `discuss-idea` skill with the project's runner. The
skill reads the issue, its comments, and the code they name, answers the newest comment with one comment, and ends. It
edits the description only when the comment asks it to. It never commits, opens a review, files an issue, or changes the
issue's labels or state. The worktree is removed when the run ends, however it ends. The run doesn't make a branch, so
`agent-desk clean` has nothing to remove. The next discussion takes up the previous session when the project still uses
the same runner and the session is available on this machine. The issue stays `open` and in Ideas throughout. The run
doesn't move it, and the release of a failed, cancelled, or timed-out run only says how it ended. Runners shows the run
as an agent run noted `discussion`. A discussion that failed shows in Needs You with Retry.

### Parent checks

A parent check closes out a parent issue, which is an issue that groups sub-issues holding its work. When the
`agent-ready` label reaches an issue with at least one sub-issue and none of them open, `agent-desk work-issue` runs
`lib/close-parent.sh`. The script takes the place of a full run's serial claim, worktree, and agent. The check keeps the
`agent <n>` request's target and agent slot, doesn't take a serial slot, and waits for a discussion's memory,
`resources.needGB.discuss`.

`lib/close-parent.sh` moves the issue to `in-progress`, which takes `agent-ready` off, and posts a note with the Claude
Code session. It makes a detached worktree of the local `main` at `~/.cache/agent-desk/parents/<owner>__<repo>/<n>` and
runs `claude -p` there with the `/agent-desk:close-parent` skill. It removes the worktree when the run ends, however it
ends, and leaves no branch, commit, or review. The skill reads the parent, its comments, its sub-issues, and the review
that each sub-issue's `fixes` link names. It checks each Done When box against them and the code on `main`, with
read-only commands. A box it can't confirm from there, such as work the description names in another repository, counts
as unmet. So a parent closes only once that work is confirmed. A sub-issue closed as a duplicate counts as its original,
which the skill reads through `agent-desk issue view <sub> --json duplicateOf`. It counts as completed once the original
closed as completed, and as unmet while the original is open or closed as not planned. A parent without a Done When is
met once every sub-issue counts as completed.

When every box is met, the agent closes the parent as completed with one comment. The comment lists each sub-issue with
its review and outcome, then each box with how it was met. In other cases the agent comments what's left under `##
Decisions Needed`, and moves the parent to `needs-design`. It does the same when a sub-issue closed as not planned, or
as a duplicate of an issue that is still open or closed as not planned. The comment gives numbered decisions, with
lettered options to file a sub-issue, accept the item as done, or close the parent as not planned. When a check ends
with the parent in neither state, `lib/close-parent.sh` moves it back to `open` with a note. When a check fails, is
cancelled, or times out, its release says how it ended.

### Branch checks

The dispatcher tests each `agent/*` branch on this machine as the branch moves, so a branch's result is known before
anything reaches GitHub. The board reads the results, and a PR's row shows its head's newest check as passing, failing,
or conflicting with main. The [merge queue](#merge-queue) merges a review once the check of its head merged with main
passes. In a project without a `test` command, it merges a review once its head holds main.

Once a second, the dispatcher reads `git for-each-ref refs/heads/agent/` in each project's main checkout. The read sees
an agent's commits in its worktree at once, since worktrees share the main checkout's `.git`. Each head that changed
since the last read becomes a `branch-moved` event in the store, including a branch that appeared or was deleted. The
change also sets the branch's row in the `branches` table, which holds each watched branch's head. A restart compares
the heads with that table, so a move while the dispatcher was down counts too. Reading once a second costs a fifth of
the CPU that reading on every 200 ms wake would cost.

The dispatcher holds a moved head until the run working its branch ends. A head whose branch no run works waits until
it stands still for 60 seconds. So a run that commits several times gets one check of its last commit, and the check
doesn't run beside the run's own tests. The branch of an agent run on issue n is
`agent/issue-<n>`. The branch of a fix, or of an agent run sent back to a PR, is the PR's head branch in the store. The
dispatcher then queues a check of the head, unless the project's [`test`](#the-config) is empty, the head's base already
holds the head, or the head was checked before. After a restart, each head in `branches` without a check waits another
60 seconds. So a head that moved just before the dispatcher restarted still gets its check.

A branch whose open review is a draft doesn't get that check, so a run that commits three fixes in a row gets one
check. The `work-issue` skill marks the review ready once it's done committing and ends the run without waiting for the
check. When a draft becomes ready, the dispatcher queues a check of its head if it never had one. When that check fails,
the [conflict fixes](#conflict-fixes) start a fix run. An agent can also ask for a draft's check with
`agent-desk review checks <n> --watch`. The watch queues a check of the draft's newest commit at once, without the 60
seconds, unless one of that commit waits, runs, or ended with a result. A branch without a review gets its check as
before.

A head's base is one of these:

- The base of its branch's open review in the store, such as `local-desk` for a review that a `base:<branch>` label
  opened.
- The base of the merge-queue batch, for a `merge-queue/` branch.
- `main`, for a branch with neither.

A queued check starts while the project has a free `check` slot. Auto and Manual start it. Hold starts it only while a
run still works its branch, so that run can wait for its check and finish. No check starts while the project's sync
runs in its main checkout, or after one that failed, as [The sync's hold](#the-syncs-hold) describes. A newer head on the branch, or the branch's
deletion, ends the check of the older head as `superseded` and stops its unit.

The same read takes the heads of the open reviews' bases, from the local branch or else from `origin/<base>`. Whenever a
review's head or its base moves, the dispatcher runs `git merge-tree --write-tree` on the pair, which doesn't touch a
worktree. It records `MERGEABLE` or `CONFLICTING` from the exit status in the branch's row, with a `branch-merges` event
when the answer changes. It does this whatever the project's `test` setting is, so the board marks a conflicting PR in a
project without checks too.

In a project whose config sets [`testOnBaseMove`](#the-config), the same read checks a ready review again when its base
moves. The dispatcher queues a re-check of the head merged with the base's newest commit when all of these hold:

- The review's head passed a check.
- The head's newest check merged an older commit of the base.
- `git merge-tree` finds that the head merges cleanly with the base's newest commit.

The dispatcher waits until the base's commit stands still for 60 seconds, so several merges in a row get one re-check of
the last. A newer commit of the base ends a queued or running re-check of an older one as `superseded` and stops its
unit. The re-check doesn't change a branch, since it merges the base in its slot's worktree as any check does. The
dispatcher leaves out drafts, reviews that a run works, and a head whose own check waits, runs, or never passed. It also
leaves out a head that already holds the base's newest commit, and a review that conflicts, which the board already
marks `conflicts`. A re-check starts in a free `check` slot after the other queued checks, so it never runs ahead of the
check of a moved head or the merge queue's own checks. A failed first attempt queues a second attempt with the same base
commit, as other checks do. When a review's re-check fails a test, retry included, main broke the review's checks. The
[conflict fixes](#conflict-fixes) then start its fix without waiting for Merge. Turning the key off cancels the
re-checks that are still queued.

Each check runs `lib/checks.py` in a unit named `agent-desk-check-<owner>-<repo>-<id>.service`. The unit has:

- The priority and environment of a run's unit.
- Its own temp folder, `/tmp/ad-check-<id>`, which the unit removes as a run's unit does.
- The config's [`checkMemoryGB`](#the-config) as its `MemoryHigh`, or an agent run's when the config doesn't set it.
- The config's [`testMinutes`](#the-config) as its time limit, 15 minutes by default.
- The config's [`checkCPUs`](#the-config), when set, as its `CPUQuota`.

The check runs in the kept worktree of the first of the project's check slots that no other check holds. That's a
detached worktree at `~/.cache/agent-desk/checks/<owner>__<repo>-slot-<n>`. A lock file beside it holds the slot for the
check and for the processes its steps start. The worktree keeps its copies of `worktree.seeds` from one check to the
next, so the build tool rebuilds only what changed, and no seed is copied. Each check resets the worktree to its head
with `git reset --hard` and `git checkout --detach`, which leave unchanged files and their times alone. Then `git clean
-ffdx`, with each seed spared, clears a failed merge, untracked files, and ignored files outside the seeds that an
earlier check left. A slot gets a new worktree with fresh copies of the seeds when its worktree is missing, or when git
can't read or reset it. When the worktree lacks a seed that the config lists, the check copies that seed. The merge
queue's checks of its `merge-queue/` branches take the same slots and worktrees. A [rename](#renaming-a-project) moves a
project's slots to its new name, and a [removal](#removing-a-project) deletes them. The hourly
[sweep](#the-dispatcher) deletes the slots numbered above the project's check count once no check holds them.

A check can take the result of the branch's newest passed check without running `test`. It does when the tree that
check tested differs only in docs from the tree this check would test. Each tree is the check's head merged with the
base commit it merges, from `git merge-tree --write-tree`, so a base that moved in code since the passed check still
gets its test. Docs are files that match `*.md` anywhere or sit under `docs/`, plus the
[`docsPaths`](#the-config) of the config. Such a check doesn't take a slot. Its log names the check it followed and the
files that differ, and it ends `passed` with the name `test`.

The check then merges the head's base, from the local branch or else from `origin/<base>`. It records on the check the
base and the commit it merges. The log's first line names both, and the log's `Merge <base>` step names the base. A
re-check merges the commit of the base that the dispatcher queued it with. Then the check runs `worktree.setup`, `test`,
`worktree.prune`, and `worktree.teardown`, with each step's output in the check's log. The log ends with the seconds
each step took, such as `Seconds by step: reset 1, merge 0, setup 41, test 212, prune 2, teardown 0.` When a check's
unit stops it before its teardown, `<slot>.set-up` stays beside the worktree. The next check in that slot first runs the
teardown and then [`worktree.recover`](#the-config). A merge conflict ends the check as `failed` with the name `merge`,
and the check doesn't run a test. A failed setup ends the check with the name `setup`. A first attempt that fails or
times out queues a second attempt of the same head, so a flaky test counts as failed only when it fails twice. A
conflict doesn't get a second attempt.

A check that reaches `testMinutes` ends as `timed-out`. It ran out of time when its log doesn't name a failed test, as
when other work loads the machine. `lib/failures.py` reads the log for that, and counts a test that crashed as failed.
It leaves out the tests that cargo-nextest marks `SIGTERM` or `SIGKILL`, which the limit stopped. A test that
cargo-nextest retries counts only when its last try failed. When both attempts ran out of time, the board and the merge
queue say so, and no fix starts. When either attempt failed a test, the pair counts as failed, and the fix's prompt,
the reason a review leaves the merge queue, the review's row in Needs You, and the Fix button's comment quote that
attempt's log. The review's Checks tab on the web page lists both attempts with their logs.

Each slot's worktree holds a full copy of the seeds for as long as the project has checks. So a project with two check
slots and a 66 GB `target` keeps 132 GB under `~/.cache/agent-desk/checks/`. Removing a slot's folder frees the space,
and the next check in the slot copies the seeds again.

A row of `checks` holds:

- The project and branch, and the review the store knows for the branch.
- The head, and the base and its commit that the check merged.
- Whether it's a re-check.
- The name: `test`, `merge`, or `setup`.
- The status: `queued`, `running`, `passed`, `failed`, `timed-out`, `superseded`, `cancelled`, or `lost`.
- The attempt, and the start and end times.
- `log_path`, which is `~/.local/state/agent-desk/checks/<owner>__<repo>/<id>.log`.

`lib/failures.py log <file>` prints the lines of such a log that say what failed, as [Conflict fixes](#conflict-fixes)
describes. `lib/failures.py first <file>` prints the one line that the review's row in [Needs You](#the-pane) quotes.

## Backup and restore

`agent-desk backup` keeps the local store in a git repository of its own, so one lost disk doesn't lose the tracker. The
repository is `~/dev/repo/agent-desk-data`, or the folder that `AGENT_DESK_DATA` names. The first backup creates it when
the folder is missing or empty, with mode 0700, since it holds every project's issues and comments. A folder that's
already a repository keeps its mode, and `agent-desk doctor` warns when group or others can enter it. Each run writes
every item as `<owner>/<repo>/<number>.json`, which holds the item with its labels, links, comments, and review fields.
Beside the items, each project has a `project.json` and a `label_colors.json`. `label_colors.json` maps each label's
name to its color. The files keep their keys sorted, so an unchanged item or set of colors leaves its file as it was,
and a run commits only when a file changed. A run never deletes a file, so a backup taken against an empty database
doesn't commit anything.

When the repository has a remote, `origin` or its only one, the backup pushes the branch at most once an hour. When a
push fails, the backup prints a warning and leaves the exit status at 0, and the next run tries again. Any git remote
works except a public GitHub repository. The store holds the issues and comments of all projects, private projects
beside public ones. So before a push to a URL on github.com, the backup asks `gh repo view <owner/repo> --json
visibility` whether the repository is public. It checks each URL that `git remote get-url --push --all` lists. It skips
the push to a public repository. It also skips the push to a repository whose visibility `gh` can't read, because `gh`
isn't installed, isn't logged in, or fails. In both cases it records why as the error. The commit stays in the backup
repository, and the next run asks again. A remote on another host gets the push without the check.

Each run saves how it went in `backup.json` beside the database:

- Its remote.
- The time of the newest backup commit and of the last push.
- Whether there are unpushed commits.
- The error of a push or backup that failed.

The GitHub sidebar on the [web page](#the-web-page) and the GitHub group in the pane read it.

`agent-desk backup snapshot` copies the whole database with `VACUUM INTO` to
`~/.local/state/agent-desk/snapshots/<date>.sqlite`, replacing one taken earlier the same day. It deletes the snapshots
older than seven days. The snapshots keep the runs, events, checks, and assets that the JSON files leave out.

`agent-desk backup install` writes and enables `agent-desk-backup.timer`, which runs `agent-desk backup tick` every 15
minutes. The tick runs the backup, then takes a snapshot when today doesn't have one, so the first tick of each day
takes it. The service keeps the `AGENT_DESK_DATA` that the install ran with. `journalctl --user -u agent-desk-backup`
prints its log.

`agent-desk restore` rebuilds a database from either source, into the state folder that `--to` names:

```bash
agent-desk restore --from ~/dev/repo/agent-desk-data --to /tmp/rehearsal/agent-desk
agent-desk restore --from ~/.local/state/agent-desk/snapshots/2026-11-11.sqlite --to ~/.local/state/agent-desk
```

It writes `desk.sqlite` in that folder and refuses to replace one that's already there. It prints each project's item
count, so a rehearsal into an empty folder can compare the counts with the live store. A restore from the repository
reads the files checked out in it. To restore an earlier state, check out an older commit first. Both sources keep the
label colors. A repository written before the backup kept colors restores without them, so each label takes a color
hashed from its name until the next import or `agent-desk label edit`. Each comment's file names its `sent_in`, empty or
not. A repository written before that left `sent_in` out of some line comments. So a restore counts each line comment
without it as sent, and the next Send to Agent doesn't quote any of them.

## Releasing

A release starts as a local review. `just release` from a clean, up-to-date `main` runs `scripts/release.py`. The script
commits the release on `agent/release-X.Y.Z` and opens a `Release X.Y.Z` review of that branch in the [local
store](#the-local-store) with `agent-desk review create`. The commit folds the pending `changelog.d/` files into a new
`CHANGELOG.md` section and deletes them. It also sets `VERSION` and the plugin's `plugin.json` to the new version. The
review's description holds the new section.

The entries pick the version. A **Breaking** entry bumps the minor number below 1.0.0, and the major number from 1.0.0
on. Other entries bump the patch number. `just release major`, `minor`, `patch`, or `X.Y.Z` overrides the choice. `just
release --dry-run` prints the version and the section without changing anything. The script refuses while a release
review is open, or when `changelog.d/` doesn't hold any entries. When a step fails, the script drops the release branch
and its changes and returns to `main`, so running it again starts over. Releases don't run on a schedule.

Merging the release review publishes the release. The [merge queue](#merge-queue) lands the review on `main`. Once the
[push queue](#pushing-main) pushes a `main` whose `VERSION` changed from agent-desk's main checkout, it runs
`scripts/release.py publish` there, as `just release publish` does. Publishing refuses unless the checkout is on `main`
without uncommitted changes to tracked files, and `origin`'s `main` holds the commit that last changed `VERSION`. So a
release branch or an unpushed `main` never publishes. Publishing then runs four steps:

1. It tags `vX.Y.Z` in local git at the commit on `main` that last changed `VERSION`, unless the tag exists. A tag that
   names another commit stops the publish.
2. It pushes the tag to `origin`, when the checkout has one.
3. It runs the release step of the config's [`host`](#the-config). For `github`, that's `gh release create` with the
   version's changelog section as its notes, unless the release exists. For `none`, the step does nothing.
4. When the checkout has a `public` git remote, it starts the public publish in a systemd user unit of its own,
   `agent-desk-publish-vX.Y.Z`. It returns without waiting, so the push queue's tick ends at once. Without that remote,
   it says it skipped this step.

When a step fails, publishing leaves the tag in place and prints why. Running `just release publish` again skips what
finished and does the rest.

agent-desk's development history stays in its private repository. The public repository gets each release as one
snapshot commit, whose only parent is the previous release's snapshot. So the public history holds only release commits.
The public publish, `scripts/publish.py vX.Y.Z`, logs to the journal (`journalctl --user -u agent-desk-publish-vX.Y.Z`)
and runs these steps:

1. It builds the public tree in a temporary folder. The tree holds the files the tag holds, minus the paths that
   `scripts/publish-exclude` lists, with the contents of `public/` laid over the root.
2. It refuses when a line or path of the tree matches a pattern in `scripts/publish-forbid`, such as this machine's user
   and host names, and names each file and line. For a binary file, one that holds a NUL byte or isn't valid UTF-8, it
   checks only the path. So a picture's compressed bytes never match by chance, and a person still needs to look at each
   picture.
3. It runs the `test-hosted` workflow at the tag with `gh workflow run` and waits up to 20 minutes for it. GitHub can
   answer 404 for a run it just created, so for the first minute a 404 only makes the publish ask again. It refuses
   unless the workflow passed, and names the run's link. The workflow builds the same public tree and runs the suites on
   it, so a test that needs a file the publish drops fails here.
4. It commits the tree as `Release X.Y.Z` on the public `main` and checks the commit with `scripts/publish_history.py`.
   That script refuses, and names the commits, when a local branch, a tag, or one of `origin`'s branches also reaches a
   commit in the new commit's history. The step pushes the commit to the public `main` and as the tag `vX.Y.Z` in one
   atomic push that never forces. Then it fetches the public `main` back with `git fetch --no-tags public main` and
   checks `FETCH_HEAD` the same way.
5. It creates the public repository's GitHub Release with the version's changelog section as notes, unless the release
   exists.

When the public repository already holds a version's tag, the publish skips to the last step, so a rerun after a
finished publish does nothing. After a failure, `just release publish` starts the public publish again, with a new
hosted test. `python3 scripts/publish.py vX.Y.Z` runs it in the foreground. `--dry-run` builds and checks the tree and
prints the files that would change since the public `main`, without the hosted test or a push. `--tree <dir> <revision>`
writes the public tree of any revision, such as `HEAD`, into a new or empty folder and exits, so you can run the suites
on it.
