// The list, Runners sidebar, card detail, History column, and hovercards share these display helpers.
import { html, useEffect, useLayoutEffect, useRef, useState } from './vendor/preact-htm.js'
import { clickedItem, deskOf, draw, PROJECT_HUES, toggleSide, ui, visit } from './app-state.js'

/**
 * A project's hue, as the index of its --project-<n> color in app.css, by its place on the page: the first six
 * projects each take their own, and later ones repeat them. A project the page doesn't list has none, as -1.
 */
export function hueOf(desk) {
  const index = (ui.server?.desks ?? []).findIndex(one => one.id === desk)
  return index < 0 ? -1 : index % PROJECT_HUES
}

/**
 * A button waiting for its confirm: `button` stays in its place, pressed, and `children`, the Confirm and Cancel
 * buttons, open in a popover under it, so the buttons beside it keep their places. The popover lines up with the
 * button's left edge, or with its right edge when the left would carry it past the card panel's.
 */
export function Confirming({ button, children }) {
  const pop = useRef(null)
  useLayoutEffect(() => {
    const box = pop.current
    const edge = (box.closest('.detail') ?? document.documentElement).getBoundingClientRect().right
    box.classList.toggle('end', box.getBoundingClientRect().right > edge)
  }, [])
  return html`<span class="confirm">${button}<span class="confirm-pop" ref=${pop}>${children}</span></span>`
}

/** An X that closes the card panel, a view in its place, or a sidebar, with `title` naming the key that does it too. */
export function CloseButton({ title, onClick }) {
  return html`<button type="button" class="close-detail" title=${title} aria-label="Close" onClick=${onClick}>
    <svg viewBox="0 0 16 16" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.5"
      stroke-linecap="round" aria-hidden="true"><path d="M4 4l8 8M12 4l-8 8" /></svg></button>`
}

/** The toasts in the page's bottom right corner, each with its tone as a class that colors its left edge. */
export function Toasts() {
  return html`<div class="toasts" aria-live="polite">${ui.toasts.map(one => html`<div class="toast ${one.tone}"
    key=${one.id}>${one.text}</div>`)}</div>`
}

// The key that shows or hides each sidebar, which app.js handles.
const SIDE_KEYS = { runners: '\\', history: 'h', chat: '`', github: 'g' }

/** The X at the right end of sidebar `side`'s head, which hides it as its header button and its key do. */
export function SideClose({ side }) {
  return html`<${CloseButton} title=${`Close (${SIDE_KEYS[side]})`}
    onClick=${() => { toggleSide(side); draw() }} />`
}

export function Chip({ desk }) {
  const hue = hueOf(desk)
  const title = deskOf(desk)?.title ?? desk
  return html`<span class=${hue < 0 ? 'chip' : `chip project-${hue}`}>${title}</span>`
}

