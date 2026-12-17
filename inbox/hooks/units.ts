// The runs the dispatcher holds on this machine, as the board draws them: in Runners while a unit works one, in Needs
// You once it failed, and in Queued while it waits for a slot, with how long a run has left before its time limit.
// board.ts reads the runs from the store with everything else and passes in what it read. Like board.ts, it imports
// no Claude Code module and no Node module, so the pane and the web server share it.
import type { Row, RowAction } from '../types'

// Each kind of run's built-in time limit in minutes, as LIMIT_MINUTES in lib/run_units.py sets it; an issue labelled
// benchmark gets the longer limit, and a discussion of an idea DISCUSS_MINUTES. They count for a run whose listing
// carries no `limit`, as one started before the store recorded it. A working run's row says how long it has left once
// it is within WARN_MINUTES of its end.
const RUN_MINUTES: Record<string, number> = { agent: 180, fix: 90, chores: 120, discussion: 30 }
const BENCHMARK_MINUTES = 300
const WARN_MINUTES = 30
// The statuses of a run that ended short, as the store writes them.
const ENDED_SHORT = new Set(['failed', 'timed-out', 'lost'])

/**
 * A run the dispatcher holds on this machine, as lib/dispatch.py lists it: an agent run's target is an issue's number,
 * `pr-<n>`, or `idea-<n>` for a discussion of an idea, a fix's a PR's number, and a chore's its skill.
 */
export type DeskRun = { id: number; kind: string; target: string; status: string; unit: string | null
  started_at: string | null; ended_at?: string | null; benchmark?: boolean
  /** While it works, the time limit in minutes the dispatcher gave its unit, with its project's `limitMinutes`. */
  limit?: number
  /** Whether it is a fresh start of an issue, which Manual holds until Start picks the issue. */
  labelled?: boolean
  /** While it waits, the gate that holds it, such as `memory` or `slot`, and why, which reads after "waits for". */
  gate?: string; reason?: string
  /** The minutes its `agent-desk gpu` calls held a GPU slot and queued for one, once one ended. */
  gpu_held?: number; gpu_queued?: number
  /**
   * Set on an agent's failed run on an issue whose open review moved on since, by a later run or a move of its branch.
   * The review's row leaves such a run out, while a stopped issue's Continue still asks for it again.
   */
  answered?: boolean
  /** Once it started, the Claude account it bills, `subscription` or `api`, as lib/account.py describes. */
  account?: string
  /**
   * While it works and lib/run_stall.py's rule flags it, the tool call it stalls in: when the call started, its tool,
   * and the first line of its input.
   */
  stalled?: Stall }

/** A stalled run's waiting tool call, as `agent-desk board --json` gives it. */
type Stall = { since: string; tool: string; summary?: string }

/** A branch check running now, as `agent-desk board --json` lists it, with its review's number or null. */
export type RunningCheck = { branch: string; review: number | null; head: string; startedAt: string | null }

/** A queued branch check the dispatcher holds, as `agent-desk board --json` lists it, with the gate and why. */
type WaitingCheck = { branch: string; review: number | null; head: string; gate: string; reason: string }

// The gates whose reason a Queued card shows, the main checkout's sync among them: the others, the desk's mode,
// blockers, serial slots, and target locks, show in the card's own note or the issue's state already. A request held
// for its on-hold issue shows as a request of its own, since the issue's card is in Blocked.
const QUEUED_GATES = new Set(['memory', 'usage', 'slot', 'hold', 'sync'])
// The end of the note lib/merge_rules.py gives a queued review that waits on an auto-fix run, and on a branch check.
const FIX_WAIT = /auto-fix (resolving|adapting it to main)$/
const CHECK_WAIT = /checks starting$/
// The branches lib/merges.py tests a batch of reviews on, as its BATCH_PREFIX names them.
const BATCH_PREFIX = 'merge-queue/'

/** How many of a project's slots of one kind work now, out of how many it has. */
type SlotCount = { kind: string; busy: number; total: number }

// The kinds of slot the dispatcher caps each project's runs by, in the order the web page's Runners sidebar names
// them. A `benchmark` slot caps the agent runs on benchmark issues, so the sidebar names it only while one works.
const SLOT_KINDS = ['agent', 'chore', 'fix', 'check']

/** An open issue or a PR, as a unit's row shows it. */
type Item = { title: string; url: string }

