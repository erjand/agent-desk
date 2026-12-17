#!/usr/bin/env bash
# Runs one maintenance skill with a headless agent in a worktree of its own:
#   agent-desk run-chore refactor
# The dispatcher runs it for a `chore <skill>` request, which agent-desk chore makes, as does the project's chores
# workflow when agent-desk chores tick finds the chore due. The agent works on agent/chore-<skill>-<time>, in a worktree
# from the project's pool (lib/pool.sh), or in ../<repo>-chore-<skill>-<time> when the project turns the pool off, and
# opens its review in the local store. When the agent opens no review, the local branch goes, and so does the worktree
# outside the pool, and origin's copy of the branch when origin's main holds it. All of them stay when the branch's
# reviews can't be read. A run whose agent ended its turn while a task it started still ran stopped early: it says so,
# on its review when it opened one, asks for no queued next run, and exits with desk_stopped.
set -euo pipefail

run_chore_main() {
    skill=${1:?usage: agent-desk run-chore <skill>}
    source "$(dirname "$0")/common.sh"
    slug="chore-$skill-$(date +%Y%m%d-%H%M)"
    session=$(uuidgen)

    repo=${GH_REPO:-$(cd "$main" && desk_repo_here || true)}
    # The run waits here, holding its slot, until the machine has the memory this chore needs.
    desk_memory_start "chore/$skill"
    desk_runner_flags chore "$skill" || return 1
    if ! desk_pool_pick "$slug" || ! desk_pool_prepare "$slug" main; then
        echo "The chore didn't start: ${desk_pool_busy:-$desk_worktree_failed}." >&2
        return 1
    fi
    commit=$(git -C "$main" rev-parse HEAD)
    echo "Running /$skill in $dest. $(desk_takeover_note "$dest" "$session")"

    # Chore skills such as refactor create their own worktree and labels and open a PR on the host by default; this run
    # already has a worktree, AGENTS.md asks before new labels, and agent-desk keeps its reviews in the local store.
    instruction="/$skill"
    if [[ $desk_runner != claude ]]; then
        skill_file=$(python3 -B "$desk_lib/chore_skills.py" --file "$main" "$skill" | jq -r '.path // empty')
        if [[ -n $skill_file ]]; then
            skill_file=${skill_file/#"$main/"/"$dest/"}
            instruction="Read and follow the $skill skill in $skill_file."
        else
            instruction="Find the $skill skill in the available Codex skills and follow its instructions. If it is missing, stop and report that."
        fi
        instruction="$instruction Use the installed agent-desk command for the project's store and keep the main checkout untouched."
    fi
    # Claude Code expands a slash command only at the very start of a prompt, so the opener follows the command there,
    # and leads the instruction to read the skill.
    if [[ $desk_runner == claude ]]; then
        prompt="$instruction

$(desk_unattended)"
    else
        prompt="$(desk_unattended)

$instruction"
    fi
    prompt="$prompt
Work in this directory, $dest, on its branch agent/$slug, instead of creating another worktree. Where the skill would
open a PR, commit to agent/$slug and open a review in agent-desk instead, with
\`agent-desk review create --branch agent/$slug --title <title> --body-file <file>\`. The branch lives in the
repository the main checkout shares, so each commit reaches the review without a push. When the project has no
\`.github/pull_request_template.md\`, lay out the review's description as Step 6 of the work-issue skill in
$desk_root/inbox/skills/work-issue/SKILL.md describes: a \`## Summary\` in plain sentences, a \`## Changes\` table with
the columns File(s), Description, and Why, and a \`## Verification\` section. Add only labels that already exist."

    # What earlier runs of this chore did: their open, merged, and rejected reviews, the files they passed over, and the
    # leads they left. A run starts from main and would otherwise often pick the same change again. lib/chore_ledger.py
    # keeps the brief to about 1,500 tokens however long the chore has run.
    prompt="$prompt

$(python3 -B "$desk_lib/chore_ledger.py" brief "$repo" "$skill" "$main")"

    status=0
    stream=$(mktemp)
    # The run's stream-json goes to a file too, for the report the agent ends with.
    desk_run "$dest" "$stream" "$prompt" "$session" 9>&- || status=$?
    left=$(desk_left_task "$stream" "$status")

    # A failed read says nothing about whether the agent opened a review, so the run then keeps what one would need.
    unread=
    pr_number=$(desk_open_review "agent/$slug") || unread=1
    python3 -B "$desk_lib/chore_ledger.py" record "$repo" "$skill" "$commit" "$stream" "${pr_number:-}" || true
    python3 -B "$desk_lib/run_log.py" record "$desk_model" "$desk_effort" "$stream" "${pr_number:-}" || true
    rm -f "$stream"
    if [[ -n $left ]]; then
        early="The agent stopped early: it ended its turn while $left still ran, so the run stopped it"
        echo "$early."
        if [[ -n ${pr_number:-} ]]; then
            desk_note review "$pr_number" "$early$(desk_run_link)."
        fi
    fi
    if [[ -n ${pr_number:-} ]]; then
        echo "The chore opened review #$pr_number."
    elif [[ -n $unread ]]; then
        echo "agent-desk couldn't read the reviews of agent/$slug, so the run keeps the branch and $dest."
    else
        echo "The chore opened no review."
        desk_end_leftovers "$dest"
        # clean.sh takes the worktree's lock itself to put it back in the pool.
        desk_pool_done
        "$desk_lib/clean.sh" "agent/$slug" false
        desk_drop_origin_branch "agent/$slug"
    fi
    desk_pool_done
    # A chore queued to run again asks for its next run when this one ends, unless this one failed or stopped early.
    # The dispatcher starts it once this run's unit lets go of the chore. desk_store writes the request as
    # agent-desk's, since the dispatcher ignores one an agent wrote.
    if [[ $(python3 -B "$desk_lib/chore_repeat.py" next "$repo" "$skill" "$status") == again ]]; then
        desk_store request chore "$skill" >/dev/null && echo "Asked for the next queued run of $skill."
    fi
    return "$status"
}

run_chore_main "$@"; exit
