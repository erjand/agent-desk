---
name: resource-report
description: Report what's using this workstation's memory and CPU, by project, agent, and app, and list what could be freed, such as stale temp folders, finished worktrees, and leftover game or build processes. It doesn't change anything. Use when the user asks why memory or swap is full, what agents are consuming, or what can be cleaned up, or from the agent-desk pane's Report button or the web page's Audit with Claude button.
---

# Resource Report

Find what's using the machine's memory and CPU and what could be freed, then report it without changing anything. The
user decides what goes. Act only on items they name, in the same conversation.

The skill runs in two places. The pane's Report button runs it in the user's Claude Code session. The Audit with
Claude button in the web page's Resources view runs it in the desk chat. There, its arguments are the figures the view
showed: free memory, the share the dispatcher keeps for the user, and the runs the dispatcher holds back for memory.
Start the report from those figures, and say how they changed by the time you read the machine. In the desk chat, each
message the user sends continues the same session. The user names the items to free in later messages, and the rules
below apply there too.

## Step 1: Read the machine's state

1. Memory, swap, and the OOM guard: `free -h`, `zramctl`, `df -h /tmp`, and `earlyoom`'s thresholds from
   `systemctl cat earlyoom` and `/etc/default/earlyoom`. When swap is zram, it keeps compressed pages in RAM, so RAM
   used already includes its compressed size. `earlyoom` stops the largest process only when free RAM and free swap
   are both under its thresholds. Once swap is used up, free RAM is the margin that matters.
2. CPU: `uptime`, and two samples of the busiest processes a few seconds apart, such as `top -b -n 2 -d 3 -o %CPU`.
3. Processes by memory, with how much of each is swapped out. Use
   `ps -eo pid,ppid,rss,etime,args --sort=-rss | head -30`, and sum `VmSwap` from `/proc/<pid>/status` by process name,
   so a browser's content processes show as one row:

   ```bash
   cat /proc/[0-9]*/status 2>/dev/null | awk '/^Name:/ { n = substr($0, 7) } /^VmSwap:/ { s[n] += $2; t += $2 }
     END { for (n in s) if (s[n]) printf "%8.1f MB  %s\n", s[n] / 1024, n; printf "%8.1f MB  total\n", t / 1024 }' |
     sort -rn | head -20
   ```

   The `cat` skips a process that exits while it reads. If `awk` read the files itself, it would stop at the first one
   that's gone.

## Step 2: Attribute it

Group the processes and say who each group belongs to. A process's working directory, from
`readlink /proc/<pid>/cwd`, tells you its checkout.

- **Agents.** agent-desk runs each agent in one of the project's pooled worktrees, `../<repo>-agent-<k>`, or in
  `../<repo>-issue-<n>` or `../<repo>-chore-*`, beside the project's main checkout. A pooled worktree's branch, from
  `git -C <worktree> branch --show-current`, names the issue or chore that last worked there. Its projects file, `${XDG_CONFIG_HOME:-~/.config}/agent-desk/projects`, lists each project's repository
  and main checkout. Its state, such as the run log `runs.jsonl`, is in `${XDG_STATE_HOME:-~/.local/state}/agent-desk/`.
  agent-desk's own checkout is the one the `agent-desk` command on PATH runs, two folders above
  `readlink -f "$(command -v agent-desk)"`. When the plugin was installed from a marketplace, Claude Code's plugin
  cache holds a separate copy of this skill outside the checkout. Name each agent's issue, and say whether the agent is
  still running. A running agent's issue has the status `in-progress`, and its run is an active systemd user unit named
  `agent-desk-<kind>-<project>-<target>-<id>.service`. `systemctl --user list-units 'agent-desk-*.service'
  --state=active` lists these units beside the dispatcher's own unit. Read each run's memory, swap, and CPU time with
  `systemctl --user show <unit> -p MemoryCurrent,MemorySwapCurrent,CPUUsageNSec`. These figures include all the
  processes the run started.
- **The user's sessions.** Interactive Claude Code sessions, the games, editors, and servers they started, and their
  scratchpads under `/tmp/claude-<uid>/<project>/<session>/`. A session is live when its transcript,
  `~/.claude/projects/<project>/<session>.jsonl`, changed in the last hour, or when a process has files open in its
  folder.
- **The user's apps.** IDEs, browsers, the desktop shell, and indexers such as `baloo_file`. Note the ones that have
  been idle for days with much of their memory swapped out. Never suggest closing one based on inference alone. Name
  it and let the user judge.

## Step 3: Find what could be freed

Check each candidate before you list it. Give its size, its age (from the newest file inside), and its owner.

