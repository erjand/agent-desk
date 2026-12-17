// The agent-desk web page: the inbox for every project in agent-desk's projects file, served to a browser on this
// machine. `agent-desk web on` runs it as a systemd user service; by hand:
//   node web/server.ts      from the agent-desk checkout, serves http://127.0.0.1:7480, or AGENT_DESK_WEB_PORT
//   node web/server.ts <owner/repo>...   serves only the projects named, such as a demo project for screenshots
// It reads the same board as the Claude Code pane, from ../inbox/hooks/board.ts, and while a page is open it follows the
// store's events: each change reads the boards of the projects it touched again and pushes them to every page.
import { readFile, stat } from 'node:fs/promises'
import { createServer } from 'node:http'
import type { IncomingMessage, ServerResponse } from 'node:http'
import { homedir } from 'node:os'
import { dirname, join } from 'node:path'

import type { Board, SystemLoad } from '../inbox/types'
import { fetchBoard } from '../inbox/hooks/board.ts'
import { gaugesOf, loadOf } from '../inbox/hooks/load.ts'
import type { CpuTimes } from '../inbox/hooks/load.ts'
import { announce } from '../inbox/hooks/moves.ts'
import { readAccount, refreshAccount } from './account.ts'
import { agentLogOf, choreLogOf } from './agent-log.ts'
import { cardsOf } from './cards.ts'
import { chatSnapshot, loadChat, onChat } from './chat.ts'
import { choreTextOf } from './chore-text.ts'
import { codeDigest, codeNotice } from './code.ts'
import { readCodexUsage, refreshCodexUsage } from './codex-usage.ts'
import { commentSourceOf } from './comment-edit.ts'
import { choreInfoOf, pendingOf, readRepeats, SCHEDULE_BRANCH, withStarting } from './chores.ts'
import { mergedRows } from './history.ts'
import type { HistoryRow } from './history.ts'
import { agentSlotsOf, configAgentSlots, configGpuSlots, configWorktreeMode, DEFAULT_AGENT_SLOTS, gpuSlotsOf, holdStamp,
  isIssueRunner, issueModelOf, issueRunnerOf, readHold, readIssueModels, readIssueRunners, readUsage,
  refreshClaudeUsage, worktreeModeOf } from './hold.ts'
import { issueTemplate } from './issue-create.ts'
import { deletable } from './issue-delete.ts'
import { sourceOf } from './item-edit.ts'
import { logFallback, logRequest, messageOf, readCleanly, tracking } from './log.ts'
import type { Named } from './log.ts'
import { desks, HERE, host, loadStored, userName } from './state.ts'
import type { Desk, Loop, Tone } from './state.ts'
import { loopback, ownPeer, refusal } from './peer.ts'
import { readResources } from './resources.ts'
import { assetFile, checkLogPath, hovercardOf, issuePreviewOf, meOf, pictureOf, pictureType, previewOf,
  relationsOf } from './review.ts'
import { reply, repliedWith, writeRoute } from './server-writes.ts'
import { upload } from './upload.ts'
import { inWebUnit, isCursor, web, webLog } from './web-service.ts'
import { choreReviews, heldRuns, labelColors, lastEvent, mergedReviews, movedSince, reviewCosts, storedCheck,
  storeOpens, storeProblem } from './store.ts'

