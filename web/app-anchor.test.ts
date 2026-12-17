// Tests for holding the list's rows still across a redraw: rows that change above the row in view scroll the list,
// and a change above the list, such as the header growing, doesn't.
import assert from 'node:assert/strict'
import { test } from 'node:test'

import { holdList, listMarks } from './app-anchor.js'

type Row = { key: string, y: number, head?: boolean }

/**
 * A list whose box starts `top` pixels down the window and is 400 pixels tall, holding one group of rows. Each row sits
 * `y` pixels down the list's content, and the group's heading heads the group's box.
 */
function fakeList(rows: Row[], top: number) {
  const list = {
    top,
    scrollTop: 0,
    rows: [] as object[],
    getBoundingClientRect: () => ({ top: list.top, bottom: list.top + 400 }),
    querySelectorAll: () => list.rows,
  }
  const at = (y: number, height: number) => () => ({ top: list.top + y - list.scrollTop,
    bottom: list.top + y + height - list.scrollTop })
  const head = { dataset: { key: 'group:open' }, getBoundingClientRect: at(0, 30), matches: () => true }
  const box = { clientTop: 0, getBoundingClientRect: at(0, 1000), querySelector: () => head }
  const node = (row: Row) => row.head ? Object.assign(head, { closest: () => box })
    : { dataset: { key: row.key }, getBoundingClientRect: at(row.y, 40), matches: () => false, closest: () => box }
  list.rows = rows.map(node)
  return list
}

const ROWS: Row[] = [{ key: 'group:open', y: 0, head: true }, { key: 'a', y: 30 }, { key: 'b', y: 70 },
  { key: 'c', y: 110 }]

test('a header that grows above the list leaves the list at its top', () => {
  const list = fakeList(ROWS, 136)
  const marks = listMarks(list, null)
  list.top = 174
  holdList(list, marks)
  assert.equal(list.scrollTop, 0)
  list.top = 136
  holdList(list, listMarks(list, null))
  assert.equal(list.scrollTop, 0)
})

test('a row added above the first row in view scrolls the list by its height', () => {
  const list = fakeList(ROWS, 136)
  list.scrollTop = 70
  const marks = listMarks(list, null)
  const added = fakeList([ROWS[0], { key: 'new', y: 30 }, ...ROWS.slice(1).map(row => ({ ...row, y: row.y + 40 }))],
    174)
  added.scrollTop = 70
  holdList(added, marks)
  assert.equal(added.scrollTop, 110)
})

test('the row under the pointer holds still before the first row in view', () => {
  const list = fakeList(ROWS, 136)
  const hovered = list.rows[3]
  const marks = listMarks(list, hovered)
  assert.equal(marks[0].key, 'c')
  const added = fakeList([ROWS[0], { key: 'a', y: 30 }, { key: 'x', y: 70 }, { key: 'y', y: 110 }, { key: 'b', y: 150 },
    { key: 'c', y: 190 }], 136)
  holdList(added, marks)
  assert.equal(added.scrollTop, 80)
})
