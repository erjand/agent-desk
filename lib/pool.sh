# shellcheck shell=bash
# shellcheck disable=SC2034,SC2154 # common.sh sources this file and sets main, desk_lib, and desk_in_use_by, and the
# scripts read the variables these functions set.
# The project's pool of kept worktrees, which its agent, chore, and fix runs and `agent-desk start` take turns in, so
# a run checks its branch out in a worktree an earlier run built instead of copying the seeds into a new one. Sourced
# after common.sh, never run.
#
# The pool's worktrees sit beside the main checkout as ../<repo>-agent-<k>, with k from 1 to desk_pool_size. Each has
# files in the main checkout's git folder, under agent-desk-pool/: <k>.lock, which the run that holds the worktree
# keeps locked on descriptor 9 until it exits or calls desk_pool_done, <k>.running, which marks a worktree from the
# moment a run takes it until the run ends, so the next run knows the last one stopped part way, and <k>.held, which
# names the process of the interactive session `agent-desk start` handed the worktree to, or the one `agent-desk
# worktree --pool` readied it for. That process holds the worktree while it lives, as lib/pool_hold.py describes.
#
# A run picks its worktree with desk_pool_pick, posts its note naming it, and then readies it with desk_pool_prepare. A
# branch that a worktree has checked out already works there, unless an interactive session holds that worktree or it's
# the main checkout, which stops the run, as desk_pool_taken says. Otherwise the run takes the first pooled worktree
# that no run, session, or process holds and that git shows has no uncommitted changes or commits on no branch, clears
# what the last run left there, and checks its branch out. With none free, it makes a new pooled worktree from
# the seeds while the pool holds fewer than desk_pool_size, and a worktree of its own, ../<repo>-<slug>, after that,
# except in Branch mode, where it stops instead. When the run ends, its worktree stays in the pool with the branch
# checked out, so a review's worktree stays until another run takes it.

# Whether the project keeps a pool: unless its config sets worktree.pool to false. AGENT_DESK_POOL=0 turns it off for
# one command, as the tests of the scripts that predate the pool do.
desk_pool_on() {
    [[ ${AGENT_DESK_POOL:-} != 0 && $(desk_config worktree.pool true) != false ]]
}

# How many worktrees the pool may hold: the project's agent, chore, and fix slots added up.
desk_pool_size() {
    python3 -B "$desk_lib/hold.py" pool-size "$GH_REPO" "$main" 2>/dev/null || echo 5
}

# Whether the project is in Branch mode, where its runs take turns in its one checkout, pooled worktree 1.
desk_pool_branch_mode() {
    [[ $(python3 -B "$desk_lib/hold.py" worktree-mode "$GH_REPO" "$main" 2>/dev/null) == branch ]]
}

# The pool's worktree number k: desk_pool_path <k>.
desk_pool_path() {
    echo "$(dirname "$main")/$(basename "$main")-agent-$1"
}

# The folder of the pool's lock files and marks, in the main checkout's git folder.
desk_pool_dir() {
    echo "$main/.git/agent-desk-pool"
}

