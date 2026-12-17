#!/usr/bin/env bash
# Removes the agent worktrees and local agent/* branches that no run, review, or person still needs:
#   agent-desk sweep
# The dispatcher runs it in a unit of its own for each project at most once an hour, as lib/dispatch_sweep.py
# describes. It catches what the end of a run or a review's cleanup left behind, such as a worktree a process briefly
# worked in, and a branch whose worktree someone removed by hand.
#
# It looks at each worktree beside the main checkout on an agent/* branch. A run's worktree is ../<repo>-issue-<n> on
# agent/issue-<n> or ../<repo>-chore-<skill>-<time> on agent/chore-<skill>-<time>, or a pooled ../<repo>-agent-<k> on
# either branch. It removes one through desk_remove_worktree, with that function's guards, once no run of its issue or
# chore, and no fix or review run of its branch's reviews, is running or queued, its branch has no open review, and
# its issue is in none of in-progress, waiting, and on-hold. An issue whose state can't be read keeps its worktree and
# branch. A pooled worktree stays in the pool without the branch instead, and one past the pool's size, as after the
# project lowered its slots or moved to Branch mode, goes once nothing holds it, even with its branch's review open,
# and leaves the branch for its next run. A worktree made by hand, such as one from `agent-desk worktree <slug>` or
# `git worktree add`, goes the same way once its branch has had a review, none of its reviews is open, and origin or
# the local main holds its commits. One on any other branch, or on a branch that never had a review, stays until the
# user removes it. It then deletes each local agent/* branch with no worktree and no open review whose commits origin
# or the local main already holds, under the same guards for an issue's or a chore's branch. Last, it deletes each of
# the project's check slots under ~/.cache/agent-desk/checks/ numbered above its check count, as `python3 checks.py
# shrink` does, once no check holds the slot. It prints one line for each worktree, branch, and check slot it removes
# or keeps, with the reason for each one it keeps. It fetches nothing.
set -euo pipefail

