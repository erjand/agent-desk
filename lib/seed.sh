#!/usr/bin/env bash
# Copies one path of the config's worktree.seeds from the main checkout into a worktree, for worktree.sh and the branch
# checks in checks.py, and appends the copy's time and source to the log a third argument names, which lib/seeds.py
# reads:
#   seed.sh <main>/target <worktree>/target ~/.local/state/agent-desk/seed-copies.log
# cp shares the seed's blocks with the copy where the filesystem can, as btrfs and XFS can, and else writes all of it.
# A build in the main checkout can delete, rename, and write files in a seed while cp walks it, such as the Rust target
# folder the sync.run build rewrites just after a merge. cp then copies the rest and exits 1, naming each file that no
# longer exists, or refusing to hard-link a new folder that took the inode of a hard-linked file it copied before, as
# cp -a links each file whose inode it has met. A pass whose only errors are those copies again over the first, taking
# only the files newer than their copy, up to three passes in all. A seed is a cache the setup completes, so when the
# third pass still meets them the copy goes without the files the build had in flight and exits 0. Exits 1 with cp's
# errors on stderr when a pass fails for another reason, such as a full disk.
set -euo pipefail

seed_passes=3

# The errors a build writing in the seed causes, as GNU cp words them under LC_ALL=C.
seed_churn="No such file or directory\$|^cp: will not create hard link '.*' to directory '.*'\$"

# Appends "<epoch seconds><tab><source>" to the log $2 names, when it names one. A log it can't write leaves the copy
# as it is.
seed_logged() {
    [[ -n $2 ]] || return 0
    { mkdir -p "$(dirname "$2")" && printf '%s\t%s\n' "$(date +%s)" "$1" >>"$2"; } 2>/dev/null || true
}

seed_main() {
    local from=${1:?usage: seed.sh <from> <to> [log]} to=${2:?usage: seed.sh <from> <to> [log]} log=${3:-} pass
    local update=()
    mkdir -p "$(dirname "$to")"
    # Global, for the trap that runs after the function returns.
    errors=$(mktemp)
    trap 'rm -f "$errors"' EXIT
    for ((pass = 1; pass <= seed_passes; pass++)); do
        # -T copies into <to> itself when a pass before made it, instead of into a folder of the seed's name inside it.
        # LC_ALL=C keeps cp's errors in the English the check below reads.
        if LC_ALL=C cp -a -T --reflink=auto "${update[@]}" "$from" "$to" 2>"$errors"; then
            seed_logged "$from" "$log"
            return 0
        fi
        cat "$errors" >&2
        if [[ ! -s $errors ]] || grep -qvE "$seed_churn" "$errors"; then
            return 1
        fi
        if ((pass == seed_passes)); then
            echo "Pass $pass of $seed_passes met files a build in $from was changing too, so the seed goes without" \
                "them for the setup to complete." >&2
            seed_logged "$from" "$log"
            return 0
        fi
        echo "Pass $pass of $seed_passes met files a build in $from was changing, so it copies again." >&2
        update=(--update)
    done
}

seed_main "$@"; exit