/** Stop number clicks from reaching the card row, which has its own click handler. */
export function Numbers({ issue, pr, issueUrl, prUrl }) {
  const follow = event => {
    event.stopPropagation()
    const item = clickedItem(event, event.currentTarget.href)
    if (item) {
      event.preventDefault()
      void visit(item.desk, item.number)
    }
  }
  const link = (href, title, cls, text) => (href
    ? html`<a class=${cls} href=${href} target="_blank" rel="noopener" title=${title} onClick=${follow}>${text}</a>`
    : html`<span class=${cls}>${text}</span>`)
  return html`<span class="num">
    ${issue !== undefined ? link(issueUrl, `Show issue #${issue}`, undefined, `#${issue}`) : null}
    ${issue !== undefined && pr !== undefined ? html`<span class="arrow">→</span>` : null}
    ${pr !== undefined ? link(prUrl, `Show PR #${pr}`, 'pr', `#${pr}`) : null}
  </span>`
}

// Each icon's strokes on a 16-pixel square, drawn in the color of the text around it, after GitHub's octicons.
const ICONS = {
  issue: html`<circle cx="8" cy="8" r="6.25" /><circle cx="8" cy="8" r="1.25" fill="currentColor" stroke="none" />`,
  pr: html`<circle cx="4" cy="3.5" r="1.75" /><circle cx="4" cy="12.5" r="1.75" /><circle cx="12" cy="12.5" r="1.75" />
    <path d="M4 5.25v5.5M12 10.75V6.5a2 2 0 0 0-2-2H7M8.75 2.75 7 4.5l1.75 1.75" />`,
  merged: html`<circle cx="4" cy="3.5" r="1.75" /><circle cx="4" cy="12.5" r="1.75" /><circle cx="12" cy="9" r="1.75" />
    <path d="M4 5.25v5.5M4 5.25c0 2.5 2.5 3.75 6.25 3.75" />`,
  closed: html`<circle cx="8" cy="8" r="6.25" /><path d="M5.5 8.25 7.25 10l3.25-3.75" />`,
  failed: html`<circle cx="8" cy="8" r="6.25" /><path d="M5.75 5.75l4.5 4.5M10.25 5.75l-4.5 4.5" />`,
  stopped: html`<circle cx="8" cy="8" r="6.25" /><path d="M6.5 5.5v5M9.5 5.5v5" />`,
  working: html`<circle cx="8" cy="8" r="6.25" /><circle cx="8" cy="8" r="3" fill="currentColor" stroke="none" />`,
  waiting: html`<circle cx="8" cy="8" r="6.25" /><path d="M8 4.75V8l2.25 1.5" />`,
  blocked: html`<circle cx="8" cy="8" r="6.25" /><path d="M3.6 3.6l8.8 8.8" />`,
  refresh: html`<path d="M13.25 8a5.25 5.25 0 1 1-1.54-3.71l1.54 1.46" /><path d="M13.25 2.5v3.25H10" />`,
  idea: html`<path d="M8 1.75a4.25 4.25 0 0 0-2.5 7.7v1.8h5v-1.8A4.25 4.25 0 0 0 8 1.75zM6 13.75h4" />`,
  backlog: html`<rect x="2" y="2.75" width="12" height="3.5" rx="0.75" />
    <path d="M3.25 6.25v6.5a1 1 0 0 0 1 1h7.5a1 1 0 0 0 1-1v-6.5M6.5 9h3" />`,
  trash: html`<path d="M6.25 1.75h3.5M2.75 4h10.5M4.25 4l.6 8.8a1.25 1.25 0 0 0 1.25 1.2h3.8a1.25 1.25 0 0 0 1.25-1.2l.6-8.8
    M6.75 6.75v4.5M9.25 6.75v4.5" />`,
}

export function Icon({ name, tone }) {
  return html`<svg class=${`icon ${tone}`} viewBox="0 0 16 16" width="16" height="16" fill="none"
    stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"
    aria-hidden="true">${ICONS[name]}</svg>`
}

export function iconOf(card) {
  if (card.chore) {
    return ['waiting', 'attention']
  }
  if (card.stage === 'needs') {
    return { review: ['pr', 'open'], conflicts: ['pr', 'danger'], failing: ['pr', 'danger'], draft: ['pr', 'muted'],
      stopped: ['stopped', 'attention'], failed: ['failed', 'danger'], 'timed out': ['stopped', 'attention'],
      merged: ['closed', 'done'] }[card.state]
      ?? ['issue', 'open']
  }
  if (card.stage === 'merging' && card.state === 'stopped') {
    return ['stopped', 'attention']
  }
  return { working: ['working', 'runners'], merging: ['pr', 'merging'], queued: ['waiting', 'attention'], design: ['issue', 'design'],
    blocked: ['blocked', 'muted'], open: ['issue', 'open'], backlog: ['backlog', 'backlog'],
    idea: ['idea', 'ideas'], merged: ['merged', 'done'] }[
    card.stage] ?? ['issue', 'open']
}

