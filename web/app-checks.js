// A review's Checks tab: each check's row with how it stands, and the check's log open under it until the row folds it.
// An open log of a check that still runs reads again every LOG_MS and follows its newest line.
import { html } from './vendor/preact-htm.js'
import { Icon } from './app-parts.js'
import { draw, LOG_MS, PREVIEW_MS, ui } from './app-state.js'

// The most lines an open check log shows, from its end; its Open Raw link shows the whole log.
export const CHECK_LOG_LINES = 600

function checkTone(check) {
  return ['success', 'neutral', 'skipped'].includes(check.state) ? 'open'
    : ['failure', 'error', 'timed_out', 'cancelled', 'action_required', 'startup_failure'].includes(check.state)
      ? 'danger' : 'attention'
}

/** Whether a check waits to run or runs, so its open log reads again every LOG_MS. */
export function checkRuns(check) {
  return check.state === 'queued' || check.state === 'in_progress'
}

/** Whether the check's log shows under its row: a check with a log URL shows it until the person folds it. */
export function checkOpen(check) {
  return check.url !== undefined && !ui.checkClosed.has(check.url)
}

/** Whether review `pr` has a check that still runs with its log open, which keeps the review and the log reading. */
export function followsChecks(pr) {
  return pr?.checks?.some(check => checkOpen(check) && checkRuns(check)) ?? false
}

/** A check log's text as its last CHECK_LOG_LINES lines, and the count of earlier lines it leaves out. */
export function tailOf(text) {
  const lines = text === '' ? [] : text.replace(/\n$/, '').split('\n')
  const cut = Math.max(0, lines.length - CHECK_LOG_LINES)
  return { lines: lines.slice(cut), cut }
}

/** Folds the open log of the check at `url`, or opens it again under its row, following its newest line. */
export function toggleCheck(url) {
  if (ui.checkClosed.has(url)) {
    ui.checkClosed.delete(url)
    ui.checkStick.set(url, true)
  } else {
    ui.checkClosed.add(url)
  }
  draw()
}

/**
 * The log of the check at `url`: read when first shown, again every LOG_MS while the check runs, again once when it
 * stops running, which catches its last lines, and after that once PREVIEW_MS old.
 */
function checkLogOf(url, live) {
  const kept = ui.checkLogs.get(url)
  const stale = Date.now() - (kept?.at ?? 0) > (live ? LOG_MS : PREVIEW_MS) || (kept?.live && !live)
  if (kept === undefined || (kept.status !== 'loading' && stale)) {
    ui.checkLogs.set(url, { status: 'loading', at: Date.now(), data: kept?.data, live })
    void (async () => {
      try {
        const res = await fetch(url)
        ui.checkLogs.set(url, res.ok ? { status: 'ready', at: Date.now(), data: tailOf(await res.text()), live }
          : { status: 'none', at: Date.now(), live })
      } catch {
        ui.checkLogs.set(url, { status: 'error', at: Date.now(), data: kept?.data, live })
      }
      draw()
    })()
  }
  return ui.checkLogs.get(url)
}

/** A check's open log under its row, with a Live badge while the check runs and a link to the whole log. */
export function CheckLog({ check }) {
  const live = checkRuns(check)
  const kept = checkLogOf(check.url, live)
  const log = kept.data
  return html`<div class="check-log-box">
    <div class="check-log-head">
      ${live ? html`<span class="live">Live</span>` : null}
      <a class="raw" href=${check.url} target="_blank" rel="noopener">Open Raw</a>
    </div>
    ${log ? html`<pre class="check-log" data-url=${check.url} onScroll=${event => {
      const pre = event.currentTarget
      ui.checkStick.set(check.url, pre.scrollHeight - pre.scrollTop - pre.clientHeight < 24)
    }}>${log.cut > 0 ? html`<span class="log-cut">${log.cut.toLocaleString()} earlier line${log.cut === 1 ? '' : 's'
      } left out. Open Raw shows the whole log.</span>${'\n'}` : null}${log.lines.join('\n')}</pre>`
      : html`<p class=${kept.status === 'error' ? 'check-log-note error' : 'check-log-note muted'}>${
        kept.status === 'none' ? 'The check has written no log yet.'
        : kept.status === 'error' ? 'Couldn\'t read the check\'s log.' : 'Reading the check\'s log…'}</p>`}
  </div>`
}

/**
 * A PR's checks, each row with how it stands, and which attempt it was when the check got two. A row with a log folds
 * or opens the log under it.
 */
export function Checks({ pr }) {
  return html`<div class="box">${pr.checks.length === 0 ? html`<div class="empty">No checks ran.</div>`
    : pr.checks.map(check => {
      const open = checkOpen(check)
      const tone = checkTone(check)
      const key = `${check.name}:${check.attempt ?? 1}`
      const parts = html`<${Icon} name=${tone === 'open' ? 'closed' : tone === 'danger' ? 'failed' : 'waiting'}
          tone=${tone} /><strong>${check.name}</strong>
        ${check.attempt ? html`<span class="muted">attempt ${check.attempt}</span>` : null}
        <span class="muted">${check.state.replace(/_/g, ' ')}</span>`
      return [check.url ? html`<button type="button" class="box-row check-row" key=${key}
          aria-expanded=${String(open)} onClick=${() => toggleCheck(check.url)}>
          <span class="caret">${open ? '▾' : '▸'}</span>${parts}
        </button>`
        : html`<div class="box-row check-row" key=${key}><span class="caret"></span>${parts}</div>`,
        open ? html`<${CheckLog} key=${`${key}:log`} check=${check} />` : null]
    })}</div>`
}
