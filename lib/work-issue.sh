#!/usr/bin/env bash
# Works one issue with a headless agent on agent/issue-<n>, in the worktree that has the branch checked out or else one
# from the project's pool (lib/pool.sh), or in ../<repo>-issue-<n> when the project turns the pool off:
#   agent-desk work-issue 12
# The dispatcher runs it when the user labels an issue agent-ready, or starts a comment on the issue or its review with
# @agent. It moves the issue to in-progress, posts the session, runs the work-issue skill, and posts the outcome, on the
# review when REPLY_PR names the review that asked. It reads the issue, its labels, its comments, and its review from
# the local store, and writes its notes and state changes back there. Running it again for the same issue continues
# the same branch and review, with its base merged in first, and takes up the last run's session when that run was cut
# off. The base is main, or the branch a base:<branch> label names, which the worktree branches from and the review
# merges into. A run that stops without a review, and not early, removes its worktree, or puts a pooled one back in the
# pool without the branch, and the branch's copy on origin when origin's main holds it. A run that can't read the
# branch's reviews keeps all of these, and the issue stays in progress. A run that stops early, its agent ending its
# turn while a task it started still ran, says so, keeps its worktree, and exits with desk_stopped, and the next run
# takes up its session. The dispatcher starts the run only once the desk's mode, the issue's blockers, and its serial
# groups let it, so agent-desk serial claim moves the issue to in-progress at once; an issue claim finds blocked after
# all waits instead, and agent-desk serial release asks for its run later.
set -euo pipefail