/** Use GitHub's default label gray for names absent from the project. */
export function labelOf(desk, name) {
  return { name, color: deskOf(desk)?.labels?.[name] ?? 'ededed' }
}

// The labels a card in the list leaves off, since its group says as much.
const FLOW_LABELS = new Set(['agent-ready', 'in-progress', 'waiting', 'needs-design', 'idea', 'backlog'])

/**
 * A card's or runner's labels beside its title, in their GitHub colors, then its note. A note that names a label, as
 * `serial` and `on hold` do, shows as that label.
 */
export function tagsOf(desk, labels = [], note, { noteApart = false } = {}) {
  const noteLabel = labelNamed(desk, note)
  const shown = labels.filter(name => !FLOW_LABELS.has(name))
  const names = noteLabel && !shown.includes(noteLabel) ? [...shown, noteLabel] : shown
  return [...names.map(name => html`<${Label} key=${name} label=${labelOf(desk, name)} />`),
    note && !noteLabel && !noteApart ? html`<span class="note" key="note">${note}</span>` : null]
}

/** The label a note names, as `on hold` names `on-hold`, when the project has one; or null. */
export function labelNamed(desk, note) {
  const named = note?.replace(/ /g, '-')
  return named && deskOf(desk)?.labels?.[named] !== undefined ? named : null
}

/** The width of the list's project column: the longest project title, with room for the chip's border. */
export function chipWidth() {
  return Math.max(0, ...(ui.server?.desks ?? []).map(desk => desk.title.length)) + 3
}

/**
 * A label in its GitHub color. The label hands its color to app.css as red, green, and blue and as hue, saturation, and
 * lightness, and app.css draws it as GitHub does in each theme.
 */
export function Label({ label }) {
  const value = parseInt(label.color, 16)
  const [r, g, b] = [value >> 16, (value >> 8) & 255, value & 255]
  const [high, low] = [Math.max(r, g, b) / 255, Math.min(r, g, b) / 255]
  const l = (high + low) / 2
  const chroma = high - low
  const sat = chroma === 0 ? 0 : chroma / (1 - Math.abs(2 * l - 1))
  const hue = chroma === 0 ? 0 : high === r / 255 ? 60 * (((g - b) / 255 / chroma + 6) % 6)
    : high === g / 255 ? 60 * ((b - r) / 255 / chroma + 2) : 60 * ((r - g) / 255 / chroma + 4)
  return html`<span class="label" style=${{ '--label-r': r, '--label-g': g, '--label-b': b,
    '--label-h': Math.round(hue), '--label-s': Math.round(sat * 100), '--label-l': Math.round(l * 100) }}>
    ${label.name}</span>`
}

// The labels the New Issue picker never offers: Agent-Ready, which hands the issue to an agent, and in-progress, which
// a run sets as it claims an issue.
export const UNOFFERED = new Set(['agent-ready', 'in-progress'])
// The labels the detail view's picker never offers to add: UNOFFERED, and the other labels the store keeps as an
// issue's workflow state in place of a label. The card's buttons and the agent's runs move those, and item-edit.ts
// refuses them, except to take needs-design off an issue in that state.
export const STATE_LABELS = new Set([...UNOFFERED, 'waiting', 'needs-design', 'on-hold'])

export function offeredLabels(projectLabels, picked, left = UNOFFERED) {
  return [...new Set([...Object.keys(projectLabels ?? {}), ...picked])].filter(name => !left.has(name))
    .sort((a, b) => a.localeCompare(b))
}