const PORT = Number(process.env.AGENT_DESK_WEB_PORT ?? 7480)
// How often the server reads the store's newest event id while a page is open, reads every project's board again
// whether or not an event came, so a new project shows and a run's age moves, and samples the machine's load and
// checks whether the checkout's code still matches what the server runs.
const EVENTS_MS = 500
const REREAD_MS = 60_000
const LOAD_MS = 10_000
// The largest request body a POST may send: a few short fields, or a comment of up to review.ts's MAX_COMMENT
// characters.
const MAX_BODY = 131_072
const CONFIG = process.env.XDG_CONFIG_HOME ?? join(homedir(), '.config')
const PROJECTS = join(CONFIG, 'agent-desk', 'projects')
// The page's own files, the only paths served besides the API: app.js and the modules it imports.
export const STATIC: Record<string, [string, string]> = {
  '/': ['index.html', 'text/html; charset=utf-8'],
  '/app.js': ['app.js', 'text/javascript; charset=utf-8'],
  '/app-anchor.js': ['app-anchor.js', 'text/javascript; charset=utf-8'],
  '/app-chat.js': ['app-chat.js', 'text/javascript; charset=utf-8'],
  '/app-checks.js': ['app-checks.js', 'text/javascript; charset=utf-8'],
  '/app-chore.js': ['app-chore.js', 'text/javascript; charset=utf-8'],
  '/app-decisions.js': ['app-decisions.js', 'text/javascript; charset=utf-8'],
  '/app-delete.js': ['app-delete.js', 'text/javascript; charset=utf-8'],
  '/app-drag.js': ['app-drag.js', 'text/javascript; charset=utf-8'],
  '/app-detail.js': ['app-detail.js', 'text/javascript; charset=utf-8'],
  '/app-edit.js': ['app-edit.js', 'text/javascript; charset=utf-8'],
  '/app-github.js': ['app-github.js', 'text/javascript; charset=utf-8'],
  '/app-header.js': ['app-header.js', 'text/javascript; charset=utf-8'],
  '/app-help.js': ['app-help.js', 'text/javascript; charset=utf-8'],
  '/app-history.js': ['app-history.js', 'text/javascript; charset=utf-8'],
  '/app-hovercard.js': ['app-hovercard.js', 'text/javascript; charset=utf-8'],
  '/app-item.js': ['app-item.js', 'text/javascript; charset=utf-8'],
  '/app-links.js': ['app-links.js', 'text/javascript; charset=utf-8'],
  '/app-log.js': ['app-log.js', 'text/javascript; charset=utf-8'],
  '/app-merging.js': ['app-merging.js', 'text/javascript; charset=utf-8'],
  '/app-new-issue.js': ['app-new-issue.js', 'text/javascript; charset=utf-8'],
  '/app-order.js': ['app-order.js', 'text/javascript; charset=utf-8'],
  '/app-parts.js': ['app-parts.js', 'text/javascript; charset=utf-8'],
  '/app-resources.js': ['app-resources.js', 'text/javascript; charset=utf-8'],
  '/app-review.js': ['app-review.js', 'text/javascript; charset=utf-8'],
  '/app-runners.js': ['app-runners.js', 'text/javascript; charset=utf-8'],
  '/app-usage.js': ['app-usage.js', 'text/javascript; charset=utf-8'],
  '/app-server.js': ['app-server.js', 'text/javascript; charset=utf-8'],
  '/app-state.js': ['app-state.js', 'text/javascript; charset=utf-8'],
  '/app.css': ['app.css', 'text/css; charset=utf-8'],
  '/app-merging.css': ['app-merging.css', 'text/css; charset=utf-8'],
  '/app-chat.css': ['app-chat.css', 'text/css; charset=utf-8'],
  '/app-header.css': ['app-header.css', 'text/css; charset=utf-8'],
  '/app-detail.css': ['app-detail.css', 'text/css; charset=utf-8'],
  '/app-diff.css': ['app-diff.css', 'text/css; charset=utf-8'],
  '/app-resources.css': ['app-resources.css', 'text/css; charset=utf-8'],
  '/favicon.svg': ['favicon.svg', 'image/svg+xml'],
  '/anthropic.svg': ['anthropic.svg', 'image/svg+xml'],
  '/openai.svg': ['openai.svg', 'image/svg+xml'],
  '/vendor/preact-htm.js': ['vendor/preact-htm.js', 'text/javascript; charset=utf-8'],
}

/** The projects agent-desk's projects file lists, one per line as `<owner>/<repo> <main checkout>`. */
export function parseProjects(text: string): { repo: string; path: string }[] {
  return text.split('\n').flatMap(line => {
    const found = line.trim().match(/^(\S+\/\S+)\s+(.+)$/)
    return found ? [{ repo: found[1] ?? '', path: found[2] ?? '' }] : []
  })
}

/** The projects listed that the server serves: the ones named, matched without regard to case, or all when none are. */
export function servedProjects<T extends { repo: string }>(listed: T[], named: string[]): T[] {
  const wanted = new Set(named.map(repo => repo.toLowerCase()))
  return wanted.size ? listed.filter(({ repo }) => wanted.has(repo.toLowerCase())) : listed
}

/**
 * The header's GPU gauges from nvidia-smi's utilization.gpu, memory.used, and memory.total, one CSV line per card in
 * MiB: its use and its free memory, colored at the CPU's and RAM's lines. A machine with several cards numbers them.
 */
