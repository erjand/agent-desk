---
name: create-issue
description: Turn a rough idea, a bug, or a finding into issues that a headless agent can work end to end, and split larger work into a set. Use when the user asks to create, file, or write up an issue, or when another skill or AGENTS.md says to file one.
---

# /agent-desk:create-issue

Turn the idea in the arguments, or the bug or finding at hand, into issues an agent can finish on its own once the user
labels them. The user triages the issues and adds `agent-ready`. The agent that works one starts with only the issue,
AGENTS.md, and the code, so put everything it needs in the issue.

## Step 1: Understand the work

1. Read the code, the design docs, and the AGENTS.md rules the work touches, so the issue names real files and fits
   the project. The project's Agent desk section names its design docs and where ideas go. The section is in the
   project's AGENTS.md, or else in its CLAUDE.md.
2. Search the open issues for the same work, by a key term and by file name, with
   `agent-desk issue list --search "<term>"`. If an issue already covers the work, add the new detail to it as a
   comment with `agent-desk issue comment <n> --body-file <file>`, and stop. Note related issues to mention.
3. Keep brainstorming out of work issues. Put an idea without a concrete outcome where the Agent desk section says
   ideas go, either a design doc or an issue labelled `idea`. When you can't tell whether it's an idea or work, ask
   the user.

## Step 2: Size and split

Size each issue for one agent run that ends in a review the user can read in a few minutes.

- Split larger work into a foundation issue that sets the pattern and follow-ups that extend it. File the foundation
  first, then each follow-up with `--blocked-by <foundation>`.
- When the user asks for a group of issues under one goal, file the goal as a parent issue and each piece with
  `--parent <goal>`.
- Label an issue `serial` when it edits the files AGENTS.md lists as serial. When AGENTS.md names a `serial:<group>`
  label for those files, such as `serial:audio`, use that label instead. Agents work the issues of one group one at a
  time, while other groups keep working. An issue that edits the files of several groups gets each group's label.
  Issues that extend the same builder need the label too, since each one rebuilds the builder's shared `.blend` and
  texture atlas.

## Step 3: Settle the design

An agent stops with `needs-design` when an issue leaves open how something looks, sounds, or feels, or when the issue
can be read two ways. Settle each of those choices before you file:

- Cite the code, design doc, or AGENTS.md rule that already settles it.
- In a session with the user, ask about the choices that are left, give the option you'd pick, and write the answers
  into the issue.
- In a headless run, write the open choice under `## Decisions Needed` in the format Step 4 gives, and mark the option
  you'd pick, so the user settles it before labelling the issue.

Don't guess silently. Tell the user about your judgement calls, such as a scope you narrowed or a requirement you
inferred.

## Step 4: Write it

Write the title the way you'd say the change out loud to a teammate who hasn't read the code. Use a capitalized
imperative, without a trailing period, and keep it short enough to scan on the board. The body carries the reason, the
details, and the code, so the title only needs to name the change someone will notice. Put command and code names in
backticks. Titles like these work well:

- Scroll Queued with the mousewheel while dragging a card
- Break down frame preparation time by step in the `times` report
- Keep `just budget` running when one place's engine fails
- Hand back the heap freed by a starting session

When the project has `.github/ISSUE_TEMPLATE/task.md`, write the body from it and leave out its comments. Otherwise,
use these sections, in this order: Decisions Needed when the issue has one, then Problem, Done When, and Notes.

- **Problem.** One to three plain sentences about what someone runs into now, written the way the user would notice
  it. Leave file, function, and setting names to Notes. Then give a concrete **Now:** and **After:** pair: what the
  user sees, types, or gets now, and what they'll get once the work lands. For work with nothing on screen, the pair
  is a command and its output, a log line, or a number.

  ```markdown
  ## Problem

  The board shows times in two formats. The header reads "Updated 20:47" while History's row beside it reads
  "8:47 PM", so you have to stop and check whether they're the same time.

  **Now:** History `8:47 PM`, waiting-card tooltip `In Needs You since Dec 9, 8:47 PM`

  **After:** History `20:47`, tooltip `In Needs You since Dec 9, 20:47`
  ```

- **Done When.** Checkboxes a reviewer can confirm from the review. They cover behaviour and tests that pass. For
  anything seen on screen, they cover the pictures the Agent desk section describes, uploaded with `agent-desk shots`.
  When that command fails, the agent keeps the pictures in its worktree and names their paths in the review.
- **Notes.** The agent's starting points: file paths and functions, steps and commands that reproduce a bug, the
  design docs and AGENTS.md rules that apply, related issues, and what you ruled out.
- **Decisions Needed.** Everything the user must answer: a design choice left open, two reasonable readings of the
  goal, a choice you made provisionally and want confirmed, or a tuning value to settle before labelling the issue.
  Number the decisions and letter their options, so the user can answer with a short reply such as `1B`. Put this
  section first in the body, unless the project's own header rule places another section above it.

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

Leave Decisions Needed out when nothing is open. When the section is missing, the user knows the issue doesn't need an
answer. Never write an empty section or `None`. Put choices the code or docs already settle, pointers to what to
review first, and notes that don't need an answer somewhere else.

Follow the writing style in AGENTS.md and the user's global instructions.

## Step 5: File it

Write the body to a temporary file and pass it with `--body-file`. Backticks and apostrophes in a `--body` argument
break in the shell. `agent-desk issue create` files the issue in the desk's local store and prints its number:

```bash
agent-desk issue create --title "<title>" --body-file <file> --label enhancement [--label serial | --label serial:<group>] [--blocked-by <n>] [--parent <n>]
```

Label a bug `bug` and anything else `enhancement`. Add any label the caller asks for, such as `audit`. When the user
says the work is for later, add `--label backlog` to file the issue in the desk's Backlog section instead of Open.
Never add `agent-ready`. The user decides what agents work on, and the label starts a run at once.

The command files the issue, its labels, and its links in one transaction. When it fails, such as on a `--blocked-by`
number that doesn't exist, it doesn't file anything. Fix the problem its error names and run it again.

Report the number and title of each issue you filed. Say which ones are ready to label and which wait on another
issue, and list the judgement calls you flagged.
