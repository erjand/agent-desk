// The web server's JSON write routes: every POST under /api/ besides /api/upload. `handle` in server.ts sends a request
// here once it has passed the peer and origin checks there and its body has parsed.
import type { ServerResponse } from 'node:http'

import type { Board, Row, RowAction } from '../inbox/types'
import { inOrder, listSection, listSortable, sortable } from '../inbox/hooks/moves.ts'
import { budgetAmount, changeBudget, clearKey, MAX_KEY, readAccount, setKey, switchAccount } from './account.ts'
import { act, close, closeReasonOf, LIST_GROUPS, listPlace, place, REVIEW_ACTIONS, reviewAction, sortList, sortOrder }
  from './card-actions.ts'
import type { ReviewAction } from './card-actions.ts'
import { clearChat, contextOf, MAX_MESSAGE, sendChat, stopChat } from './chat.ts'
import { editComment } from './comment-edit.ts'
import { changeSchedule, runChore, scheduleRequest, stopChore } from './chores.ts'
import { agentSlotsOf, changeHold, changeIssueModel, changeIssueRunner, changeSlots, changeUsageLimit,
  DEFAULT_AGENT_SLOTS, gpuSlotsOf, isIssueModel, isIssueRunner, isWorktreeMode, PROJECT_MODES, readUsage,
  worktreeModeOf } from './hold.ts'
import type { WorktreeMode } from './hold.ts'
import { createIssue } from './issue-create.ts'
import { deleteIssue } from './issue-delete.ts'
import { editLinks } from './issue-links.ts'
import { editItem, tickTask } from './item-edit.ts'
import { markdownOf, MAX_COMMENT, postComment, postLineComment } from './review.ts'
import { desks, host, MAX_NAME } from './state.ts'
import type { Loop } from './state.ts'
import { restartWeb, web } from './web-service.ts'

// The longest file path a line comment may name.
const MAX_PATH = 4_096
// The most agent slots the Runners sidebar's stepper may set for a project.
const MAX_SLOTS = 20

// The status and error each response answered with, which server.ts logs for a write request answered with an error.
const answers = new WeakMap<ServerResponse, { status: number; error: string }>()

/** The status a response answered with, and the error it gave the page, or undefined before an answer. */
export function repliedWith(res: ServerResponse): { status: number; error: string } | undefined {
  return answers.get(res)
}

/** Answers a request with a status and, when given, a JSON body. */
export function reply(res: ServerResponse, status: number, data?: unknown): void {
  const error = (data as { error?: unknown } | undefined)?.error
  answers.set(res, { status, error: typeof error === 'string' ? error : '' })
  res.writeHead(status, { 'Content-Type': 'application/json' })
  res.end(data === undefined ? '' : JSON.stringify(data))
}

/** The rows of a board, across its sections. */
function rowsOf(board: Board): Row[] {
  return [board.runners, board.needs, board.merging ?? [], board.queued, board.next, board.blocked, board.design,
    board.backlog, board.ideas, board.merged].flat()
}

/** Whether a line comment's path names a file plainly: not empty, not too long, and on one line. */
function plainPath(path: unknown): path is string {
  return typeof path === 'string' && path !== '' && path.length <= MAX_PATH && !/[\0\n\r]/.test(path)
}

/**
 * Runs the write route at `path` with the request's parsed body, and answers it. `quotas` reads the usage quotas
 * again after the issue runner changes.
 */
