// The web server's own service, for the page's Server dialog: whether this server runs as agent-desk-web.service, the
// last lines of that service's journal and the lines after them, and a restart. A server started with
// `agent-desk web run` or `just run` runs in a terminal, which shows its log and stops it, so the page offers neither.
import type { Run } from './resources.ts'

/** The systemd user unit `agent-desk web on` writes. */
export const WEB_UNIT = 'agent-desk-web.service'
// How many of the journal's last lines the dialog opens with, and the most one later read returns.
export const LOG_LINES = 200
export const MAX_LINES = 1_000
// A journal cursor as journalctl prints it, such as `s=…;i=…;b=…;m=…;t=…;x=…`.
const CURSOR = /^[a-z]=[0-9a-f]{1,64}(?:;[a-z]=[0-9a-f]{1,64}){0,15}$/

/**
 * This server: whether it runs as WEB_UNIT, which the server reads from /proc/self/cgroup when it starts, and when it
 * started, in milliseconds, which tells the page a restarted server from the one it asked to restart.
 */
export const web = { service: false, started: Date.now() }

/**
 * Whether /proc/self/cgroup's text puts this process in WEB_UNIT's cgroup, or `just demo` asks the server to act as the
 * service with AGENT_DESK_DEMO_SERVICE=1, where the demo's own journalctl and systemctl answer in place of systemd's.
 */
export function inWebUnit(cgroup: string, env: NodeJS.ProcessEnv = process.env): boolean {
  return env.AGENT_DESK_DEMO_SERVICE === '1' || cgroup.split('\n').some(line => line.trim().split('/').at(-1) === WEB_UNIT)
}

/** Whether `text` reads as a journal cursor the log route may pass on to journalctl. */
export function isCursor(text: string): boolean {
  return CURSOR.test(text)
}

/** The journal's lines and the cursor after the last of them, as `journalctl --show-cursor` prints them. */
export function logOf(out: string): { lines: string[]; cursor: string | null } {
  const lines = out.split('\n').filter(line => line !== '' && line !== '-- No entries --')
  const last = lines.at(-1)?.match(/^-- cursor: (\S+)$/)
  const cursor = last?.[1] && isCursor(last[1]) ? last[1] : null
  return { lines: (last ? lines.slice(0, -1) : lines).slice(-MAX_LINES), cursor }
}

/**
 * WEB_UNIT's journal: its last LOG_LINES lines, or with `after` the lines since that cursor, with the cursor to ask
 * after next time, which stays `after` when no line came. Null when journalctl fails.
 */
export async function webLog(run: Run, after: string | null): Promise<{ lines: string[]; cursor: string | null }
  | null> {
  const out = await run(['journalctl', '--user', '--unit', WEB_UNIT, '--output', 'short-iso', '--no-pager',
    '--show-cursor', ...after ? ['--after-cursor', after] : ['--lines', String(LOG_LINES)]])
  if (out === null) {
    return null
  }
  const read = logOf(out)
  return { lines: read.lines, cursor: read.cursor ?? after }
}

/**
 * Asks systemd to restart WEB_UNIT and returns once it took the job, before the restart stops this server, so the
 * request that asked can still get its answer. False when systemctl refused.
 */
export async function restartWeb(run: Run): Promise<boolean> {
  return await run(['systemctl', '--user', 'restart', '--no-block', WEB_UNIT]) !== null
}
