#!/usr/bin/env bash
# Creates a worktree for an agent task beside the main checkout, on a new agent/<slug> branch from the main checkout's
# local <base> branch:
#   agent-desk worktree river-flow              creates ../<repo>-river-flow on agent/river-flow, from main
#   agent-desk worktree issue-12 local-desk     cuts agent/issue-12 from local-desk
# The base comes from the second argument, else AGENT_DESK_BASE, else main. A base the main checkout has no local branch
# for exits with status 4. It never fetches, so it works with origin out of reach. A local agent/<slug> branch that
# already exists is checked out instead, so an agent can come back to its review. Copies the paths the config lists
# under worktree.seeds from the main checkout with seed.sh, such as caches and the generated or downloaded folders git
# ignores, then runs worktree.setup in the new worktree. A failed setup runs worktree.teardown before it removes the
# worktree. When AGENT_DESK_SETUP_FAILURE names a file, a failed seed copy or setup writes there, in Markdown, the
# clause that names it, such as "the worktree setup, `just build`, failed", for the caller's comment. With
# AGENT_DESK_SETUP_MAY_FAIL set, a failed setup on a branch that existed before keeps the worktree and exits 0, after
# it writes that clause, so a run can start an agent to repair the branch. AGENT_DESK_SETUP_OUTPUT names the file that
# gets the setup's last lines.
#   agent-desk worktree --teardown chore-schedule
# runs worktree.teardown in ../<repo>-chore-schedule, for a caller about to remove that worktree itself, and exits 0
# even when the teardown fails or runs past its limit. `--at <path>` puts the worktree at that path instead of
# ../<repo>-<slug>, as lib/pool.sh does for a new worktree of the pool.
#   agent-desk worktree --pool issue-12
# readies agent/issue-12 the way a run does: in the worktree that has it checked out, or else in one from the project's
# pool (lib/pool.sh), such as to play an older review's build, and holds a pooled worktree while the process that ran
# the command lives, or AGENT_DESK_HOLDER names another.
set -euo pipefail

worktree_main() {
    local teardown=0 at='' pool=0
    while [[ ${1:-} == --teardown || ${1:-} == --at || ${1:-} == --pool ]]; do
        if [[ $1 == --teardown ]]; then
            teardown=1
            shift
        elif [[ $1 == --pool ]]; then
            pool=1
            shift
        else
            at=${2:?usage: agent-desk worktree [--teardown] [--at <path>] <slug> [base]}
            shift 2
        fi
    done
    slug=${1:?usage: agent-desk worktree [--teardown] [--at <path>] <slug> [base]}
    base=${2:-${AGENT_DESK_BASE:-main}}
    if [[ ! $slug =~ ^[a-z0-9][a-z0-9-]*$ ]]; then
        echo "The slug takes lowercase letters, digits, and hyphens: $slug" >&2
        exit 2
    fi
    source "$(dirname "$0")/common.sh"
    # The project's env reaches the checkout, the seed copies, the setup, and the teardown, as it reaches the runs and
    # checks the dispatcher starts. A project that sets GIT_LFS_SKIP_SMUDGE=1 keeps the LFS pointers in the worktree.
    local pair
    while IFS= read -r -d '' pair; do
        if [[ ${pair%%=*} =~ ^[A-Za-z_][A-Za-z0-9_]*$ ]]; then
            export "${pair%%=*}=${pair#*=}"
        fi
    done < <(desk_config --env)
    dest=${at:-$(desk_worktree "$slug")}
    if ((teardown)); then
        desk_teardown "$dest"
        return 0
    fi
    if ((pool)); then
        local status=0
        desk_pool_holder=${AGENT_DESK_HOLDER:-$PPID}
        if ! desk_pool_pick "$slug"; then
            echo "$desk_pool_busy" >&2
            exit 1
        fi
        desk_pool_prepare "$slug" "$base" || status=$?
        if ((status)); then
            echo "${desk_worktree_failed:-agent-desk failed to make the worktree}." >&2
            exit "$status"
        fi
        desk_pool_hold "$desk_pool_holder"
        desk_pool_done
        echo "Worktree ready: $dest on agent/$slug"
        return 0
    fi

    made_branch=1
    if git -C "$main" show-ref --verify --quiet "refs/heads/agent/$slug"; then
        git -C "$main" worktree add -q "$dest" "agent/$slug"
        made_branch=0
    elif ! git -C "$main" show-ref --verify --quiet "refs/heads/$base"; then
        echo "The main checkout has no local branch $base to cut agent/$slug from." >&2
        exit 4
    else
        git -C "$main" worktree add -q -b "agent/$slug" "$dest" "refs/heads/$base"
    fi
    # The callers skip setup for a worktree that exists, so a failed seed copy or setup removes the worktree, and the
    # branch this run made, for the next run to seed and set up again.
    remove_worktree() {
        git -C "$main" worktree remove --force "$dest"
        if ((made_branch)); then
            git -C "$main" branch -q -D "agent/$slug"
        fi
        echo "$1, so $dest is removed." >&2
        if [[ -n ${AGENT_DESK_SETUP_FAILURE:-} ]]; then
            printf '%s\n' "$2" >"$AGENT_DESK_SETUP_FAILURE"
        fi
        exit 1
    }

    local seed copied copy_status
    while read -r seed; do
        [[ -n $seed && -e $main/$seed ]] || continue
        copy_status=0
        copied=$("$(dirname "$0")/seed.sh" "$main/$seed" "$dest/$seed" \
            "${XDG_STATE_HOME:-$HOME/.local/state}/agent-desk/seed-copies.log" 2>&1) || copy_status=$?
        if [[ -n $copied ]]; then
            echo "$copied" >&2
        fi
        if ((copy_status)); then
            remove_worktree "The copy of the seed $seed failed" \
                "the copy of the seed \`$seed\` from \`$main/$seed\` failed: \`$(tail -n 1 <<<"$copied")\`"
        fi
    done < <(desk_config worktree.seeds "")

    setup=$(desk_config worktree.setup "")
    desk_setup_output=${AGENT_DESK_SETUP_OUTPUT:-}
    if [[ -n $setup ]] && ! desk_setup "$dest" "$setup"; then
        desk_end_leftovers "$dest"
        if ((!made_branch)) && [[ -n ${AGENT_DESK_SETUP_MAY_FAIL:-} ]]; then
            echo "The worktree setup failed: $setup. agent/$slug existed before this run, so $dest stays for the \
agent to repair." >&2
            if [[ -n ${AGENT_DESK_SETUP_FAILURE:-} ]]; then
                printf '%s\n' "the worktree setup, \`$setup\`, failed" >"$AGENT_DESK_SETUP_FAILURE"
            fi
            echo "Worktree ready: $dest on agent/$slug"
            return 0
        fi
        desk_teardown "$dest" >&2
        remove_worktree "The worktree setup failed: $setup" "the worktree setup, \`$setup\`, failed"
    fi
    echo "Worktree ready: $dest on agent/$slug"
}

worktree_main "$@"; exit