/** What the board read that the units' rows show. */
export type UnitContext = {
  /** The open issues, by number. */
  issues: Map<number, Item>
  /** The open PRs and the recently merged ones, by number. */
  prs: Map<number, Item>
  /** The open PRs' numbers. */
  openPrs: Set<number>
  /** The issue each agent PR's agent/issue-<n> branch names, by PR. */
  issueOfPr: Map<number, number>
  /** The open issues labelled with a serial group. */
  serial: Set<number>
  /** How a row names a number: by its PR's issue, as a PR, or as an issue. */
  refOf(number: number | undefined): Pick<Row, 'number' | 'issue' | 'pr'>
  /** How a row names an issue an agent works: by its open review with the review's link, or as the issue. */
  workRef(issue: number | undefined): Pick<Row, 'number' | 'issue' | 'pr' | 'url'>
  /** How long a run has left before its time limit, `limit` minutes or else its workflow's, once that is near. */
  timeLeft(workflow: string, started: string | undefined, issue: number | undefined, benchmark?: boolean,
    limit?: number): string | undefined
  /** How long ago a time was, compactly. */
  ago(stamp: string): string
  /** What a stalled run's row says of its stall, as stallNote words it. */
  stalled(stall: unknown): string | undefined
  /** What Stop Command asks before it stops a stalled run's command, as stopAsk words it. */
  stopAsk(stall: unknown): string | undefined
}

/**
 * How long a run of `workflow` that started at `started` has left at `now` before its time limit ends it, once that
 * is WARN_MINUTES or less. The limit is `minutes`, the one its unit runs under, or else its workflow's built-in one.
 */
export function timeLeft(now: number, workflow: string, started: string | undefined, benchmark = false,
  minutes?: number): string | undefined {
  const limit = typeof minutes === 'number' && minutes > 0 ? minutes
    : workflow === 'agent' && benchmark ? BENCHMARK_MINUTES : RUN_MINUTES[workflow]
  if (limit === undefined || !started) {
    return undefined
  }
  const left = Math.max(0, Math.ceil(limit - (now - Date.parse(started)) / 60_000))
  return left <= WARN_MINUTES ? `${left} min left` : undefined
}

/** A stall's minutes at `now` and what it waits in, its tool and the first line of its input; undefined for none. */
function stallOf(now: number, stall: unknown): { minutes: number; what: string } | undefined {
  const one = stall as Partial<Stall> | null | undefined
  if (typeof one?.since !== 'string' || typeof one.tool !== 'string' || Number.isNaN(Date.parse(one.since))) {
    return undefined
  }
  return { minutes: Math.max(0, Math.floor((now - Date.parse(one.since)) / 60_000)),
    what: `${one.tool}${one.summary ? `: ${one.summary}` : ''}` }
}

/**
 * What a stalled run's row says at `now`: how long its tool call has waited, its tool, and the first line of its input,
 * such as `stalled 12 min in Bash: cargo test …`; undefined for a run that doesn't stall.
 */
export function stallNote(now: number, stall: unknown): string | undefined {
  const one = stallOf(now, stall)
  return one && `stalled ${one.minutes} min in ${one.what}`
}

/**
 * What Stop Command asks at `now` before it stops a stalled run's command, with its tool, the first line of its input,
 * and how long it has run, such as `Stop Bash: cargo test … after 14 min? The agent sees it fail and keeps going.`;
 * undefined for a run that doesn't stall.
 */
export function stopAsk(now: number, stall: unknown): string | undefined {
  const one = stallOf(now, stall)
  return one && `Stop ${one.what} after ${one.minutes} min? The agent sees it fail and keeps going.`
}

/** Minutes as a GPU total reads them: whole minutes, or `<1 min` for a part of one. */
function gpuMinutes(minutes: number): string {
  if (minutes > 0 && minutes < 0.5) {
    return '<1 min'
  }
  const whole = Math.round(minutes)
  return `${whole} ${whole === 1 ? 'min' : 'mins'}`
}

/**
 * How long a run's GPU calls, or the runs behind a review, held a GPU slot and queued for one, such as `Held GPU for
 * 12 mins, waited 9 mins for it`, leaving out a queue they never waited in; undefined when they never used the GPU.
 */
export function gpuUse(held: unknown, queued: unknown): string | undefined {
  if (typeof held !== 'number') {
    return undefined
  }
  const waited = typeof queued === 'number' && queued > 0 ? `, waited ${gpuMinutes(queued)} for it` : ''
  return `Held GPU for ${gpuMinutes(held)}${waited}`
}

