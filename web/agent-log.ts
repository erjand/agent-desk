import { createHash } from 'node:crypto'
import { readdir, realpath, stat } from 'node:fs/promises'
import { dirname, join, resolve } from 'node:path'

import { transcriptFolder } from './chat.ts'
import { HERE, host } from './state.ts'
import type { Desk } from './state.ts'
import { startsIn, storedChoreRun, storedComments, storedLinked, storePath } from './store.ts'

// The formatter that turns a session's transcript into the log an Actions run shows, merged with the session's beats
// file, the character it leads each beat line with, and how many of the log's newest lines the page gets.
const AGENT_LOG = join(HERE, '..', 'lib', 'agent_log.py')
const BEAT_MARK = '\x1e'
const LOG_LINES = 600

/**
 * An issue's newest agent session, as its log reads: the session, its worktree, when it last wrote, its lines, and the
 * indexes of the lines that are beats, which lib/agent_run.py logs while the agent waits on a quiet tool call.
 */
type Runner = 'claude' | 'codex'

type AgentLog = { runner: Runner; session: string; worktree: string; at: string; sessions: number; lines: string[];
  beats: number[]; resumeCommand?: string }

/** The beats file lib/agent_run.py writes for a session, in agent-desk's state folder beside the store. */
function beatsFile(session: string): string {
  return join(dirname(storePath()), 'beats', session)
}

/** A merged log's lines with each beat's leading mark taken off, and the indexes of the lines that carried it. */
export function splitBeats(out: string): { lines: string[]; beats: number[] } {
  const lines: string[] = []
  const beats: number[] = []
  for (const line of out.split('\n').filter(Boolean)) {
    if (line.startsWith(BEAT_MARK)) {
      beats.push(lines.length)
    }
    lines.push(line.startsWith(BEAT_MARK) ? line.slice(BEAT_MARK.length) : line)
  }
  return { lines, beats }
}

export function codexLogFolder(state: string, worktree: string): string {
  const key = createHash('sha256').update(resolve(worktree)).digest('hex')
  return join(state, 'codex-logs', key)
}

async function sessionsIn(folder: string, runner: Runner) {
  const names = await readdir(folder).catch(() => [])
  return (await Promise.all(names.filter(name => /^[0-9a-f-]{36}\.jsonl$/.test(name)).map(async name => {
    const path = join(folder, name)
    const info = await stat(path).catch(() => null)
    return info?.isFile() ? { path, session: name.slice(0, -6), at: info.mtimeMs, runner } : null
  }))).filter(one => one !== null)
}

type Session = { path: string; session: string; at: number; runner: Runner }

/**
 * The issue's sessions in one worktree. Every session in its own `<main>-issue-<n>` is the issue's. A pooled worktree
 * holds the sessions of every issue that ran there, so only the Claude sessions the issue's notes name count, and the
 * Codex sessions last written while the issue held the worktree: from one of its notes that started an agent there
 * until the next such note on any of the project's items.
 */
async function sessionsOf(desk: Desk, worktree: string, own: boolean, notes: { body: string; createdAt: string }[]) {
  const cwd = await realpath(worktree).catch(() => worktree)
  const [claude, codex] = await Promise.all([
    sessionsIn(transcriptFolder(worktree, process.env.AGENT_DESK_TRANSCRIPTS || undefined), 'claude'),
    sessionsIn(codexLogFolder(dirname(storePath()), cwd), 'codex'),
  ])
  if (own) {
    return [...claude, ...codex]
  }
  const named = notes.map(note => note.body).join('\n')
  const starts = startsIn(desk.repo, worktree).map(at => Date.parse(at))
  const spans = notes.filter(note => note.body.startsWith('An agent started') && note.body.includes(`in \`${worktree}\``))
    .map(note => Date.parse(note.createdAt))
    .map(from => [from, starts.find(at => at > from) ?? Infinity])
  return [...claude.filter(one => named.includes(one.session)),
    ...codex.filter(one => spans.some(([from, until]) => one.at >= from && one.at < until))]
}

