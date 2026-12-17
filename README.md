# agent-desk

agent-desk hands a project's issues to headless Claude Code or Codex agents and brings their work back to you as
reviews. You file an issue and label it `agent-ready`, and agent-desk starts an agent in a separate worktree. The agent
writes the change, runs the tests, and opens a review. You read the diff, then either press Merge or send the agent back
with a comment. A web page and a pane beside the Claude Code chat show the agents' work and what needs you.

Everything runs on your machine. Issues and reviews live in a local SQLite store. The dispatcher starts a run as a
systemd unit with its own time limit and memory claim, and a branch's tests run locally before it merges. One copy of
agent-desk serves every project you register. GitHub is optional. agent-desk can push `main` and agent branches to
GitHub and publish releases there, and a project kept only on your machine doesn't need a GitHub account.

![The agent-desk web page: issues grouped by stage on the left, and the selected issue's review on the right](docs/images/web-page.png)

## Prerequisites

agent-desk runs on Linux with systemd. `agent-desk doctor` checks the items below and says how to fix what's missing:

- A systemd user manager that `systemctl --user` can reach, and cgroup v2 mounted at `/sys/fs/cgroup`.
- `git`, `python3`, Node 24 or newer, `flock` from util-linux, and `loginctl` and `busctl` from systemd.
- A git identity for the agents' commits: `git config --global user.name "Your Name"` and
  `git config --global user.email you@example.com`.
- [Claude Code](https://claude.com/claude-code), signed in to the account the agents run on.
- Lingering, on a machine without a desktop session, so the timers keep running after you log out:
  `sudo loginctl enable-linger $USER`.

GitHub and a `gh` login are optional. When a project's `.agent-desk.json` sets `"host": "github"`, agent-desk uses `gh`
only to publish releases and to import issues from GitHub. A project whose `host` is `none` doesn't need either one.
Read [SECURITY.md](SECURITY.md) first to learn who can start a run on your machine and what an agent can reach.

## Quickstart

This walk-through sets up agent-desk and a copy of [agent-desk-demo](https://github.com/erjand/agent-desk-demo), a small
Python package for trying agent-desk out. An agent works one issue into a review, and you merge it.

### Install

Install the plugin, which holds the pane and the agents' skills. Clone this repository for the `agent-desk` command:

```bash
claude plugin marketplace add erjand/agent-desk
claude plugin install agent-desk
git clone https://github.com/erjand/agent-desk ~/agent-desk
~/agent-desk/install.sh
```

`install.sh` links `~/.local/bin/agent-desk` to the clone, and tells you when `~/.local/bin` isn't on your PATH. Then
turn on the services, which serve every project you register:

```bash
agent-desk dispatch install   # the dispatcher, which starts the runs
agent-desk chores on          # the timers that move the merge queue, fix conflicts, and run chores
agent-desk web on             # the web page at http://127.0.0.1:7480
agent-desk backup install     # the backup timer, which backs up the local store every 15 minutes
```

The backup timer commits every issue, review, and comment as JSON to a git repository at `~/dev/repo/agent-desk-data`.
To use another folder, set `AGENT_DESK_DATA` when you run `backup install`. Once a day it also saves a snapshot of the
whole database, and it keeps seven days of them. Without the timer, agent-desk doesn't keep a backup. [Backup and
restore](docs/reference.md#backup-and-restore) explains how to push the repository to a remote and restore from either.

To work on agent-desk itself, clone it and run `./install.sh` without the marketplace plugin, as
[CONTRIBUTING.md](CONTRIBUTING.md) describes.

### Set up the demo project

Clone the demo and keep it on this machine, so agent-desk doesn't push anything:

```bash
git clone https://github.com/erjand/agent-desk-demo ~/agent-desk-demo
cd ~/agent-desk-demo
git remote remove origin
sed -i 's/"host": "github"/"host": "none"/' .agent-desk.json
git commit -qam "Keep the demo on this machine"
agent-desk install demo/agent-desk-demo
agent-desk doctor
```

`agent-desk install` records the checkout and registers the project in the local store. `agent-desk doctor` should end
with `0 failed`. If a check fails, follow the fix printed under it, and see [Troubleshooting](#troubleshooting).

### Work an issue

1. Open <http://127.0.0.1:7480>. The demo's tab shows an empty board.
2. Press New Issue, or `i`, check the Agent-Ready box, and file an issue such as this one:

   > **Add truncate(text, width)**
   >
   > Add `truncate(text, width)` to `tinytext`. It cuts the text at the last word boundary that fits in `width`
   > characters and adds `…`, and returns text that already fits unchanged. Add tests.

   Or run `agent-desk issue create --title "..." --body "..." --label agent-ready` in the demo's checkout.
3. The card moves to Queued, then to Working when the dispatcher starts the agent. The card's Agent Log tab shows what
   the agent is doing. A task this size takes a few minutes.
4. When the agent finishes, the card moves to Needs You with its review. Read the review's description and its Files
   Changed tab, and check that its branch check passed.

   ![A review's Files Changed tab: a file tree beside the diff, with Merge in the header](docs/images/review-files.png)

5. To ask for a change, comment on a line of the diff or write in the review's comment box, then press Send to Agent.
   The agent goes back to work on the same branch, and the card returns to Needs You when it finishes.
6. Press Merge. The merge queue tests the review merged with `main`, then fast-forwards `main`. The cleanup then closes
   the issue and deletes the branch.

To watch from Claude Code instead, run `/agent-desk` in a session in the demo's checkout. The pane docks beside the chat
with the same board and buttons. The pane doesn't show a review's description or diff; press the review to open it on
the web page. To read a review from a terminal, run `agent-desk review view <n>` for its description, comments, and
branch. Then run `git diff main...<branch>` in the demo's checkout to see its changes.

![The agent-desk pane in Claude Code: Needs You, Queued, and the other sections with their buttons](docs/images/pane.png)

### Set up your own project

Run `agent-desk install` from your project's main checkout. If the project doesn't have a `.agent-desk.json`, the
command writes a starter one. Fill in its `test` command as [Configuration](#configuration) describes, and add an Agent
desk section to the project's AGENTS.md. Commit both files and run `agent-desk doctor`. If the project has no remote, or
its origin is a path on disk, pass the project's name as an argument: `agent-desk install <owner>/<repo>`.

## How work flows

```mermaid
flowchart TD
    issue["Issue in the local store"] -->|"you label it agent-ready"| gates
    gates{"The dispatcher's gates: mode, usage limit, hold,<br/>blockers, serial group, slot, target, memory"}
    gates -->|"all clear"| unit["A systemd unit runs<br/>agent-desk work-issue"]
    unit --> worktree["A worktree on agent/issue-n,<br/>beside the main checkout"]
    worktree --> runner["The project runner works the issue<br/>with the work-issue skill"]
    runner --> review["A review in the local store"]
    runner -.->|"needs a decision"| design["Needs Design:<br/>you answer on the issue"]
    design -.-> issue
    review --> check["The branch check runs the<br/>project's test command"]
    check --> you{"You read the review"}
    you -->|"Send to Agent, or an @agent comment"| gates
    you -->|"Merge"| queue["The merge queue tests the review<br/>merged with main, then lands it"]
    queue --> cleanup["The cleanup closes the issue<br/>and deletes the branch"]
```

1. You label an issue `agent-ready`. It stays in Queued until the dispatcher's gates clear. The desk's mode has to allow
   the start, no open issue can block it, and no other issue can hold its serial group. The project needs a free agent
   slot, and the machine needs the memory. Drag a project's queued cards to set their start order.
2. The dispatcher starts `agent-desk work-issue <n>` as a systemd unit. The agent works on `agent/issue-<n>` in one of
   the project's pooled worktrees, `../<repo>-agent-<k>`, and commits as it goes. It opens a draft review at its first
   commit, so the work survives the run's time limit.
3. The agent marks the review ready when it's done, and its run ends. The dispatcher then tests the branch's newest
   commit merged with `main`, and tests it again each time the branch moves. It keeps a worktree for each check slot
   and runs the project's `test` command there. When the check fails, the desk starts a fix run that gets the check's
   log.
4. When an agent needs a decision from you, it moves the issue to Needs Design and asks under `## Decisions Needed`. The
   questions are numbered and their options lettered, so you can answer `1B`. When you send a comment to the agent on
   the issue or the review, another run starts on the same branch.
5. Merge adds the review to the merge queue. The queue tests the review merged with the newest `main`, lands it, and
   runs the project's sync command. Then the cleanup closes the issue and deletes the branch.

The same dispatcher runs the desk's other work, each run in a unit with its own log. That work includes chores such as a
weekly audit or refactor, fixes that resolve a review's conflicts with `main`, and discussions of issues labelled
`idea`. The Auto, Manual, and Hold buttons in the web page's header set whether new runs start on their own, only when
you press Start, or not at all. [The reference](docs/reference.md) describes the parts, starting from the [issue
lifecycle](docs/reference.md#issue-lifecycle).

## Configuration

Each project has a `.agent-desk.json` committed in its main checkout:

```json
{
  "title": "Lantern Game",
  "host": "github",
  "test": "just test",
  "worktree": { "seeds": [".godot/imported"], "setup": "just build" },
  "sync": { "run": "just build", "skipWhile": ["godot"] },
  "chores": { "every": { "refactor": 3 } }
}
```

| Key | What it sets |
| --- | --- |
| `title` | The project's name on the page and in the pane |
| `host` | `github` to push `main` and publish releases there, or `none` for a project kept on this machine |
| `issueRunner` | `claude` (default) or `codex` for headless agent runs |
| `test` | The command the branch check runs. Leave it empty to turn the checks off, and reviews merge untested |
| `testMinutes`, `limitMinutes` | The time limit for a branch check, and for each kind of run |
| `checkCPUs` | The CPU threads a branch check may use at once |
| `checkMemoryGB` | The memory ceiling of a branch check, in GB, when it needs more than an agent run's |
| `env` | Environment variables for runs, checks, and every worktree the desk makes |
| `slots` | How many agent, chore, fix, and check runs the project can have at once |
| `worktree` | Paths to copy into a new worktree, a command that sets it up, whether runs share a pool of worktrees, and `"mode": "branch"` to run agents, chores, and fixes [one at a time in one checkout](docs/reference.md#branch-mode) |
| `sync` | A command to run in the main checkout after the merge queue moves `main` |
| `chores` | The chore skills the project runs and the days between their runs |
| `fixes`, `resources`, `presence`, `models` | Conflict fixes, memory limits, when chores start, and each run's model |

[The config](docs/reference.md#the-config) in the reference lists every key with its default.

Add an Agent desk section to the project's AGENTS.md. If the project's AGENTS.md is shared beyond the project, use its
CLAUDE.md instead. The `/agent-desk:work-issue` and `/agent-desk:create-issue` skills read the section to learn the test
command, how agents show a visual change, which files make an issue `serial`, and where design docs and ideas go.

## Troubleshooting

Run `agent-desk doctor` from a project's checkout first. It marks each check `ok`, `warn`, or `fail`, prints a fix under
any warning or failure, and exits 1 when a check fails.

| `doctor` reports | What to do |
| --- | --- |
| A command isn't on PATH, or Node is older than 24 | Install it. The fix names the package |
| git has no `user.name` or `user.email` for this account | Set them with the `git config --global` commands `doctor` prints |
| `systemctl --user` can't reach the user's manager | Log in to a session with a systemd user manager, or enable lingering |
| `/sys/fs/cgroup` isn't cgroup v2 | Boot with `systemd.unified_cgroup_hierarchy=1` |
| `agent-desk` isn't on PATH, or runs another checkout | Run `install.sh` from the clone that should be live |
| Claude Code doesn't load the agent-desk plugin, or loads two | Run `install.sh`, and remove the extra plugin it names |
| The plugin's version differs from the clone's, or lacks a skill | Run `claude plugin update agent-desk`, or pull the clone |
| The state folder is open to other accounts | `chmod 700 ~/.local/state/agent-desk` |
| Files are left over from an older agent-desk | Delete them with the `rm -r` command `doctor` prints |
| The local store is missing, unreadable, or fails SQLite's quick check | Run `agent-desk install` in a project, or restore it as [Backup and restore](docs/reference.md#backup-and-restore) describes |
| The store's schema is newer than the checkout | Pull the clone that `agent-desk` on PATH runs |
| The weekly usage limit can't read your usage | Sign in to Claude Code again, or run `agent-desk usage-limit off` |
| The dispatcher, a timer, or the web page isn't active, or runs another checkout | Run the command `doctor` names, such as `agent-desk dispatch install` |
| `agentdesk.slice` is missing or differs | Run `agent-desk dispatch install` |
| No desktop session and no lingering | `sudo loginctl enable-linger $USER` |
| `.agent-desk.json` is missing or fails a check | Run `agent-desk install`, or fix the line `doctor` names |
| The config doesn't set a `test` command | Set `test`, or accept that the project's reviews merge untested |
| The projects file or the store doesn't record the checkout | Run `agent-desk install` from the main checkout |
| `gh` is missing or logged out, for a `github` project | Install `gh` and run `gh auth login`, or set `host` to `none` |
| GitHub has an open PR from an `agent/*` branch | Open a review for the branch with `agent-desk review create`, and close the PR |
| Claude Code can't find the skill for a chore | Install the skill, or take it out of `chores.every` |

If another program is using port 7480, run `AGENT_DESK_WEB_PORT=7481 agent-desk web on` to serve the web page on another
port. The service keeps that port through upgrades, and the pane opens items on it.

When a run fails, its card in Needs You shows the `journalctl --user -u <unit>` command that prints the run's log. The
Agent Log tab shows the agent's session. `journalctl --user -u agent-desk-dispatch` prints the dispatcher's log. A
waiting card's note names the gate that holds it, such as `waits for memory: 5.3 GB free of 1 GB + 8 GB reserve`.

## Upgrade

1. Pull the clone that `agent-desk` on PATH runs.
2. Run `./install.sh` from it to point the command, the plugin, and the systemd user units at the clone again. If you
   installed the plugin from the marketplace, also run `claude plugin update agent-desk` and restart Claude Code.
3. Run `agent-desk doctor` from each project's main checkout, and follow the fix under any warning or failure.

[CHANGELOG.md](CHANGELOG.md) lists the changes in each release and marks breaking changes with **Breaking**. [Installing
and upgrading](docs/reference.md#installing-and-upgrading) says which services to restart.

## Documentation

- [docs/reference.md](docs/reference.md): every command and config key, and how the parts work, from the dispatcher and
  the merge queue to the pane, the web page, the local store, backups, and releases.
- [CONTRIBUTING.md](CONTRIBUTING.md): how to run the tests and how a change reaches `main`.
- [SECURITY.md](SECURITY.md): who can start a run, what an agent can reach, and how to report a vulnerability.
- [CHANGELOG.md](CHANGELOG.md): the changes in each release.

## License

agent-desk is released under the MIT license in [`LICENSE`](LICENSE). The web page vendors Preact, htm, and `marked`,
which keep their own licenses. [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md) lists them.