export function gpuGauges(csv: string): { text: string; color: string }[] {
  const red = '#ff3b30'
  const healthy = '#5f875f'
  const cards = csv.trim().split('\n').map(line => line.split(',').map(Number)).filter(fields => fields.length === 3
    && fields.every(Number.isFinite))
  return cards.flatMap(([use = 0, used = 0, total = 0], index) => {
    const name = cards.length > 1 ? `GPU${index}` : 'GPU'
    const free = (total - used) / 1024
    return [
      { text: `${name} ${Math.round(use)}%`, color: use >= 90 ? red : use >= 70 ? 'warning' : healthy },
      { text: `${cards.length > 1 ? `${name} ` : ''}VRAM ${free < 10 ? free.toFixed(1) : Math.round(free)}G free`,
        color: free < total / 1024 * 0.1 ? red : free < total / 1024 * 0.15 ? 'warning' : healthy },
    ]
  })
}

const clients = new Set<ServerResponse>()
let load: SystemLoad | null = null
// nvidia-smi's last reading, empty on a machine without it.
let gpu = ''
let lastCpu: CpuTimes | null = null
// The checkout the server runs from, and digests of its modules as the server started with them and as they last stood.
const CHECKOUT = dirname(HERE)
let codeStarted: string | null = null
let codeNow: string | null = null
let sampling: NodeJS.Timeout | null = null
let following: NodeJS.Timeout | null = null
let rereading: NodeJS.Timeout | null = null
// The newest store event the server has read, and the newest every board it publishes was read after, which each
// state carries as its event id.
let readTo = 0
let builtTo = 0
// The catch-up with the store under way, which a tick that comes meanwhile joins; whether the next one reads every
// board again; the store's open count the server last read events under; and the store problem the page last got.
let catching: Promise<void> | null = null
let rereadDue = false
// When lib/hold.py had last saved its state as the boards were read, since a board's Start buttons and notes follow
// the mode.
let heldAt = holdStamp()
let readOpens = 0
let toldProblem: string | null = null
// The projects the server was started for, by owner/repo, or none to serve every project in the projects file.
let only: string[] = []

/** Reads the projects file again, keeping the desks it still lists and adding new ones. */
export async function readDesks(): Promise<void> {
  const listed = servedProjects(parseProjects(await readFile(PROJECTS, 'utf8').catch(() => '')), only)
  const seen = new Set<string>()
  for (const { repo, path } of listed) {
    let config: { title?: string; chores?: { every?: Record<string, number> }; slots?: unknown; issueRunner?: unknown;
      worktree?: unknown }
    const file = join(path, '.agent-desk.json')
    try {
      config = JSON.parse(await readFile(file, 'utf8'))
      readCleanly(file)
    } catch (error) {
      // A project without a config isn't set up yet, which needs no entry.
      if ((error as NodeJS.ErrnoException).code === 'ENOENT') {
        readCleanly(file)
      } else {
        logFallback(file, `skipped project ${repo}: couldn't read ${file}: ${messageOf(error)}`)
      }
      continue
    }
    const [owner = '', id = repo] = repo.split('/')
    seen.add(id)
    const desk = desks.get(id)
    const issueRunner = config.issueRunner === undefined ? 'claude' : isIssueRunner(config.issueRunner)
      ? config.issueRunner : null
    const fields = { repo, owner, title: config.title ?? id, main: path, issueRunner,
      chores: Object.keys(config.chores?.every ?? {}), agentSlots: configAgentSlots(config),
      gpuSlots: configGpuSlots(config), worktreeMode: configWorktreeMode(config) }
    if (desk) {
      Object.assign(desk, fields)
    } else {
      desks.set(id, { id, ...fields, board: null, at: 0, refreshing: false, starting: new Map(),
        labels: {}, models: {}, chorePrs: {}, schedulePr: null, modelsFor: '', known: null, refreshes: 0, commands: 0 })
    }
  }
  for (const id of desks.keys()) {
    if (!seen.has(id)) {
      desks.delete(id)
    }
  }
}

function effectiveIssueRunner(desk: Desk, saved: Record<string, unknown>) {
  return issueRunnerOf(desk.repo, desk.issueRunner === undefined ? 'claude' : desk.issueRunner, saved)
}

/**
 * What the page draws: each project's board, by title, the machine's load, and a notice when the checkout holds newer
 * code than the server runs.
 */