/** The runs in the store's board that read as runs, each with its id, kind, and target; none from anything else. */
export function deskRuns(listed: unknown): DeskRun[] {
  return Array.isArray(listed) ? listed.filter(one => typeof one?.id === 'number' && typeof one?.kind === 'string'
    && typeof one?.target === 'string') as DeskRun[] : []
}

/** The waiting checks in the store's board that read as checks with a reason; none from anything else. */
export function waitingChecks(listed: unknown): WaitingCheck[] {
  return Array.isArray(listed) ? listed.filter(one => typeof one?.branch === 'string' && typeof one?.gate === 'string'
    && typeof one?.reason === 'string') as WaitingCheck[] : []
}

/**
 * A merging review's note with why the dispatcher holds the run its queue waits on: the review's auto-fix run, a `fix`
 * of its PR that waits, in place of `auto-fix resolving` or `auto-fix adapting it to main`, or the branch check of its
 * head, or of its batch on a merge-queue/ branch, in place of `checks starting`. Any other note stays as it is.
 */
export function mergeWait(note: string, pr: number, branch: string | undefined, units: DeskRun[],
  checks: WaitingCheck[]): string {
  if (FIX_WAIT.test(note)) {
    const fix = units.find(one => one.kind === 'fix' && one.status === 'requested' && one.target === String(pr)
      && one.reason)
    return fix ? note.replace(FIX_WAIT, `auto-fix waiting for ${fix.reason}`) : note
  }
  if (CHECK_WAIT.test(note)) {
    const batch = note.startsWith('batch with ')
    const check = checks.find(one => (batch ? one.branch.startsWith(BATCH_PREFIX)
      : one.review === pr || one.branch === branch))
    return check ? note.replace(CHECK_WAIT, `check waiting for ${check.reason}`) : note
  }
  return note
}

/**
 * A Queued row with why the dispatcher holds its request, after any note it has, when the gate is spare memory, the
 * weekly usage limit, a free slot, its issue on hold, or the main checkout's sync: the request the row names, or else
 * the newest that waits on its issue.
 */
export function queuedWait(row: Row, units: DeskRun[], issueOfPr: Map<number, number>): Row {
  const issue = row.pr ? row.issue : row.number
  const id = row.request ?? (issue === undefined ? undefined : waitingRequest(units, issue, issueOfPr))
  const request = units.find(one => one.id === id && one.status === 'requested')
  if (!request?.reason || !QUEUED_GATES.has(request.gate ?? '')) {
    return row
  }
  const note = [row.note, `waiting for ${request.reason}`].filter(Boolean).join('; ')
  return { ...row, text: `${row.title ?? row.text}  (${note})`, note }
}

/** The running checks in the store's board that read as checks, each with its branch and head; none from anything else. */
export function runningChecks(listed: unknown): RunningCheck[] {
  return Array.isArray(listed) ? listed.filter(one => typeof one?.branch === 'string'
    && typeof one?.head === 'string') as RunningCheck[] : []
}

/**
 * Each kind of a project's slots with how many work now, as lib/dispatch.py counts them: its running units of the kind,
 * or for `check` its running branch checks, out of `slots`, the project's slots as lib/run_units.py's slots_of reads
 * them. A kind with no slots is left out, and `benchmark` shows only while a benchmark run works. Slots that aren't an
 * object give none.
 */
export function slotCounts(slots: unknown, units: DeskRun[], checks: RunningCheck[]): SlotCount[] {
  if (typeof slots !== 'object' || slots === null) {
    return []
  }
  const totals = slots as Record<string, unknown>
  const working = units.filter(one => one.status === 'running')
  const busyOf = (kind: string) => (kind === 'check' ? checks.length
    : kind === 'benchmark' ? working.filter(one => one.kind === 'agent' && one.benchmark).length
      : working.filter(one => one.kind === kind).length)
  const counts = SLOT_KINDS.map(kind => ({ kind, busy: busyOf(kind), total: totals[kind] }))
  const benchmark = { kind: 'benchmark', busy: busyOf('benchmark'), total: totals.benchmark }
  return [...counts, ...(benchmark.busy > 0 ? [benchmark] : [])]
    .filter((one): one is SlotCount => typeof one.total === 'number' && one.total > 0)
}

/** The issue's or PR's number a run's target names; NaN for a chore's skill. */
function numberOfUnit(one: DeskRun): number {
  return Number(one.target.replace(/^(pr|idea)-/, ''))
}

