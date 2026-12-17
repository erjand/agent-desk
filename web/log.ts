// What the web server writes to its stderr when something fails, which its systemd unit sends to the journal: an entry
// for each command it ran that failed, each write request it refused, each card action that failed, and each file or
// read it falls back from, such as a project's config that doesn't parse. What works writes nothing. Each entry is
// one line that starts with TAG and a severity; a failed command's stderr follows it, indented.
import { AsyncLocalStorage } from 'node:async_hooks'
import type { ExecFileException } from 'node:child_process'

export const TAG = 'agent-desk-web:'
/** What a failed action's toast ends with, so the person knows where its entry is. */
export const JOURNAL_HINT = 'See journalctl --user -u agent-desk-web.'
// The most lines of a failed command's stderr an entry keeps, from its end.
export const TAIL_LINES = 20
// The most characters of one argument an entry shows, so a long script or text doesn't flood the journal.
const MAX_ARG = 300

/** How bad a failure is: an error when something broke, a warning when the server refused what the page asked. */
export type Severity = 'error' | 'warning'

/** A command that failed, as host.run saw it. */
export type CommandFailure = {
  argv: readonly string[]
  cwd: string
  /** The exit code, or the reason it didn't run, such as ENOENT. */
  code: number | string | null
  signal: string | null
  /** Whether host.run stopped it at its time limit. */
  timedOut: boolean
  /** How long it ran, in milliseconds. */
  ms: number
  stderr: string
}

/** Writes an entry to stderr: the tag, the severity, the line, and any further lines below it. */
function write(severity: Severity, line: string, more: string[] = []): void {
  console.error([`${TAG} ${severity}: ${line}`, ...more].join('\n'))
}

/** An argument as a shell reads it, quoted unless it is plain, and cut short past MAX_ARG characters. */
function shown(arg: string): string {
  const cut = arg.length > MAX_ARG ? `${arg.slice(0, MAX_ARG)}…(${arg.length - MAX_ARG} more characters)` : arg
  return /^[\w@%+=:,./-]+$/.test(cut) ? cut : `'${cut.replaceAll("'", "'\\''")}'`
}

/** Why a command failed, in a few words: its exit code, the signal that stopped it, or its time limit. */
export function failureReason(failure: Pick<CommandFailure, 'code' | 'signal' | 'timedOut'>): string {
  if (failure.code === 'ERR_CHILD_PROCESS_STDIO_MAXBUFFER') {
    return 'output past its limit'
  }
  if (failure.timedOut) {
    return 'timed out'
  }
  if (typeof failure.code === 'number') {
    return `exit ${failure.code}`
  }
  if (failure.signal) {
    return `killed by ${failure.signal}`
  }
  return `couldn't start: ${failure.code ?? 'unknown error'}`
}

/** The last TAIL_LINES lines of a command's stderr, indented, after a line that counts any it dropped. */
function tail(stderr: string): string[] {
  const text = stderr.replace(/\s+$/, '')
  if (text === '') {
    return []
  }
  const lines = text.split('\n')
  const dropped = Math.max(0, lines.length - TAIL_LINES)
  const kept = lines.slice(dropped).map(one => `    ${one}`)
  return dropped ? [`    (${dropped} earlier line${dropped === 1 ? '' : 's'} dropped)`, ...kept] : kept
}

/** The entry for a failed command: why and after how long, where, the argv, then its stderr's tail. */
export function commandEntry(failure: CommandFailure): string[] {
  const seconds = (failure.ms / 1000).toFixed(1)
  return [`command failed (${failureReason(failure)}, ${seconds}s) in ${failure.cwd}: ${failure.argv.map(shown)
    .join(' ')}`, ...tail(failure.stderr)]
}

/** A failed command's error in one line: its stderr's last line, or why it failed when it wrote none. */
export function commandError(failure: CommandFailure): string {
  const last = failure.stderr.trim().split('\n').at(-1)?.trim()
  return last ? `${failureReason(failure)}: ${last}` : failureReason(failure)
}

// What git says, in one line, when `git cat-file blob <ref>:<path>` finds no such ref, or no such file at it.
const MISSING_BLOB =
  /^fatal: (invalid object name|not a valid object name|path '.*' (does not exist|exists on disk, but not in))/i

// What the store says, in one line, when `issue delete` refuses an issue with work behind it, as Store.deletion in
// lib/store_delete.py words it.
const DELETE_REFUSED = /^agent-desk: #\d+ has .+, so it can't be deleted\. Close it instead with /

/**
 * Whether a failure is a command's answer to a question the server asks in normal use, which no entry logs: exit 1,
 * with no stderr, from `git rev-parse --verify` for a commit that isn't there, `git merge-base --is-ancestor` for a
 * commit that isn't an ancestor, and `ps -p` for a process that has ended; exit 128 from `git cat-file blob` for a ref
 * or a file that isn't there, such as a picture a review links on a branch origin doesn't have; exit 1 from the
 * store's `issue delete` without `--yes`, which asks whether it would delete an issue, when it refuses one with work
 * behind it; or `nvidia-smi` missing on a machine without an NVIDIA card.
 */