- **Temp files.** `/tmp` is a tmpfs, so its files sit in RAM and swap. zram's `DATA` from `zramctl` holds two things.
  One is the swapped pages of all processes, which the `VmSwap` sum from Step 1 gives. The other is the swapped part
  of the tmpfs, which is at most its used size from `df -h /tmp`. Name both figures in the report, so the user sees
  how much of the swap temp files take up. `/tmp` can hold over 100,000 entries. That's more than a shell glob such as
  `/tmp/*` can pass to one command, and a list of each entry buries the leaks. Size every entry without a glob, and
  group the entries by name with the random suffix removed, so a thousand `agent-desk-web-*` folders show as one row
  with a count and a total:

  ```bash
  find /tmp -mindepth 1 -maxdepth 1 -print0 | du -xs --files0-from=- 2>/dev/null |
    awk -F'\t' '{ n = $2; sub(/^.*\//, "", n)
      if (match(n, /[-._][A-Za-z0-9_]{6,}$/)) n = substr(n, 1, RSTART) "*"
      else if (match(n, /[A-Za-z0-9_]{6}$/)) { t = substr(n, RSTART)
        if ((t ~ /[A-Z]/) + (t ~ /[a-z]/) + (t ~ /[0-9_]/) >= 2) n = substr(n, 1, RSTART - 1) "*" }
      gsub(/[0-9]+/, "N", n); kb[n] += $1; c[n]++ }
      END { for (n in kb) printf "%9.1f MB %7d  %s\n", kb[n] / 1024, c[n], n }' | sort -rn | head -40
  ```

  To find a group of many small entries, sort by the count column with `sort -k3,3rn`. The row named `*` holds names
  that are random from start to end. List a group's members with `find /tmp -maxdepth 1 -name '<prefix>*'`. Size the
  session scratchpads inside `claude-<uid>` the same way, with
  `find /tmp/claude-$(id -u) -mindepth 2 -maxdepth 2 -print0 | du -xs --files0-from=- | sort -rn | head -20`.

  A folder is a candidate when nothing inside it changed in the last day, and no process uses it as its working
  directory or holds a file open in it. Check both with the commands under
  [Checking a group in one pass](#checking-a-group-in-one-pass): run the `/proc` scan once for the whole report or
  group, never once per folder. `find <dir> -mmin -1440 -print -quit` prints the first path in the folder that changed
  in the last day, and prints nothing for an untouched folder. Claude Code's shell runs `find` as `bfs`. `bfs` rejects
  relative dates such as `-newermt '-1 day'`: it writes an error to stderr and prints nothing else. A broken check then
  makes all folders look untouched, so trust an empty result only when `find` exits 0. Leave apps' own folders alone,
  such as browser and IDE folders, `.dotnet`, and daemon sockets.
- **Scratch folders.** `.scratch/` in each checkout. The projects' Memory rule puts large intermediate files there.
- **Worktrees.** For each registered project, list its worktrees with `git worktree list`. For each worktree, check its
  branch, its review's state (`agent-desk review list --state all --head <branch> --json number,state`), commits not
  in `origin/main`, uncommitted changes, and processes inside. A worktree is a candidate when its review merged or
  closed and its only uncommitted changes are generated files that `main` already tracks.
  Never list the worktrees that a project's AGENTS.md or the user's memory says to keep.
- **Leftover processes.** Games, benchmarks, build servers such as `VBCSCompiler`, Blender, Godot editors, and local
  servers whose checkout doesn't have a live session or running agent.

## Step 4: Report

Start with one line on the state: free RAM, free swap, CPU, and how far free RAM is from `earlyoom`'s threshold. Then
give two tables, largest first:

1. **Using it now**: group, owner, memory (resident and swapped), CPU, and whether it's live.
2. **Could be freed**: item, size, age, owner, why it's safe, and the command that frees it.

Number the rows of the second table so the user can answer with numbers. End with the two or three moves that free
the most for the least risk. If nothing is worth freeing, say so.

## Checking a group in one pass

Reading `/proc` for each folder repeats a scan of every process, and for a group of a thousand folders that runs past
the Bash tool's 10-minute limit. Read it once, before you check or delete any folder of the group. This prints the
entries directly under `root` that a process uses as its working directory or holds a file open in:

```bash
root=/tmp
for p in /proc/[0-9]*; do readlink "$p/cwd" "$p"/fd/*; done 2>/dev/null |
  sed -n "s| (deleted)\$||; s|^\($root/[^/]*\).*|\1|p" | sort -u
```

Set `root` to `/tmp/claude-$(id -u)/<project>` to find the session scratchpads in use. The scan reads only your own
processes, since `/proc` hides other users' links.

To delete a group the user named, run this as one command, with `prefix` set to the group's name without its random
suffix. It lists the group's members, keeps each one a process holds or that has a path changed in the last day, and
deletes the rest with one `rm`. It stops without deleting when the age check fails, as a `bfs` error would make it.
A group of 1,500 folders takes under a second.

```bash
set -o pipefail; export LC_ALL=C
root=/tmp prefix=mountain-terrain-
lines() { printf '%s\n' "$@" | sed '/^$/d' | sort -u; }
top() { sed -n "s| (deleted)\$||; s|^\($root/[^/]*\).*|\1|p" | sort -u; }
members=$(find "$root" -mindepth 1 -maxdepth 1 -name "$prefix*" | sort) || exit
held=$(for p in /proc/[0-9]*; do readlink "$p/cwd" "$p"/fd/*; done 2>/dev/null | top)
recent=$(lines "$members" | tr '\n' '\0' | xargs -0 -r sh -c 'find "$@" -mmin -1440' sh | top) ||
  { echo 'The age check failed, so nothing was deleted.'; exit 1; }
keep=$(comm -12 <(lines "$members") <(lines "$held" "$recent"))
gone=$(comm -23 <(lines "$members") <(lines "$keep"))
echo "Deleting $(lines "$gone" | wc -l) of $(lines "$members" | wc -l). Kept:"; lines "$keep"
lines "$gone" | tr '\n' '\0' | xargs -0 -r rm -rf --
```

Tell the user which folders it kept and why.

## Rules

- **Don't change anything until the user names what goes.** Then free only those items, and check each one again
  first, with one `/proc` scan for all of them as [Checking a group in one pass](#checking-a-group-in-one-pass) shows,
  never a scan per folder. If a folder changed or gained an open file since the report, keep it and tell the user why.
- **Never discard work you didn't create without that answer.** Uncommitted changes, unpushed commits, and files that
  a live session or running agent uses aren't candidates, however stale they look.
- **Stop processes only when the user says to,** and only ones that a finished session or agent left behind. Never stop
  another session's running work or the user's apps.
