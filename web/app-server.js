// The web server's own controls: the header's Server button and the dialog it opens, and the Restart button on the
// header's restart notice. When the server runs as agent-desk-web.service, the dialog shows the last lines of its
// journal, reads the lines after them every WEB_LOG_MS while it's open, and offers Restart. A restart shows in the
// header until a state comes from a server that started after it, which the page's event stream reconnects to on its
// own. A server started with `agent-desk web run` or `just run` runs in a terminal, so the dialog says so and offers
// neither the log nor Restart. The page has no Stop: a stopped server can't serve the page that would start it again.
import { html, useEffect, useRef } from './vendor/preact-htm.js'
import { draw, toast, ui } from './app-state.js'

// How often the open dialog reads the journal's new lines, in milliseconds, and the most lines it keeps.
const WEB_LOG_MS = 2_000
export const WEB_LOG_LINES = 1_000
// How long the header waits for the restarted server before it says the server hasn't come back, in milliseconds.
export const RESTART_WAIT_MS = 60_000

let timer = null

/** Whether the page comes from the agent-desk-web.service service rather than a server in a terminal. */
function asService() {
  return ui.server?.web?.service === true
}

/**
 * Adds the journal's lines after the dialog's cursor to its log, keeping the last WEB_LOG_LINES, or says why the read
 * failed. A read that a restart overlaps keeps quiet, since the server is away until the restart ends.
 */
export async function readWebLog() {
  const view = ui.webServer
  const after = view.cursor
  try {
    const res = await fetch(`/api/web-log${after ? `?after=${encodeURIComponent(after)}` : ''}`)
    const data = await res.json().catch(() => ({}))
    if (!res.ok) {
      throw new Error(data.error ?? `the server answered ${res.status}`)
    }
    if (view.cursor === after) {
      view.lines = [...view.lines, ...data.lines].slice(-WEB_LOG_LINES)
      view.cursor = data.cursor
      view.read = true
      view.error = null
    }
  } catch (error) {
    view.error = view.restart ? null : error instanceof Error ? error.message : String(error)
  }
  if (view.open) {
    draw()
  }
}

/** Opens the dialog, and while the page comes from the service, reads the log now and every WEB_LOG_MS. */
export function openWebServer() {
  ui.webServer.open = true
  draw()
  if (!asService()) {
    return Promise.resolve()
  }
  timer ??= setInterval(() => {
    if (!ui.webServer.open) {
      clearInterval(timer)
      timer = null
    } else if (!ui.webServer.restart) {
      void readWebLog()
    }
  }, WEB_LOG_MS)
  return readWebLog()
}

/** Closes the dialog; the reads stop at their next turn, and the log it read stays for the next open. */
function closeWebServer() {
  ui.webServer.open = false
  draw()
}

/**
 * Asks the server to restart its service. The header says the restart is under way until a state comes from the new
 * server, or after RESTART_WAIT_MS that it hasn't come back. A request the restart cut off counts as under way too; a
 * refusal ends it with a toast.
 */
export async function restartWebServer() {
  const from = ui.server?.web?.started
  if (from === undefined || ui.webServer.restart) {
    return
  }
  const restart = { from, late: false }
  ui.webServer.restart = restart
  draw()
  const res = await fetch('/api/web-restart', { method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: '{}' }).catch(() => null)
  if (res && !res.ok) {
    const sent = await res.json().catch(() => ({}))
    ui.webServer.restart = null
    toast(`Couldn't restart the web server: ${sent.error ?? `the server answered ${res.status}`}.`, 'error')
    return
  }
  setTimeout(() => {
    if (ui.webServer.restart === restart) {
      restart.late = true
      draw()
    }
  }, RESTART_WAIT_MS)
}

/** Ends a restart once `state`, the state the event stream just drew, comes from a server that started after it. */
export function onServerState(state) {
  const restart = ui.webServer.restart
  if (restart && state.web && state.web.started !== restart.from) {
    ui.webServer.restart = null
    toast('The web server restarted.', 'success')
  }
}

