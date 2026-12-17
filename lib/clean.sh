#!/usr/bin/env bash
# Cleans up after a review closes or merges. See "Issue lifecycle" in docs/reference.md for the cleanup rules.
set -euo pipefail

clean_main() {
    branch=${1:?usage: agent-desk clean <agent/slug> <merged: true|false>}
    merged=${2:?usage: agent-desk clean <agent/slug> <merged: true|false>}
    if [[ $branch != agent/* ]]; then
        echo "Only agent/* branches are cleaned: $branch" >&2
        exit 2
    fi
    source "$(dirname "$0")/common.sh"
    slug=${branch#agent/}
    dest=$(desk_agent_worktree "$branch")

    # Waits for stopped agents to leave before cleanup tries to remove the worktree.
    stop_agent_runs() {
        local issue=$1 reviews unit waited=0 running=false
        reviews=$(desk_store review list --head "$branch" --state all --json number |
            jq -r '[.[].number | "review #\(.)"] | join(", ")')
        # The exit handler reads the stop note and skips its own outcome note.
        while read -r unit; do
            [[ -n $unit ]] || continue
            desk_note issue "$issue" "The agent stopped: ${reviews:-its review} closed while it worked \
(log: \`journalctl --user -u $unit\`)." || true
            echo "Stopping agent run $unit."
            running=true
        done < <(python3 -B "$desk_lib/dispatch.py" stop agent "$issue" --dry-run 2>/dev/null || true)
        python3 -B "$desk_lib/dispatch.py" stop agent "$issue" >/dev/null 2>&1 || true
        while [[ $running == true && -d $dest ]] && desk_in_use "$dest" && ((waited < 120)); do
            sleep 5
            waited=$((waited + 5))
        done
    }

    # Treats a missing issue as closed, and one whose state can't be read as not closed. The cleanup then closes it,
    # which changes nothing on an issue closed already.
    issue_closed() {
        local status
        status=$(desk_issue_status "$1") || return 1
        [[ ${status:-closed} == closed ]]
    }

    # A stacked merge leaves its fixed issues open. Cleanup closes them when their base lands on main.
    close_stacked() {
        local into=$1 landed=$2 found review head issue
        # Read before the loop, since bash ignores a failure inside <(...).
        found=$(desk_store review list --state merged --base "$into" --limit 50 --json number,headRefName |
            jq -r '.[] | "\(.number) \(.headRefName)"')
        while read -r review head; do
            [[ -n $review && $head != "$into" ]] || continue
            if [[ $head =~ ^agent/issue-([0-9]+)$ ]]; then
                issue=${BASH_REMATCH[1]}
                if ! issue_closed "$issue"; then
                    desk_note issue "$issue" "Landed on main with $landed, which holds #$review."
                    desk_store issue close "$issue" >/dev/null
                    echo "Closed #$issue: its review #$review landed on main with $landed."
                fi
            fi
            close_stacked "$head" "$landed"
        done <<<"$found"
    }

    base=
    state=all
    [[ $merged == true ]] && state=merged
    found=$(desk_store review list --head "$branch" --state "$state" --limit 1 --json number,baseRefName)
    review=$(jq -r '.[0].number // empty' <<<"$found")
    # The review's base can hold the commits if origin is out of reach.
    target=$(jq -r '.[0].baseRefName // empty' <<<"$found")
    if [[ $merged == true ]]; then
        base=$(jq -r '.[0].baseRefName // "main"' <<<"$found")
    fi
    if [[ $slug =~ ^issue-([0-9]+)$ ]]; then
        stop_agent_runs "${BASH_REMATCH[1]}"
    fi
    # Save commits made since the push queue's last tick before checking whether the local branch can go.
    if [[ $merged != true ]] && git -C "$main" show-ref --verify --quiet "refs/heads/$branch"; then
        python3 -B "$desk_lib/pushes.py" push "$main" "$branch" || true
    fi
    desk_remove_worktree "$dest" "$branch" "$target" || true

    # The inbox shows stacked issues as waiting on the review of their base branch.
    landed=${review:+#$review}
    landed=${landed:-$branch}
    if [[ $slug =~ ^issue-([0-9]+)$ ]]; then
        issue=${BASH_REMATCH[1]}
        if [[ $base == agent/* ]]; then
            echo "Kept #$issue in progress: its review merged into $base."
        elif [[ $base == main ]]; then
            # The store closed the issue already when the review fixes it, and the note still says where it landed.
            desk_note issue "$issue" "Landed on main with $landed." || true
            if ! issue_closed "$issue"; then
                desk_store issue close "$issue" >/dev/null
            fi
            echo "Closed #$issue: it landed on main with $landed."
        else
            desk_leave_state "$issue" in-progress
            echo "Moved #$issue from in-progress back to open."
        fi
        # The issue gave up the serial slot, if it held it, so the next waiting serial issue starts from this main.
        "$desk_lib/serial.sh" release
    fi

    if [[ $merged == true && $base == main ]]; then
        close_stacked "$branch" "$landed"
    fi

    if [[ $merged == true ]]; then
        # Origin out of reach keeps its copy of the branch, and the cleanup goes on.
        desk_retry desk_delete_on_origin "$branch" || echo "Couldn't delete $branch on origin."
    fi
}

clean_main "$@"; exit
