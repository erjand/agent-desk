// Run with: node --test web/
import assert from 'node:assert/strict'
import { afterEach, test } from 'node:test'

import { MergingItem, span } from './app-merging.js'
import { ui } from './app-state.js'

afterEach(() => {
  ui.server = null
  ui.tab = 'all'
})

type Element = { type: unknown; props: Record<string, unknown> }

/** Each element under a drawn one, depth first, with its function components drawn in place. */
function drawn(node: unknown): Element[] {
  if (Array.isArray(node)) {
    return node.flatMap(drawn)
  }
  if (node === null || typeof node !== 'object') {
    return []
  }
  const element = node as Element
  return typeof element.type === 'function' ? drawn((element.type as (props: unknown) => unknown)(element.props))
    : [element, ...drawn(element.props?.children)]
}

/** The text an element holds, its children's included. */
function textOf(node: unknown): string {
  return Array.isArray(node) ? node.map(textOf).join('') : typeof node === 'string' || typeof node === 'number'
    ? String(node) : node && typeof node === 'object' ? textOf((node as Element).props?.children) : ''
}

/** A card's drawn row: its classes, and the text and the first element of each part by class. */
function row(card: object) {
  ui.tab = 'game'
  const parts = drawn(MergingItem({ card: { id: 'game:60', desk: 'game', stage: 'merging', number: 60, pr: 61,
    title: 'Model rope', ...card }, selected: false }))
  const part = (name: string) => parts.find(one => String(one.props.class ?? '').split(' ')[0] === name)
  return { classes: String(parts[0]?.props.class), part, text: (name: string) => textOf(part(name)) }
}

const since = (minutes: number) => new Date(Date.now() - minutes * 60_000 - 5_000).toISOString()

test('a merging review shows its place, its timer, and its check\'s progress', () => {
  const shown = row({ note: '290/580 tests (3m)',
    merge: { rank: 1, state: 'merging', since: since(4), progress: 0.5 } })
  assert.equal(shown.classes, 'item merge-item merging first')
  assert.equal(shown.text('merge-rank'), '1')
  assert.equal(shown.text('merge-timer'), 'Merging 4m')
  assert.equal(shown.text('merge-note'), '290/580 tests (3m)')
  assert.deepEqual((drawn(shown.part('merge-bar'))[1]?.props.style), { width: '50%' })
  assert.equal(shown.part('merge-status')?.props.class, 'merge-status')
})

test('a review that only waits its turn takes one line, and a check past its usual time takes the warning tone', () => {
  const waits = row({ merge: { rank: 3, state: 'waiting', since: since(80) } })
  assert.equal(waits.classes, 'item merge-item waiting')
  assert.equal(waits.text('merge-timer'), 'Waiting 1h 20m')
  assert.equal(waits.part('merge-status'), undefined)
  const late = row({ note: 'checks running (21m)',
    merge: { rank: 2, state: 'waiting', progress: 1, late: true } })
  assert.equal(late.part('merge-status')?.props.class, 'merge-status late')
  assert.equal(late.part('merge-note')?.props.title, 'checks running (21m), longer than usual for this project')
  assert.equal(late.text('merge-timer'), 'Waiting')
})

test('a review the queue stopped on says Stopped, with no bar', () => {
  const stopped = row({ state: 'stopped', note: 'README.md uncommitted in the main checkout',
    merge: { rank: 1, state: 'waiting', since: since(12) } })
  assert.equal(stopped.classes, 'item merge-item stopped first')
  assert.equal(stopped.text('merge-timer'), 'Stopped 12m')
  assert.equal(stopped.part('merge-bar'), undefined)
})

test('a timer reads in minutes, then hours, then days', () => {
  const now = Date.parse('2026-12-15T12:00:00Z')
  assert.deepEqual(['2026-12-15T11:59:30Z', '2026-12-15T11:48:00Z', '2026-12-15T10:40:00Z', '2026-12-13T09:00:00Z']
    .map(one => span(one, now)), ['<1m', '12m', '1h 20m', '2d 3h'])
})