/** `titles` holds what a label's button says on hover, by the label's name. */
export function LabelPicker({ desk, picked, left, titles, typed, disabled, onToggle, onType, onAdd, onKeyDown }) {
  const names = offeredLabels(deskOf(desk)?.labels, picked, left)
  return html`<div class="label-picker" onKeyDown=${onKeyDown}>
    ${names.length > 0 ? html`<div class="labels">${names.map(name => html`<button type="button" key=${name}
      class="label-pick" aria-pressed=${String(picked.includes(name))} title=${titles?.[name]} disabled=${disabled}
      onClick=${() => onToggle(name)}><${Label} label=${labelOf(desk, name)} /></button>`)}</div>`
      : html`<p class="muted">This project has no labels yet.</p>`}
    <div class="label-new">
      <input type="text" placeholder="New label" aria-label="New label" value=${typed} disabled=${disabled}
        onInput=${event => onType(event.target.value)}
        onKeyDown=${event => {
          if (event.key === 'Enter' && !event.ctrlKey && !event.metaKey) {
            event.preventDefault()
            onAdd()
          }
        }} />
      <button type="button" class="small" disabled=${disabled} onClick=${onAdd}>Add</button>
    </div>
  </div>`
}

/**
 * A body's HTML, kept to what a description shows: the server's renderer cleans it already, and this drops anything
 * that runs code or leaves for an address other than a web page, the server's own picture route, or a link on the
 * page, besides.
 */