export function expected(failure: CommandFailure): boolean {
  const [program, ...args] = failure.argv
  if (program === 'nvidia-smi') {
    return failure.code === 'ENOENT'
  }
  if (args.includes('issue') && args[args.indexOf('issue') + 1] === 'delete' && !args.includes('--yes')
    && !args.includes('-y')) {
    const said = failure.stderr.trim()
    return failure.code === 1 && !said.includes('\n') && DELETE_REFUSED.test(said)
  }
  if (program === 'git' && args.includes('cat-file')) {
    const said = failure.stderr.trim()
    return failure.code === 128 && !said.includes('\n') && MISSING_BLOB.test(said)
  }
  const question = (program === 'git' && (args.includes('--is-ancestor')
    || (args.includes('rev-parse') && args.includes('--verify'))))
    || (program === 'ps' && args[0] === '-p')
  return question && failure.code === 1 && failure.stderr.trim() === ''
}

// The failed commands' errors, in the order they failed, of the request or card action under way.
const failures = new AsyncLocalStorage<string[]>()

/** Logs a failed command, and notes its error for the request or card action that ran it. */
export function logCommand(failure: CommandFailure): void {
  const [line = '', ...more] = commandEntry(failure)
  write('error', line, more)
  failures.getStore()?.push(commandError(failure))
}

/**
 * Logs a command that execFile reports as failed, started at `started` in milliseconds, unless its failure is an
 * answer `expected` lists. A program execFile killed, other than for too much output, ran past its time limit.
 */
export function logFailed(argv: readonly string[], cwd: string | undefined, started: number, error: ExecFileException,
  stderr: string | Buffer): void {
  const failure = { argv, cwd: cwd ?? process.cwd(), code: error.code ?? null, signal: error.signal ?? null,
    timedOut: error.killed === true && error.code !== 'ERR_CHILD_PROCESS_STDIO_MAXBUFFER', ms: Date.now() - started,
    stderr: String(stderr) }
  if (!expected(failure)) {
    logCommand(failure)
  }
}

/**
 * Runs `work`, which gets the errors of the commands that fail while it runs, its own and those of what it starts,
 * so an entry for it can name the command behind its failure.
 */
export function tracking<T>(work: (failed: readonly string[]) => Promise<T>): Promise<T> {
  const failed: string[] = []
  return failures.run(failed, () => work(failed))
}

/** What follows an entry's error: the last failed command's error, when one failed. */
function cause(failed: readonly string[]): string {
  const last = failed.at(-1)
  return last === undefined ? '' : ` (command: ${last})`
}

/** A project or card name the page sent, when it is plain enough to log; text of another shape stays out. */
function plain(value: unknown): string | null {
  return typeof value === 'string' && /^[\w.-]{1,100}$/.test(value) ? value : null
}

/** What a write request names: its project, its item's number, and the card it acts on, as the page sent them. */
export type Named = { desk?: unknown; number?: unknown; key?: unknown }

/**
 * The entry for a write request answered with an error: its method, path, project, item, status, and the error the
 * page gets. It names nothing else the request sent, so a comment's text, a picture, or a key stays out.
 */
export function requestEntry(method: string, path: string, named: Named, status: number, error: string,
  failed: readonly string[] = []): string {
  const desk = plain(named.desk)
  const number = Number.isInteger(named.number) && Number(named.number) > 0 ? ` #${named.number}` : ''
  const key = plain(named.key)
  const item = `${desk ? ` in ${desk}` : ''}${number}${key ? ` (card ${key})` : ''}`
  return `${method} ${path}${item} answered ${status}: ${error || 'no error text'}${cause(failed)}`
}

/** Logs a write request answered with an error: a warning for a refusal, an error for a failure, from 500. */
export function logRequest(method: string, path: string, named: Named, status: number, error: string,
  failed: readonly string[] = []): void {
  write(status >= 500 ? 'error' : 'warning', requestEntry(method, path, named, status, error, failed))
}

/** The entry for a card action that failed: the action, project, card, and the command error behind it. */
export function actionEntry(action: string, repo: string, card: string, text: string, failed: readonly string[]):
  string {
  return `card action ${action} failed in ${repo} on ${card}: ${failed.at(-1) ?? `no command failed; ${text}`}`
}

/** Logs a card action that failed, after the toast text that says so on the page. */
export function logAction(action: string, repo: string, card: string, text: string, failed: readonly string[]): void {
  write('error', actionEntry(action, repo, card, text, failed))
}

// The last entry logged for each read the server falls back from, by what it reads, such as a project's config.
const fellBack = new Map<string, string>()

/**
 * Logs an error for a read of `subject` that failed, after which the server goes on without it, unless the last entry
 * for `subject` said the same; so a read that keeps failing the same way logs once, and again when its error changes.
 */
export function logFallback(subject: string, line: string): void {
  if (fellBack.get(subject) !== line) {
    fellBack.set(subject, line)
    write('error', line)
  }
}

/** Forgets the last entry for `subject` once its read works, so its next failure logs again. */
export function readCleanly(subject: string): void {
  fellBack.delete(subject)
}

/** An error's message, without the stack. */
export function messageOf(error: unknown): string {
  return error instanceof Error ? error.message : String(error)
}
