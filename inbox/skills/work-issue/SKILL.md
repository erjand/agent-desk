---
name: work-issue
description: In a project set up with agent-desk, work one issue end to end, from reading it to a review ready for the user, or return to an issue's open review with new feedback. Use when given an issue number to work, such as `/agent-desk:work-issue 12`, including headless runs the dispatcher starts.
---

# /agent-desk:work-issue

Work issue `#<n>` from the arguments into a review the user can read in a few minutes. The user hands issues over by
labelling them `agent-ready`, and often isn't watching. Put everything they need on the issue or the review.

Read and write issues and reviews with `agent-desk issue` and `agent-desk review`. They keep issues and reviews in the
desk's local store, and they take the same verbs and flags as `gh issue` and `gh pr`. Never call `gh` for them.

The project's AGENTS.md has an Agent desk section. It gives the test command, how to show visual changes, and which
files make an issue `serial`. A project whose AGENTS.md is shared outside the project keeps the section in its
CLAUDE.md instead. Read the section first. It overrides the defaults below.

## Step 1: Get into the worktree

Work on the branch `agent/issue-<n>`, in the worktree agent-desk readies for it beside the main checkout. That's
usually one of the project's pooled worktrees, `../<repo>-agent-<k>`, and its path changes from run to run, so never
assume one. In headless runs, `agent-desk work-issue` readies the worktree and starts you there. In an interactive
session, run `agent-desk start <n>` from the main checkout and work in the directory it prints. The command claims the
issue the way headless runs do, and readies a worktree with the branch checked out, continuing the branch when it
exists. It also posts a note that names this session.
The inbox reads that note and shows the issue as worked here instead of as stopped. If the command exits with status 3,
the issue is waiting behind another serial issue, so tell the user and stop. Run `agent-desk` from PATH.

Never edit the main checkout or another agent's worktree.

## Step 2: Read the work

1. Read the issue with its comments: `agent-desk issue view <n> --comments`. When the output ends with a `Pictures:`
   section, open each listed file with your Read tool, since the issue's text links to pictures you can't open
   otherwise. A picture listed as `missing` isn't in the store, so say so if the work depends on it.
2. Check for an open review of your branch: `agent-desk review list --head agent/issue-<n>`. If one exists, you're
   iterating. Read its description and comments with `agent-desk review view <review>`, which prints each line
   comment with its file and line. Treat everything since your last commit as the new request. When the user started
   the run with a comment for the agent, the request is in that comment and the line comments submitted with it. Open
   the pictures its `Pictures:` section lists the same way.
3. Never add `agent-ready` yourself. Post a comment with `agent-desk issue comment <n> --body-file <file>` or
   `agent-desk review comment <review> --body-file <file>`. End every comment with these two lines. The second line is
   hidden when the comment renders. In a run the dispatcher started, replace `<unit>` with the value of
   `$AGENT_DESK_UNIT` without `.service`. When `$AGENT_DESK_UNIT` is unset, as in an interactive session, drop
   ` in <unit>`.

   ```markdown
   <sub>Posted by agent-desk in <unit></sub>
   <!-- agent-desk -->
   ```

   Only a comment sent with `--to-agent` asks for a run, so leave that flag off. The dispatcher ignores a sent comment
   that an agent posts from a run. Never write `@agent` in a comment.
   `agent-desk serial` has already held back any `serial` issue that had to wait for another one, so a run that reaches
   this step can go ahead.
4. Decisions sit under `## Decisions Needed`, in the issue body, the review's description, or an agent's comment. The
   user answers them in words or with a short reply such as `1B`, `1: B`, or `1 B, 2 A`. A short reply picks the
   lettered option of the numbered decision in the newest `## Decisions Needed` section on the issue or its review, so
   `1B` picks option B of decision 1. Record each answer in the issue's Notes, and remove the decision's whole block,
   from its heading through its options. Keep the numbers of the decisions that are left, so a later `2A` still means
   the same decision. Remove `## Decisions Needed` once no decisions are left. Sections in the older format hold one
   bullet per decision. Remove an answered bullet the same way. Keep the two closing lines on any comment you edit.
   Edit an agent's comment in place with `agent-desk issue comment <n> --edit <comment> --body-file <file> --note
   "<what changed>"`, or the same command on `review`, using the comment id that `view` prints. The store adds the
   note to the comment above its closing lines, so the comment shows what you changed. Keep the notes from earlier
   edits.

## Step 3: Decide whether you can finish it

Stop and ask when the issue leaves open a design choice the user would want to make. That includes how something
should look, sound, or feel, a change to a design doc, and two reasonable readings of the goal that lead to different
work. Post the questions as a comment on the issue. Start the comment with the heading `## Decisions Needed`, unless
the project's own header rule places another section above it. Number the decisions and letter their options, so the
user can answer with a short reply such as `1B`:

