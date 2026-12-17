// The header's hold controls: which new runs the dispatcher starts, through lib/hold.py, and the weekly usage limit.
import { execFile } from 'node:child_process'
import { readFileSync, statSync } from 'node:fs'
import { dirname, join } from 'node:path'

import { logFailed } from './log.ts'
import { childEnv, DESK_HOME, desks, host, STATE } from './state.ts'
import type { Desk, Loop } from './state.ts'

// lib/hold.py, which holds new runs, and the state it keeps.
const HOLD = join(DESK_HOME, 'lib', 'hold.py')
const HOLD_STATE = join(dirname(STATE), 'hold.json')
// lib/usage.py, which sets the weekly usage limit that hold.json keeps as `usageLimit`, and the plan's usage it last
// read, which the dispatcher, the chore timer, and the command keep fresh while the limit is on.
const USAGE = join(DESK_HOME, 'lib', 'usage.py')
const USAGE_STATE = join(dirname(STATE), 'usage.json')
// How long a reading holds runs when no newer one comes, as usage.py's STALE_SECONDS.
const STALE_S = 3600

// The modes, each of which one project can also take on its own, which lib/hold.py keeps by repository.
export const PROJECT_MODES = new Set(['running', 'manual', 'held'])

/**
 * Which new runs the dispatcher starts: running, which is Auto; manual, where only the issues picked from the desk
 * start; or held, where new runs wait. Held carries the mode Resume goes back to, and `beforeProjects` the modes
 * projects had of their own before Hold on All. `projects` holds the modes projects have of their own, by repository;
 * the rest take `state`.
 */
export type Hold = { state: string; since: string | null; before: string; projects: Record<string, string>
  beforeProjects: Record<string, string> }

/** The entries of `modes`, a project's mode by repository from hold.json, whose mode a project can take. */
function ownModes(modes: Record<string, string> | undefined): Record<string, string> {
  return Object.fromEntries(Object.entries(modes ?? {}).filter(([, mode]) => PROJECT_MODES.has(mode)))
}

export function readHold(): Hold {
  try {
    const { state, since, before, projects, before_projects: beforeProjects } = JSON.parse(readFileSync(HOLD_STATE,
      'utf8')) as { state?: string; since?: string; before?: string; projects?: Record<string, string>
      before_projects?: Record<string, string> }
    const own = ownModes(projects)
    if (state === 'manual' || state === 'held') {
      return { state, since: since ?? null, before: before === 'manual' ? 'manual' : 'running', projects: own,
        beforeProjects: state === 'held' ? ownModes(beforeProjects) : {} }
    }
    return { state: 'running', since: null, before: 'running', projects: own, beforeProjects: {} }
  } catch {
    // No hold file means every new run starts.
  }
  return { state: 'running', since: null, before: 'running', projects: {}, beforeProjects: {} }
}

/**
 * When lib/hold.py last saved its state, or 0 before it saved any. It changes with every mode set from the page, the
 * command line, or a run, the way the dispatcher's hold_stamp watches it.
 */
export function holdStamp(): number {
  try {
    return statSync(HOLD_STATE).mtimeMs
  } catch {
    return 0
  }
}

// How long lib/hold.py may take to change the mode.
const HOLD_MS = 60_000

/**
 * Runs lib/hold.py with a command, past host.run's 30 seconds, and says whether it succeeded. A failure logs an entry
 * to the journal.
 */
function runHold(...args: string[]): Promise<boolean> {
  return new Promise(resolve => {
    const argv = ['python3', '-B', HOLD, ...args]
    const started = Date.now()
    execFile(argv[0] ?? '', argv.slice(1), { env: childEnv(), timeout: HOLD_MS }, (error, _stdout, stderr) => {
      if (error) {
        logFailed(argv, undefined, started, error, stderr)
      }
      resolve(!error)
    })
  })
}

/**
 * The toast Resume sends once the projects have their modes back: the mode they all came back in, when they share
 * Auto or Manual, or that each has its mode from before Hold. `repos` names the desk's projects.
 */
export function resumedText(hold: Hold, repos: string[]): string {
  const modes = new Set(repos.length ? repos.map(repo => hold.projects[repo] ?? hold.state) : [hold.state])
  const [mode] = modes.size === 1 ? [...modes] : []
  return mode === 'running' ? 'Auto mode is on.' : mode === 'manual' ? 'Manual: runs start when you press Start.'
    : 'Back to the modes before Hold.'
}

