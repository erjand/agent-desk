// Run with: node --test web/
import assert from 'node:assert/strict'
import { afterEach, test } from 'node:test'

import { firstTab, ui } from './app-state.js'
import { History, toHistorySearch } from './app-history.js'

// The paths the page read, and the rows the stubbed server answers each read with.
const asked: string[] = []
let answer: { ok: boolean; rows: unknown[] } = { ok: true, rows: [] }
Object.assign(globalThis, {
  fetch: async (path: string) => {
    asked.push(path)
    if (path.startsWith('/api/hovercard')) {
      return { ok: true, status: 200, json: async () => ({ kind: 'pr', title: 'The merged PR', labels: [] }) }
    }
    const { ok, rows } = answer
    return { ok, status: ok ? 200 : 500, json: async () => ({ rows }) }
  },
})

afterEach(() => {
  ui.server = null
  ui.visiting = null
  ui.selected = null
  ui.tab = 'all'
  ui.history = { query: '', range: '24h', from: '', to: '', sort: { key: 'at', dir: 'desc' }, page: 0, read: null }
  asked.length = 0
  answer = { ok: true, rows: [] }
})

// The text a drawn element holds, in order, with a space around each element's, since htm drops the space between
// tags.
type Drawn = { type?: unknown; props?: Record<string, unknown> } | string | number | null | undefined | boolean
  | Drawn[]
function textOf(node: Drawn): string {
  if (node === null || node === undefined || typeof node === 'boolean') {
    return ''
  }
  if (typeof node === 'string' || typeof node === 'number') {
    return String(node)
  }
  if (Array.isArray(node)) {
    return node.map(textOf).join('')
  }
  if (typeof node.type === 'function') {
    return textOf((node.type as (props: unknown) => Drawn)(node.props))
  }
  return ` ${textOf(node.props?.children as Drawn)} `
}
const squash = (text: string) => text.replace(/\s+/g, ' ').trim()

// The elements a drawn tree holds, with each component drawn, in order.
type Element = { type: string; props: Record<string, unknown> }
function elementsOf(node: Drawn): Element[] {
  if (node === null || node === undefined || typeof node !== 'object') {
    return []
  }
  if (Array.isArray(node)) {
    return node.flatMap(elementsOf)
  }
  if (typeof node.type === 'function') {
    return elementsOf((node.type as (props: unknown) => Drawn)(node.props))
  }
  return [node as Element, ...elementsOf(node.props?.children as Drawn)]
}
const textsOf = (node: Drawn, type: string) => elementsOf(node).filter(one => one.type === type)
  .map(one => squash(textOf(one.props.children as Drawn)))
// Each row's Item cell, top to bottom.
const titles = (node: Drawn) => elementsOf(node).filter(one => one.type === 'td' && one.props.class === 'title')
  .map(one => squash(textOf(one.props.children as Drawn)))
const totals = (node: Drawn) => squash(textOf(elementsOf(node).find(one => one.props.class === 'history-totals muted')
  ?.props.children as Drawn))
// Presses a heading's sort button, or Previous or Next, by its text.
function press(node: Drawn, text: string) {
  const button = elementsOf(node).find(one => one.type === 'button' && squash(textOf(one.props.children as Drawn))
    .replace(/ [▲▼]$/, '') === text)
  assert.ok(button, `no ${text} button`)
  ;(button.props.onClick as () => void)()
}

const desk = (id: string, title: string) => ({ id, title, repo: `org/${id}`, cards: [] })
const row = (number: number, title: string, at: string, more: Record<string, unknown> = {}) => ({
  kind: 'pr', desk: 'game', number, pr: number + 100, title, at, cost: 1, runs: 1,
  url: `https://github.com/org/game/pull/${number + 100}`, ...more })

/** The History column once its first read answered with `rows` for the projects `desks` names. */
async function drawn(rows: unknown[], desks = [desk('game', 'Game')]) {
  ui.server = { desks } as typeof ui.server
  answer = { ok: true, rows }
  History()
  await new Promise(resolve => setImmediate(resolve))
  return History()
}

