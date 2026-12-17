// Run with: node --test web/
// Tests of the web server's own service: how the server tells agent-desk-web.service from a terminal, the journal the
// Server dialog reads through /api/web-log, and the restart /api/web-restart asks systemd for.
// First, so the server's modules read the temporary folders it sets.
import './test-env.ts'
import assert from 'node:assert/strict'
import { afterEach, test } from 'node:test'

import { getFrom, postTo } from './server-fixture.ts'
import { host } from './state.ts'
import { inWebUnit, isCursor, LOG_LINES, logOf, MAX_LINES, WEB_UNIT, web } from './web-service.ts'

const CURSOR = 's=dcc3107b;i=84fa94;b=b6cc0e2e;m=2eb6bad99e;t=661a9e974e6d8;x=69544cdc'
const LATER = 's=dcc3107b;i=84fa99;b=b6cc0e2e;m=2eb6bad9ff;t=661a9e974e7aa;x=69544cdd'
const real = host.run

afterEach(() => {
  host.run = real
  web.service = false
})

/** Has every program the server runs answer `answer`, and returns the argv of each run. */
function answering(answer: string | null): string[][] {
  const ran: string[][] = []
  host.run = async argv => {
    ran.push(argv)
    return answer
  }
  return ran
}

const json = (body: Buffer) => JSON.parse(body.toString())

test('the server is the service only in its cgroup, not in a terminal or another unit', () => {
  assert.ok(inWebUnit(`0::/user.slice/user-1000.slice/user@1000.service/app.slice/${WEB_UNIT}\n`))
  assert.ok(!inWebUnit('0::/user.slice/user-1000.slice/user@1000.service/app.slice/vte-spawn-1a2b.scope\n', {}))
  assert.ok(!inWebUnit('0::/user.slice/user-1000.slice/user@1000.service/agentdesk.slice/'
    + 'agent-desk-agent-me-game-12-3.service\n', {}))
  assert.ok(!inWebUnit(`0::/user.slice/${WEB_UNIT}.d/other.scope\n`, {}))
  assert.ok(!inWebUnit('', {}))
  // `just demo` acts as the service, with its own journalctl and systemctl.
  assert.ok(inWebUnit('', { AGENT_DESK_DEMO_SERVICE: '1' }))
})

test('the journal reads as its lines and the cursor after them, without the no-entries line', () => {
  assert.deepEqual(logOf(`2026-12-02T10:24:14-07:00 host node[1]: agent-desk at http://127.0.0.1:7480\n-- cursor: ${
    CURSOR}\n`), { lines: ['2026-12-02T10:24:14-07:00 host node[1]: agent-desk at http://127.0.0.1:7480'],
    cursor: CURSOR })
  assert.deepEqual(logOf(`-- No entries --\n-- cursor: ${CURSOR}\n`), { lines: [], cursor: CURSOR })
  assert.deepEqual(logOf('-- No entries --\n'), { lines: [], cursor: null })
  const many = Array.from({ length: MAX_LINES + 5 }, (_, at) => `line ${at}`)
  assert.deepEqual(logOf(many.join('\n')).lines, many.slice(-MAX_LINES))
  assert.ok(isCursor(CURSOR))
  assert.ok(!isCursor('--since=yesterday x'))
  assert.ok(!isCursor(''))
})

test('the log route reads the service\'s last lines, then the lines after its cursor', async () => {
  web.service = true
  let ran = answering(`2026-12-02T10:24:14-07:00 host node[1]: started\n-- cursor: ${CURSOR}\n`)
  let got = await getFrom('/api/web-log')
  assert.equal(got.status, 200)
  assert.deepEqual(json(got.body), { lines: ['2026-12-02T10:24:14-07:00 host node[1]: started'], cursor: CURSOR })
  assert.deepEqual(ran, [['journalctl', '--user', '--unit', WEB_UNIT, '--output', 'short-iso', '--no-pager',
    '--show-cursor', '--lines', String(LOG_LINES)]])

  ran = answering(`2026-12-02T10:25:00-07:00 host node[1]: later\n-- cursor: ${LATER}\n`)
  got = await getFrom(`/api/web-log?after=${encodeURIComponent(CURSOR)}`)
  assert.deepEqual(json(got.body), { lines: ['2026-12-02T10:25:00-07:00 host node[1]: later'], cursor: LATER })
  assert.deepEqual(ran[0]?.slice(-2), ['--after-cursor', CURSOR])

  // No new line keeps the cursor the page asked after.
  answering('-- No entries --\n')
  got = await getFrom(`/api/web-log?after=${encodeURIComponent(LATER)}`)
  assert.deepEqual(json(got.body), { lines: [], cursor: LATER })
})

test('the log route refuses a bad cursor, and says when journalctl fails', async () => {
  web.service = true
  const ran = answering(null)
  let got = await getFrom('/api/web-log?after=--since%3Dyesterday')
  assert.equal(got.status, 400)
  assert.deepEqual(ran, [])
  got = await getFrom('/api/web-log')
  assert.equal(got.status, 502)
  assert.deepEqual(json(got.body), { error: 'journalctl couldn\'t read the log' })
})

test('the restart route asks systemd to restart the service without waiting, and says when systemctl refuses',
  async () => {
    web.service = true
    let ran = answering('')
    assert.deepEqual(await postTo('/api/web-restart', {}), { status: 202, data: {} })
    assert.deepEqual(ran, [['systemctl', '--user', 'restart', '--no-block', WEB_UNIT]])
    ran = answering(null)
    assert.deepEqual(await postTo('/api/web-restart', {}),
      { status: 502, data: { error: 'systemctl couldn\'t restart the web server' } })
    assert.equal(ran.length, 1)
  })

test('a server from `agent-desk web run` offers no log and no restart, and runs nothing', async () => {
  const ran = answering('')
  const got = await getFrom('/api/web-log')
  assert.equal(got.status, 409)
  assert.deepEqual(json(got.body), { error: 'the web server runs in a terminal' })
  assert.deepEqual(await postTo('/api/web-restart', {}),
    { status: 409, data: { error: 'the web server runs in a terminal' } })
  assert.deepEqual(ran, [])
})

test('a cross-origin post can\'t restart the service', async () => {
  web.service = true
  const ran = answering('')
  const got = await postTo('/api/web-restart', {}, { host: '127.0.0.1:7480', origin: 'http://evil.example',
    'content-type': 'application/json' })
  assert.equal(got.status, 403)
  assert.deepEqual(ran, [])
})