function snapshot(): unknown {
  const all = [...desks.values()].sort((a, b) => a.title.localeCompare(b.title))
  const savedRunners = readIssueRunners()
  const savedModels = readIssueModels()
  return {
    desks: all.map(desk => ({ id: desk.id, repo: desk.repo, title: desk.title, owner: desk.owner, board: desk.board,
      cards: desk.board && desk.board.error === null ? cardsOf(desk.id, desk.board) : [], labels: desk.labels,
      repeats: readRepeats(desk.repo), choreInfo: choreInfoOf(desk), schedule: pendingOf(desk),
      agentSlots: agentSlotsOf(desk.repo, desk.agentSlots ?? DEFAULT_AGENT_SLOTS),
      gpuSlots: gpuSlotsOf(desk.repo, desk.gpuSlots ?? null),
      worktreeMode: worktreeModeOf(desk.repo, desk.worktreeMode ?? 'worktrees'),
      issueRunner: effectiveIssueRunner(desk, savedRunners),
      issueModel: { ...issueModelOf(desk.repo, savedModels), default: desk.defaultModel ?? null },
      refreshing: desk.refreshing })),
    gauges: [...load === null ? [] : gaugesOf(load), ...gpuGauges(gpu)],
    hold: readHold(),
    usage: readUsage(),
    codexUsage: readCodexUsage(),
    account: readAccount(),
    // The person the server acts as, as the store names them, with the name they gave the page.
    me: meOf(userName()),
    store: storeProblem(),
    code: codeNotice(codeStarted, codeNow),
    web,
  }
}

/** Writes one server-sent event; a state carries the store event id its boards were read after, as its `id`. */
function send(client: ServerResponse, event: string, data: unknown, id?: number): void {
  client.write(`${id === undefined ? '' : `id: ${id}\n`}event: ${event}\ndata: ${JSON.stringify(data)}\n\n`)
}

function publish(): void {
  toldProblem = storeProblem()
  const state = snapshot()
  for (const client of clients) {
    send(client, 'state', state, builtTo)
  }
}

// Each change to the chat goes to every open page.
onChat(patch => {
  for (const client of clients) {
    send(client, 'chat', patch)
  }
})

/**
 * Sends `text` to each page as a toast. Its `tone` colors the toast's left edge: green for success, red for an error,
 * and blue for a notice.
 */
function toast(text: string, tone: Tone = 'info'): void {
  for (const client of clients) {
    send(client, 'toast', { text, tone })
  }
}

/**
 * Toasts an action that failed, after its project's name. One that worked sends nothing, since its card's move or the
 * board read after it shows it.
 */
function fail(desk: Desk, text: string): void {
  toast(`${desk.title}: ${text}`, 'error')
}

/** Reads a project's board again and publishes it, showing the project as refreshing meanwhile. */
async function refresh(desk: Desk): Promise<void> {
  desk.refreshing = true
  publish()
  await rebuild(desk)
  publish()
}

/**
 * Reads a project's board, label colors, and chore PRs from the store, and its model table when it's due, without
 * publishing it. A read that a later one or a button's command overtook leaves the board as that one made it, and no
 * read starts while a button's command runs; the read after the command shows what it wrote.
 */
export async function rebuild(desk: Desk): Promise<void> {
  if (desk.commands > 0) {
    return
  }
  const mine = ++desk.refreshes
  let fetched: Board
  try {
    // The model table changes only with the project's config, models.py, or the model override a Claude Code project
    // takes from hold.json, so it's read when one of those changes.
    const config = join(desk.main, '.agent-desk.json')
    const override = effectiveIssueRunner(desk, readIssueRunners()).effective === 'claude'
      ? issueModelOf(desk.repo).override : null
    const modelsFor = [...await Promise.all([config, MODELS].map(path => stat(path).then(info => info.mtimeMs, () => 0))),
      override ?? ''].join(':')
    // The agent model without the override is the project's default, which the page's model dropdown names.
    const fresh = modelsFor !== desk.modelsFor
    const [board, models, agent] = await Promise.all([
      fetchBoard(host, { root: desk.main, main: desk.main }),
      fresh ? host.run(['python3', '-B', MODELS, config, ...override ? ['--model', override] : [], 'table',
        ...desk.chores], desk.main) : Promise.resolve(null),
      fresh ? host.run(['python3', '-B', MODELS, config, 'agent'], desk.main) : Promise.resolve(null)])
    fetched = board
    desk.labels = labelColors(desk.repo)
    const prs = choreReviews(desk.repo)
    desk.chorePrs = Object.fromEntries(prs.map(pr => [pr.number, pr.state]))
    desk.schedulePr = prs.find(pr => pr.branch === SCHEDULE_BRANCH && pr.state === 'OPEN')?.number ?? null
    try {
      if (models && agent !== null) {
        desk.models = JSON.parse(models)
        desk.defaultModel = agent.split('\n')[0] ?? ''
        desk.modelsFor = modelsFor
        readCleanly(`models ${desk.repo}`)
      }
    } catch (error) {
      // A table Python couldn't print leaves the last one, and the next read tries it again.
      logFallback(`models ${desk.repo}`,
        `kept the last model table of ${desk.repo}: couldn't read the new one: ${messageOf(error)}`)
    }
  } catch (error) {
    logFallback(`board ${desk.repo}`, `couldn't read the board of ${desk.repo}: ${messageOf(error)}`)
    fetched = { at: '', runners: [], needs: [], design: [], designTotal: 0, queued: [], next: [], blocked: [],
      backlog: [], ideas: [], merged: [], chores: [], error: `Couldn't read the board: ${String(error)}` }
  } finally {
    if (mine === desk.refreshes) {
      desk.refreshing = false
    }
  }
  if (mine !== desk.refreshes) {
    return
  }
  desk.board = fetched.error === null
    ? withStarting(fetched, desk.starting, Date.now()) : fetched
  desk.at = Date.now()
  if (fetched.error === null) {
    readCleanly(`board ${desk.repo}`)
    const watched = [...desk.board.needs, ...desk.board.design]
    const before = desk.known
    for (const row of before === null ? [] : watched.filter(one => !before.has(one.key))) {
      toast(`${desk.title}: ${announce(row)}`, 'info')
    }
    desk.known = new Set(watched.map(row => row.key))
  }
}

