---
name: discuss-idea
description: Answer the newest comment sent to the agent on an idea, which is an issue labelled `idea`. Reply in one comment with research, options, or a sharper scope, and don't change code. Use when given an idea's issue number, such as `/agent-desk:discuss-idea 12`, including the headless discussion runs the dispatcher starts.
---

# /agent-desk:discuss-idea

Answer the person on idea `#<n>` from the arguments. An idea is an issue labelled `idea` that the person hasn't
planned yet. They sent you a comment, from the issue's comment box or with an `@agent` mention, so you'd think the idea
through with them. They may want research, a comparison of options, or a sharper scope. Answer with one comment and
stop. The idea stays an idea until they plan it.

`agent-desk discuss-idea` starts you in a detached worktree of `main`. It creates the worktree for this run and removes
it when the run ends. Read the code there. A later discussion of the same idea resumes this session, so you keep what
you learned.

Read and write the issue with `agent-desk issue`. It keeps the issue in the desk's local store, and it takes the same
verbs and flags as `gh issue`. Never call `gh` for it.

## Step 1: Read

1. Read the issue with its comments: `agent-desk issue view <n> --comments`. Answer the person's newest comment. The
   comments before it, and your earlier answers, are the conversation so far.
2. Read the project's AGENTS.md, or the Agent desk section in its CLAUDE.md, and the design docs it names, such as the
   README.
3. Read the code, issues, and reviews that the idea and the comment name, and anything else the question needs.
   Search the code to check each claim you make about it.

## Step 2: Answer

Write one comment that answers the newest comment. Give what you found, the options with what each one costs, and the
one you'd pick and why. Or give a sharper scope, with a Problem and a Done When list the person could plan from. Name
files as `path:line`. Keep it short enough to read in a few minutes.

When the answer asks the person to choose, put the choices under `## Decisions Needed` in the format
`/agent-desk:work-issue` Step 3 gives, so they can answer with a short reply such as `1B`:

```markdown
## Decisions Needed

### 1. Should the runner list sort by load?

The list sorts by name, so a busy runner is hard to spot among idle ones.

- **A. Sort by load** ✅ *my pick*: the busiest runner sits at the top, where the person looks first.
- **B. Keep the name order**: runners keep their places, and the person scans the load column to find a busy one.
```

Give each decision an `### <n>. <question>` heading with a short question, then its context in a sentence or two.
Write its options as bullets `- **<letter>. <short label>**: <what follows from it>`. Put ` ✅ *my pick*` after the
label of the option you'd pick, and say why in its text. A reply such as `1B` picks option B of decision 1 in your
newest `## Decisions Needed` section.

The comment may ask you to change the idea's description, for example to fold the discussion into it. Then edit the
description with `agent-desk issue edit <n> --body-file <file>`. Keep the parts the comment didn't ask you to change,
and say in your answer what you changed. Otherwise, leave the description alone.

Write the answer to a file outside the worktree, such as under `/tmp`, and post it with
`agent-desk issue comment <n> --body-file <file>`. Never write `@agent` in it.

## Limits

In this run you talk the idea through with the person and leave the code alone:

- Never commit, push, create a branch, or open a review. Leave the files in the worktree as you found them.
- Never file an issue, and never change the idea's labels or state. When you think the idea should become work, say so
  in your answer and let the person plan it.
- Post one comment per run, then end.