/** Whether a run is an agent's discussion of an idea, which changes no code and leaves its issue's state alone. */
function discusses(one: DeskRun): boolean {
  return one.kind === 'agent' && one.target.startsWith('idea-')
}

/** The workflow a run's time limit and its failure's note name: a discussion's own, or its kind's. */
function workflowOf(one: DeskRun): string {
  return one.kind === 'chore' ? 'chores' : discusses(one) ? 'discussion' : one.kind
}

/** Whether a run is an agent's on an issue, and not on a PR. */
function worksIssue(one: DeskRun): boolean {
  return one.kind === 'agent' && !one.target.startsWith('pr-')
}

/**
 * A run's issue: an agent run names its issue, or a PR whose agent/issue-<n> branch names the issue, and a fix names
 * its PR the same way.
 */
function issueOfUnit(one: DeskRun, issueOfPr: Map<number, number>): number {
  return worksIssue(one) ? numberOfUnit(one) : issueOfPr.get(numberOfUnit(one)) ?? numberOfUnit(one)
}

/** The issues the dispatcher's agent and fix runs in `status` work on, by issueOfUnit; a discussion works none. */
export function branchIssues(units: DeskRun[], status: string, issueOfPr: Map<number, number>): number[] {
  return units.filter(one => (one.kind === 'agent' || one.kind === 'fix') && !discusses(one) && one.status === status)
    .map(one => issueOfUnit(one, issueOfPr))
}

function known(number: number): number | undefined {
  return Number.isNaN(number) ? undefined : number
}

/**
 * A unit at work shows in Runners under its kind, as a runner's job does under the runner's name. An agent's row takes
 * its issue's title and number, with the issue's open review when it has one, a fix's or a PR-only agent's its PR's,
 * and a chore's its skill, and its note says how long its GPU calls held and queued for the GPU once one ended. A run
 * that stalls leads its note with the stall, and its row carries `stalled`. An agent's row on an issue has Pause, which
 * stops the run and holds the issue, and while it stalls Stop Command, which ends the command it waits on and leaves
 * the run going, after asking with `stopAsk`.
 */
export function unitRows(units: DeskRun[], seen: UnitContext): Row[] {
  return units.filter(one => one.status === 'running').map(one => {
    const chore = one.kind === 'chore'
    const number = chore ? undefined : known(numberOfUnit(one))
    const issue = chore ? undefined : known(issueOfUnit(one, seen.issueOfPr))
    const shown = worksIssue(one) ? seen.issues.get(number ?? Number.NaN) : seen.prs.get(number ?? Number.NaN)
    const title = chore ? `chore: ${one.target}` : shown?.title ?? `#${number}`
    const started = one.started_at ?? undefined
    const gpu = gpuUse(one.gpu_held, one.gpu_queued)
    const stalled = seen.stalled(one.stalled)
    const ask = stalled && pausable(one) ? seen.stopAsk(one.stalled) : undefined
    // A discussion holds no serial slot.
    const note = [stalled, one.kind === 'fix' ? 'fix' : discusses(one) ? 'discussion' : '',
      issue !== undefined && !discusses(one) && seen.serial.has(issue) ? 'serial' : '',
      seen.timeLeft(workflowOf(one), started, issue, one.benchmark, one.limit), gpu].filter(Boolean).join(' · ')
    return { key: `unit-${one.id}`, text: `${one.kind.padEnd(9)} ${title}${note ? `  (${note})` : ''}`,
      ...(shown ? { url: shown.url } : {}), ...(worksIssue(one) ? seen.workRef(number) : seen.refOf(number)),
      runner: one.kind,
      state: 'working', title, ...(note ? { note } : {}), ...(stalled ? { stalled: true } : {}),
      ...(ask ? { stopAsk: ask } : {}), ...(started ? { since: started } : {}),
      time: started ? seen.ago(started) : undefined,
      actions: [...(shown ? ['open'] : []), ...(ask ? ['stop-command'] : []), ...(pausable(one) ? ['pause'] : [])] as
        RowAction[] }
  })
}

/** Whether Pause can stop a run: an agent's on an issue, which `dispatch.py pause` stops by the issue's number. */
function pausable(one: DeskRun): boolean {
  return one.kind === 'agent' && /^\d+$/.test(one.target)
}