export async function writeRoute(res: ServerResponse, path: string, sent: Record<string, unknown>, loop: Loop,
  quotas: () => void): Promise<void> {
  const desk = desks.get(String(sent.desk ?? ''))
  if (path === '/api/web-restart') {
    // A server in a terminal restarts there. The service's restart may stop this server before the answer goes,
    // which the page reads as a restart under way.
    const started = web.service && await restartWeb(argv => host.run(argv))
    reply(res, !web.service ? 409 : started ? 202 : 502, !web.service ? { error: 'the web server runs in a terminal' }
      : started ? undefined : { error: 'systemctl couldn\'t restart the web server' })
  } else if (path === '/api/hold' && ['running', 'manual', 'held', 'resume'].includes(String(sent.state))) {
    // Auto, Manual, and Hold act on the project named, or on every project when none is; Resume acts on every
    // project.
    reply(res, 202)
    void changeHold(loop, String(sent.state), PROJECT_MODES.has(String(sent.state)) ? desk : undefined)
  } else if (path === '/api/slots') {
    // The Runners sidebar's steppers set a project's agent or gpu slots, as `{ agent: n }` or `{ gpu: n }`, its
    // switch sets the worktree mode, as `{ worktree: 'branch' }`, and each Reset drops its kind's override, as
    // `{ reset: 'agent' }`, `{ reset: 'gpu' }`, or `{ reset: 'worktree' }`, the way `agent-desk slots` does from a
    // shell. A gpu count stays at or under the agent count.
    if (desk === undefined) {
      reply(res, 404, { error: 'no such project' })
      return
    }
    if (sent.worktree !== undefined || sent.reset === 'worktree') {
      const reset = sent.reset === 'worktree'
      if (!reset && !isWorktreeMode(sent.worktree)) {
        reply(res, 400, { error: 'the worktree mode is worktrees or branch' })
        return
      }
      const done = await changeSlots(loop, desk, 'worktree', reset ? null : sent.worktree as WorktreeMode)
      reply(res, done ? 200 : 502, done ? { worktree: worktreeModeOf(desk.repo, desk.worktreeMode ?? 'worktrees') }
        : { error: 'the slots command failed' })
      return
    }
    const kind = sent.gpu !== undefined || sent.reset === 'gpu' ? 'gpu' : 'agent'
    const agents = agentSlotsOf(desk.repo, desk.agentSlots ?? DEFAULT_AGENT_SLOTS)
    const most = kind === 'gpu' ? agents.count : MAX_SLOTS
    const reset = sent.reset === true || sent.reset === kind
    if (!reset && !(Number.isInteger(sent[kind]) && Number(sent[kind]) >= 0 && Number(sent[kind]) <= most)) {
      reply(res, 400, { error: `${kind} slots are a whole number from 0 to ${most}` })
      return
    }
    const done = await changeSlots(loop, desk, kind, reset ? null : Number(sent[kind]))
    reply(res, done ? 200 : 502, done ? { agent: agentSlotsOf(desk.repo, desk.agentSlots ?? DEFAULT_AGENT_SLOTS),
      gpu: gpuSlotsOf(desk.repo, desk.gpuSlots ?? null) } : { error: 'the slots command failed' })
  } else if (path === '/api/issue-runner') {
    const targets = sent.all === true && sent.desk === undefined ? [...desks.values()] : desk ? [desk] : []
    if (targets.length === 0) {
      reply(res, 404, { error: 'no such project' })
      return
    }
    const runner = sent.runner
    if (runner !== 'default' && !isIssueRunner(runner)) {
      reply(res, 400, { error: 'choose Claude Code, Codex, Local, or the project default' })
      return
    }
    const done = await changeIssueRunner(loop, targets, runner)
    if (done) {
      quotas()
    }
    reply(res, done ? 200 : 502, done ? undefined : { error: 'could not save the issue runner' })
  } else if (path === '/api/issue-model') {
    // The account popover's model dropdown sets the Claude model of one project's runs, or with `all` of every
    // served project, and `default` drops it, so each run kind takes its own from `models` again.
    const targets = sent.all === true && sent.desk === undefined ? [...desks.values()] : desk ? [desk] : []
    if (targets.length === 0) {
      reply(res, 404, { error: 'no such project' })
      return
    }
    const model = sent.model
    if (model !== 'default' && !isIssueModel(model)) {
      reply(res, 400, { error: 'choose Fable, Opus, Sonnet, Haiku, or the project default' })
      return
    }
    const done = await changeIssueModel(loop, targets, model)
    reply(res, done ? 200 : 502, done ? undefined : { error: 'could not save the model' })
  } else if (path === '/api/usage-limit') {
    // One weekly usage limit covers every project, so the page names none: on at a whole percentage, or off.
    const percent = sent.percent
    if (typeof sent.on !== 'boolean' || (sent.on && !(Number.isInteger(percent) && Number(percent) >= 0
      && Number(percent) <= 100))) {
      reply(res, 400, { error: 'the weekly usage limit is a whole percentage from 0 to 100' })
      return
    }
    const done = await changeUsageLimit(loop, sent.on, sent.on ? Number(percent) : undefined)
    reply(res, done ? 200 : 502, done ? readUsage() : { error: 'the usage limit command failed' })
  } else if (path === '/api/account') {
    // One account covers every project, so the page names none: `subscription` or `api`.
    if (sent.account !== 'subscription' && sent.account !== 'api') {
      reply(res, 400, { error: 'the account is subscription or api' })
      return
    }
    const refused = await switchAccount(loop, sent.account)
    reply(res, refused === null ? 200 : 409, refused === null ? readAccount() : { error: refused })
  } else if (path === '/api/account-key') {
    // `{ key }` saves a key and `{ clear: true }` removes it. The key goes to lib/account.py's standard input alone,
    // and neither the answer nor the log holds it: a refusal says why in words of the script's or the server's own.
    const clear = sent.clear === true
    if (!clear && (typeof sent.key !== 'string' || sent.key.trim() === '' || sent.key.length > MAX_KEY)) {
      reply(res, 400, { error: `an API key is text of up to ${MAX_KEY} characters` })
      return
    }
    const refused = clear ? await clearKey(loop) : await setKey(loop, String(sent.key))
    reply(res, refused === null ? 200 : 400, refused === null ? readAccount() : { error: refused })
  } else if (path === '/api/api-budget') {
    // The monthly API budget: on at a positive number of dollars, or off, keeping its amount.
    if (typeof sent.on !== 'boolean' || (sent.on && !budgetAmount(sent.dollars))) {
      reply(res, 400, { error: 'the API budget is a positive number of dollars, with at most two decimals' })
      return
    }
    const refused = await changeBudget(loop, sent.on, sent.on ? Number(sent.dollars) : undefined)
    reply(res, refused === null ? 200 : 502, refused === null ? readAccount() : { error: refused })
  } else if (path === '/api/user-name') {
    // The person's name, whose first letter their avatar shows; an empty name clears it.
    const name = typeof sent.name === 'string' ? sent.name.trim() : null
    if (name === null || name.length > MAX_NAME) {
      reply(res, 400, { error: `a name is text of up to ${MAX_NAME} characters` })
      return
    }
    await host.set('user-name', name === '' ? null : name)
    loop.publish()
    reply(res, 200, { name: name === '' ? null : name })
  } else if (path === '/api/refresh') {
    reply(res, 202)
    void (desk ? loop.refresh(desk) : loop.refreshAll())
  } else if (path === '/api/chat') {
    // A message for the chat, with what the page has selected, which must name a served project's issue or review.
    const context = contextOf(sent.context)
    if (typeof sent.text !== 'string' || sent.text.trim() === '' || sent.text.length > MAX_MESSAGE
      || context === undefined) {
      reply(res, 400, { error: 'a chat message is text, with the selected issue or review if there is one' })
      return
    }
    const refused = await sendChat(sent.text.trim(), context)
    reply(res, refused === null ? 202 : 409, refused === null ? {} : { error: refused })
  } else if (path === '/api/chat-stop') {
    stopChat()
    reply(res, 200, {})
  } else if (path === '/api/chat-clear') {
    await clearChat()
    reply(res, 200, {})
  } else if (desk === undefined) {
    reply(res, 404, { error: 'no such project' })
  } else if (path === '/api/act') {
    // The page names a row and an action; the row comes from the board here, and the action must be one it offers.
    const action = String(sent.action) as RowAction
    const row = desk.board ? rowsOf(desk.board).find(one => one.key === sent.key) : undefined
    if (row === undefined || !row.actions.includes(action)) {
      reply(res, 409, { error: 'that row has moved; refresh' })
      return
    }
    // A close from the comment box carries a reason and a comment, which the store writes together, and waits for
    // the store, so the box keeps its text when the close fails. A close as a duplicate names an issue the project
    // has, or the server refuses it with the reason.
    if (action === 'close' && (sent.reason !== undefined || sent.comment !== undefined)) {
      const asked = closeReasonOf(desk, row, sent.reason, sent.duplicateOf)
      if ('error' in asked) {
        reply(res, 400, asked)
        return
      }
      const comment = typeof sent.comment === 'string' && sent.comment.length <= MAX_COMMENT ? sent.comment.trim()
        : ''
      const done = await close(loop, desk, row, asked.reason, comment || undefined)
      reply(res, done ? 200 : 502, done ? {} : { error: 'the store refused the close' })
      void loop.refresh(desk)
      return
    }
    reply(res, 202)
    void act(loop, desk, row, action)
  } else if (path === '/api/place') {
    // A drop names a queued or waiting issue's row, which offers Move Up or Move Down, and its new place from 1.
    const row = desk.board ? desk.board.queued.find(one => one.key === sent.key) : undefined
    const to = Number(sent.to)
    if (row === undefined || !inOrder(row) || !row.actions.some(one => one === 'up' || one === 'down')) {
      reply(res, 409, { error: 'that row has moved; refresh' })
      return
    }
    if (!Number.isInteger(to) || to < 1) {
      reply(res, 400, { error: 'places start at 1' })
      return
    }
    reply(res, 202)
    void place(loop, desk, row, to)
  } else if (path === '/api/sort-order') {
    // The Queued heading's Sort button, for a project whose board shows two or more queued or waiting issues.
    if (!desk.board || !sortable(desk.board.queued)) {
      reply(res, 409, { error: 'that order has changed; refresh' })
      return
    }
    reply(res, 202)
    void sortOrder(loop, desk)
  } else if (path === '/api/list-place') {
    // A drop names a review's row in Merging or an issue's in Open, Blocked, Needs Design, Backlog, or Ideas, which offers Move Up or Move
    // Down, and the issue of the same section it lands right above, as `before`, or right below, as `after`.
    const section = listSection({ key: String(sent.key) })
    const rows = desk.board && section ? desk.board[section].filter(one => listSection(one) !== null) : []
    const row = rows.find(one => one.key === sent.key)
    const side = sent.before !== undefined ? 'before' : 'after'
    const beside = Number(sent[side])
    const named = [sent.before, sent.after].filter(one => one !== undefined).length
    if (row === undefined || !row.actions.some(one => one === 'up' || one === 'down')) {
      reply(res, 409, { error: 'that row has moved; refresh' })
      return
    }
    if (named !== 1 || !Number.isInteger(beside) || beside === row.number) {
      reply(res, 400, { error: 'a drop needs one other card to land before or after' })
      return
    }
    if (!rows.some(one => one.number === beside)) {
      reply(res, 409, { error: `#${beside} has moved; refresh` })
      return
    }
    reply(res, 202)
    void listPlace(loop, desk, row, side === 'before' ? { before: beside } : { after: beside })
  } else if (path === '/api/sort-list') {
    // A Sort button on the Open, Blocked, Needs Design, Backlog, or Ideas heading, for a project whose board shows
    // two or more of the section's issues in the list order.
    const group = Object.hasOwn(LIST_GROUPS, String(sent.group)) ? LIST_GROUPS[String(sent.group)] : undefined
    if (group === undefined) {
      reply(res, 400, { error: 'no such group' })
      return
    }
    if (!desk.board || !listSortable(desk.board[group[0]])) {
      reply(res, 409, { error: 'that order has changed; refresh' })
      return
    }
    reply(res, 202)
    void sortList(loop, desk, ...group)
  } else if (path === '/api/chore' && typeof sent.name === 'string') {
    const times = sent.times === 'forever' ? 'forever'
      : Number.isInteger(sent.times) && Number(sent.times) >= 1 && Number(sent.times) <= 99 ? String(sent.times) : '1'
    reply(res, 202)
    void runChore(loop, desk, sent.name, times)
  } else if (path === '/api/chore-stop' && typeof sent.name === 'string') {
    reply(res, 202)
    void stopChore(loop, desk, sent.name).then(loop.publish)
  } else if (path === '/api/chore-schedule' && typeof sent.name === 'string') {
    // A schedule change goes through a PR, which the page waits for.
    const change = scheduleRequest(sent)
    const skill = sent.name
    if (typeof change === 'string') {
      reply(res, 400, { error: change })
    } else if (!desk.chores.includes(skill)) {
      reply(res, 404, { error: `no chore named ${sent.name}` })
    } else {
      const done = await changeSchedule(desk, skill, change).catch((error: unknown) => String(error instanceof Error
        ? error.message : error))
      // The page shows the answer: a failure in the schedule's dialog, and the PR it opened in a toast.
      if (typeof done === 'string') {
        reply(res, 502, { error: done })
      } else {
        desk.schedulePr = done.pr
        reply(res, 200, done)
      }
    }
  } else if (path === '/api/line-comment') {
    const number = Number(sent.number)
    const line = Number(sent.line)
    const head = typeof sent.head === 'string' ? sent.head : null
    if (!Number.isInteger(number) || number < 1 || !Number.isInteger(line) || line < 1 || !plainPath(sent.path)
      || typeof sent.text !== 'string' || sent.text.trim() === '' || sent.text.length > MAX_COMMENT) {
      reply(res, 400, { error: 'a line comment needs a file, a line, and its text' })
      return
    }
    // A review that is merged or closed, a file its diff doesn't change, or a head that isn't one of its commits
    // takes no line comment.
    const posted = await postLineComment(desk, number, sent.path, line, head, sent.text)
    reply(res, 'error' in posted ? posted.status : 201, 'error' in posted ? { error: posted.error }
      : { comment: posted })
  } else if (path === '/api/task') {
    if (!Number.isInteger(sent.task) || typeof sent.checked !== 'boolean' || typeof sent.version !== 'string') {
      reply(res, 400, { error: 'a tick needs a task, whether it is checked, and the description\'s version' })
      return
    }
    const done = await tickTask(desk, Number(sent.number), Number(sent.task), sent.checked, sent.version)
    if ('error' in done) {
      reply(res, done.status, { error: done.error })
      return
    }
    reply(res, 200, done)
    void loop.refresh(desk)
  } else if (path === '/api/edit') {
    const done = await editItem(desk, Number(sent.number), sent)
    if ('error' in done) {
      reply(res, done.status, { error: done.error })
      return
    }
    reply(res, 200, done)
    void loop.refresh(desk)
  } else if (path === '/api/links') {
    // A blocker or a parent from the Dependencies section's Edit, which answers with the issue's relations after.
    const done = await editLinks(desk, Number(sent.number), sent)
    if ('error' in done) {
      reply(res, done.status, { error: done.error })
      return
    }
    reply(res, 200, done)
    void loop.refresh(desk)
  } else if (path === '/api/comment-edit') {
    // A comment's new text from its Edit, which the store takes only on a comment you wrote and didn't send.
    const done = await editComment(desk, sent)
    if ('error' in done) {
      reply(res, done.status, { error: done.error })
      return
    }
    reply(res, 200, done)
    void loop.refresh(desk)
  } else if (path === '/api/issue-create') {
    // The New Issue form's issue, which the page selects once the board it reads after shows it.
    const done = await createIssue(desk, sent)
    if ('error' in done) {
      reply(res, done.status, { error: done.error })
      return
    }
    reply(res, 201, done)
    void loop.refresh(desk)
  } else if (path === '/api/issue-delete') {
    // A delete the page's dialog confirmed, which the store refuses for an issue with work behind it.
    const done = await deleteIssue(desk, sent)
    if ('error' in done) {
      reply(res, done.status, { error: done.error })
      return
    }
    reply(res, 200, done)
    void loop.refresh(desk)
  } else if (path === '/api/review' && REVIEW_ACTIONS.includes(sent.action as ReviewAction)) {
    const text = typeof sent.text === 'string' ? sent.text : ''
    const done = text.length > MAX_COMMENT ? { status: 400, data: { error: 'that comment is too long' } }
      : await reviewAction(loop, desk, Number(sent.number), sent.action as ReviewAction, text)
    reply(res, done.status, done.data)
  } else if ((path === '/api/comment' || path === '/api/markdown') && typeof sent.text === 'string'
    && sent.text.trim() !== '' && sent.text.length <= MAX_COMMENT) {
    if (path === '/api/markdown') {
      reply(res, 200, { html: markdownOf(desk, sent.text) })
      return
    }
    // `toAgent` sends the comment to the agent, as an open issue's box offers, and the store puts @agent in front of
    // a text without the mention.
    const number = Number(sent.number)
    const posted = Number.isInteger(number) && number > 0
      ? await postComment(desk, number, sent.text, sent.toAgent === true) : null
    if (posted !== null && 'error' in posted) {
      reply(res, posted.status, { error: posted.error })
    } else {
      reply(res, posted ? 201 : 502, posted ? { comment: posted } : { error: 'the store refused the comment' })
    }
  } else {
    reply(res, 404, { error: 'not found' })
  }
}