/**
 * Moves to Auto or Manual, holds new runs, or resumes the mode Hold left, each project's own. With a project, Auto,
 * Manual, or Hold changes that project alone.
 */
export async function changeHold(loop: Loop, asked: string, desk?: Desk): Promise<void> {
  const resume = asked === 'resume'
  const done = await runHold(...(resume ? ['resume'] : desk ? ['set', asked, desk.repo] : ['set', asked]))
  if (!done) {
    loop.toast('Couldn\'t change the mode.', 'error')
  } else if (resume) {
    loop.toast(resumedText(readHold(), [...desks.values()].map(one => one.repo)), 'success')
  } else if (asked === 'running' || asked === 'manual') {
    loop.toast(asked === 'manual'
      ? `${desk ? `${desk.title} in ` : ''}Manual: runs start when you press Start.`
      : `Auto mode is on${desk ? ` for ${desk.title}` : ''}.`, 'success')
  }
  loop.publish()
  if (resume || asked === 'running' || asked === 'manual') {
    void loop.refreshAll()
  }
}

// A project's agent slots when its `.agent-desk.json` sets none, as lib/run_units.py's DEFAULT_SLOTS.
export const DEFAULT_AGENT_SLOTS = 3

/** A whole count of 0 or more, as run_units.slots_of takes one, or null for anything else. */
function countOf(value: unknown): number | null {
  return Number.isInteger(value) && Number(value) >= 0 ? Number(value) : null
}

/** The count a project's `.agent-desk.json` sets for slots of `kind`, or null when it sets none. */
function configured(config: { slots?: unknown }, kind: string): number | null {
  return typeof config.slots === 'object' && config.slots !== null
    ? countOf((config.slots as Record<string, unknown>)[kind]) : null
}

/** The agent slots a project's `.agent-desk.json` sets, or DEFAULT_AGENT_SLOTS, as run_units.slots_of reads them. */
export function configAgentSlots(config: { slots?: unknown }): number {
  return configured(config, 'agent') ?? DEFAULT_AGENT_SLOTS
}

/**
 * The gpu slots a project's `.agent-desk.json` sets, which cap its agent runs on issues labelled `gpu`, or null when
 * it sets none and they cap nothing beyond the agent slots.
 */
export function configGpuSlots(config: { slots?: unknown }): number | null {
  return configured(config, 'gpu')
}

/** The count of `kind` that `agent-desk slots` or the page set for `repo` in hold.json, or null for none. */
function overrideOf(repo: string, kind: string): number | null {
  try {
    return countOf(JSON.parse(readFileSync(HOLD_STATE, 'utf8'))?.slots?.[repo]?.[kind])
  } catch {
    // No hold file means no override.
    return null
  }
}

/**
 * A project's slots of one kind for the Runners sidebar's stepper: the count the dispatcher uses, the count its config
 * sets, and whether an override from `agent-desk slots` or the page sets the first. A gpu count is null while neither
 * sets one.
 */
type KindSlots<Count> = { count: Count; config: Count; override: boolean }
type AgentSlots = KindSlots<number>
type GpuSlots = KindSlots<number | null>

/** The project's agent slots, with the override hold.json keeps for `repo` over `config`, its config's count. */
export function agentSlotsOf(repo: string, config: number): AgentSlots {
  const agent = overrideOf(repo, 'agent')
  return { count: agent ?? config, config, override: agent !== null }
}

/** The project's gpu slots, with the override hold.json keeps for `repo` over `config`, its config's count or null. */
export function gpuSlotsOf(repo: string, config: number | null): GpuSlots {
  const gpu = overrideOf(repo, 'gpu')
  return { count: gpu ?? config, config, override: gpu !== null }
}

/**
 * How a project's agent, chore, and fix runs share worktrees, as lib/run_units.py's WORKTREE_MODES: side by side in
 * a pool of them, or one at a time in one checkout.
 */
export type WorktreeMode = 'worktrees' | 'branch'

export function isWorktreeMode(value: unknown): value is WorktreeMode {
  return value === 'worktrees' || value === 'branch'
}