test('the column reads the shown projects\' merges over the span and lists them newest first with their totals',
  async () => {
    const column = await drawn([
      row(1, 'Plant the seeds', '2026-11-16T08:00:00Z', { cost: 2.5, runs: 2 }),
      row(2, 'Water the garden', '2026-11-16T10:00:00Z', { cost: 4, runs: 1 }),
    ], [desk('game', 'Game'), desk('site', 'Site')])
    assert.equal(asked.length, 1)
    assert.match(asked[0], /^\/api\/history\?desks=game%2Csite&since=\d+&until=\d+$/)
    const [since, until] = asked[0].match(/since=(\d+)&until=(\d+)/)!.slice(1).map(Number)
    assert.equal(until - since, 86_400_000)
    assert.deepEqual(titles(column), ['Water the garden', 'Plant the seeds'])
    assert.equal(totals(column), '2 merged, from 3 runs · $7 at API prices')
    // A second draw within the minute reads nothing more.
    History()
    assert.equal(asked.length, 1)
  })

test('each row\'s time reads on the 24-hour clock, with the day before it for a row from before today', async () => {
  const today = new Date()
  today.setHours(8, 5, 0, 0)
  const earlier = new Date(2025, 11, 9, 20, 47)
  const column = await drawn([row(1, 'Plant the seeds', today.toISOString()),
    row(2, 'Water the garden', earlier.toISOString())])
  const day = earlier.toLocaleDateString([], { month: 'short', day: 'numeric' })
  const times = elementsOf(column).filter(one => one.type === 'td' && one.props.class === 'time')
    .map(one => squash(textOf(one.props.children as Drawn)))
  assert.deepEqual(times, ['08:05', `${day} 20:47`])
})

test('the Project column shows only while more than one project shows', async () => {
  const one = await drawn([row(1, 'Plant the seeds', '2026-11-16T08:00:00Z')])
  assert.deepEqual(textsOf(one, 'th'), ['Time ▼', 'Number', 'Item', 'Cost'])
  ui.history.read = null
  const two = await drawn([row(1, 'Plant the seeds', '2026-11-16T08:00:00Z')], [desk('game', 'Game'),
    desk('site', 'Site')])
  assert.deepEqual(textsOf(two, 'th'), ['Time ▼', 'Project', 'Number', 'Item', 'Cost'])
})

test('each PR\'s Cost names the GPU minutes its runs held and queued, and the totals add them up', async () => {
  const column = await drawn([
    row(1, 'Plant the seeds', '2026-11-16T08:00:00Z', { gpuHeld: 12.4, gpuQueued: 9.2,
      gpu: 'Held GPU for 12 mins, waited 9 mins for it', runs: 2 }),
    row(2, 'Water the garden', '2026-11-16T09:00:00Z', { gpuHeld: 0.2, gpuQueued: 0, gpu: 'Held GPU for <1 min' }),
    row(3, 'Mow the lawn', '2026-11-16T10:00:00Z'),
  ])
  const cells = elementsOf(column).filter(one => one.type === 'td' && one.props.class === 'cost')
  assert.deepEqual(cells.map(one => one.props.title), ['1 run', '1 run · Held GPU for <1 min',
    '2 runs · Held GPU for 12 mins, waited 9 mins for it'])
  assert.equal(totals(column), '3 merged, from 4 runs · $3 at API prices · Held GPU for 13 mins, waited 9 mins for it')
})

test('the totals leave the GPU out while no PR\'s runs used it', async () => {
  assert.equal(totals(await drawn([row(1, 'Plant the seeds', '2026-11-16T08:00:00Z')])),
    '1 merged, from 1 run · $1 at API prices')
})

test('the search keeps the rows that hold every word, by title, number, PR number, or project title', async () => {
  const rows = [row(1, 'Plant the seeds', '2026-11-16T08:00:00Z', { cost: 3 }),
    row(2, 'Water the seeds', '2026-11-16T09:00:00Z'),
    row(3, 'Mow the lawn', '2026-11-16T10:00:00Z', { desk: 'site' })]
  await drawn(rows, [desk('game', 'Garden Game'), desk('site', 'Site')])
  const search = (query: string) => {
    ui.history.query = query
    return History()
  }
  assert.deepEqual(titles(search('SEEDS plant')), ['Plant the seeds'])
  assert.equal(totals(search('seeds plant')), '1 of 3 merged, from 1 run · $3 at API prices')
  assert.deepEqual(titles(search('#2')), ['Water the seeds'])
  assert.deepEqual(titles(search('PR #103')), ['Mow the lawn'])
  assert.deepEqual(titles(search('garden')), ['Water the seeds', 'Plant the seeds'])
  const none = search('  weeds ')
  assert.deepEqual(titles(none), [])
  assert.ok(squash(textOf(none)).includes('Nothing in this span matches “weeds”.'))
})

