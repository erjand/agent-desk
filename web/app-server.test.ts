// Run with: node --test web/
import assert from 'node:assert/strict'
import { afterEach, beforeEach, mock, test } from 'node:test'

import { CodeNotice, onServerState, openWebServer, readWebLog, RESTART_WAIT_MS, restartStatus, restartWebServer,
  ServerButton, ServerSheet, WEB_LOG_LINES, WebLog } from './app-server.js'
import { ui } from './app-state.js'

// The paths the page asked for, which the stubbed fetch answers with `answer`, or fails on when `answer` is null, as
// a fetch the restart cut off does.
const asked: string[] = []
let answer: { ok: boolean; status: number; data: unknown } | null = { ok: true, status: 200, data: {} }
Object.assign(globalThis, {
  fetch: async (path: string) => {
    asked.push(path)
    if (answer === null) {
      throw new TypeError('Failed to fetch')
    }
    const sent = answer
    return { ok: sent.ok, status: sent.status, json: async () => sent.data }
  },
})

const NOTICE = 'Restart the web server to load the new code.'
const SERVICE = { desks: [], code: NOTICE, web: { service: true, started: 1000 } }
const TERMINAL = { desks: [], code: NOTICE, web: { service: false, started: 1000 } }

beforeEach(() => {
  mock.timers.enable({ apis: ['setTimeout', 'setInterval'] })
})

afterEach(() => {
  mock.timers.reset()
  ui.server = null
  ui.toasts = []
  ui.webServer = { open: false, lines: [], cursor: null, read: false, error: null, restart: null }
  asked.length = 0
  answer = { ok: true, status: 200, data: {} }
})

// A drawn element, with its function components drawn in place, apart from the log box, whose hooks need a page.
type Drawn = { type?: unknown; props?: Record<string, unknown> } | string | number | null | undefined | boolean
  | Drawn[]
function draw(node: Drawn): Drawn {
  if (Array.isArray(node)) {
    return node.map(draw)
  }
  if (node === null || typeof node !== 'object') {
    return node
  }
  if (node.type === WebLog) {
    return { type: 'pre', props: { class: 'web-log', children: 'the log' } }
  }
  if (typeof node.type === 'function') {
    return draw((node.type as (props: unknown) => Drawn)(node.props))
  }
  return { ...node, props: { ...node.props, children: draw(node.props?.children as Drawn) } }
}
function textOf(node: Drawn): string {
  if (Array.isArray(node)) {
    return node.map(textOf).join(' ')
  }
  if (node === null || node === undefined || typeof node === 'boolean') {
    return ''
  }
  return typeof node === 'object' ? ` ${textOf(node.props?.children as Drawn)} ` : String(node)
}
function find(node: Drawn, name: string): { props: Record<string, unknown> }[] {
  if (Array.isArray(node)) {
    return node.flatMap(one => find(one, name))
  }
  if (node === null || typeof node !== 'object') {
    return []
  }
  const own = String(node.props?.class ?? '').split(' ').includes(name) ? [node as { props: Record<string, unknown> }]
    : []
  return [...own, ...find(node.props?.children as Drawn, name)]
}
const squash = (text: string) => text.replace(/\s+/g, ' ').trim()
/** Lets the stubbed fetches and the code awaiting them finish. */
const settle = () => new Promise(resolve => setImmediate(resolve))

test('the restart notice offers Restart when the page comes from the service', () => {
  ui.server = SERVICE
  const notice = draw(CodeNotice())
  assert.equal(squash(textOf(notice)), `${NOTICE} Restart`)
  assert.equal(find(notice, 'restart-server').length, 1)
})

test('a server in a terminal offers no Restart and no log, and says it runs in a terminal', () => {
  ui.server = TERMINAL
  const notice = draw(CodeNotice())
  assert.equal(squash(textOf(notice)), `${NOTICE} Stop it in its terminal and start it again.`)
  assert.deepEqual(find(notice, 'restart-server'), [])
  assert.match(String((ServerButton() as { props: Record<string, unknown> }).props.title), /runs in a terminal/)
  void openWebServer()
  const sheet = draw(ServerSheet())
  assert.match(squash(textOf(sheet)), /The web server runs in a terminal, from agent-desk web run or just run \. Its log prints there\./)
  assert.deepEqual(find(sheet, 'web-log'), [])
  assert.deepEqual(find(sheet, 'restart-server'), [])
  assert.deepEqual(asked, [])
})