sweep_main() {
    source "$(dirname "$0")/common.sh"
    local runs path branch slug kept worked base reviews slot size
    # The project's runs that wait or work, one "<kind> <target>" per line.
    if ! runs=$(python3 -B "$desk_lib/dispatch.py" runs --repo "$GH_REPO" |
        jq -r '.[] | select(.status == "requested" or .status == "running") | "\(.kind) \(.target)"'); then
        echo "Couldn't read the project's runs, so the sweep removed nothing." >&2
        exit 1
    fi

    # Why a branch's issue or chore still needs it, or nothing when none does, in kept, the base its newest review
    # targets, or main, in base, and how many reviews it has had in reviews: busy <branch>. Sets worked to why a run or
    # session still needs the branch's worktree, which an open review alone doesn't.
    busy() {
        local open
        worked=
        needs "$1"
        worked=$kept
        [[ -n $open ]] && kept="its review #$open is open"
        return 0
    }

    # The part of busy that sets kept without the open review, which it sets in open: needs <branch>.
    needs() {
        local branch=$1 slug=${1#agent/} found review status
        kept=
        found=$(desk_store review list --head "$branch" --state all --limit 100 --json number,state,baseRefName)
        base=$(jq -r '.[0].baseRefName // "main"' <<<"$found")
        reviews=$(jq length <<<"$found")
        open=$(jq -r '[.[] | select(.state == "OPEN")][0].number // empty' <<<"$found")
        for review in $(jq -r '.[].number' <<<"$found"); do
            if grep -qxF -e "agent pr-$review" -e "fix $review" <<<"$runs"; then
                kept="a run on its review #$review is running or queued"
                return 0
            fi
        done
        if [[ $slug =~ ^issue-([0-9]+)$ ]]; then
            if grep -qxF "agent ${BASH_REMATCH[1]}" <<<"$runs"; then
                kept="a run of #${BASH_REMATCH[1]} is running or queued"
                return 0
            fi
            # A paused issue's next run takes up its session in the same worktree.
            if ! status=$(desk_issue_status "${BASH_REMATCH[1]}"); then
                kept="agent-desk couldn't read the state of #${BASH_REMATCH[1]}"
            elif [[ $status == in-progress || $status == waiting || $status == on-hold ]]; then
                kept="#${BASH_REMATCH[1]} is $status"
            fi
        elif [[ $slug =~ ^chore-(.+)-[0-9]{8}-[0-9]{4}$ ]]; then
            if grep -qxF "chore ${BASH_REMATCH[1]}" <<<"$runs"; then
                kept="a run of the ${BASH_REMATCH[1]} chore is running or queued"
            fi
        fi
        return 0
    }

    # A worktree whose directory someone deleted no longer holds its branch once git forgets it.
    git -C "$main" worktree prune
    size=$(desk_pool_size)
    local -A swept=()
    while IFS=$'\t' read -r path branch; do
        [[ $path == "$main" ]] && continue
        slug=${branch#agent/}
        if [[ -z $branch ]] && slot=$(desk_pool_slot_of "$path"); then
            if ((slot <= size)); then
                echo "Kept $path: it waits in the pool."
            else
                desk_pool_shrink "$slot" || true
            fi
            continue
        elif [[ $branch != agent/* ]]; then
            echo "Kept $path: it isn't on an agent/* branch."
            continue
        elif [[ $(dirname "$path") != "$(dirname "$main")" ]]; then
            echo "Kept $path: it isn't beside the main checkout."
            continue
        fi
        swept[$branch]=1
        busy "$branch"
        # A pooled worktree past the pool's size, as after a switch to Branch mode, gives its branch back once no run
        # or session needs it, so the branch's next run checks it out in the pool, and the worktree goes.
        if slot=$(desk_pool_slot_of "$path") && ((slot > size)) && [[ -z $worked ]]; then
            if (desk_pool_held "$slot" && { echo "Kept $path: an interactive session holds it."; exit 1; }
                desk_pool_lock "$slot" || { echo "Kept $path: a run holds it."; exit 1; }
                desk_pool_unpark "$path" "$branch"); then
                desk_pool_shrink "$slot" || true
            fi
            [[ -n $kept ]] && continue
            path=$(desk_branch_worktree "$branch")
            [[ -n $path ]] || path=$(desk_worktree "$slug")
        fi
        # A worktree made by hand may hold a person's own work, so it goes only once its branch has had a review and
        # origin or the local main holds its commits.
        if [[ -z $kept && ! (($path == "$(desk_worktree "$slug")" || -n $(desk_pool_slot_of "$path")) &&
            $slug =~ ^(issue-[0-9]+|chore-.+-[0-9]{8}-[0-9]{4})$) ]]; then
            if ((reviews == 0)); then
                kept="it was made by hand, and $branch has never had a review"
            elif desk_unsaved "refs/heads/$branch" main; then
                kept="it was made by hand, and it has commits that aren't on origin or main"
            fi
        fi
        if [[ -n $kept ]]; then
            echo "Kept $path: $kept."
            continue
        fi
        desk_remove_worktree "$path" "$branch" "$base" || true
    done < <(git -C "$main" worktree list --porcelain | awk '
        /^worktree / { if (path != "") print path "\t" branch; path = substr($0, 10); branch = "" }
        /^branch refs\/heads\// { branch = substr($0, 19) }
        END { if (path != "") print path "\t" branch }')

    # The branches without a worktree, apart from those of the worktrees above, whose removal said what it did with
    # the branch.
    while read -r branch; do
        [[ -n ${swept[$branch]:-} ]] && continue
        busy "$branch"
        if [[ -n $kept ]]; then
            echo "Kept local $branch: $kept."
            continue
        fi
        desk_remove_worktree "" "$branch" "$base" || true
    done < <(git -C "$main" for-each-ref --format='%(refname:short) %(worktreepath)' 'refs/heads/agent/' |
        awk 'NF == 1 { print $1 }')

    # The check slots above the project's check count, as after the user lowered it, which no check takes again.
    python3 -B "$desk_lib/checks.py" shrink "$GH_REPO" "$main" || true
}

sweep_main "$@"; exit