test('a heading sorts by its column, a second press flips it, and a tie goes newest first', async () => {
  const column = await drawn([row(1, 'Bravo', '2026-11-16T08:00:00Z', { cost: 2 }),
    row(2, 'alpha', '2026-11-16T09:00:00Z', { cost: 10 }),
    row(3, 'Charlie', '2026-11-16T10:00:00Z', { cost: 2 })])
  press(column, 'Item')
  assert.deepEqual(ui.history.sort, { key: 'title', dir: 'asc' })
  assert.deepEqual(titles(History()), ['alpha', 'Bravo', 'Charlie'])
  press(History(), 'Item')
  assert.deepEqual(titles(History()), ['Charlie', 'Bravo', 'alpha'])
  // A number column starts largest first, and sorts 10 above 2.
  press(History(), 'Cost')
  assert.deepEqual(ui.history.sort, { key: 'cost', dir: 'desc' })
  assert.deepEqual(titles(History()), ['alpha', 'Charlie', 'Bravo'])
  press(History(), 'Cost')
  assert.deepEqual(titles(History()), ['Charlie', 'Bravo', 'alpha'])
})

test('the column pages through thirty rows at a time and starts again from the first page on a new sort', async () => {
  const rows = Array.from({ length: 65 }, (_, i) => row(i + 1, `Merge ${i + 1}`,
    new Date(Date.UTC(2026, 10, 16, 0, i)).toISOString()))
  const first = await drawn(rows)
  assert.equal(titles(first).length, 30)
  assert.equal(titles(first)[0], 'Merge 65')
  assert.ok(squash(textOf(first)).includes('Previous 1–30 of 65 Next'))
  press(first, 'Next')
  press(History(), 'Next')
  const last = History()
  assert.deepEqual(titles(last), ['Merge 5', 'Merge 4', 'Merge 3', 'Merge 2', 'Merge 1'])
  assert.ok(squash(textOf(last)).includes('61–65 of 65'))
  const next = elementsOf(last).find(one => one.type === 'button' && squash(textOf(one.props.children as Drawn)) === 'Next')
  assert.equal(next?.props.disabled, true)
  press(last, 'Time')
  assert.equal(ui.history.page, 0)
  assert.equal(titles(History())[0], 'Merge 1')
})

test('a page past the last, as a narrower search leaves, shows the last page', async () => {
  await drawn(Array.from({ length: 25 }, (_, i) => row(i + 1, `Merge ${i + 1}`,
    new Date(Date.UTC(2026, 10, 16, 0, i)).toISOString())))
  ui.history.page = 1
  ui.history.query = 'merge 2'
  // Merge 2, 12, and 20 to 25 fit one page.
  assert.deepEqual(titles(History()), ['Merge 25', 'Merge 24', 'Merge 23', 'Merge 22', 'Merge 21', 'Merge 20',
    'Merge 12', 'Merge 2'])
})

test('a custom span reads whole days, and one that ends before it starts asks for the days', async () => {
  ui.history.range = 'custom'
  ui.history.from = '2026-11-10'
  ui.history.to = '2026-11-12'
  await drawn([])
  const [since, until] = asked[0].match(/since=(\d+)&until=(\d+)/)!.slice(1).map(Number)
  assert.equal(since, new Date(2026, 10, 10).getTime())
  assert.equal(until, new Date(2026, 10, 13).getTime())
  ui.history.to = '2026-11-09'
  asked.length = 0
  assert.ok(squash(textOf(History())).includes('Pick the first and last day.'))
  assert.deepEqual(asked, [])
})

test('a read the server refuses says so', async () => {
  ui.server = { desks: [desk('game', 'Game')] } as typeof ui.server
  answer = { ok: false, rows: [] }
  History()
  await new Promise(resolve => setImmediate(resolve))
  assert.ok(squash(textOf(History())).includes('Couldn\'t read the history.'))
})