/**
 * Reads the newest Claude or Codex session of the issue, in its own worktree or in the worktrees its notes say its
 * agents started in, such as pooled ones, and merges its beats into the log. The notes include those on the reviews
 * that fix the issue, since a run on a review's feedback posts its takeover note on the review.
 */
export async function agentLogOf(desk: Desk, number: number): Promise<AgentLog | null> {
  const own = `${desk.main}-issue-${number}`
  const notes = [number, ...storedLinked(desk.repo, number, 'fixes', false).map(one => one.number)]
    .flatMap(item => storedComments(desk.repo, item))
  const named = notes.flatMap(note => note.body.startsWith('An agent started')
    ? [...note.body.matchAll(/ in `([^`]+)`/g)].map(found => found[1]) : [])
  const worktrees = [...new Set([own, ...named])]
  const found: Session[][] = await Promise.all(worktrees.map(one => sessionsOf(desk, one, one === own, notes)))
  const dated = found.flat().sort((a, b) => b.at - a.at)
  const newest = dated[0]
  if (newest === undefined) {
    return null
  }
  return logOf(newest, worktrees.find((_, index) => found[index].includes(newest)) ?? own, dated.length)
}

/**
 * Reads the session of a project's chore run `run`. A chore works on `agent/chore-<skill>-<time>`, in a pooled
 * worktree or one of its own, so its sessions are those written since the run started in the worktree that has such a
 * branch checked out. The log shows the session the run's row names, or the newest of them while the row names none.
 */
export async function choreLogOf(desk: Desk, run: number): Promise<AgentLog | null> {
  const chore = storedChoreRun(desk.repo, run)
  const since = Date.parse(chore?.startedAt ?? '')
  if (chore === null || Number.isNaN(since)) {
    return null
  }
  const branch = new RegExp(`^branch refs/heads/agent/chore-${chore.skill.replace(/[^\w-]/g, '\\$&')}-\\d{8}-\\d{4}$`)
  const listed = await host.run(['git', '-C', desk.main, 'worktree', 'list', '--porcelain'])
  const worktrees = (listed ?? '').split('\n\n').map(entry => entry.split('\n'))
    .filter(lines => lines.some(line => branch.test(line)))
    .map(lines => lines.find(line => line.startsWith('worktree '))?.slice('worktree '.length))
    .filter(one => one !== undefined)
  const found = await Promise.all(worktrees.map(one => sessionsOf(desk, one, true, [])))
  const dated = found.flat().filter(one => one.at >= since).sort((a, b) => b.at - a.at)
  const newest = dated.find(one => one.session === chore.session) ?? dated[0]
  if (newest === undefined) {
    return null
  }
  return logOf(newest, worktrees.find((_, index) => found[index].includes(newest)) ?? desk.main, dated.length)
}

/** Session `newest`'s log as the page shows it, from `worktree`, the newest of `sessions` sessions. */
async function logOf(newest: Session, worktree: string, sessions: number): Promise<AgentLog> {
  const { session, runner, at, path } = newest
  const [out, initial] = await Promise.all([
    host.run(['bash', '-c', 'python3 -B "$1" "$2" < "$3" | tail -n "$4"', '_', AGENT_LOG,
      beatsFile(session), path, String(LOG_LINES)]),
    runner === 'codex' ? host.run(['head', '-n', '1', '--', path]) : null,
  ])
  let resumeCommand: string | undefined
  try {
    const settings = JSON.parse(initial ?? 'null')?.local_runner
    if ((settings?.provider === 'ollama' || settings?.provider === 'lmstudio') && typeof settings.model === 'string') {
      const model = settings.model.replaceAll("'", "'\\''")
      resumeCommand = `codex resume --oss --local-provider ${settings.provider} --model='${model}' ${session}`
    }
  } catch {
    // A partial transcript can still show its formatted log.
  }
  return { runner, session, worktree, at: new Date(at).toISOString(), sessions, resumeCommand,
    ...splitBeats(out ?? '') }
}