/**
 * Reads the store's newest event id, and when it moved, reads the projects file again and the boards of the projects
 * whose events came since the last read, along with any project not read yet, and publishes them under that id. A
 * catch-up due to read everything again, or one that finds the store's file replaced or the mode changed, reads every
 * board. A catch-up asked for while one runs joins it, and the next tick reads whatever came meanwhile.
 */
export function catchUp(): Promise<void> {
  // The promise clears itself only once it settles, after it is assigned, even when the read had nothing to wait for.
  catching ??= follow().finally(() => {
    catching = null
  })
  return catching
}

async function follow(): Promise<void> {
  const reread = rereadDue
  rereadDue = false
  let moved = movedSince(readTo)
  // Another file's event ids say nothing about this one's, so the server reads it from its first event.
  const replaced = storeOpens() !== readOpens
  if (replaced) {
    readOpens = storeOpens()
    moved = movedSince(0)
  }
  // A mode set outside the page, by agent-desk hold or resume or lib/hold.py, writes no store event.
  const held = holdStamp()
  const remoded = held !== heldAt
  heldAt = held
  // hold.json keeps the account and the budget, which a command or a run may have changed.
  if (remoded) {
    await refreshAccount()
  }
  const all = reread || replaced || remoded || moved.all
  const fresh = all || moved.last > readTo
  readTo = moved.last
  if (fresh) {
    await readDesks()
  }
  const stale = [...desks.values()].filter(desk => desk.board === null || all || moved.projects.has(desk.repo))
  if (fresh || stale.length > 0) {
    await Promise.all(stale.map(rebuild))
    builtTo = replaced ? moved.last : Math.max(builtTo, moved.last)
    publish()
  } else if (storeProblem() !== toldProblem) {
    publish()
  }
}

/** Whether every project's board is built and as new as the store, so a page that connects can have it at once. */
function current(): boolean {
  return builtTo >= lastEvent() && storeOpens() === readOpens && holdStamp() === heldAt
    && [...desks.values()].every(desk => desk.board !== null)
}

/** Reads the projects file and every project's board again, and publishes them under the store's newest event id. */
async function refreshAll(): Promise<void> {
  const last = lastEvent()
  heldAt = holdStamp()
  readTo = Math.max(readTo, last)
  await readDesks()
  await Promise.all([...desks.values()].map(refresh))
  builtTo = Math.max(builtTo, last)
  publish()
}

function refreshQuotas(): void {
  const saved = readIssueRunners()
  const runners = new Set([...desks.values()].map(desk => effectiveIssueRunner(desk, saved).effective))
  if (runners.has('codex')) {
    void refreshCodexUsage()?.then(publish)
  }
  if (runners.has('claude') && readAccount()?.account === 'subscription') {
    void refreshClaudeUsage()?.then(publish)
  }
}

async function sampleLoad(): Promise<void> {
  refreshQuotas()
  const [proc, card] = await Promise.all([
    Promise.all(['/proc/meminfo', '/proc/stat'].map(path => readFile(path, 'utf8').catch(() => ''))),
    host.run(['nvidia-smi', '--query-gpu=utilization.gpu,memory.used,memory.total', '--format=csv,noheader,nounits']),
  ])
  gpu = card ?? ''
  codeNow = await codeDigest(CHECKOUT)
  // The month's spend grows as runs end and the Chat answers.
  await refreshAccount()
  const sample = loadOf(proc.join('\n'), lastCpu)
  lastCpu = sample.cpu
  load = sample.load
  publish()
}