/** The worktree mode a project's `.agent-desk.json` sets in `worktree.mode`, or `worktrees` when it sets none. */
export function configWorktreeMode(config: { worktree?: unknown }): WorktreeMode {
  const mode = typeof config.worktree === 'object' && config.worktree !== null
    ? (config.worktree as Record<string, unknown>).mode : undefined
  return isWorktreeMode(mode) ? mode : 'worktrees'
}

/**
 * The project's worktree mode for the Runners sidebar's switch: the mode the dispatcher uses, its config's, and
 * whether the override `agent-desk slots <repo> worktree=<mode>` keeps in hold.json sets the first, as
 * lib/run_units.py's worktree_mode reads them.
 */
export function worktreeModeOf(repo: string, config: WorktreeMode): KindSlots<WorktreeMode> {
  let saved: unknown
  try {
    saved = JSON.parse(readFileSync(HOLD_STATE, 'utf8'))?.slots?.[repo]?.worktree
  } catch {
    // No hold file means no override.
  }
  const override = isWorktreeMode(saved) ? saved : null
  return { count: override ?? config, config, override: override !== null }
}

/**
 * Sets a project's slots of `kind`, agent or gpu, to `value` through lib/hold.py, as `agent-desk slots <repo>
 * <kind>=<n>` does, or its worktree mode with `worktree`, or with null drops the override so the project follows its
 * config again, and publishes the page's new state. A value equal to the config's drops the override too. Says whether
 * the command took it. The server rereads every board once it sees hold.json change, which brings the sidebar's rows
 * to the new count.
 */
export async function changeSlots(loop: Loop, desk: Desk, kind: 'agent' | 'gpu' | 'worktree',
  value: number | WorktreeMode | null): Promise<boolean> {
  const done = await runHold('slots', desk.repo, ...(value === null ? ['--reset', kind] : [`${kind}=${value}`]))
  loop.publish()
  return done
}

export type IssueRunner = 'claude' | 'codex' | 'local'
type IssueRunnerChoice = IssueRunner | 'default'

export function isIssueRunner(value: unknown): value is IssueRunner {
  return value === 'claude' || value === 'codex' || value === 'local'
}

/** The choices hold.json keeps by repository under `field`, issueRunners or issueModels, from one read of it. */
function readChoices(field: 'issueRunners' | 'issueModels'): Record<string, unknown> {
  try {
    const saved: unknown = JSON.parse(readFileSync(HOLD_STATE, 'utf8'))?.[field]
    return saved !== null && typeof saved === 'object' && !Array.isArray(saved) ? saved as Record<string, unknown> : {}
  } catch {
    return {}
  }
}

/** The saved choices from a single read of the hold state. */
export function readIssueRunners(): Record<string, unknown> {
  return readChoices('issueRunners')
}

/** The project's configured runner and the override that applies to new issue runs. */
export function issueRunnerOf(repo: string, config: IssueRunner | null, saved = readIssueRunners()) {
  const choice = saved[repo]
  const override = isIssueRunner(choice) ? choice : null
  return { config, override, effective: override ?? config }
}

export async function changeIssueRunner(loop: Loop, [first, ...rest]: Desk[], runner: IssueRunnerChoice): Promise<boolean> {
  const done = await runHold('issue-runner', first.repo, runner, ...rest.map(desk => desk.repo))
  if (done) {
    loop.publish()
  }
  return done
}

// The Claude Code aliases a project's model override takes, as lib/hold.py's ISSUE_MODELS.
const ISSUE_MODELS = ['fable', 'opus', 'sonnet', 'haiku'] as const
type IssueModel = typeof ISSUE_MODELS[number]

export function isIssueModel(value: unknown): value is IssueModel {
  return (ISSUE_MODELS as readonly unknown[]).includes(value)
}

/** The Claude model overrides hold.json keeps by repository, from one read of it. */
export function readIssueModels(): Record<string, unknown> {
  return readChoices('issueModels')
}

/** The Claude model a project's runs take over each run kind's model from `models`, or null when it sets none. */
export function issueModelOf(repo: string, saved = readIssueModels()): { override: IssueModel | null } {
  const choice = saved[repo]
  return { override: isIssueModel(choice) ? choice : null }
}