/**
 * A branch check at work shows in the web page's Runners sidebar under `check`, as a unit does under its kind: by its
 * review's issue and title with its branch as the note, or by its branch alone while it has no review.
 */
export function checkRows(checks: RunningCheck[], seen: UnitContext): Row[] {
  return checks.map(one => {
    const review = one.review ?? undefined
    const shown = review === undefined ? undefined : seen.prs.get(review)
    const title = shown?.title ?? one.branch
    const note = shown ? one.branch : undefined
    const started = one.startedAt ?? undefined
    return { key: `check-${one.branch}@${one.head}`, text: `${'check'.padEnd(9)} ${title}${note ? `  (${note})` : ''}`,
      ...(review === undefined ? {} : seen.refOf(review)), ...(shown ? { url: shown.url } : {}), runner: 'check',
      state: 'working', title, ...(note ? { note } : {}), ...(started ? { since: started } : {}),
      time: started ? seen.ago(started) : undefined, actions: (shown ? ['open'] : []) as RowAction[] }
  })
}

/**
 * Whether Retry on a run carries on its session: lib/work-issue.sh takes up the session of an agent's run on an issue
 * that hit its time limit, while every other run starts fresh.
 */
export function continues(one: DeskRun): boolean {
  return worksIssue(one) && !discusses(one) && one.status === 'timed-out'
}

/** Whether an agent or fix run worked review `pr`, by the review's number or by the issue of its agent branch. */
function worksReview(one: DeskRun, pr: number, issueOfPr: Map<number, number>): boolean {
  return one.kind !== 'chore' && !discusses(one)
    && (worksIssue(one) ? issueOfPr.get(pr) : pr) === numberOfUnit(one)
}

/**
 * The newest agent or fix run on open review `pr` that failed, timed out, or was lost, while no later run and no move
 * of the review's branch answered it; undefined for none.
 */
export function reviewFailure(units: DeskRun[], pr: number, issueOfPr: Map<number, number>): DeskRun | undefined {
  return newestFailure(units.filter(one => !one.answered && worksReview(one, pr, issueOfPr)))
}

/**
 * A review's row with its failed run folded in: its note leads with how the run ended, such as `auto-fix failed` or
 * `agent run timed out`, ahead of the review's own, and it offers the run's Log. An agent's run adds Retry, which acts
 * on the row's `rerun`; a fix run adds none, since Fix covers it.
 */
export function withFailure(row: Row, failure: DeskRun | undefined): Row {
  if (failure === undefined) {
    return row
  }
  const agent = failure.kind === 'agent'
  const note = [`${agent ? 'agent run' : 'auto-fix'} ${endedAs(failure)}`, row.note].filter(Boolean).join(': ')
  const log = logOf(failure)
  const [open, ...rest] = row.actions
  return { ...row, text: `${row.state}  ${row.title}  (${note})`, note, ...(log ? { log } : {}),
    ...(agent ? { rerun: -failure.id, ...(continues(failure) ? { continues: true } : {}) } : {}),
    actions: [open, ...(log ? ['log'] : []), ...rest, ...(agent ? ['retry'] : [])] as RowAction[] }
}

/**
 * A chore, a discussion, or an agent's run on an issue without an open review that failed, timed out, or vanished shows
 * in Needs You until a later run asks for its target, or its issue closes, unless its id is in `covered`, the runs a
 * stopped issue's row carries as its rerun, which shows the run in its place. A run on an open review shows on the
 * review's row, as withFailure folds it in. The row carries the run's id below zero, which tells Retry and Dismiss it
 * from an Actions run's: Retry asks the dispatcher for the run again, and reads Continue on a row that continues. A run
 * whose unit the store names has a Log, the command that prints the unit's log from the journal.
 */
export function unitFailures(units: DeskRun[], seen: UnitContext, covered: Set<number> = new Set()): Row[] {
  const onReview = (one: DeskRun) => [...seen.openPrs].some(pr => worksReview(one, pr, seen.issueOfPr))
  const ended = units.filter(one => ENDED_SHORT.has(one.status) && !covered.has(one.id) && !onReview(one))
  return ended.flatMap(one => {
    const chore = one.kind === 'chore'
    const number = chore ? undefined : known(numberOfUnit(one))
    const shown = worksIssue(one) ? seen.issues.get(number ?? Number.NaN) : undefined
    if (!chore && shown === undefined) {
      return []
    }
    const state = endedAs(one)
    const workflow = workflowOf(one)
    const title = chore ? one.target : shown?.title ?? ''
    const log = logOf(one)
    return [{ key: `failed-unit-${one.id}`, text: `${state}  ${workflow}: ${title}`, ...(chore ? {} : { number }),
      ...(shown ? { url: shown.url } : {}),
      ...(log ? { log } : {}), run: -one.id, ...(continues(one) ? { continues: true } : {}), title, state,
      note: workflow, ...(one.ended_at ? { since: one.ended_at } : {}),
      actions: [...(shown ? ['open'] : []), ...(log ? ['log'] : []), 'retry', 'dismiss'] as RowAction[] }]
  })
}