/**
 * Follows the store, reads every board again each REREAD_MS, and samples the machine's load while a page is open, and
 * stops when the last one closes.
 */
function watch(): void {
  if (clients.size > 0 && sampling === null) {
    sampling = setInterval(() => void sampleLoad(), LOAD_MS)
    following = setInterval(() => void catchUp().catch(error => console.error(error)), EVENTS_MS)
    rereading = setInterval(() => {
      rereadDue = true
    }, REREAD_MS)
    void sampleLoad()
  } else if (clients.size === 0 && sampling !== null) {
    clearInterval(sampling)
    clearInterval(following ?? undefined)
    clearInterval(rereading ?? undefined)
    sampling = null
    following = null
    rereading = null
  }
}

// lib/models.py, which picks each run's model and effort.
const MODELS = join(HERE, '..', 'lib', 'models.py')
// The longest span the History column asks for.
const HISTORY_DAYS = 90
// The most merged reviews one span reads.
const HISTORY_LIMIT = 300

/** The reviews a project merged in [since, until), in milliseconds, each with what the runs behind it cost. */
function historyOf(desk: Desk, since: number, until: number): HistoryRow[] {
  return mergedRows(mergedReviews(desk.repo, since, until, HISTORY_LIMIT), desk.id, since, until,
    reviewCosts(desk.repo))
}

export const loop: Loop = { publish, toast, fail, refresh, refreshAll }

async function body(req: IncomingMessage): Promise<Record<string, unknown> | null> {
  let text = ''
  for await (const chunk of req) {
    text += String(chunk)
    if (text.length > MAX_BODY) {
      return null
    }
  }
  try {
    const parsed: unknown = JSON.parse(text || '{}')
    return typeof parsed === 'object' && parsed !== null ? parsed as Record<string, unknown> : null
  } catch {
    return null
  }
}

/**
 * Answers a request from the page. A write, a POST under /api/, that it answers with an error logs an entry, with the
 * error of the last command that failed while it ran.
 */
export async function handle(req: IncomingMessage, res: ServerResponse): Promise<void> {
  const path = new URL(req.url ?? '/', 'http://localhost').pathname
  if (req.method !== 'POST' || !path.startsWith('/api/')) {
    await route(req, res)
    return
  }
  await tracking(async failed => {
    const named = await route(req, res)
    const answer = repliedWith(res)
    if (answer !== undefined && answer.status >= 400) {
      logRequest('POST', path, named ?? {}, answer.status, answer.error, failed)
    }
  })
}

