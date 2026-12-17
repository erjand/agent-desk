// The Dependencies section's Edit on an open issue's page: its blockers, each with a Remove button, a box that adds a
// blocker by number, and its parent, with a box that sets it and a Clear button. Each change posts to /api/links,
// which writes it through the store's `issue edit` and answers with the issue's relations after.
import { html } from './vendor/preact-htm.js'
import { editKey } from './app-edit.js'
import { deskOf, draw, post, toast, ui } from './app-state.js'

/** The key of issue `number`'s Dependencies edit in ui.edits, and with `box`, of the number typed in that box. */
function linksKey(desk, number, box) {
  return `${editKey(desk, number, 'links')}${box ? `:${box}` : ''}`
}

/** Whether the Dependencies section shows its Edit on issue `number`. */
export function editingLinks(desk, number) {
  return ui.edits.has(linksKey(desk, number))
}

/** Opens the Dependencies section's Edit on an issue, or closes it and forgets the numbers typed in its boxes. */
export function toggleLinks(desk, number) {
  const key = linksKey(desk, number)
  if (ui.edits.delete(key)) {
    ui.drafts.delete(linksKey(desk, number, 'blocker'))
    ui.drafts.delete(linksKey(desk, number, 'parent'))
  } else {
    ui.edits.set(key, { status: 'ready' })
  }
  draw()
}

/** The issue number typed in a box, with or without its #, or null for anything else. */
export function typedNumber(text) {
  const found = /^\s*#?(\d+)\s*$/.exec(text ?? '')
  return found && Number(found[1]) > 0 ? Number(found[1]) : null
}

/**
 * Changes issue `number`'s links through /api/links, as `change` names them in `addBlockedBy`, `removeBlockedBy`, or
 * `parent`, a number or null, and on success hands the relations the server answered with to `saved`. One write at a
 * time: the boxes wait while one runs. A change the server refuses changes nothing, and the toast gives the reason
 * after the project's name. Returns whether the store took it.
 */
export async function writeLinks(desk, number, change, saved) {
  const edit = ui.edits.get(linksKey(desk, number))
  if (edit?.status !== 'ready') {
    return false
  }
  edit.status = 'saving'
  draw()
  const sent = await post('/api/links', { desk, number, ...change }, deskOf(desk)?.title ?? desk)
  edit.status = 'ready'
  if (!sent) {
    draw()
    return false
  }
  saved(sent)
  return true
}

/**
 * Sends the number typed in box `box`, `blocker` or `parent`, as the change `changeOf` makes of it, and empties the
 * box once the store has it. A box that doesn't hold an issue number sends nothing and says so.
 */
async function sendTyped(desk, number, box, changeOf, saved) {
  const key = linksKey(desk, number, box)
  const typed = typedNumber(ui.drafts.get(key))
  if (typed === null) {
    toast('Type an issue number, such as 12.', 'error')
    return
  }
  if (await writeLinks(desk, number, changeOf(typed), saved)) {
    ui.drafts.delete(key)
    draw()
  }
}

/** The Dependencies section's Edit or Done button on issue `number`. */
export function LinksButton({ desk, number }) {
  const open = editingLinks(desk, number)
  return html`<button type="button" class="small" aria-expanded=${String(open)}
    aria-label=${open ? `Close #${number}'s dependencies editor` : `Edit #${number}'s blockers and parent`}
    onClick=${() => toggleLinks(desk, number)}>${open ? 'Done' : 'Edit'}</button>`
}

/** A box for an issue number with its button, which sends the number on the button or Enter. */
function NumberBox({ desk, number, box, label, button, disabled, send }) {
  const key = linksKey(desk, number, box)
  return html`<div class="label-new">
    <input type="text" inputmode="numeric" placeholder="Issue number" aria-label=${label} disabled=${disabled}
      value=${ui.drafts.get(key) ?? ''} onInput=${event => ui.drafts.set(key, event.target.value)}
      onKeyDown=${event => {
        if (event.key === 'Enter' && !event.ctrlKey && !event.metaKey) {
          event.preventDefault()
          send()
        }
      }} />
    <button type="button" class="small" disabled=${disabled} onClick=${send}>${button}</button>
  </div>`
}

/**
 * The Dependencies section's Edit on issue `number`, whose relations are `related`: each blocker with a Remove button
 * and a box that adds one, then the parent with a Clear button and a box that sets it. `saved` takes the relations
 * each change answers with. Esc closes it.
 */
export function LinksEdit({ desk, number, related, saved }) {
  const disabled = ui.edits.get(linksKey(desk, number))?.status === 'saving'
  const write = change => void writeLinks(desk, number, change, saved)
  return html`<div class="links-edit" onKeyDown=${event => {
    if (event.key === 'Escape') {
      event.preventDefault()
      event.stopPropagation()
      toggleLinks(desk, number)
    }
  }}>
    <h5>Blocked by</h5>
    ${related.blockedBy.length > 0 ? html`<ul class="links-list">${related.blockedBy.map(one => html`<li key=${one.ref}>
      <span class="links-title" title=${one.title}><span class="muted">${one.ref}</span> ${one.title}</span>
      <button type="button" class="small" disabled=${disabled} aria-label=${`Remove ${one.ref} from #${number}'s blockers`}
        onClick=${() => write({ removeBlockedBy: [one.number] })}>Remove</button></li>`)}</ul>`
      : html`<p class="muted">Nothing blocks it.</p>`}
    <${NumberBox} desk=${desk} number=${number} box="blocker" label="Add a blocker by its issue number" button="Add"
      disabled=${disabled} send=${() => void sendTyped(desk, number, 'blocker', blocker => ({ addBlockedBy: [blocker] }),
        saved)} />
    <h5>Parent</h5>
    ${related.parent ? html`<ul class="links-list"><li><span class="links-title" title=${related.parent.title}>
      <span class="muted">${related.parent.ref}</span> ${related.parent.title}</span>
      <button type="button" class="small" disabled=${disabled} aria-label=${`Clear #${number}'s parent`}
        onClick=${() => write({ parent: null })}>Clear</button></li></ul>`
      : html`<p class="muted">It isn't a sub-issue.</p>`}
    <${NumberBox} desk=${desk} number=${number} box="parent" label="Set the parent by its issue number" button="Set"
      disabled=${disabled} send=${() => void sendTyped(desk, number, 'parent', parent => ({ parent }), saved)} />
  </div>`
}