/** What the header says in place of the connection's state while a restart is under way, or null. */
export function restartStatus() {
  const restart = ui.webServer.restart
  return !restart ? null : restart.late ? 'The web server hasn\'t come back. Run agent-desk web status in a terminal.'
    : 'Restarting the web server…'
}

/** The Restart button, which reads Restarting… and stays off while a restart is under way. */
function RestartButton({ small = false }) {
  const busy = ui.webServer.restart !== null
  return html`<button type="button" class=${small ? 'small restart-server' : 'primary restart-server'} disabled=${busy}
    title="Restart agent-desk-web.service" onClick=${() => void restartWebServer()}>
    ${busy ? 'Restarting…' : 'Restart'}</button>`
}

/** The header's restart notice, with a Restart button when the page comes from the service. */
export function CodeNotice() {
  const text = ui.server?.code
  if (!text) {
    return null
  }
  return html`<span class="code-notice warning" role="status">${text}${asService() ? html` <${RestartButton} small />`
    : ' Stop it in its terminal and start it again.'}</span>`
}

/** The header's Server button, which opens the dialog. */
export function ServerButton() {
  if (!ui.server) {
    return null
  }
  return html`<button type="button" aria-pressed=${String(ui.webServer.open)} title=${asService()
    ? 'Show the web server\'s log, or restart it' : 'The web server runs in a terminal'}
    onClick=${() => void openWebServer()}>Server</button>`
}

/** The journal's lines, which follow the newest line while the box is scrolled to its end. */
export function WebLog() {
  const box = useRef(null)
  const stick = useRef(true)
  const view = ui.webServer
  useEffect(() => {
    if (stick.current && box.current) {
      box.current.scrollTop = box.current.scrollHeight
    }
  })
  return html`<pre class="web-log" ref=${box} tabindex="0" aria-label="The web server's log" onScroll=${event => {
    const el = event.currentTarget
    stick.current = el.scrollHeight - el.scrollTop - el.clientHeight < 8
  }}>${view.lines.length > 0 ? view.lines.join('\n') : view.read ? 'The log has no lines yet.'
    : 'Reading the log…'}</pre>`
}

/** The dialog's content: the service's log and Restart, or where a server in a terminal keeps them. */
export function ServerSheet() {
  const view = ui.webServer
  if (!asService()) {
    return html`<div class="server-sheet">
      <h2>Web server</h2>
      <p>The web server runs in a terminal, from <code>agent-desk web run</code> or <code>just run</code>. Its log
        prints there. To restart it, stop it there and start it again.</p>
      <div class="server-buttons"><button type="button" onClick=${closeWebServer}>Close</button></div>
    </div>`
  }
  return html`<div class="server-sheet">
    <h2>Web server</h2>
    <p>It runs as <code>agent-desk-web.service</code>. The log shows its last lines and adds new ones while this stays
      open.</p>
    <${WebLog} />
    ${view.error ? html`<p class="server-error" role="alert">Couldn't read the log: ${view.error}.</p>` : null}
    ${view.restart ? html`<p class="muted" role="status">${restartStatus()}</p>` : null}
    <div class="server-buttons">
      <button type="button" onClick=${closeWebServer}>Close</button>
      <${RestartButton} />
    </div>
  </div>`
}

/**
 * The Server dialog over the page while it's open, with Close focused. Escape or a click outside it closes it, and keys
 * stay inside it, so the page's own keys wait until it closes.
 */
export function ServerDialog() {
  const dialog = useRef(null)
  useEffect(() => {
    dialog.current.showModal()
    dialog.current.querySelector('.server-buttons button')?.focus()
  }, [])
  return html`<dialog ref=${dialog} class="server-dialog" aria-label="Web server"
    onCancel=${event => {
      event.preventDefault()
      closeWebServer()
    }}
    onKeyDown=${event => event.stopPropagation()}
    onClick=${event => event.target === dialog.current && closeWebServer()}><${ServerSheet} /></dialog>`
}