/**
 * A request that no row in Queued shows gets a row of its own, so nothing the dispatcher holds is out of sight, with
 * Cancel to end it: one on an issue, as Continue makes on an issue without labels while the desk is on Hold, by the
 * issue, a fix or an agent's run on a PR by the PR, and a chore by its skill. `queued` holds the issues Queued's other
 * rows show, by issueOfUnit, as a row that names a PR shows its issue. A request held for its issue on hold has Resume
 * too, since the web page shows the issue's card here in place of its card in Blocked.
 */
export function unitRequests(units: DeskRun[], seen: Pick<UnitContext, 'issues' | 'prs' | 'issueOfPr' | 'refOf'>,
  queued: Set<number | undefined>): Row[] {
  return units.filter(one => one.status === 'requested').flatMap(one => {
    if (one.kind === 'chore') {
      const title = `chore: ${one.target}`
      return [{ key: `request-${one.id}`, text: `${title}  (waiting to start)`, title, note: 'waiting to start',
        request: one.id, actions: ['cancel'] as RowAction[] }]
    }
    const number = numberOfUnit(one)
    const shown = worksIssue(one) ? seen.issues.get(number) : seen.prs.get(number)
    if (shown === undefined || queued.has(issueOfUnit(one, seen.issueOfPr))) {
      return []
    }
    return [{ key: `request-${one.id}`, text: `${shown.title}  (waiting to start)`,
      ...(worksIssue(one) ? { number } : seen.refOf(number)), url: shown.url, title: shown.title,
      note: 'waiting to start', request: one.id,
      actions: (one.gate === 'hold' && worksIssue(one) ? ['open', 'unpause', 'cancel']
        : ['open', 'cancel']) as RowAction[] }]
  })
}

/** The agent and fix requests that wait on `issue`, by issueOfUnit, oldest first. */
export function waitingRequests(units: DeskRun[], issue: number, issueOfPr: Map<number, number>): DeskRun[] {
  return units.filter(one => (one.kind === 'agent' || one.kind === 'fix') && one.status === 'requested'
    && issueOfUnit(one, issueOfPr) === issue).sort((a, b) => a.id - b.id)
}

/**
 * The newest agent or fix request that waits on `issue`, by issueOfUnit, as Cancel ends it; undefined when none
 * waits.
 */
export function waitingRequest(units: DeskRun[], issue: number, issueOfPr: Map<number, number>): number | undefined {
  return waitingRequests(units, issue, issueOfPr).at(-1)?.id
}

/**
 * The newest agent run on `issue` that failed, timed out, or was lost, as Continue asks for again; undefined when there
 * is none, or when `answered` says an agent went on after it ended. A discussion of the issue while it was an idea is
 * no work to restart.
 */
export function lastFailure(units: DeskRun[], issue: number,
  answered: (ended: string) => boolean): DeskRun | undefined {
  return newestFailure(units.filter(one => worksIssue(one) && !discusses(one) && numberOfUnit(one) === issue
    && !(one.ended_at && answered(one.ended_at))))
}

/** The run among `units` that failed, timed out, or was lost last; undefined for none. */
function newestFailure(units: DeskRun[]): DeskRun | undefined {
  return units.filter(one => ENDED_SHORT.has(one.status))
    .sort((a, b) => (b.ended_at ?? '').localeCompare(a.ended_at ?? '') || b.id - a.id)[0]
}

/** How a run that ended short reads on its row: `timed out` at its time limit, or else `failed`. */
export function endedAs(one: DeskRun): string {
  return one.status === 'timed-out' ? 'timed out' : 'failed'
}

/** The command that prints a run's log from the journal, which Log copies; undefined when the store names no unit. */
export function logOf(one: DeskRun): string | undefined {
  return one.unit ? `journalctl --user -u ${one.unit}` : undefined
}
