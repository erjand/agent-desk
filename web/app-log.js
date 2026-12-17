// The Agent Log tab of an issue or a working chore: the newest agent session's log, read again every LOG_MS while the
// agent works, with a button that copies the command to take the session over.
import { html } from './vendor/preact-htm.js'
import { age, draw, LOG_MS, PREVIEW_MS, toast, ui } from './app-state.js'

/**
 * The newest agent session's log for issue `number`, or for chore run `run` without one: read again every LOG_MS while
 * its agent works, and once a PREVIEW_MS otherwise.
 */
function logOf(desk, number, run, live) {
  const asked = number !== undefined ? `number=${number}` : `run=${run}`
  const id = `${desk}:${asked}`
  const kept = ui.logs.get(id)
  const stale = Date.now() - (kept?.at ?? 0) > (live ? LOG_MS : PREVIEW_MS)
  if (kept === undefined || (kept.status !== 'loading' && stale)) {
    ui.logs.set(id, { status: 'loading', at: Date.now(), data: kept?.data })
    void (async () => {
      try {
        const res = await fetch(`/api/log?desk=${encodeURIComponent(desk)}&${asked}`)
        ui.logs.set(id, res.ok ? { status: 'ready', at: Date.now(), data: await res.json() }
          : { status: 'none', at: Date.now() })
      } catch {
        ui.logs.set(id, { status: 'error', at: Date.now(), data: kept?.data })
      }
      draw()
    })()
  }
  return ui.logs.get(id)
}

/** Copies `text` to the clipboard, or asks the person to run it in a terminal when the page can't. */
export async function copy(text) {
  try {
    await navigator.clipboard.writeText(text)
    toast(`Copied: ${text}`, 'info')
  } catch {
    toast(`Run in a terminal: ${text}`, 'info')
  }
}

const STAMP = /^(\d\d:\d\d:\d\d) /

/**
 * The agent's log lines joined by newlines, with the `HH:MM:SS` time that leads a line in its own `log-time` span, so
 * the times stand out while the log's text copies as before. Each line whose index `beats` lists, a beat logged while
 * the agent waited on a quiet tool call, goes in a muted `log-beat` span, so the agent's own lines stand out.
 */
export function logLines(lines, beats = []) {
  const muted = new Set(beats)
  return lines.flatMap((line, at) => {
    const stamp = STAMP.exec(line)
    const parts = stamp ? [html`<span class="log-time">${stamp[1]}</span>`, line.slice(stamp[1].length)] : [line]
    const shown = muted.has(at) ? [html`<span class="log-beat">${parts}</span>`] : parts
    return at ? ['\n', ...shown] : shown
  })
}

/**
 * The agent's log for issue `number`, or for chore run `run`, from the newest Claude Code or Codex session in its
 * worktree on this machine. It follows the newest line while the agent works, until the person scrolls up.
 */
export function AgentLog({ desk, number, run, live }) {
  const kept = logOf(desk, number, run, live)
  const log = kept.data
  if (!log) {
    return kept.status === 'none' ? html`<p class="muted">${number !== undefined
      ? `No agent session has run for #${number} on this machine.`
      : 'The chore\'s agent hasn\'t started a session on this machine yet.'}</p>`
      : kept.status === 'error' ? html`<p class="error">Couldn't read the agent's log.</p>`
      : html`<p class="muted">Reading the agent's log…</p>`
  }
  const worktree = /^[\w./-]+$/.test(log.worktree) ? log.worktree : `'${log.worktree.replaceAll("'", "'\\''")}'`
  const codex = log.runner === 'codex'
  const resume = `cd ${worktree} && ${log.resumeCommand ?? `${codex ? 'codex resume' : 'claude --resume'} ${log.session}`}`
  return html`<div class="box agent-log-box">
    <div class="box-head static">
      ${live ? html`<span class="live">Live</span>` : null}
      <span>${codex ? 'Codex session' : 'Claude Code session'} <code>${log.session.slice(0, 8)}</code></span>
      <span class="muted">updated ${age(log.at)} ago${log.sessions > 1 ? ` · newest of ${log.sessions} sessions` : ''}
        </span>
      <span class="head-actions">
        <button type="button" class="small" title=${resume} onClick=${() => void copy(resume)}>Copy Take Over Command
          </button>
      </span>
    </div>
    <pre class="agent-log" onScroll=${event => {
      const pre = event.currentTarget
      ui.logStick = pre.scrollHeight - pre.scrollTop - pre.clientHeight < 24
    }}>${logLines(log.lines, log.beats)}</pre>
  </div>`
}
