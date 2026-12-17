// Run with: node --test web/
import assert from 'node:assert/strict'
import { afterEach, test } from 'node:test'

import { helpSections, onHelpKey, REVIEW, SECTIONS } from './app-help.js'
import { REVIEW_KEYS } from './app-review.js'
import { drawWith, KEYS, ui } from './app-state.js'

drawWith(() => undefined)

afterEach(() => {
  ui.help = false
})

// A keydown on the dialog with `key`, which records whether the handler stopped it or prevented its default.
function keydown(key: string) {
  const event = { key, target: {}, stopped: false, prevented: false,
    stopPropagation() { event.stopped = true }, preventDefault() { event.prevented = true } }
  return event
}

// The names SECTIONS gives the action keys, each card action's by itself and each review button's after REVIEW.
const named = SECTIONS.flatMap(([, rows]) => rows.filter(row => typeof row === 'string'))

test('every action key names its section, once, and every named action has a key', () => {
  const actions = [...Object.keys(KEYS), ...Object.keys(REVIEW_KEYS).map(action => `${REVIEW}${action}`)]
  for (const action of actions) {
    assert.equal(named.filter(one => one === action).length, 1, `${action} has one row in SECTIONS`)
  }
  assert.deepEqual(named.filter(one => !actions.includes(one)), [], 'every row in SECTIONS names a key')
})

test('no two rows in the dialog show the same key, and every row says what its key does', () => {
  const rows = helpSections().flatMap(([, rows]) => rows)
  const keys = rows.map(([key]) => key)
  assert.deepEqual(keys.filter((key, at) => keys.indexOf(key) !== at), [], 'keys shown twice')
  for (const [key, what] of rows) {
    assert.ok(typeof key === 'string' && key !== '', `a row shows a key: ${what}`)
    assert.ok(typeof what === 'string' && what !== '', `${key} says what it does`)
  }
})

test('the dialog shows its sections in order, each with its keys in order', () => {
  assert.deepEqual(helpSections().map(([title, rows]) => [title, rows.map(([key]) => key)]), [
    ['Move Around', ['/', 'j / ↓', 'k / ↑', '← / →', 'o / Enter', '1-9', '-', '+ / =']],
    ['Issues', ['a', 's', 'z', 'e', 'v', 'n', 'b', 'u', 'q', 'c']],
    ['Order', ['[', ']', '{', '}']],
    ['Runs', ['r', 't', 'd', 'x', 'w', '!']],
    ['Reviews', ['m', 'f', 'p', 'l']],
    ['Panels', ['\\', 'h', '`', 'g', 'i', '?']],
    ['Confirm and Cancel', ['y', 'Esc', 'Ctrl+Enter', 'A-Z']],
  ])
})

test('the moves\' keys say they work in Merging, in Queued, and in the five groups the list order sets', () => {
  const order = helpSections().find(([title]) => title === 'Order')?.[1]
  assert.deepEqual(order, [['[', 'Move Up, in Merging, Queued, Open, Blocked, Needs Design, Backlog, or Ideas'],
    [']', 'Move Down'], ['{', 'Move to Top'], ['}', 'Move to Bottom']])
})

test('c reads Close Issue, apart from the panel\'s X, and l reads Close Without Merging', () => {
  const rows = new Map(helpSections().flatMap(([, rows]) => rows))
  assert.equal(rows.get('c'), 'Close Issue')
  assert.equal(rows.get('l'), 'Close Without Merging')
})

test('the arrows\' row names the picture viewer beside the tabs', () => {
  const rows = new Map(helpSections().flatMap(([, rows]) => rows))
  assert.equal(rows.get('← / →'), 'Previous or Next Tab, or Picture While One Is Open')
})

test('keys pressed in the open dialog stop there, so the page under it never sees them', () => {
  ui.help = true
  for (const key of ['j', 'k', 'ArrowDown', KEYS.retry, 'y', 'Enter', 'Escape', 'i', '1']) {
    const event = keydown(key)
    onHelpKey(event)
    assert.ok(event.stopped, `${key} stops in the dialog`)
    assert.equal(ui.help, true, `${key} leaves the dialog open`)
    // Escape keeps its default, so the dialog's cancel closes it.
    assert.equal(event.prevented, false, `${key} keeps its default`)
  }
})

test('? pressed in the open dialog closes it', () => {
  ui.help = true
  const event = keydown('?')
  onHelpKey(event)
  assert.ok(event.stopped, '? stops in the dialog, so the page doesn\'t open it again')
  assert.equal(ui.help, false)
})