/** Answers a request, and returns what a write names: its project, item, and card, as the page sent them. */
async function route(req: IncomingMessage, res: ServerResponse): Promise<Named | undefined> {
  // The page loads nothing from elsewhere, pictures included, and no other page may frame it to steer a click onto
  // Merge.
  res.setHeader('Content-Security-Policy', "default-src 'self'; img-src 'self'; frame-ancestors 'none'")
  res.setHeader('X-Content-Type-Options', 'nosniff')
  if (!await ownPeer(req.socket)) {
    reply(res, 403, { error: 'another user' })
    return
  }
  const refused = refusal(req.method, req.headers, PORT)
  if (refused !== null) {
    reply(res, 403, { error: refused })
    return
  }
  const url = new URL(req.url ?? '/', 'http://localhost')
  const path = url.pathname
  const asked = (name: string) => url.searchParams.get(name) ?? ''
  const page = STATIC[path]
  if (req.method === 'GET' && page) {
    res.writeHead(200, { 'Content-Type': page[1], 'Cache-Control': 'no-cache' })
    res.end(await readFile(join(HERE, page[0])))
  } else if (req.method === 'GET' && path === '/api/events') {
    res.writeHead(200, { 'Content-Type': 'text/event-stream', 'Cache-Control': 'no-cache', Connection: 'keep-alive' })
    // A page that reconnects names the last event id it saw, as EventSource's Last-Event-ID or the page's `after`, and
    // no id it saw is newer than the store. Unless the server's own boards are as new as the store, as they are not in
    // a server that just started, the first state waits for them to catch up, so the page never draws a board older
    // than the events it saw.
    if (!current()) {
      await catchUp()
    }
    if (req.socket.destroyed) {
      return
    }
    clients.add(res)
    send(res, 'state', snapshot(), builtTo)
    send(res, 'chat', chatSnapshot())
    req.on('close', () => {
      clients.delete(res)
      watch()
    })
    watch()
  } else if (req.method === 'GET' && path === '/api/pr') {
    const desk = desks.get(asked('desk'))
    const preview = desk && /^\d+$/.test(asked('number')) ? await previewOf(desk, Number(asked('number'))) : null
    reply(res, preview ? 200 : 404, preview ?? { error: 'no such PR' })
  } else if (req.method === 'GET' && path === '/api/issue') {
    const desk = desks.get(asked('desk'))
    const preview = desk && /^\d+$/.test(asked('number')) ? issuePreviewOf(desk, Number(asked('number'))) : null
    // Delete Issue shows only on an issue the store would delete.
    if (desk && preview) {
      preview.deletable = await deletable(desk, preview.number)
    }
    reply(res, preview ? 200 : 404, preview ?? { error: 'no such issue' })
  } else if (req.method === 'GET' && path === '/api/source') {
    // An item's stored title and Markdown description, or with `comment` that comment's Markdown, which Edit puts in
    // its box.
    const desk = desks.get(asked('desk'))
    const comment = asked('comment')
    const source = !desk ? null : comment ? /^\d+$/.test(comment) ? commentSourceOf(desk, Number(comment)) : null
      : /^\d+$/.test(asked('number')) ? sourceOf(desk, Number(asked('number'))) : null
    reply(res, source ? 200 : 404, source ?? { error: comment ? 'no such comment' : 'no such issue or review' })
  } else if (req.method === 'GET' && path === '/api/chore-text') {
    // A chore's skill and the project's profile for it, for the panel a Chores row opens: only a chore the project's
    // chores.every lists.
    const desk = desks.get(asked('desk'))
    const text = desk ? await choreTextOf(desk, asked('name')) : null
    reply(res, text ? 200 : 404, text ?? { error: 'no such chore' })
  } else if (req.method === 'GET' && path === '/api/history') {
    const since = Number(asked('since'))
    const until = Number(asked('until'))
    const shown = asked('desks').split(',').flatMap(id => desks.get(id) ?? [])
    if (!Number.isFinite(since) || !Number.isFinite(until) || until <= since
      || until - since > HISTORY_DAYS * 86_400_000) {
      reply(res, 400, { error: `the span can be up to ${HISTORY_DAYS} days` })
      return
    }
    reply(res, 200, { rows: shown.flatMap(desk => historyOf(desk, since, until)) })
  } else if (req.method === 'GET' && path === '/api/resources') {
    // What uses the machine's memory, swap, and CPU, for the Resources view, which reads it again while it shows.
    const deskOf = (repo: string) => [...desks.values()].find(desk => desk.repo === repo)?.id ?? null
    reply(res, 200, await readResources(argv => host.run(argv), heldRuns(), deskOf))
  } else if (req.method === 'GET' && path === '/api/issue-template') {
    // The body the New Issue form starts from in the project.
    const desk = desks.get(asked('desk'))
    reply(res, desk ? 200 : 404, desk ? { template: await issueTemplate(desk) } : { error: 'no such project' })
  } else if (req.method === 'GET' && path === '/api/hovercard') {
    const desk = desks.get(asked('desk'))
    const card = desk && /^\d+$/.test(asked('number')) ? hovercardOf(desk, Number(asked('number'))) : null
    reply(res, card ? 200 : 404, card ?? { error: 'no such issue or PR' })
  } else if (req.method === 'GET' && path === '/api/relations') {
    const desk = desks.get(asked('desk'))
    const relations = desk && /^\d+$/.test(asked('number')) ? relationsOf(desk, Number(asked('number'))) : null
    reply(res, relations ? 200 : 404, relations ?? { error: 'no such issue' })
  } else if (req.method === 'GET' && path === '/api/check-log') {
    // A check's log, as lib/checks.py writes it, for the Checks tab's Details link.
    const desk = desks.get(asked('desk'))
    const check = Number(asked('check'))
    const log = desk && /^\d+$/.test(asked('check')) && storedCheck(desk.repo, check)
      ? await readFile(checkLogPath(desk.repo, check)).catch(() => null) : null
    if (log === null) {
      reply(res, 404, { error: 'no log for that check yet' })
    } else {
      res.writeHead(200, { 'Content-Type': 'text/plain; charset=utf-8', 'Cache-Control': 'no-cache' })
      res.end(log)
    }
  } else if (req.method === 'GET' && path === '/api/log') {
    // An issue's newest agent session by its `number`, or a running chore's by its `run`.
    const desk = desks.get(asked('desk'))
    const log = !desk ? null : /^\d+$/.test(asked('number')) ? await agentLogOf(desk, Number(asked('number')))
      : /^\d+$/.test(asked('run')) ? await choreLogOf(desk, Number(asked('run'))) : null
    reply(res, log ? 200 : 404, log ?? { error: 'no agent session ran for this issue or chore here' })
  } else if (req.method === 'GET' && path === '/api/web-log') {
    // The service's journal for the Server dialog: its last lines, or with `after` the lines since that cursor.
    const after = asked('after')
    if (!web.service || (after && !isCursor(after))) {
      reply(res, web.service ? 400 : 409, { error: web.service ? 'bad cursor' : 'the web server runs in a terminal' })
      return
    }
    const log = await webLog(argv => host.run(argv), after || null)
    reply(res, log ? 200 : 502, log ?? { error: 'journalctl couldn\'t read the log' })
  } else if (req.method === 'GET' && path === '/api/asset') {
    const desk = desks.get(asked('desk'))
    const type = pictureType(asked('ref'), asked('path'))
    const bytes = desk && type ? await pictureOf(desk, asked('ref'), asked('path')) : null
    if (bytes === null || type === null) {
      reply(res, 404, { error: 'no such picture' })
    } else {
      res.writeHead(200, { 'Content-Type': type, 'Cache-Control': 'private, max-age=86400' })
      res.end(bytes)
    }
  } else if (req.method === 'GET' && path.startsWith('/api/asset/')) {
    // A picture `agent-desk shots` saved, named by the hash of its content, which never changes.
    const asset = assetFile(path.slice('/api/asset/'.length))
    const bytes = asset ? await readFile(asset.path).catch(() => null) : null
    if (asset === null || bytes === null) {
      reply(res, 404, { error: 'no such picture' })
    } else {
      res.writeHead(200, { 'Content-Type': asset.type, 'Cache-Control': 'private, max-age=31536000, immutable' })
      res.end(bytes)
    }
  } else if (req.method === 'POST' && path === '/api/account-key' && !loopback(req.socket.remoteAddress)) {
    // The key may cross no network, so the server reads none from another address, not even its body.
    reply(res, 403, { error: 'the server takes an API key only from this machine' })
  } else if (req.method === 'POST' && path === '/api/upload') {
    // A picture pasted into a Markdown box, which carries a body larger than MAX_BODY allows.
    const done = await upload(req)
    reply(res, done.status, done.data)
    return { desk: done.desk }
  } else if (req.method === 'POST' && path.startsWith('/api/')) {
    const sent = await body(req)
    if (sent === null) {
      reply(res, 400, { error: 'bad request' })
    } else {
      await writeRoute(res, path, sent, loop, () => {
        if (clients.size > 0) {
          refreshQuotas()
        }
      })
      return sent
    }
  } else {
    reply(res, 404, { error: 'not found' })
  }
}