work_issue_main() {
    issue=${1:?usage: agent-desk work-issue <issue>}
    source "$(dirname "$0")/common.sh"
    slug="issue-$issue"
    session=$(uuidgen)
    run_link=$(desk_run_link)
    reply_to=${REPLY_PR:-$issue}

    # Posts a note where the request came from. A request from the review also leaves a line on the issue, so the
    # issue's history shows every round of work.
    report() {
        if [[ $reply_to == "$issue" ]]; then
            desk_note issue "$issue" "$1"
        else
            desk_note review "$reply_to" "$1"
            desk_note issue "$issue" "$2"
        fi
    }

    # A request from the issue and one from its PR run under different workflow concurrency groups, so the second waits
    # here for the first. The worktree setup and the agent run close the lock's descriptor, so build servers and games
    # they leave running never hold it.
    exec 8>"$main/.git/agent-issue-$issue.lock"
    flock 8

    # A parent issue's work lives in its sub-issues, so labelling it again after the split starts no agent while any
    # sub-issue is open, and runs lib/close-parent.sh's short check once they have all closed. Its first run, before
    # any sub-issue exists, still splits it, and an @agent comment still reaches it to change the split.
    if [[ ${EVENT:-} == issues ]]; then
        subs=$(desk_store issue view "$issue" --json subIssues)
        open_subs=$(jq -r '.subIssues[] | select(.state == "OPEN") | "- #\(.number) \(.title)"' <<<"$subs")
        if [[ -n $open_subs ]]; then
            desk_leave_state "$issue" queued
            desk_note issue "$issue" "This parent issue's work is in its open sub-issues, so agent-desk started no \
agent. Label a sub-issue agent-ready to work it, or comment to the agent here to change the split.

$open_subs"
            exit 0
        fi
        # The check holds the issue's lock, with no serial claim, worktree under the project, or branch.
        if jq -e '.subIssues | length > 0' <<<"$subs" >/dev/null; then
            exec "$desk_lib/close-parent.sh" "$issue"
        fi
    fi

    # A worktree that a session holds, or the main checkout with the branch checked out, stops the run before the claim
    # moves the issue, which that session may still be working.
    if desk_pool_taken "agent/$slug"; then
        report "The agent didn't start: $desk_pool_busy$run_link." \
            "The agent didn't start on the feedback from #$reply_to: $desk_pool_busy$run_link."
        exit 1
    fi

    status_before=$(desk_issue_status "$issue")
    claim=0
    "$desk_lib/serial.sh" claim "$issue" || claim=$?
    if ((claim == 3)); then
        exit 0
    elif ((claim != 0)); then
        exit "$claim"
    fi
    # The issue is the agent's now, so a pick for Manual has done its work; a later run from a label waits for Start.
    python3 -B "$desk_lib/hold.py" spend "$issue" || true
    # The store keeps the workflow state apart from the labels, so these are the grouping labels alone, such as
    # base:<branch>, serial:<group>, and benchmark.
    issue_labels=$(desk_store issue view "$issue" --json labels | jq -r '[.labels[].name] | join(",")')
    # A base:<branch> label names the branch the work starts from and merges into, such as one that gathers a larger
    # change before it lands on main. A base the main checkout has no local branch for, or more than one, stops the run
    # before it waits for memory. The run reads only local branches, so it starts with origin out of reach.
    mapfile -t bases < <(desk_issue_bases "$issue_labels")
    base=${bases[0]:-main}
    stop=
    if ((${#bases[@]} > 1)); then
        # shellcheck disable=SC2016 # The backticks are Markdown for the comment, not command substitution.
        stop="the issue has more than one base label ($(printf '`base:%s` ' "${bases[@]}" | sed 's/ $//')). Keep \
one, then label the issue agent-ready again"
    elif [[ $base != main ]] && ! git -C "$main" show-ref --verify --quiet "refs/heads/$base"; then
        stop="the main checkout has no branch \`$base\`, which the issue's \`base:$base\` label names. Create the \
branch there or change the label, then label the issue agent-ready again"
    fi
    if [[ -n $stop ]]; then
        desk_free_issue "$issue"
        report "The agent didn't start: $stop$run_link." \
            "The agent didn't start on the feedback from #$reply_to: $stop$run_link."
        "$desk_lib/serial.sh" release
        exit 1
    fi
    if ! desk_runner_flags agent "$issue_labels"; then
        stop=$desk_runner_error
        desk_free_issue "$issue"
        report "The agent didn't start: $stop$run_link." \
            "The agent didn't start on feedback from #$reply_to: $stop$run_link."
        "$desk_lib/serial.sh" release
        exit 1
    fi
    # The run waits here, holding its slot, until the machine has the memory its issue's kind of work needs.
    desk_memory_start agent "$issue_labels"

    # A branch the desk has already worked continues, with its base merged in. The worktree that has it checked out
    # keeps the last run's session for this one to take up; a pooled worktree that another run used since starts a
    # new session.
    branch_existed=0
    git -C "$main" show-ref --verify --quiet "refs/heads/agent/$slug" && branch_existed=1
    picked=0
    desk_pool_pick "$slug" || picked=$?
    if ((picked)); then
        # A worktree taken since the check before the claim gives the issue back the state the claim moved it from.
        if ((picked == 2)); then
            [[ $status_before == in-progress || $status_before == closed ]] ||
                desk_store issue edit "$issue" --status "$status_before" >/dev/null
        else
            desk_free_issue "$issue"
        fi
        report "The agent didn't start: $desk_pool_busy$run_link." \
            "The agent didn't start on the feedback from #$reply_to: $desk_pool_busy$run_link."
        "$desk_lib/serial.sh" release
        exit 1
    fi
    # A run cut off, at its time limit or by hand, left its session on this machine, so the next run takes that session
    # up again, with all it knew, in place of a new one. So does a run that stopped early, when the agent ended its turn
    # while a task it started still ran. The notes on the issue and its review say whether the last run was cut off or
    # stopped early, with the task it stopped, and which session it ran.
    kept=0
    [[ $desk_pool_mode == kept ]] && kept=1
    continuing=$((kept || branch_existed))
    resumed=
    cut_off=no
    last_session=
    stopped_task=
    last_runner=
    read -r cut_off last_runner last_session stopped_task < <({ desk_store issue view "$issue" --json comments
        desk_store review view "agent/$slug" --json comments 2>/dev/null || true; } |
        jq -c '.comments[] | {id, createdAt, body}' | python3 -B -c '
import json, re, sys
notes = sorted((json.loads(line) for line in sys.stdin if line.strip()), key=lambda one: (one["createdAt"], one["id"]))
ours = [one["body"] for one in notes if re.match(r"An agent started|The agent (finished|stopped|run)", one["body"])]
last = ours[-1] if ours else ""
early = re.match(r"The agent stopped early: it ended its turn while (.+?) still ran, so the run stopped it\.", last)
cut = "early" if early else "yes" if last.startswith("The agent run") and "cancelled" in last.split("(")[0] else "no"
starts = [body for body in ours if body.startswith("An agent started on `agent/issue-") and
          ("claude --resume " in body or "Codex session ID is in the run log" in body)]
match = re.search(r"claude --resume ([0-9a-f-]+)", starts[-1]) if starts else None
runner = "claude" if match else "-"
if starts and not match:
    runner = "local" if "Local Codex session ID is in the run log" in starts[-1] else "codex"
print(cut, runner, match.group(1) if match else "-", early.group(1) if early else "")') || true
    [[ $last_session == - ]] && last_session=
    marker=
    if [[ $desk_runner != claude && $kept == 1 ]]; then
        marker=$(git -C "$dest" rev-parse --path-format=absolute --git-path agent-desk-codex-session)
    fi
    if [[ ($cut_off == yes || $cut_off == early) && $kept == 1 && $desk_runner == "$last_runner" ]]; then
        if [[ $desk_runner != claude ]]; then
            resumed=$(desk_codex_thread "$marker") || resumed=
        elif desk_has_claude_session "$last_session"; then
            resumed=$last_session
        fi
    fi

    if [[ -n $marker && -z $resumed ]] && ! rm -f -- "$marker"; then
        desk_free_issue "$issue"
        "$desk_lib/serial.sh" release
        return 1
    fi
    started="An agent started on \`agent/$slug\`${resumed:+, taking up the session stopped last time,}$run_link."
    takeover=$(desk_takeover_note "$dest" "${resumed:-$session}")
    report "$started $takeover" "An agent started on feedback from #$reply_to$run_link."

    # A failed setup, such as a main that doesn't build, frees the issue as a run that stops without a PR does. A run
    # that returns to the branch's open review starts the agent anyway, with the setup's output, so it can repair a
    # branch that stopped building after it merged its base.
    desk_setup_may_fail=
    if ((branch_existed)) && [[ -n $(desk_open_review "agent/$slug") ]]; then
        desk_setup_may_fail=1
    fi
    if ! desk_pool_prepare "$slug" "$base"; then
        desk_free_issue "$issue"
        report "The agent didn't start: $desk_worktree_failed$run_link." \
            "The agent didn't start on the feedback from #$reply_to: $desk_worktree_failed$run_link."
        "$desk_lib/serial.sh" release
        exit 1
    fi

    # A worktree an earlier run left takes in its base first, so the agent goes on from the fixes that landed since,
    # such as the project's own tools.
    merged=
    if ((continuing)); then
        if ! changed=$(git -C "$dest" status --porcelain --untracked-files=no); then
            merged="git can't read the worktree's changes, so agent-desk left $base unmerged: repair the worktree \
without losing the edits in its files, then merge it."
        elif [[ -n $changed ]]; then
            merged="The worktree has uncommitted changes, so agent-desk left $base unmerged: commit or drop them, then \
merge it."
        elif git -C "$dest" merge -q --no-edit "refs/heads/$base" >/dev/null 2>&1; then
            merged="agent-desk merged $base into the branch, so it has what landed since."
        else
            git -C "$dest" merge --abort 2>/dev/null || true
            merged="$base conflicts with the branch, and agent-desk left it unmerged: merge it and resolve the \
conflicts first."
        fi
        echo "$merged"
    fi

    # The opener names the review for a run its review asked for, and the issue otherwise. Claude Code expands a slash
    # command only at the very start of a prompt, so the opener follows the command there, and leads every other prompt.
    if [[ $reply_to == "$issue" ]]; then
        opener=$(desk_unattended issue "$issue")
    else
        opener=$(desk_unattended review "$reply_to")
    fi
    prompt="/agent-desk:work-issue $issue

$opener"
    carry_on="Read the comments on the issue and its review since your last commit for anything new, then carry on \
with the /agent-desk:work-issue skill from where you stopped: commit, open or update the draft review, verify, and \
finish."
    resume=
    if [[ -n $resumed && $cut_off == early ]]; then
        resume="agent-desk stopped your last run on #$issue early: you ended your turn while $stopped_task still \
ran, so the run stopped it, and this run takes up the same session. $merged Run it again in the foreground, and don't \
end your turn until it returns: if your shell moves it to the background, wait for it to finish before you go on. \
$carry_on"
    elif [[ -n $resumed ]]; then
        resume="agent-desk stopped your last run on #$issue before it finished, at the run's time limit or because \
the user paused it, and this run takes up the same session. $merged $carry_on"
    fi
    if [[ -n $resume ]]; then
        prompt="$opener

$resume"
    fi

    status=0
    stream=$(mktemp)
    # The run's stream-json goes to a file too, for its length and turns in the run log.
    if [[ $desk_runner != claude ]]; then
        marker=${marker:-$(git -C "$dest" rev-parse --path-format=absolute --git-path agent-desk-codex-session)}
        handoff="$opener

Work issue #$issue. Read and follow $desk_root/inbox/skills/work-issue/SKILL.md.
Agent Desk already claimed the issue and prepared this worktree. Begin with Step 2.
Use the installed agent-desk command for the project's store and keep the main checkout untouched."
        if [[ -n $resume ]]; then
            handoff="$handoff

$resume"
        fi
        prompt=$handoff
    fi
    setup_note=$(desk_setup_note)
    if [[ -n $setup_note ]]; then
        prompt+=$'\n\n'$setup_note
    fi
    desk_run "$dest" "$stream" "$prompt" "$session" "$resumed" "$marker" 8>&- 9>&- || status=$?
    # A run that stopped early names the task it stopped, for the note and the next run's prompt.
    left=$(desk_left_task "$stream" "$status")

    # The agent moves the issue to needs-design when it stops for a decision, and has commented already.
    status_now=$(desk_store issue view "$issue" --json status | jq -r .status)
    # A failed read says nothing about whether the agent opened a review, so the run then keeps what one would need.
    pr_number=
    pr=
    unread=
    if found=$(desk_store review list --head "agent/$slug" --state open --json number,isDraft |
        jq -r '.[0] | select(.)
    | "\(.number) review #\(.number)" + (if .isDraft then " (still a draft)" else " (ready for review)" end)'); then
        read -r pr_number pr <<<"$found"
    else
        unread="agent-desk couldn't read the reviews of \`agent/$slug\`"
        echo "$unread." >&2
    fi
    start=new
    if [[ -n $resumed ]]; then
        start=resumed
    elif ((continuing)); then
        start=feedback
    fi
    python3 -B "$desk_lib/run_log.py" record "$desk_model" "$desk_effort" "$stream" "$pr_number" \
        --labels "$issue_labels" --start "$start" || true
    rm -f "$stream" "${desk_setup_output:-}"
    early="The agent stopped early: it ended its turn while $left still ran, so the run stopped it."
    if [[ $status_now == needs-design && -z $pr && -z $unread ]]; then
        # The agent asked for a decision and opened no review. The run after the answer starts a new session and makes
        # the worktree again, so nothing waits on this one. A branch that holds work the agent never pushed stays.
        desk_end_leftovers "$dest"
        desk_remove_worktree "$dest" "agent/$slug" || true
        desk_drop_origin_branch "agent/$slug"
    elif [[ $status_now == needs-design ]]; then
        :
    elif [[ -n $left && -n $pr ]]; then
        # The next run takes up the session, so the issue keeps its worktree and stays in progress.
        desk_note issue "$issue" "$early Its work is on $pr, and the next run on the issue takes up the same \
session$run_link."
        desk_note review "$pr_number" "$early The next run on the issue takes up the same session$run_link."
    elif [[ -n $left ]]; then
        desk_note issue "$issue" "$early ${unread:-It opened no review yet}, and the next run on the issue takes up \
the same session$run_link."
    elif [[ $desk_runner == local && $status != 0 ]]; then
        desk_free_issue "$issue"
        failure="Local Codex using $desk_local_provider exited with status $status. See the run log for details$run_link."
        report "$failure" "The local Codex run on feedback from #$reply_to failed$run_link."
    elif [[ -n $pr ]]; then
        # The issue and the review both get the same note, whichever one asked.
        desk_note issue "$issue" "The agent finished: $pr$run_link."
        desk_note review "$pr_number" "The agent finished: $pr$run_link."
    elif [[ -n $unread ]]; then
        report "The agent stopped, and $unread, so the issue stays in progress and keeps its worktree$run_link." \
            "The agent stopped on the feedback from #$reply_to, and $unread, so the issue stays in progress and \
keeps its worktree$run_link."
    else
        desk_leave_state "$issue" in-progress
        report "The agent stopped without opening a PR$run_link." \
            "The agent stopped on the feedback from #$reply_to without a PR$run_link."
        # Nothing waits on the worktree, and a later run makes a new one. A branch that holds work the agent never
        # pushed stays. Origin's copy goes when origin's main holds it, and worktree.sh cuts a new branch from main.
        desk_end_leftovers "$dest"
        desk_remove_worktree "$dest" "agent/$slug" || true
        desk_drop_origin_branch "agent/$slug"
    fi
    # A pooled worktree goes back to the pool, with the review's branch checked out until another run takes it.
    desk_pool_done
    # An issue that stopped for a decision or without a PR no longer holds the serial slot, so the queue moves on.
    "$desk_lib/serial.sh" release
    return "$status"
}

work_issue_main "$@"; exit
