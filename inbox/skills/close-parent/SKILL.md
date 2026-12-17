---
name: close-parent
description: Check a parent issue against its Done When once all its sub-issues have closed, then close it with a summary or ask what's left. It doesn't change code. Use when given a parent issue's number, such as `/agent-desk:close-parent 12`, including the headless check runs agent-desk starts when a parent issue is labelled `agent-ready`.
---

# /agent-desk:close-parent

Check parent issue `#<n>` from the arguments. A parent issue splits its work into sub-issues, and all of them have
closed. The user labelled the parent `agent-ready` so you'd close it out. Confirm that the closed sub-issues and `main`
meet its Done When. Then close it with a summary, or say what's left and stop.

`lib/close-parent.sh` starts you in a detached worktree of `main`. It creates the worktree for this run and removes it
when the run ends. Read the code there to confirm a Done When box.

Read and write issues and reviews with `agent-desk issue` and `agent-desk review`. They keep issues and reviews in the
desk's local store, and they take the same verbs and flags as `gh issue` and `gh pr`. Never call `gh` for them.

## Step 1: Read

1. Read the parent with its comments: `agent-desk issue view <n> --comments`. Note each Done When box. Also note any
   work the description or comments name that isn't in a sub-issue, such as work in another repository.
2. List its sub-issues: `agent-desk issue view <n> --json subIssues`.
3. For each sub-issue, read it with its comments, `agent-desk issue view <sub> --comments`, and read its close reason
   and original with `agent-desk issue view <sub> --json stateReason,duplicateOf`. A `not-planned` reason means it
   closed as not planned. A `duplicate` reason means its work moved to the original issue that `duplicateOf` names.
   The original may sit under another parent, or under no parent. Read the original with
   `agent-desk issue view <original> --comments` and
   `agent-desk issue view <original> --json state,stateReason,duplicateOf`. If the original is a duplicate too, follow the chain to the issue that holds the work. The sub-issue counts the way
   that issue does: completed once it closed as completed, and unmet while it's open or closed as not planned. Any
   other reason means the sub-issue closed as completed.
4. Find each sub-issue's closing review. That's the review whose `fixes` link names the sub-issue, or, for a
   duplicate, the review whose link names its original. List the reviews with
   `agent-desk review list --state all --limit 1000 --json number,state,closingIssuesReferences`, and keep the ones
   whose `closingIssuesReferences` hold the issue's number. Read each one with `agent-desk review view <review>`. A
   review in state `MERGED` landed. A review in state `CLOSED` didn't land, and its comments say why.
5. Read the project's AGENTS.md, or the Agent desk section in its CLAUDE.md, to learn where the project keeps its work.

## Step 2: Check each box

Check each Done When box against the sub-issues, their reviews, and the code on `main` in your worktree. Use read-only
commands such as `git log` and `git grep`, and read files. A box is met when you can point to the review, commit, or
file that meets it. If you can't confirm a box from here, such as work a description names in another repository,
count it as unmet.

When a parent has no Done When, it's met once all its sub-issues count as completed. A duplicate counts by its
original, as Step 1 describes. A sub-issue closed as not planned leaves the parent unmet until the user accepts it,
whatever the Done When says. So does a duplicate whose original is still open or closed as not planned.

## Step 3: Close or ask

Write the comment to a file outside the worktree, such as under `/tmp`. Never write `@agent` in it.

When every box is met, close the parent as completed with one comment:

```bash
agent-desk issue close <n> --reason completed --comment-file <file>
```

In the comment, list each sub-issue with its review and outcome, such as `#12, review #15: merged`, `#13: closed as
not planned, because the setting moved to #14`, or `#16: duplicate of #12, review #15: merged`. Then list each Done
When box with how it was met, and name the review, commit, or `path:line`.

Comment on the parent instead when a box is unmet or can't be confirmed, when a sub-issue closed as not planned, or
when a duplicate's original is open or closed as not planned. Post the comment with
`agent-desk issue comment <n> --body-file <file>`, and start it with the heading `## Decisions Needed`. Give each unmet
box, not-planned sub-issue, and such duplicate a numbered decision in the format `/agent-desk:work-issue` Step 3
gives, so the user can answer with a short reply such as `1B`. A decision has an `### <n>. <question>` heading that
names it, a sentence on what's left, and lettered options. Put ` ✅ *my pick*` after the label of the option you'd
pick, and say why in its text:

```markdown
## Decisions Needed

### 1. What should happen to the unmet box "The pane shows the runner's name"?

Review #15 shows the name on the page, and the pane still doesn't show it.

- **A. File a sub-issue** ✅ *my pick*: the pane matches the page once it lands, and the parent stays open until then.
- **B. Accept it as done**: the parent closes now, and the pane still doesn't show the name.
- **C. Close the parent as not planned**: the parent closes now, and the gap isn't recorded anywhere.
```

Below the decisions, list the met boxes and how each was met under a `## Met` heading, so the list doesn't read as
part of the last decision. Then move the parent to `needs-design`:

```bash
agent-desk issue edit <n> --status needs-design
```

## Limits

This run checks and reports. The work itself belongs in the sub-issues:

- Never commit, push, create a branch, or open a review. Leave the files in the worktree as you found them.
- Never file an issue, and never change an issue other than the parent. When work is left, offer a new sub-issue as
  an option and let the user file it.
- Post one comment, end with the parent closed or in `needs-design`, and stop.
