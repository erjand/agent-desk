#!/usr/bin/env bash
# Sends a headless agent back to a review of an agent/<slug> branch other than agent/issue-<n>, such as a
# chore's or an interactive session's, with the user's request:
#   REQUEST="@agent Merge main ..." agent-desk work-pr 537
# The dispatcher runs it when the user mentions @agent on such a review, as the inbox's Fix conflicts button does, and
# passes the comment in REQUEST. The agent works in the worktree that has the review's branch checked out, or else
# checks the branch out in one from the project's pool (lib/pool.sh), or in ../<repo>-<slug> when the project turns
# the pool off, and the script posts the outcome on the review. It reads the review and writes its
# notes in the local store, and reads only local branches, so it starts with origin out of reach. A worktree someone
# works in stops the run, as does a review whose branch the main checkout lacks. A chore's review runs with that chore's
# model and memory; any other runs as an agent. A run whose agent ended its turn while a task it started still ran
# stopped early: it says so on the review, naming the task, and exits with desk_stopped.
set -euo pipefail

work_pr_main() {
    pr=${1:?usage: agent-desk work-pr <pr>}
    source "$(dirname "$0")/common.sh"
    review=$(desk_store review view "$pr" --json headRefName,baseRefName)
    branch=$(jq -r .headRefName <<<"$review")
    base=$(jq -r .baseRefName <<<"$review")
    if [[ $branch =~ ^agent/issue-[0-9]+$ || ! $branch =~ ^agent/([a-z0-9][a-z0-9-]*)$ ]]; then
        echo "Review #$pr is from $branch, not an agent/<slug> branch other than agent/issue-<n>." >&2
        exit 2
    fi
    slug=${BASH_REMATCH[1]}
    dest=$(desk_agent_worktree "$branch")
    session=$(uuidgen)
    run_link=$(desk_run_link)
    if [[ $slug =~ ^chore-(.+)-[0-9]{8}-[0-9]{4}$ ]]; then
        name=${BASH_REMATCH[1]}
        opened="A chore run of the $name skill opened review #$pr"
    else
        name=
        opened="Review #$pr was opened"
    fi

    if desk_pool_taken "$branch"; then
        desk_note review "$pr" "The agent didn't start: $desk_pool_busy$run_link."
        exit 0
    elif [[ -d $dest ]] && desk_in_use "$dest"; then
        desk_note review "$pr" "The agent didn't start: someone works in \`$dest\`$run_link."
        exit 0
    elif [[ ! -d $dest ]] && ! git -C "$main" show-ref --verify --quiet "refs/heads/$branch"; then
        desk_note review "$pr" "The agent didn't start: the main checkout has no branch \`$branch\`$run_link."
        exit 1
    fi
    repo=${GH_REPO:-$(cd "$main" && desk_repo_here || true)}
    # The run waits here, holding its slot, until the machine has the memory its kind of run needs.
    if [[ -n $name ]]; then
        desk_memory_start "chore/$name"
        desk_runner_flags chore "$name" || return 1
    else
        desk_memory_start agent
        desk_runner_flags agent || return 1
    fi
    if ! desk_pool_pick "$slug"; then
        desk_note review "$pr" "The agent didn't start: $desk_pool_busy$run_link."
        exit 0
    fi
    desk_note review "$pr" "An agent started on \`$branch\`$run_link. $(desk_takeover_note "$dest" "$session")"

    # The review's branch exists already, so a setup that fails on it starts the agent with the setup's output.
    desk_setup_may_fail=1
    if ! desk_pool_prepare "$slug" "$base"; then
        desk_note review "$pr" "The agent didn't start: $desk_worktree_failed$run_link."
        exit 1
    fi

    # The store records the agent as the author of the comments it posts, so they need no footer.
    prompt="$(desk_unattended review "$pr")

$opened from this directory, $dest, on its branch $branch. The user asked for more on it, in this comment on the
review:

<request>
${REQUEST:-}
</request>

Read the review and its comments with \`agent-desk review view $pr\`, and its diff with
\`git diff $base...HEAD\`, then do what the request asks on this branch, keeping the review to its own change,
and commit. The branch lives in the repository this worktree shares with the main checkout, so each commit reaches the
review without a push."
    setup_note=$(desk_setup_note)
    if [[ -n $setup_note ]]; then
        prompt+=$'\n\n'$setup_note
    fi

    status=0
    stream=$(mktemp)
    # The run's stream-json goes to a file too, for its length and turns in the run log.
    desk_run "$dest" "$stream" "$prompt" "$session" 9>&- || status=$?
    left=$(desk_left_task "$stream" "$status")

    python3 -B "$desk_lib/run_log.py" record "$desk_model" "$desk_effort" "$stream" "$pr" --start feedback || true
    rm -f "$stream" "${desk_setup_output:-}"
    if [[ -n $left ]]; then
        outcome="The agent stopped early on \`$branch\`: it ended its turn while $left still ran, so the run stopped \
it$run_link. Any commits it made are on the branch."
    elif ((status == 0)); then
        outcome="The agent finished on \`$branch\`$run_link."
    else
        outcome="The agent stopped with an error on \`$branch\`$run_link."
    fi
    desk_note review "$pr" "$outcome"
    desk_pool_done
    return "$status"
}

work_pr_main "$@"; exit