test('the page has no Stop button', () => {
  for (const server of [SERVICE, TERMINAL]) {
    ui.server = server
    const drawn = squash(textOf(draw([CodeNotice(), ServerButton(), ServerSheet()])))
    assert.doesNotMatch(drawn, /\bStop\b(?! it in its terminal)/)
  }
})

test('the dialog shows the service\'s log with Restart, and reads the lines after its cursor while it is open',
  async () => {
    ui.server = SERVICE
    answer = { ok: true, status: 200, data: { lines: ['one', 'two'], cursor: 's=1' } }
    await openWebServer()
    assert.deepEqual(asked, ['/api/web-log'])
    assert.deepEqual(ui.webServer.lines, ['one', 'two'])
    const sheet = draw(ServerSheet())
    assert.equal(find(sheet, 'web-log').length, 1)
    assert.equal(squash(textOf(find(sheet, 'restart-server'))), 'Restart')

    answer = { ok: true, status: 200, data: { lines: ['three'], cursor: 's=2' } }
    mock.timers.tick(2_000)
    await settle()
    assert.deepEqual(asked, ['/api/web-log', '/api/web-log?after=s%3D1'])
    assert.deepEqual(ui.webServer.lines, ['one', 'two', 'three'])
    assert.equal(ui.webServer.cursor, 's=2')

    // The reads stop once the dialog closes.
    ui.webServer.open = false
    mock.timers.tick(4_000)
    await settle()
    assert.equal(asked.length, 2)
  })

test('the log keeps its last lines, and a failed read says why', async () => {
  ui.server = SERVICE
  ui.webServer.lines = Array.from({ length: WEB_LOG_LINES }, (_, at) => `line ${at}`)
  ui.webServer.cursor = 's=1'
  answer = { ok: true, status: 200, data: { lines: ['newest'], cursor: 's=2' } }
  await readWebLog()
  assert.equal(ui.webServer.lines.length, WEB_LOG_LINES)
  assert.equal(ui.webServer.lines.at(-1), 'newest')
  assert.equal(ui.webServer.lines[0], 'line 1')
  answer = { ok: false, status: 502, data: { error: 'journalctl couldn\'t read the log' } }
  await readWebLog()
  assert.equal(ui.webServer.error, 'journalctl couldn\'t read the log')
  assert.equal(ui.webServer.cursor, 's=2')
})

test('Restart shows the restart in the header until a state comes from the new server', async () => {
  ui.server = SERVICE
  answer = { ok: true, status: 202, data: {} }
  await restartWebServer()
  assert.deepEqual(asked, ['/api/web-restart'])
  assert.equal(restartStatus(), 'Restarting the web server…')
  assert.equal(squash(textOf(draw(CodeNotice()))), `${NOTICE} Restarting…`)
  // The old server's state, or one the stream reads again before the restart, leaves it under way.
  onServerState(SERVICE)
  assert.equal(restartStatus(), 'Restarting the web server…')
  onServerState({ ...SERVICE, code: null, web: { service: true, started: 2000 } })
  assert.equal(restartStatus(), null)
  assert.deepEqual(ui.toasts.map(one => one.text), ['The web server restarted.'])
})

test('a restart that cut off its own request is under way, and one that never comes back says so', async () => {
  ui.server = SERVICE
  answer = null
  await restartWebServer()
  assert.equal(restartStatus(), 'Restarting the web server…')
  mock.timers.tick(RESTART_WAIT_MS)
  assert.equal(restartStatus(), 'The web server hasn\'t come back. Run agent-desk web status in a terminal.')
  assert.deepEqual(ui.toasts, [])
})

test('a refused restart ends at once with the server\'s reason', async () => {
  ui.server = SERVICE
  answer = { ok: false, status: 502, data: { error: 'systemctl couldn\'t restart the web server' } }
  await restartWebServer()
  assert.equal(restartStatus(), null)
  assert.deepEqual(ui.toasts.map(one => one.text),
    ['Couldn\'t restart the web server: systemctl couldn\'t restart the web server.'])
})