if (import.meta.main) {
  codeStarted = await codeDigest(CHECKOUT)
  web.service = inWebUnit(await readFile('/proc/self/cgroup', 'utf8').catch(() => ''))
  only = process.argv.slice(2)
  const listed = parseProjects(await readFile(PROJECTS, 'utf8').catch(() => ''))
  const missing = only.filter(repo => !servedProjects(listed, [repo]).length)
  if (missing.length) {
    console.error(`agent-desk: ${missing.join(', ')} ${missing.length === 1 ? 'isn\'t' : 'aren\'t'} in ${PROJECTS}.`
      + ' Run `agent-desk install` in its checkout.')
    process.exit(2)
  }
  await loadStored()
  await readDesks()
  await loadChat()
  await refreshAccount()
  const server = createServer((req, res) => {
    handle(req, res).catch(error => {
      console.error(error)
      if (!res.headersSent) {
        reply(res, 500, { error: 'server error' })
      }
    })
  })
  server.on('connection', socket => void ownPeer(socket))
  // An open page holds its event stream; a comment every half minute keeps idle connections from timing out.
  setInterval(() => {
    for (const client of clients) {
      client.write(': keep-alive\n\n')
    }
  }, 30_000)
  server.listen(PORT, '127.0.0.1', () => {
    console.log(`agent-desk at http://127.0.0.1:${PORT} for ${[...desks.keys()].join(', ') || 'no projects'}`)
  })
}