```markdown
## Decisions Needed

### 1. Should the banner pause combat?

When a unit levels up mid-turn, a banner shows for two seconds.

- **A. Pause combat** while it shows: the player can read it, and each level-up adds two seconds to the fight.
- **B. Overlay it** ✅ *my pick*: combat keeps its pace, and the banner fades in over the board.
```

- Give each decision an `### <n>. <question>` heading, numbered from 1, with a short question ending in `?`.
- Put the context the question needs, if any, in one or two sentences under the heading.
- Write each option as a bullet `- **<letter>. <short label>**: <what follows from it>`, lettered A, B, C.
- Mark the option you'd pick with ` ✅ *my pick*` after its label, and say why in its text.
- When a decision points at another section, such as a value in a `## Suggested Design` section, give it its own
  heading too, with one line pointing there.

The questions live in the comment, so don't copy them into the issue body. Start any other comment that needs the
user's answer the same way. Then replace `in-progress` with `needs-design` by running
`agent-desk issue edit <n> --add-label needs-design --remove-label in-progress`, and stop. In an interactive session,
also run `agent-desk serial release`. Headless runs do that on their own. Don't ask about choices that the code,
AGENTS.md, or the design docs already settle.

## Step 4: Do the work

Open the review early. Once you have a first commit, open the draft review as Step 6 describes. Your branch is in the
repository that the main checkout and all its worktrees share. So each commit reaches the review and the board without
a push, and the work survives when a headless run ends at its time limit.

Follow AGENTS.md throughout. Keep the change to what the issue asks. When you find something else, such as a bug, a
cleanup, or a refactor, file it with the `/agent-desk:create-issue` skill and name it in the review. You don't need
permission to file. The user triages new issues before any agent works one, so file the issue instead of asking in the
review whether to.

The first time you edit a file that the Agent desk section lists as serial, check that the issue has that file's
`serial` or `serial:<group>` label. If it doesn't, add the label at once with
`agent-desk issue edit <n> --add-label <label>`, before you go on. While an issue is in progress, it holds a slot in
each of its groups. Once the label is on, another issue of the group waits for yours before its run starts. Until the
label is on, another issue can start beside you on the same files.

Before you open the review, count the lines of each source file you changed. File a cleanup issue for each one over
1000 lines, or over the limit the project's conventions set, unless an open issue already covers it. In the issue,
name the file, its size, and the split you'd make.

## Step 5: Verify

- When the project's `.agent-desk.json` sets a `test` command, run only the test files or test names that cover the
  code you changed and added, such as `cargo nextest run -p game --test falls`, `pytest tests/test_queue.py`, or a
  name filter. Leave the full suite to the branch check, which runs that command on your commit merged with its base
  once you mark the review ready in Step 6. A whole crate's or package's suite counts as the full suite here, so don't
  run one because it holds your change. Run the full suite yourself when you can't tell which tests cover the change,
  such as a change to a shared helper or a build setting. When the project doesn't have a `test` command, the branch
  check doesn't run, so run the project's tests the way its Agent desk section says. Either way, add tests for new
  logic the way AGENTS.md describes.
- When the project has a check to run before a push, such as `just prepush`, run it once, after your last fix and
  before you mark the review ready in Step 6. Don't run it again after each small fix. Run it again only when a later
  fix touched what it checks.
- For anything seen on screen, capture it the way the Agent desk section describes, at the places and times the
  issue's Done When names. Look at every picture you take.
- Go through the issue's Done When list and check each item you can.
- Wait on a long run, such as a benchmark or a render, with a shell loop in the foreground, such as
  `timeout 1800 bash -c 'until grep -q "ERROR:" run.log || ! kill -0 <pid> 2>/dev/null; do sleep 10; done'`. Have it
  stop when the run ends or when an error line such as `ERROR:` appears, and stop the run when an error line appears.
  Otherwise a run that fails on each frame keeps the GPU, and holds up the agents queued behind it, until its timeout.
  Don't end your turn while the run goes on in the background, because a headless run stops what you leave running.

## Step 6: Open or update the review

1. Commit with a message in the repository's style, ending with the `Co-Authored-By` line your harness specifies.
2. Merge the base into your branch before you open the review, and again before you mark it ready in item 9. That way
   the check doesn't spend its turn on a conflict you could have resolved first. When you're iterating, the base is
   your review's base. Otherwise it's the branch a `base:<branch>` label names, or `main`. Read only local branches,
   and don't fetch. `git log --oneline HEAD..<base>` lists the base's commits that your branch doesn't have. When it
   lists none, go on. Otherwise, run `git merge --no-edit <base>`, resolve any conflict, and commit the merge. Then run
   the tests that cover the files both your branch and the base changed. Merge, and never rebase or force-push, the
   way the conflict fixes do.