/**
 * Sets the Claude model override of every project in `desks` through lib/hold.py, or with `default` drops it, and
 * publishes the page's new state. Says whether the command took it. The server rereads every board, and with it the
 * model table, once it sees hold.json change.
 */
export async function changeIssueModel(loop: Loop, [first, ...rest]: Desk[], model: IssueModel | 'default'):
  Promise<boolean> {
  const done = await runHold('issue-model', first.repo, model, ...rest.map(desk => desk.repo))
  if (done) {
    loop.publish()
  }
  return done
}

/**
 * The weekly usage limit and the plan's last reading, for the header: whether the limit is on, its percentage, or null
 * before one was set, and the reading's percentage, when it was read, and when its window resets, each null without a
 * reading. `problem` says why the reading doesn't count, as lib/usage.py's check does, or is null while it counts: an
 * error, no reading, or a reading over an hour old or from a window that has reset. The page reads no usage itself.
 */
type Quota = { percent: number; resetsAt: string | null }
type Usage = { on: boolean; limit: number | null; percent: number | null; readAt: number | null
  resetsAt: string | null; problem: string | null; fiveHour: Quota | null }

function quotaReading(data: Record<string, unknown>, now: number) {
  const percent = typeof data.percent === 'number' && Number.isFinite(data.percent) && data.percent >= 0
    ? data.percent : null
  const readAt = typeof data.read_at === 'number' ? data.read_at : null
  const resetsAt = typeof data.resets_at === 'string' ? data.resets_at : null
  const resets = resetsAt === null ? NaN : Date.parse(resetsAt) / 1000
  const fresh = percent !== null && readAt !== null && now - readAt >= 0 && now - readAt < STALE_S
    && (Number.isNaN(resets) || now < resets)
  return { percent, readAt, resetsAt, fresh }
}

/** The weekly usage limit lib/usage.py keeps and the reading it last took, at `now` in seconds since the epoch. */
export function readUsage(now = Date.now() / 1000): Usage {
  const json = (path: string): Record<string, unknown> => {
    try {
      const data: unknown = JSON.parse(readFileSync(path, 'utf8'))
      return data !== null && typeof data === 'object' && !Array.isArray(data) ? data as Record<string, unknown> : {}
    } catch {
      return {}
    }
  }
  const limit = json(HOLD_STATE).usageLimit as { on?: unknown; percent?: unknown } | undefined
  const set = typeof limit?.on === 'boolean' && Number.isInteger(limit.percent) && Number(limit.percent) >= 0
    && Number(limit.percent) <= 100
  const data = json(USAGE_STATE)
  const { percent, readAt, resetsAt, fresh } = quotaReading(data, now)
  const problem = fresh ? null : typeof data.error === 'string' && data.error ? data.error
    : readAt === null ? 'no reading yet' : 'the last reading is out of date'
  const short = data.five_hour as Record<string, unknown> | null
  const fiveHour = quotaReading(short ?? {}, now)
  return { on: set && limit.on === true, limit: set ? Number(limit.percent) : null, percent, readAt, resetsAt, problem,
    fiveHour: fiveHour.fresh && fiveHour.percent !== null
      ? { percent: fiveHour.percent, resetsAt: fiveHour.resetsAt } : null }
}

let claudeTried = -Infinity
let refreshingClaude = false

/** Refreshes the Claude reading for the header, including when the weekly limit is off. */
export function refreshClaudeUsage(now = Date.now()): Promise<void> | null {
  if (refreshingClaude || now - claudeTried < 60_000) {
    return null
  }
  claudeTried = now
  refreshingClaude = true
  // usage.reading shares the dispatcher's cache, lock and fetch interval.
  return host.run(['python3', '-B', '-c', 'import usage; usage.reading()'], dirname(USAGE))
    .then(() => {}).finally(() => { refreshingClaude = false })
}

/**
 * Turns the weekly usage limit on at `percent`, or off, through lib/usage.py as `agent-desk usage-limit` does, and
 * publishes the header's new state. Turning it on reads the plan's usage when the last reading is due. Says whether
 * the command took it.
 */
export async function changeUsageLimit(loop: Loop, on: boolean, percent?: number): Promise<boolean> {
  const done = await host.run(['python3', '-B', USAGE, on ? String(percent) : 'off'])
  loop.publish()
  return done !== null
}
