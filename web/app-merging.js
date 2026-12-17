// Merging's rows, in the order their reviews merge. Each has its place in its project's merge queue, how long it has
// merged or waited, and under its title, what it waits on, with a bar for how far its running check got.
import { html } from './vendor/preact-htm.js'
import { dragClass, dragProps } from './app-drag.js'
import { noteOf, SubsBadge } from './app-item.js'
import { Chip, Numbers, tagsOf } from './app-parts.js'
import { select, ui } from './app-state.js'

const STATES = { merging: 'Merging', waiting: 'Waiting', stopped: 'Stopped' }

/** How long since `since`, as a timer shows it: `<1m`, `12m`, `1h 20m`, or `2d 3h`. */
export function span(since, now = Date.now()) {
  const minutes = Math.max(0, Math.floor((now - Date.parse(since)) / 60_000))
  const hours = Math.floor(minutes / 60)
  return minutes < 1 ? '<1m' : minutes < 60 ? `${minutes}m` : hours < 24 ? `${hours}h ${minutes % 60}m`
    : `${Math.floor(hours / 24)}d ${hours % 24}h`
}

/** A Merging card's row. A rail joins the places of one project's queue, and starts again at each project's first.
 * A row drags to a new place in its project's queue. */
export function MergingItem({ card, selected }) {
  const { rank, since, progress, late, ...merge } = card.merge ?? { state: 'waiting' }
  const state = card.state === 'stopped' ? 'stopped' : merge.state
  const note = noteOf(card)
  const tags = tagsOf(card.desk, card.labels, card.note, { noteApart: true })
  const classes = ['item', 'merge-item', state, rank === 1 ? 'first' : '', selected ? 'selected' : '',
    dragClass(card)]
  return html`<div role="option" class=${classes.filter(Boolean).join(' ')} aria-selected=${String(selected)}
    data-key=${card.id} ...${dragProps(card)} onClick=${() => select(card.id)}>
    <span class="merge-rank">${rank}</span>
    ${ui.tab === 'all' ? html`<span class="chip-cell"><${Chip} desk=${card.desk} /></span>` : null}
    <${Numbers} issue=${card.number !== card.pr ? card.number : undefined} pr=${card.pr} />
    <div class="merge-line">
      <span class="text" title=${card.title}>${card.title}</span>
      ${card.subs ? html`<${SubsBadge} card=${card} />` : null}
      <span class="tags">${tags}</span>
      <span class="merge-timer" title=${since ? `${STATES[state]} since ${new Date(since).toLocaleString()}` : null}>${
        STATES[state]}${since ? html` <b>${span(since)}</b>` : null}</span>
    </div>
    ${note ? html`<div class=${late ? 'merge-status late' : 'merge-status'}>
      ${progress === undefined ? null : html`<span class="merge-bar" aria-hidden="true"><span
        style=${{ width: `${Math.round(progress * 100)}%` }}></span></span>`}
      <span class="merge-note" title=${late ? `${note}, longer than usual for this project` : note}>${note}</span>
    </div>` : null}
  </div>`
}