3. If you haven't opened the draft review yet, write its description to a file, starting from
   `.github/pull_request_template.md` when the project has one. Then open the review:

   ```bash
   agent-desk review create --branch agent/issue-<n> --title "<title>" --body-file <file> --draft --fixes <n>
   ```

   Title the review by the title guidance in Step 4 of the `create-issue` skill, reading "the body" there as the review's
   description.
   `--fixes <n>` closes the issue when the review merges into `main`. When the issue has a `base:<branch>` label, add
   `--base <branch>`. agent-desk cut your branch from that base and merges the review into it. When you're iterating,
   update the description with `agent-desk review edit <review> --body-file <file>`. Reply to each comment you
   addressed with `agent-desk review comment <review> --body-file <file>`.
4. Start the description with a `## Summary` of one or two plain sentences. Tell the user what the review changes for
   them and why, in words they can follow without reading the code. Keep file paths, function names, and other
   identifiers out of it. They belong in the changes that come after it, as item 5 lays out.

   ```markdown
   ## Summary

   Leveling up mid-fight doesn't pause combat anymore. The level-up banner fades in over the board while the fight
   goes on, so battles keep their pace.
   ```

   When the Summary leaves the cause unclear, as with many bug fixes, add a `## Why` section after it. Walk through
   one concrete example there, before the changes. Each time you update the description on a later iteration, reread
   the Summary, and rewrite it if it doesn't match what the review changes anymore.
5. After the Summary, use the sections of the project's `.github/pull_request_template.md` when it has one. Otherwise,
   follow the Summary with `## Changes` and then `## Verification`. Under `## Changes`, put a table with the columns
   File(s), Description, and Why:

   ```markdown
   | File(s) | Description | Why |
   | --- | --- | --- |
   | `lib/assets.py` | Finds the pictures to prune before it takes the write lock. | Other writes failed while it held the lock. |
   | `web/upload.ts`, `web/upload.test.ts` | Refuses pictures over 20 MB. | Fixes #802. |
   ```

   - **File(s):** one file per row, or several files in one row when they change together for the same reason, such as
     a module and its test or the call sites of one renamed function. Write each path as its last two or three
     segments, and add a segment only when two rows would otherwise read the same.
   - **Description:** what the change does, as a full sentence with its articles. Leave out telegram grammar and the
     story of the session.
   - **Why:** a short phrase, or one short sentence at most. A few words are enough when the Description makes the
     reason obvious.

   Fall back to a list only when the changes don't fit a table. Under `## Verification`, say what you ran and what it
   showed, and name anything you couldn't check.
6. When the review needs the user's answer, such as on a choice you made provisionally and want confirmed before
   merge, put a `## Decisions Needed` section first in the description, unless the project's own header rule places
   another section above it. Put the Summary directly under it. Use numbered decisions and lettered options in the
   format Step 3 gives. Under each decision's options, add a line that names the option the branch implements, so the
   user can tell whether an answer needs more work. When the branch implements none of the options, write `none` and
   say in a sentence what it does instead. Update the line when a later commit changes which option the branch holds.

   ```markdown
   ### 1. Should the banner pause combat?

   - **A. Pause combat** while it shows: the player can read it, and each level-up adds two seconds to the fight.
   - **B. Overlay it** ✅ *my pick*: combat keeps its pace, and the banner fades in over the board.

   **On this branch:** B.
   ```

   Leave the heading out when nothing needs an answer, and never write an empty section or `None`. Put pointers to
   what to review first, and notes that don't need an answer, somewhere else.
7. For a change you can see, such as a model, lighting, or UI, upload the pictures that show it best with
   `agent-desk shots <review> <picture>...`. Put the Markdown it prints in the review's verification notes, with each
   picture under a line that says what it shows. Two to four pictures are usually enough. After a fix, upload again
   and replace the pictures. The command keeps the pictures on this machine and doesn't need the network. When it
   fails, keep the pictures in your worktree. In the verification notes, name each picture's path under the line that
   says what it shows, and say the upload failed.
8. Run each description edit as its own command, separate from comments on other issues or reviews. When a permission
   check blocks one part of a combined command, the whole command stops. After each edit, read the description back
   with `agent-desk review view <review> --json body`, and fix any placeholder or missing picture.
9. Once you're done committing, you've merged the base as item 2 says, and the description you read back says what
   you checked, run `agent-desk review ready <review>` and finish. If an item in Done When stays unchecked, say why in
   the description. Don't wait for the desk's branch check. Once the review is ready and your run ends, the desk
   checks your newest commit merged with the review's base, and the review shows the result. When that check fails,
   the desk starts a fix run that gets the check's log. When the project doesn't set a `test` command, no check runs,
   so say in the description which tests you ran.

## Finish

End with a summary of two or three sentences: what changed, how you verified it, and anything the user should look at
first. Headless runs print it at the end of the run log.