export function clean(markup) {
  const doc = new DOMParser().parseFromString(markup, 'text/html')
  doc.querySelectorAll('script, style, iframe, object, embed, form, link, meta, base, frame, frameset')
    .forEach(node => node.remove())
  for (const node of doc.body.querySelectorAll('*')) {
    for (const { name, value } of [...node.attributes]) {
      const lower = name.toLowerCase()
      const address = ['href', 'src', 'action', 'formaction', 'xlink:href', 'poster'].includes(lower)
      if (lower.startsWith('on') || lower === 'style' || lower === 'srcset'
        || (address && !/^(https?:|\/api\/asset[?/]|#)/i.test(value.trim()))) {
        node.removeAttribute(name)
      }
    }
    if (node.tagName === 'A') {
      node.setAttribute('target', '_blank')
      node.setAttribute('rel', 'noopener')
    }
  }
  return doc.body.innerHTML
}

/**
 * The picture a click on a body opens in the viewer: a plain left click on a picture the renderer wrapped in a link to
 * itself, as `image` in markdown.ts writes it. A click with a modifier key, or with another button, goes to the browser,
 * which opens the link in a new tab or window.
 */
export function viewedPicture(event) {
  if (event.defaultPrevented || event.button !== 0 || event.ctrlKey || event.metaKey || event.shiftKey
    || event.altKey) {
    return null
  }
  const link = event.target?.closest?.('a.picture-link')
  return link?.querySelector('img') ? pictureOf(link) : null
}

/** What the viewer shows of the picture `link` wraps, with the link. */
function pictureOf(link) {
  const picture = link.querySelector('img')
  return { link, src: picture.getAttribute('src'), alt: picture.getAttribute('alt') ?? '' }
}

/** Opens the picture `event` clicked in the viewer through `show`, in place of following its link. */
export function openPicture(event, show) {
  const picture = viewedPicture(event)
  if (picture) {
    event.preventDefault()
    show(picture)
  }
}

/**
 * Every picture the viewer steps through from the one `link` wraps, in page order: those in the item's open tab, across
 * its description and comments, or in the same body when it shows outside an item's page. A picture the page hides, as
 * in a closed <details>, isn't one of them.
 */
export function picturesAround(link) {
  const within = link.closest('.gh-main') ?? link.closest('.markdown')
  return [...within.querySelectorAll('a.picture-link')]
    .filter(one => one === link || (one.querySelector('img') && one.checkVisibility()))
    .map(pictureOf)
}

/** The index `by` pictures after `at` of `count`, going around from the last to the first and back. */
export function stepped(count, at, by) {
  return (at + by + count) % count
}

/**
 * A key pressed in the viewer. Left and Right go to the previous and next picture through `step`. With a modifier key
 * they stay the browser's, as Alt+Left goes back. No key reaches the page's own keys.
 */
export function onViewerKey(event, step) {
  event.stopPropagation()
  const by = event.key === 'ArrowLeft' ? -1 : event.key === 'ArrowRight' ? 1 : 0
  if (by !== 0 && !event.ctrlKey && !event.metaKey && !event.shiftKey && !event.altKey) {
    event.preventDefault()
    step(by)
  }
}

/** The viewer's buttons to the previous and next of `count` pictures, which go there through `step`; none for one. */
export function PictureArrows({ count, step }) {
  if (count < 2) {
    return null
  }
  return [['previous', -1, 'Previous picture (←)', 'M10 3l-5 5 5 5'], ['next', 1, 'Next picture (→)', 'M6 3l5 5-5 5']]
    .map(([side, by, title, path]) => html`<button type="button" key=${side} class=${`picture-arrow ${side}`}
      title=${title} aria-label=${title} onClick=${() => step(by)}>
      <svg viewBox="0 0 16 16" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.5"
        stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d=${path} /></svg></button>`)
}

/**
 * A picture over the page at its natural size, shrunk to fit the window. Left, Right, and the arrow buttons step
 * through the pictures around it. Escape, the close button, or a click outside the picture closes it and focuses the
 * link of the picture last shown, which scrolls the page there. Keys stay inside it, so the page's own keys, such as
 * Escape closing the issue, wait until it closes.
 */
function PictureViewer({ picture, onClose }) {
  const dialog = useRef(null)
  const [pictures] = useState(() => picturesAround(picture.link))
  const [at, setAt] = useState(() => pictures.findIndex(one => one.link === picture.link))
  useEffect(() => dialog.current.showModal(), [])
  const step = by => setAt(now => stepped(pictures.length, now, by))
  const shown = pictures[at]
  const closed = () => {
    onClose()
    shown.link.focus()
  }
  return html`<dialog ref=${dialog} class="picture-viewer" aria-label=${shown.alt || 'Picture'} onClose=${closed}
    onKeyDown=${event => onViewerKey(event, step)}
    onClick=${event => event.target === dialog.current && dialog.current.close()}>
    <img src=${shown.src} alt=${shown.alt} />
    <button type="button" class="picture-close" title="Close (Esc)" aria-label="Close"
      onClick=${() => dialog.current.close()}>
      <svg viewBox="0 0 16 16" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.5"
        stroke-linecap="round" aria-hidden="true"><path d="M4 4l8 8M12 4l-8 8" /></svg></button>
    <${PictureArrows} count=${pictures.length} step=${step} />
  </dialog>`
}

export function Markup({ markup, empty = 'No description provided.' }) {
  const [picture, setPicture] = useState(null)
  if (!markup.trim()) {
    return html`<p class="muted"><em>${empty}</em></p>`
  }
  return html`<div class="markdown" onClick=${event => {
    openPicture(event, setPicture)
    followAnchor(event)
  }}
    dangerouslySetInnerHTML=${{ __html: markup }} />
    ${picture ? html`<${PictureViewer} picture=${picture} onClose=${() => setPicture(null)} />` : null}`
}

/**
 * Follows a plain click on a link to a place in the conversation, as an answer comment's `#issue-body` links its
 * Decisions Needed section, by scrolling to it in place of opening a tab. A link to an item, `#<project>:<number>`,
 * goes to the page's own handler.
 */
function followAnchor(event) {
  const link = event.defaultPrevented ? null : event.target?.closest?.('a[href^="#"]')
  const anchor = link?.getAttribute('href').slice(1)
  if (anchor && /^[\w-]+$/.test(anchor)) {
    event.preventDefault()
    scrollToAnchor(link, anchor)
  }
}

/** Scrolls the conversation around `from` to the element with `anchor`: a Decisions Needed section, else a comment. */
export function scrollToAnchor(from, anchor) {
  const timeline = from.closest('.timeline')
  const target = timeline?.querySelector(`.decisions[data-anchor="${anchor}"]`)
    ?? timeline?.querySelector(`[data-anchor="${anchor}"]`)
  target?.scrollIntoView({ block: 'start', behavior: 'smooth' })
}

/** What a comment's 👀 says: that the agent picked the comment up in run `run`. */
function reactionTitle(run) {
  return `The agent picked this up in run ${run}.`
}

/**
 * The 👀 under a comment that sent work to the agent once the dispatcher asked for its run, as the GitHub agent
 * workflow's reaction showed it; nothing under any other comment.
 */
export function Reaction({ run }) {
  if (run === undefined) {
    return null
  }
  const said = reactionTitle(run)
  return html`<div class="reactions"><span class="reaction" role="img" title=${said} aria-label=${said}>👀</span></div>`
}

/** How many --avatar-<n> colors app-detail.css defines. */
const AVATAR_HUES = 8

/**
 * An author's circle: the first letter or digit of their login, uppercased, or ? for a login with neither, and the
 * index of its --avatar-<n> color, which an FNV-1a hash of the login picks, so a login keeps its color everywhere.
 */
export function avatarOf(login) {
  const initial = /[\p{L}\p{N}]/u.exec(login)?.[0].toUpperCase() ?? '?'
  let hash = 0x811c9dc5
  for (const char of login) {
    hash = Math.imul(hash ^ char.codePointAt(0), 0x01000193)
  }
  return { initial, hue: (hash >>> 0) % AVATAR_HUES }
}

export function authorName(person) {
  return person.posting?.model ?? person.login
}

export function PostingFooter({ person }) {
  const posting = person.posting
  return posting ? html`<div class="posting-footer muted">
    <small>${`Posted by ${posting.model} with agent-desk v${posting.version}`}</small>
  </div>` : null
}

/** The name the person at the page gave, for their own posts as `you`, or null for anyone else or no name. */
export function givenName(person) {
  return person.login === 'you' ? person.name ?? ui.server?.me?.name ?? null : null
}

const PROVIDER_MARKS = { anthropic: '/anthropic.svg', openai: '/openai.svg' }

/**
 * A provider mark, agent-desk's own icon for what the desk posts, or an author's initial, hidden from screen readers
 * since their name follows it.
 */
export function Avatar({ person, size = 40 }) {
  if (person.login === 'desk') {
    return html`<span class="avatar avatar-desk" aria-hidden="true" style=${{ width: size, height: size }}>
      <img src="/favicon.svg" alt="" />
    </span>`
  }
  const provider = person.posting?.provider
  if (Object.hasOwn(PROVIDER_MARKS, provider)) {
    return html`<span class=${`avatar avatar-provider avatar-${provider}`} aria-hidden="true"
      style=${{ width: size, height: size }}>
      <img src=${PROVIDER_MARKS[provider]} alt="" />
    </span>`
  }
  // The person at the page keeps their own color when they give a name, and shows its first letter.
  const { hue } = avatarOf(authorName(person))
  const { initial } = avatarOf(givenName(person) ?? authorName(person))
  const style = { width: `${size}px`, height: `${size}px`, fontSize: `${Math.round(size * 0.45)}px` }
  return html`<span class=${`avatar avatar-${hue}`} aria-hidden="true" style=${style}>${initial}</span>`
}

/**
 * How long a review's runs worked, as its sidebar's Time Worked shows it, such as `1h 12m over 3 runs`, or the
 * duration alone for one run; null without runs. Each run counts from its start to its end, and one still working to
 * `now`. A duration reads `<1m` under a minute, minutes under an hour, and hours and minutes from there.
 */
export function timeWorked(runs, now = Date.now()) {
  if (!runs?.length) {
    return null
  }
  const ms = runs.reduce((sum, run) => sum
    + Math.max(0, (run.endedAt ? Date.parse(run.endedAt) : now) - Date.parse(run.startedAt)), 0)
  const minutes = Math.floor(ms / 60_000)
  const duration = minutes < 1 ? '<1m' : minutes < 60 ? `${minutes}m`
    : `${Math.floor(minutes / 60)}h ${minutes % 60}m`
  return runs.length === 1 ? duration : `${duration} over ${runs.length} runs`
}