# The number of the pooled worktree at a path, or status 1 for any other path: desk_pool_slot_of <path>.
desk_pool_slot_of() {
    local prefix
    prefix="$(dirname "$main")/$(basename "$main")-agent-"
    [[ $1 == "$prefix"* && ${1#"$prefix"} =~ ^[1-9][0-9]*$ ]] || return 1
    echo "${1#"$prefix"}"
}

# The worktree that has a branch checked out, or nothing: desk_branch_worktree <branch>.
desk_branch_worktree() {
    git -C "$main" worktree list --porcelain | awk -v branch="branch refs/heads/$1" '
        /^worktree / { path = substr($0, 10) }
        $0 == branch { print path; exit }'
}

# The worktree of an agent branch: the one that has it checked out, or else ../<repo>-<slug>, where a run before the
# pool made it: desk_agent_worktree <agent/slug>.
desk_agent_worktree() {
    local found
    found=$(desk_branch_worktree "$1")
    if [[ -n $found ]]; then
        echo "$found"
    else
        desk_worktree "${1#agent/}"
    fi
}

# Holds the pooled worktree desk_pool_pick chose for a process while it lives, or does nothing for a worktree outside
# the pool: desk_pool_hold <pid>.
desk_pool_hold() {
    [[ -n $desk_pool_slot ]] || return 0
    python3 -B "$desk_lib/pool_hold.py" take "$(desk_pool_dir)/$desk_pool_slot.held" "$1"
}

# Whether the process desk_pool_hold held pooled worktree k for still runs: desk_pool_held <k>.
desk_pool_held() {
    [[ -f $(desk_pool_dir)/$1.held ]] && python3 -B "$desk_lib/pool_hold.py" held "$(desk_pool_dir)/$1.held"
}

# The process a command readies a worktree for, as desk_pool_hold takes it, which may take the worktree it holds again.
# agent-desk start and agent-desk worktree --pool set it, and a run leaves it empty.
desk_pool_holder=

# Whether a run has to leave the worktree that has a branch checked out alone, with the reason in desk_pool_busy:
# desk_pool_taken <branch>. It does when a live process other than desk_pool_holder holds the worktree, and when it's
# the main checkout, where a person works. Git checks a branch out in one worktree only, so the run can't go elsewhere.
desk_pool_taken() {
    local branch=$1 found k pid
    found=$(desk_branch_worktree "$branch")
    [[ -n $found && -d $found ]] || return 1
    if [[ $found -ef $main ]]; then
        desk_pool_busy="the main checkout, \`$main\`, has \`$branch\` checked out; switch it to another branch"
        return 0
    fi
    k=$(desk_pool_slot_of "$found") || return 1
    desk_pool_held "$k" || return 1
    read -r pid _ <"$(desk_pool_dir)/$k.held"
    [[ $pid != "$desk_pool_holder" ]] || return 1
    desk_pool_busy="an interactive session ($(desk_process_report "$pid")) holds \`$found\`, which has \`$branch\` \
checked out"
}

# Takes the lock of pooled worktree k on descriptor 9 without waiting, or returns 1 when another run holds it:
# desk_pool_lock <k>.
desk_pool_lock() {
    mkdir -p "$(desk_pool_dir)"
    exec 9>>"$(desk_pool_dir)/$1.lock"
    flock -n 9 && return 0
    exec 9>&-
    return 1
}

# Why a pooled worktree can't go to another run, or nothing when it can: desk_pool_refusal <path>. A merge in progress
# is aborted first, since the run that started it ended. A git check that fails refuses the worktree too, with git's
# error on the lines after the reason.
desk_pool_refusal() {
    local dest=$1 why found
    if desk_in_use "$dest"; then
        echo "a process is working in it: $desk_in_use_by"
        return
    fi
    if git -C "$dest" rev-parse -q --verify MERGE_HEAD >/dev/null 2>&1 && ! git -C "$dest" merge --abort 2>/dev/null; then
        echo "a merge is in progress that git couldn't abort"
        return
    fi
    why=$(desk_uncommitted "$dest" --untracked-files=no)
    if [[ -n $why ]]; then
        echo "$why"
    elif ! found=$(git -C "$dest" rev-list -1 HEAD --not --branches --remotes 2>/dev/null); then
        desk_unread "$dest" rev-list -1 HEAD --not --branches --remotes
    elif [[ -n $found ]]; then
        echo "it has commits on no branch"
    fi
}

# Whether a folder is a worktree of the main checkout's repository that git can still read: desk_pool_readable <path>.
desk_pool_readable() {
    [[ -f $1/.git ]] && [[ $(git -C "$1" rev-parse --path-format=absolute --git-common-dir 2>/dev/null) == \
        "$(git -C "$main" rev-parse --path-format=absolute --git-common-dir)" ]]
}

# Whether git lists a path among the main checkout's worktrees, even one it can no longer read: desk_pool_listed <path>.
desk_pool_listed() {
    git -C "$main" worktree list --porcelain | grep -qxF "worktree $1"
}

# Picks the worktree a run on agent/<slug> works in, and holds it: desk_pool_pick <slug>. Sets dest to its path,
# desk_pool_slot to its number in the pool, or nothing for a worktree outside it, and desk_pool_mode to how
# desk_pool_prepare readies it: `kept` for a worktree that has the branch checked out already, `reuse` for a free
# pooled one, and `make` for a new one. Holds a pooled worktree's lock on descriptor 9. Returns 2, with the reason in
# desk_pool_busy, when desk_pool_taken keeps the run out of the worktree that has the branch checked out. Returns 1,
# with the reason there too, when another run holds that worktree, and in Branch mode when the one checkout isn't free,
# since a worktree of the run's own would copy the seeds again. The dispatcher holds a run in Queued for the same
# reasons, as lib/branch_mode.py describes, so this stops only a run that started anyway.
desk_pool_pick() {
    local slug=$1 branch="agent/$1" found k size why passed=
    desk_pool_slot=
    desk_pool_busy=
    found=$(desk_branch_worktree "$branch")
    if [[ -n $found && -d $found ]]; then
        dest=$found
        desk_pool_mode=kept
        if k=$(desk_pool_slot_of "$dest"); then
            if ! desk_pool_lock "$k"; then
                desk_pool_busy="another run holds \`$dest\`, which has \`$branch\` checked out"
                return 1
            fi
        fi
        # A session takes its hold before it lets go of the lock, so a check under the lock sees it.
        if desk_pool_taken "$branch"; then
            [[ -z $k ]] || exec 9>&-
            return 2
        fi
        desk_pool_slot=$k
        return 0
    fi
    dest=$(desk_worktree "$slug")
    if ! desk_pool_on; then
        desk_pool_mode="make"
        [[ -d $dest ]] && desk_pool_mode=kept
        return 0
    fi
    size=$(desk_pool_size)
    for ((k = 1; k <= size; k++)); do
        [[ -d $(desk_pool_path "$k") ]] || continue
        if desk_pool_held "$k"; then
            passed="an interactive session holds \`$(desk_pool_path "$k")\`"
            echo "Passed over $(desk_pool_path "$k"): an interactive session holds it."
            continue
        fi
        if ! desk_pool_lock "$k"; then
            passed="another run holds \`$(desk_pool_path "$k")\`"
            echo "Passed over $(desk_pool_path "$k"): another run holds it."
            continue
        fi
        why=
        if desk_pool_readable "$(desk_pool_path "$k")"; then
            why=$(desk_pool_refusal "$(desk_pool_path "$k")")
        elif ! desk_pool_listed "$(desk_pool_path "$k")"; then
            # A folder git doesn't know as one of its worktrees may hold someone's files, so it stays as it is.
            why="it isn't a worktree of $main"
        fi
        if [[ -n $why ]]; then
            passed="\`$(desk_pool_path "$k")\` isn't free: ${why%%$'\n'*}"
            desk_say_why "Passed over $(desk_pool_path "$k")" "$why"
            exec 9>&-
            continue
        fi
        dest=$(desk_pool_path "$k")
        desk_pool_slot=$k
        desk_pool_mode=reuse
        return 0
    done
    for ((k = 1; k <= size; k++)); do
        [[ -e $(desk_pool_path "$k") ]] && continue
        desk_pool_lock "$k" || continue
        dest=$(desk_pool_path "$k")
        desk_pool_slot=$k
        desk_pool_mode="make"
        return 0
    done
    if desk_pool_branch_mode; then
        desk_pool_busy="the project is in Branch mode and ${passed:-its one checkout is busy}, so the run doesn't \
make a worktree of its own"
        return 1
    fi
    echo "The pool's $size worktrees are all busy, so the run makes $dest for itself."
    desk_pool_mode="make"
    [[ -d $dest ]] && desk_pool_mode=kept
    return 0
}

# Readies the worktree desk_pool_pick chose, from the local <base> for a new branch: desk_pool_prepare <slug> <base>.
# A free pooled worktree gets worktree.teardown, worktree.recover when the run before stopped part way, its untracked
# files and the ignored ones outside the seeds cleared, the branch checked out, worktree.prune, and worktree.setup. A
# pooled worktree that has the branch checked out already gets worktree.recover when needed and worktree.prune. One git can't read
# or switch is made again from the seeds. On a failure it sets desk_worktree_failed, as desk_make_worktree does, puts
# a pooled worktree back in the pool without the branch it cut, and returns 1. A caller that sets desk_setup_may_fail,
# such as a fix run, goes on after a failed setup on a branch that existed before: the worktree keeps the branch,
# desk_setup_failed holds the clause naming the setup, and the file desk_setup_output names holds its last lines, for
# desk_setup_note. A branch the run cut from its base still stops, since its base doesn't build.
desk_pool_prepare() {
    local slug=$1 base=$2 branch="agent/$1" mark recover setup seed made=0 status=0
    local -a spared=()
    desk_setup_failed=
    mark=$(desk_pool_dir)/${desk_pool_slot:-none}.running
    if [[ $desk_pool_mode == kept ]]; then
        if [[ -n $desk_pool_slot && -f $mark ]]; then
            desk_pool_recover "$dest"
        fi
        if [[ -n $desk_pool_slot ]]; then
            desk_pool_prune "$dest"
            touch "$mark"
        fi
        return 0
    fi
    if [[ $desk_pool_mode == reuse ]]; then
        if desk_pool_readable "$dest"; then
            desk_teardown "$dest"
            if [[ -f $mark ]]; then
                desk_pool_recover "$dest"
            fi
            while read -r seed; do
                seed=${seed#/}
                seed=${seed%/}
                [[ -n $seed ]] && spared+=(-e "/$seed")
            done < <(desk_config worktree.seeds "")
            rm -f -- "$(git -C "$dest" rev-parse --path-format=absolute --git-path agent-desk-codex-session)"
            if ! git -C "$main" show-ref --verify --quiet "refs/heads/$branch"; then
                if ! git -C "$main" show-ref --verify --quiet "refs/heads/$base"; then
                    desk_worktree_failed="the main checkout has no local branch \`$base\` to cut \`$branch\` from"
                    return 4
                fi
                made=1
            fi
            if git -C "$dest" clean -q -ffdx "${spared[@]}" &&
                if ((made)); then
                    git -C "$dest" checkout -q -b "$branch" "refs/heads/$base"
                else
                    git -C "$dest" checkout -q "$branch"
                fi; then
                touch "$mark"
                echo "Reusing $dest from the pool, on $branch."
                desk_pool_prune "$dest"
                setup=$(desk_config worktree.setup "")
                desk_setup_output=
                if [[ -n $setup && -n ${desk_setup_may_fail:-} ]] && ((!made)); then
                    desk_setup_output=$(mktemp)
                fi
                if [[ -n $setup ]] && ! desk_setup "$dest" "$setup" 8>&-; then
                    desk_end_leftovers "$dest"
                    if [[ -n $desk_setup_output ]]; then
                        desk_setup_failed="the worktree setup, \`$setup\`, failed"
                        echo "The worktree setup failed on $branch, which existed before this run, so the agent \
starts and gets its output."
                        return 0
                    fi
                    desk_worktree_failed="the worktree setup, \`$setup\`, failed"
                    desk_pool_park "$dest" "$branch" "$made"
                    rm -f "$mark"
                    return 1
                fi
                if [[ -n $desk_setup_output ]]; then
                    rm -f "$desk_setup_output"
                    desk_setup_output=
                fi
                return 0
            fi
            echo "git couldn't switch $dest to $branch, so the run makes it again from the seeds." >&2
        else
            echo "git can't read $dest as a worktree of $main, so the run makes it again from the seeds." >&2
        fi
        git -C "$main" worktree remove --force "$dest" 2>/dev/null || rm -rf -- "$dest"
    fi
    # A pooled worktree someone deleted by hand leaves git's record of it, which would refuse a new one at its path.
    git -C "$main" worktree prune
    rm -f "$mark"
    desk_make_worktree --at "$dest" "$slug" "$base" || status=$?
    if ((status == 0)) && [[ -n $desk_pool_slot ]]; then
        touch "$mark"
    fi
    return "$status"
}

# Runs the config's worktree.recover in a pooled worktree whose last run stopped part way, which clears what a build
# stopped mid-run can leave broken, such as Rust's incremental data: desk_pool_recover <dest>. A recovery that fails
# says so, and the run goes on.
desk_pool_recover() {
    local recover
    recover=$(desk_config worktree.recover "") || recover=
    [[ -n ${recover//[[:space:]]/} ]] || return 0
    echo "The last run in $1 stopped part way, so it recovers: $recover"
    (cd "$1" && bash -c "$recover" </dev/null) 8>&- || echo "The recovery failed, so the setup builds on what it left."
}

# Runs the config's worktree.prune in a pooled worktree a run takes, which trims what earlier builds left stale in its
# seeds, as the main checkout's prune after a sync does: desk_pool_prune <dest>. The run holds the worktree's lock on
# descriptor 9 while it runs. A prune that fails says so, and the run goes on.
desk_pool_prune() {
    local prune
    prune=$(desk_config worktree.prune "") || prune=
    [[ -n ${prune//[[:space:]]/} ]] || return 0
    if (cd "$1" && bash -c "$prune" </dev/null) 8>&-; then
        echo "Pruned the seeds in $1."
    else
        echo "The prune in $1 failed, so the run goes on with the seeds as they are."
    fi
}

# Puts a pooled worktree back in the pool without a branch, and deletes the branch when made is 1, as for a run whose
# setup failed after it cut the branch: desk_pool_park <dest> <branch> <made>.
desk_pool_park() {
    git -C "$1" checkout -q --detach 2>/dev/null || true
    if (($3)); then
        git -C "$main" branch -q -D "$2" 2>/dev/null || true
    fi
}

# Takes a branch out of the pooled worktree that has it checked out, so the branch can go and the worktree waits for
# the pool's next run: desk_pool_unpark <dest> <branch>. Keeps both, and returns 1, when the worktree has uncommitted
# changes or git can't read them. The caller holds the worktree's lock.
desk_pool_unpark() {
    local why
    why=$(desk_uncommitted "$1" --untracked-files=no)
    if [[ -n $why ]]; then
        desk_say_why "Kept $1" "$why"
        return 1
    fi
    if [[ $(git -C "$1" symbolic-ref -q HEAD) == "refs/heads/$2" ]]; then
        git -C "$1" checkout -q --detach || return 1
        echo "Put $1 back in the pool without $2."
    fi
}

# Removes a pooled worktree past the pool's size, as after the project lowered its slots, once no run, session, or
# process holds it and git shows it has no uncommitted changes or commits on no branch: desk_pool_shrink <k>. Its files
# in the pool's folder go with it.
desk_pool_shrink() {
    local dest why
    dest=$(desk_pool_path "$1")
    (
        desk_pool_held "$1" && { echo "Kept $dest: an interactive session holds it."; exit 1; }
        desk_pool_lock "$1" || { echo "Kept $dest: a run holds it."; exit 1; }
        why=$(desk_pool_refusal "$dest")
        [[ -z $why ]] || { desk_say_why "Kept $dest" "$why"; exit 1; }
        desk_teardown "$dest"
        git -C "$main" worktree remove --force "$dest" || exit 1
        rm -f "$(desk_pool_dir)/$1".{running,held}
        echo "Removed $dest: the pool holds $(desk_pool_size) worktrees at most."
    )
}

# Ends a run's hold on its pooled worktree, which stays in the pool with its branch checked out: the run's leftover
# processes end, the mark that says a run works there goes, and the lock lets go. A worktree outside the pool is left
# as it is.
desk_pool_done() {
    [[ -n ${desk_pool_slot:-} ]] || return 0
    desk_end_leftovers "$dest"
    rm -f "$(desk_pool_dir)/$desk_pool_slot.running"
    exec 9>&-
    desk_pool_slot=
}