test('the row whose card the detail view shows looks selected, whether the board lists it or not', async () => {
  const game = { ...desk('game', 'Game'), cards: [{ id: 'game:issue-2', desk: 'game', number: 2, pr: 102,
    stage: 'merging', title: 'Water the garden' }] }
  await drawn([row(1, 'Plant the seeds', '2026-11-16T08:00:00Z'), row(2, 'Water the garden', '2026-11-16T09:00:00Z')],
    [game])
  // The selected rows' titles, and each row's aria-current, top to bottom.
  const marked = (shown?: string) => {
    const rows = elementsOf(History({ showing: shown })).filter(one => one.type === 'tr' && one.props.onClick)
    return { selected: rows.filter(one => one.props.class === 'selected').map(one => one.props.title),
      current: rows.map(one => one.props['aria-current']) }
  }
  assert.deepEqual(marked('game:issue-2'), { selected: ['Water the garden'], current: ['true', undefined] })
  // A merged PR the board doesn't list shows in a card `visit` makes.
  assert.deepEqual(marked('game:visit-101'), { selected: ['Plant the seeds'], current: [undefined, 'true'] })
  assert.deepEqual(marked('game:issue-9'), { selected: [], current: [undefined, undefined] })
  assert.deepEqual(marked(undefined), { selected: [], current: [undefined, undefined] })
})

test('pressing a row the board doesn\'t list shows its PR with the issue behind it, at the Review tab', async () => {
  // Row 1's PR came from issue 1; row 2's PR, #102, has no issue, as a chore's.
  const column = await drawn([row(1, 'Plant the seeds', '2026-11-16T08:00:00Z', { issueUrl: '#game:1' }),
    row(102, 'Sweep the logs', '2026-11-16T09:00:00Z', { pr: 102 })])
  const rows = elementsOf(column).filter(one => one.type === 'tr' && one.props.onClick)
  const pressRow = async (title: string) => {
    ;(rows.find(one => one.props.title === title)?.props.onClick as () => void)()
    await new Promise(resolve => setImmediate(resolve))
  }
  const card = () => {
    const { id, number, pr } = ui.visiting as unknown as { id: string; number: number; pr: number }
    return { id, number, pr, selected: ui.selected, tab: firstTab(ui.visiting as object, true) }
  }
  await pressRow('Plant the seeds')
  assert.deepEqual(card(), { id: 'game:visit-101', number: 1, pr: 101, selected: 'game:visit-101', tab: 'review' })
  await pressRow('Sweep the logs')
  assert.deepEqual(card(), { id: 'game:visit-102', number: 102, pr: 102, selected: 'game:visit-102', tab: 'review' })
  // Each row keeps its selected look while its card shows.
  const selected = (showing: string) => elementsOf(History({ showing })).find(one => one.type === 'tr'
    && one.props.class === 'selected')?.props.title
  assert.equal(selected('game:visit-101'), 'Plant the seeds')
  assert.equal(selected('game:visit-102'), 'Sweep the logs')
})

test('the X after the span hides the column', async () => {
  ui.side = 'history'
  const column = await drawn([])
  const head = elementsOf(column).find(one => one.props.class === 'history-head') as Element
  assert.deepEqual(elementsOf(head).map(one => one.type).filter(type => ['h2', 'select', 'button'].includes(type)),
    ['h2', 'select', 'button'])
  const close = elementsOf(head).find(one => one.type === 'button') as Element
  assert.equal(close.props.title, 'Close (h)')
  ;(close.props.onClick as () => void)()
  assert.equal(ui.side, null)
})

test('a / typed into the empty list filter moves to History\'s search box only while History shows', () => {
  // A stand-in for History's box, which counts what the move does to it.
  const box = { focused: 0, selected: 0, focus() { this.focused++ }, select() { this.selected++ } }
  const asks: string[] = []
  const press = (value: string, more: Record<string, unknown> = {}) => {
    let prevented = false
    const moved = toHistorySearch({ key: '/', ...more, preventDefault: () => { prevented = true },
      target: { value, ownerDocument: { querySelector: (selector: string) => {
        asks.push(selector)
        return box
      } } } })
    return [moved, prevented]
  }
  try {
    ui.side = 'history'
    assert.deepEqual(press(''), [true, true])
    assert.deepEqual([box.focused, box.selected], [1, 1])
    assert.deepEqual(asks, ['.history .search input'])
    // A filter that holds text, a key with Ctrl or Alt, or another key, types into the filter as before.
    assert.deepEqual(press('fix'), [false, false])
    assert.deepEqual(press('', { ctrlKey: true }), [false, false])
    assert.deepEqual(press('', { altKey: true }), [false, false])
    assert.equal(toHistorySearch({ key: 'a', target: { value: '' }, preventDefault: () => assert.fail() }), false)
    // With another column, or none, beside the list, the / types into the filter.
    for (const side of ['runners', 'chat', null]) {
      ui.side = side
      assert.deepEqual(press(''), [false, false])
    }
    assert.deepEqual([box.focused, box.selected], [1, 1])
  } finally {
    ui.side = null
  }
})
