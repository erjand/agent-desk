// Run with: node --test web/
// Tests of the routes that change the queue, holds, and runners through the server: the Move buttons in Merging, Move
// to Open, Unpick, and Close on a queued card, Move to Backlog and back, the header's weekly usage limit, the person's
// name, the Runners sidebar's agent slots, and an issue's runner and model.
// First, so the server's modules read the temporary folders it sets.
import './test-env.ts'
import assert from 'node:assert/strict'
import { execFileSync } from 'node:child_process'
import { existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { DatabaseSync } from 'node:sqlite'
import { test } from 'node:test'

import { issueModelOf, issueRunnerOf } from './hold.ts'
import { meOf } from './review.ts'
import { rebuild } from './server.ts'
import { JSON_POST, postTo } from './server-fixture.ts'
import { desks, host, userName } from './state.ts'
import type { Desk } from './state.ts'
import { storeFixture } from './store-fixture.ts'
import { storePath } from './store.ts'
import { TEST_HOME } from './test-env.ts'

test('Move to Open on a queued card cancels the runs that wait for the issue and sets it open, and leaves an issue '
  + 'whose run started in Queued', async () => {
  const main = mkdtempSync(join(tmpdir(), 'agent-desk-barn-'))
  storeFixture(['p = "me/barn"', 'q = store.create(p, "issue", "Paint the barn", labels=["agent-ready"])',
    'w = store.create(p, "issue", "Fix the door")', 'store.set_state(p, w, "waiting")',
    'r = store.create(p, "issue", "Oil the hinge", labels=["agent-ready"])',
    'store.request_run(p, "agent", str(q), env={"EVENT": "issues"})',
    'store.request_run(p, "agent", str(w), env={"EVENT": "issues"})',
    'store.run_started(store.request_run(p, "agent", str(r)), "agent-desk-agent-me-barn-3-3.service")'].join('\n'),
  storePath())
  const desk = { id: 'barn', repo: 'me/barn', owner: 'me', title: 'Barn', main, chores: [], board: null, at: 0,
    refreshing: false, starting: new Map(), labels: {}, models: {}, chorePrs: {},
    schedulePr: null, modelsFor: '', known: null, refreshes: 0, commands: 0 } as Desk
  desks.set('barn', desk)
  // The board's read and the dispatcher's command run from this checkout against the test's store.
  const real = host.run
  let pending = 0
  host.run = async (argv, _cwd, stdin) => {
    if (argv[0] !== 'bash') {
      return null
    }
    pending += 1
    try {
      return execFileSync(argv[0], argv.slice(1), { cwd: main, encoding: 'utf8', input: stdin, stdio: 'pipe',
        env: { ...process.env, AGENT_DESK_HOME: join(import.meta.dirname, '..'), GH_REPO: 'me/barn' } })
    } catch {
      return null
    } finally {
      pending -= 1
    }
  }
  const settled = async () => {
    do {
      await new Promise(resolve => setTimeout(resolve, 20))
    } while (pending > 0 || desk.commands > 0 || desk.refreshing)
  }
  const stored = () => {
    const db = new DatabaseSync(storePath(), { readOnly: true })
    try {
      return { states: db.prepare('SELECT number, state FROM items WHERE project = ? ORDER BY number').all('me/barn')
        .map(row => [row.number, row.state]),
      runs: db.prepare('SELECT target, status FROM runs WHERE project = ? ORDER BY id').all('me/barn')
        .map(row => [row.target, row.status]) }
    } finally {
      db.close()
    }
  }
  const rows = (stage: 'queued' | 'next') => (desk.board?.[stage] ?? []).map(row => [row.key, row.actions])
  try {
    await rebuild(desk)
    // #3's run started before the run moved it to in-progress, so its card still offers the button.
    assert.deepEqual(rows('queued'), [['queued-1', ['open', 'to-open', 'close', 'down', 'bottom']],
      ['waiting-2', ['open', 'to-open', 'close', 'up', 'down', 'top', 'bottom']],
      ['queued-3', ['open', 'to-open', 'close', 'up', 'top']]])
    for (const key of ['queued-1', 'waiting-2', 'queued-3']) {
      assert.equal((await postTo('/api/act', { desk: 'barn', key, action: 'to-open' })).status, 202, key)
      await settled()
    }
    // The dispatcher refused #3's move, so it stays queued with its run.
    assert.deepEqual(stored(), { states: [[1, 'open'], [2, 'open'], [3, 'queued']],
      runs: [['1', 'cancelled'], ['2', 'cancelled'], ['3', 'running']] })
    assert.deepEqual(rows('queued'), [['queued-3', ['open', 'to-open', 'close']]])
    assert.deepEqual(rows('next').map(([key]) => key).sort(), ['next-1', 'next-2'])
  } finally {
    host.run = real
    desks.delete('barn')
    rmSync(main, { recursive: true, force: true })
  }
})

test('the Move buttons on a card in Merging change the order its project merges in', async () => {
  const main = mkdtempSync(join(tmpdir(), 'agent-desk-jetty-'))
  execFileSync('git', ['init', '-q', '-b', 'main', main])
  writeFileSync(join(main, '.agent-desk.json'), '{}\n')
  storeFixture(['p = "me/jetty"', 'for slug in ("a", "b", "c"):',
    '    store.create(p, "review", "Work on " + slug, branch="agent/" + slug)'].join('\n'), storePath())
  const queue = join(TEST_HOME, 'state', 'agent-desk', 'merges', 'me__jetty.json')
  mkdirSync(join(queue, '..'), { recursive: true })
  writeFileSync(queue, JSON.stringify({ queue: [1, 2, 3].map(pr => ({ pr, added: 1_800_000_000 })), dropped: [] }))
  const order = () => JSON.parse(readFileSync(queue, 'utf8')).queue.map((one: { pr: number }) => one.pr)
  const desk = { id: 'jetty', repo: 'me/jetty', owner: 'me', title: 'Jetty', main, chores: [], board: null, at: 0,
    refreshing: false, starting: new Map(), labels: {}, models: {}, chorePrs: {},
    schedulePr: null, modelsFor: '', known: null, refreshes: 0, commands: 0 } as Desk
  desks.set('jetty', desk)
  const real = host.run
  let pending = 0
  host.run = async (argv, _cwd, stdin) => {
    if (argv[0] !== 'bash') {
      return null
    }
    pending += 1
    try {
      return execFileSync(argv[0], argv.slice(1), { cwd: main, encoding: 'utf8', input: stdin, stdio: 'pipe',
        env: { ...process.env, AGENT_DESK_HOME: join(import.meta.dirname, '..'), GH_REPO: 'me/jetty' } })
    } catch {
      return null
    } finally {
      pending -= 1
    }
  }
  try {
    await rebuild(desk)
    assert.deepEqual((desk.board?.merging ?? []).map(row => row.key), ['merging-1', 'merging-2', 'merging-3'])
    for (const [key, action, after] of [['merging-3', 'up', [1, 3, 2]], ['merging-1', 'down', [3, 1, 2]],
      ['merging-2', 'top', [2, 3, 1]], ['merging-2', 'bottom', [3, 1, 2]]] as const) {
      assert.equal((await postTo('/api/act', { desk: 'jetty', key, action })).status, 202, `${action} on ${key}`)
      do {
        await new Promise(resolve => setTimeout(resolve, 20))
      } while (pending > 0 || desk.commands > 0 || desk.refreshing)
      assert.deepEqual(order(), after, `${action} on ${key}`)
    }
  } finally {
    host.run = real
    desks.delete('jetty')
    rmSync(main, { recursive: true, force: true })
    rmSync(queue, { force: true })
  }
})

test('Unpick on a picked queued card drops its pick through lib/hold.py and shows Start, and a pick the issue\'s run '
  + 'claimed meanwhile changes nothing', async () => {
  const main = mkdtempSync(join(tmpdir(), 'agent-desk-crib-'))
  storeFixture(['p = "me/crib"', 'a = store.create(p, "issue", "Patch the roof", labels=["agent-ready"])',
    'b = store.create(p, "issue", "Sweep the loft", labels=["agent-ready"])',
    'store.request_run(p, "agent", str(a), env={"EVENT": "issues"})',
    'store.request_run(p, "agent", str(b), env={"EVENT": "issues"})'].join('\n'), storePath())
  // lib/hold.py's state, in Manual with both issues picked and a pick of another project's issue.
  const held = join(TEST_HOME, 'state', 'agent-desk', 'hold.json')
  mkdirSync(join(TEST_HOME, 'state', 'agent-desk'), { recursive: true })
  const pickedOf = () => JSON.parse(readFileSync(held, 'utf8')).picked
  writeFileSync(held, JSON.stringify({ state: 'manual', since: null, picked: ['me/crib#1', 'me/crib#2', 'me/barn#9'] }))
  const desk = { id: 'crib', repo: 'me/crib', owner: 'me', title: 'Crib', main, chores: [], board: null, at: 0,
    refreshing: false, starting: new Map(), labels: {}, models: {}, chorePrs: {},
    schedulePr: null, modelsFor: '', known: null, refreshes: 0, commands: 0 } as Desk
  desks.set('crib', desk)
  // The board's read and lib/hold.py run from this checkout against the test's store and state folder.
  const real = host.run
  let pending = 0
  host.run = async (argv, _cwd, stdin) => {
    if (argv[0] !== 'bash') {
      return null
    }
    pending += 1
    try {
      return execFileSync(argv[0], argv.slice(1), { cwd: main, encoding: 'utf8', input: stdin, stdio: 'pipe',
        env: { ...process.env, AGENT_DESK_HOME: join(import.meta.dirname, '..'), GH_REPO: 'me/crib' } })
    } catch {
      return null
    } finally {
      pending -= 1
    }
  }
  const settled = async () => {
    do {
      await new Promise(resolve => setTimeout(resolve, 20))
    } while (pending > 0 || desk.commands > 0 || desk.refreshing)
  }
  const rows = () => (desk.board?.queued ?? []).map(row => [row.key, row.note, row.actions])
  try {
    await rebuild(desk)
    assert.deepEqual(rows(), [['queued-1', 'you pressed Start', ['open', 'unpick', 'to-open', 'close', 'down', 'bottom']],
      ['queued-2', 'you pressed Start', ['open', 'unpick', 'to-open', 'close', 'up', 'top']]])
    assert.equal((await postTo('/api/act', { desk: 'crib', key: 'queued-1', action: 'unpick' })).status, 202)
    // The card shows Start before lib/hold.py answers.
    assert.deepEqual(rows()[0], ['queued-1', 'waiting for you to press Start', ['open', 'start', 'to-open', 'close', 'down', 'bottom']])
    await settled()
    assert.deepEqual(pickedOf(), ['me/crib#2', 'me/barn#9'])
    assert.deepEqual(rows()[0], ['queued-1', 'waiting for you to press Start', ['open', 'start', 'to-open', 'close', 'down', 'bottom']])
    // Unpick is gone from the card, so the server refuses it.
    assert.equal((await postTo('/api/act', { desk: 'crib', key: 'queued-1', action: 'unpick' })).status, 409)

    // #2's run claimed it after the board's read, which dropped its pick, so lib/hold.py refuses and changes nothing.
    writeFileSync(held, JSON.stringify({ state: 'manual', since: null, picked: ['me/barn#9'] }))
    assert.equal((await postTo('/api/act', { desk: 'crib', key: 'queued-2', action: 'unpick' })).status, 202)
    await settled()
    assert.deepEqual(pickedOf(), ['me/barn#9'])
    assert.deepEqual(rows()[1], ['queued-2', 'waiting for you to press Start', ['open', 'start', 'to-open', 'close', 'up', 'top']])
  } finally {
    host.run = real
    desks.delete('crib')
    rmSync(held, { force: true })
    rmSync(main, { recursive: true, force: true })
  }
})

test('Move to Backlog labels an Open card backlog and moves it to Backlog at once, Move to Open takes the label off, '
  + 'and a label the store refuses puts the card back', async () => {
  const main = mkdtempSync(join(tmpdir(), 'agent-desk-silo-'))
  storeFixture(['p = "me/silo"', 'store.create(p, "issue", "Sweep the loft")',
    'store.create(p, "issue", "Stack the hay", labels=["backlog"])'].join('\n'), storePath())
  const desk = { id: 'silo', repo: 'me/silo', owner: 'me', title: 'Silo', main, chores: [], board: null, at: 0,
    refreshing: false, starting: new Map(), labels: {}, models: {}, chorePrs: {},
    schedulePr: null, modelsFor: '', known: null, refreshes: 0, commands: 0 } as Desk
  desks.set('silo', desk)
  const real = host.run
  let pending = 0
  let refuse = false
  // The board's read and the label edits run from this checkout against the test's store, and a refused edit fails.
  host.run = async (argv, _cwd, stdin) => {
    if (argv[0] !== 'bash' || (refuse && argv.includes('edit'))) {
      return null
    }
    pending += 1
    try {
      return execFileSync(argv[0], argv.slice(1), { cwd: main, encoding: 'utf8', input: stdin, stdio: 'pipe',
        env: { ...process.env, AGENT_DESK_HOME: join(import.meta.dirname, '..'), GH_REPO: 'me/silo' } })
    } catch {
      return null
    } finally {
      pending -= 1
    }
  }
  const settled = async () => {
    do {
      await new Promise(resolve => setTimeout(resolve, 20))
    } while (pending > 0 || desk.commands > 0 || desk.refreshing)
  }
  const labels = (number: number) => {
    const db = new DatabaseSync(storePath(), { readOnly: true })
    try {
      return db.prepare('SELECT name FROM labels WHERE project = ? AND number = ? ORDER BY name').all('me/silo', number)
        .map(row => row.name)
    } finally {
      db.close()
    }
  }
  const rows = (stage: 'next' | 'backlog') => (desk.board?.[stage] ?? []).map(row => [row.key, row.actions])
  try {
    await rebuild(desk)
    assert.deepEqual(rows('next'), [['next-1', ['open', 'ready', 'to-backlog', 'close']]])
    assert.deepEqual(rows('backlog'), [['backlog-2', ['open', 'to-open', 'close']]])
    // The card moves before the command returns, and the read after it finds the label in the store.
    assert.equal((await postTo('/api/act', { desk: 'silo', key: 'next-1', action: 'to-backlog' })).status, 202)
    assert.deepEqual(rows('next'), [])
    assert.equal(rows('backlog')[0]?.[0], 'backlog-1')
    await settled()
    assert.deepEqual(labels(1), ['backlog'])
    assert.deepEqual(rows('backlog').map(([key]) => key).sort(), ['backlog-1', 'backlog-2'])
    assert.equal((await postTo('/api/act', { desk: 'silo', key: 'backlog-2', action: 'to-open' })).status, 202)
    await settled()
    assert.deepEqual(labels(2), [])
    assert.deepEqual(rows('next'), [['next-2', ['open', 'ready', 'to-backlog', 'close']]])
    // A label the store refuses puts the card back in Open.
    refuse = true
    assert.equal((await postTo('/api/act', { desk: 'silo', key: 'next-2', action: 'to-backlog' })).status, 202)
    await settled()
    assert.deepEqual(labels(2), [])
    assert.deepEqual(rows('next').map(([key]) => key), ['next-2'])
    assert.deepEqual(rows('backlog').map(([key]) => key), ['backlog-1'])
  } finally {
    host.run = real
    desks.delete('silo')
    rmSync(main, { recursive: true, force: true })
  }
})

test('Close on a queued or waiting card takes it out of Queued at once, closes the issue, cancels the runs that wait '
  + 'for it, and drops its pick', async () => {
  const main = mkdtempSync(join(tmpdir(), 'agent-desk-grain-'))
  storeFixture(['p = "me/grain"', 'q = store.create(p, "issue", "Seal the silo", labels=["agent-ready"])',
    'w = store.create(p, "issue", "Seal it again", labels=["agent-ready"])', 'store.set_state(p, w, "waiting")',
    'k = store.create(p, "issue", "Paint the silo", labels=["agent-ready"])',
    'for n in (q, w, k): store.request_run(p, "agent", str(n), env={"EVENT": "issues"})'].join('\n'), storePath())
  // lib/hold.py's state, in Manual with every issue picked and a pick of another project's issue.
  const held = join(TEST_HOME, 'state', 'agent-desk', 'hold.json')
  mkdirSync(join(TEST_HOME, 'state', 'agent-desk'), { recursive: true })
  const pickedOf = () => JSON.parse(readFileSync(held, 'utf8')).picked
  writeFileSync(held, JSON.stringify({ state: 'manual', since: null,
    picked: ['me/grain#1', 'me/grain#2', 'me/grain#3', 'me/barn#9'] }))
  const desk = { id: 'grain', repo: 'me/grain', owner: 'me', title: 'Grain', main, chores: [], board: null, at: 0,
    refreshing: false, starting: new Map(), labels: {}, models: {}, chorePrs: {},
    schedulePr: null, modelsFor: '', known: null, refreshes: 0, commands: 0 } as Desk
  desks.set('grain', desk)
  const real = host.run
  let pending = 0
  host.run = async (argv, _cwd, stdin) => {
    if (argv[0] !== 'bash') {
      return null
    }
    pending += 1
    try {
      return execFileSync(argv[0], argv.slice(1), { cwd: main, encoding: 'utf8', input: stdin, stdio: 'pipe',
        env: { ...process.env, AGENT_DESK_HOME: join(import.meta.dirname, '..'), GH_REPO: 'me/grain' } })
    } catch {
      return null
    } finally {
      pending -= 1
    }
  }
  const settled = async () => {
    do {
      await new Promise(resolve => setTimeout(resolve, 20))
    } while (pending > 0 || desk.commands > 0 || desk.refreshing)
  }
  const stored = () => {
    const db = new DatabaseSync(storePath(), { readOnly: true })
    try {
      return { states: db.prepare('SELECT number, state, state_reason AS reason FROM items WHERE project = ? '
        + 'ORDER BY number').all('me/grain').map(row => [row.number, row.state, row.reason]),
      runs: db.prepare('SELECT target, status FROM runs WHERE project = ? ORDER BY id').all('me/grain')
        .map(row => [row.target, row.status]) }
    } finally {
      db.close()
    }
  }
  const rows = () => (desk.board?.queued ?? []).map(row => [row.key, row.actions])
  try {
    await rebuild(desk)
    assert.deepEqual(rows(), [['queued-1', ['open', 'unpick', 'to-open', 'close', 'down', 'bottom']],
      ['waiting-2', ['open', 'unpick', 'to-open', 'close', 'up', 'down', 'top', 'bottom']],
      ['queued-3', ['open', 'unpick', 'to-open', 'close', 'up', 'top']]])
    // The card's Close leaves Queued before the store answers, and the rows left get the moves of their new places.
    assert.equal((await postTo('/api/act', { desk: 'grain', key: 'queued-1', action: 'close' })).status, 202)
    assert.deepEqual(rows(), [['waiting-2', ['open', 'unpick', 'to-open', 'close', 'down', 'bottom']],
      ['queued-3', ['open', 'unpick', 'to-open', 'close', 'up', 'top']]])
    await settled()
    // The waiting card's comment box closes it as a duplicate of #3.
    assert.equal((await postTo('/api/act', { desk: 'grain', key: 'waiting-2', action: 'close', reason: 'duplicate',
      duplicateOf: 3, comment: 'Same silo.' })).status, 200)
    await settled()
    assert.deepEqual(stored(), { states: [[1, 'closed', 'completed'], [2, 'closed', 'duplicate'], [3, 'queued', null]],
      runs: [['1', 'cancelled'], ['2', 'cancelled'], ['3', 'requested']] })
    assert.deepEqual(pickedOf(), ['me/grain#3', 'me/barn#9'])
    assert.deepEqual(rows(), [['queued-3', ['open', 'unpick', 'to-open', 'close']]])
  } finally {
    host.run = real
    desks.delete('grain')
    rmSync(held, { force: true })
    rmSync(main, { recursive: true, force: true })
  }
})

test('the header\'s usage limit saves through lib/usage.py, as agent-desk usage-limit does, and refuses a bad value '
  + 'before it runs', async () => {
  const folder = join(TEST_HOME, 'state', 'agent-desk')
  mkdirSync(folder, { recursive: true })
  const now = Date.now() / 1000
  // A reading just taken, so the command fetches nothing, with no sign-in for a fetch to use besides.
  writeFileSync(join(folder, 'usage.json'), JSON.stringify({ percent: 81.4, resets_at: null, read_at: now,
    tried_at: now, error: null }))
  const signIn = process.env.CLAUDE_CONFIG_DIR
  process.env.CLAUDE_CONFIG_DIR = mkdtempSync(join(tmpdir(), 'agent-desk-claude-'))
  const limit = () => JSON.parse(readFileSync(join(folder, 'hold.json'), 'utf8')).usageLimit
  try {
    const on = await postTo('/api/usage-limit', { on: true, percent: 80 })
    assert.equal(on.status, 200)
    assert.deepEqual(limit(), { on: true, percent: 80 })
    // The answer is the header's new state, at or over the limit here.
    assert.deepEqual([on.data.on, on.data.limit, on.data.percent, on.data.problem], [true, 80, 81.4, null])
    const off = await postTo('/api/usage-limit', { on: false })
    assert.equal(off.status, 200)
    assert.deepEqual(limit(), { on: false, percent: 80 }, 'off keeps the percentage for on')
    for (const bad of [{ on: true, percent: 101 }, { on: true, percent: -1 }, { on: true, percent: 50.5 },
      { on: true, percent: '80' }, { on: true }, { on: 'yes', percent: 80 }, {}]) {
      const refused = await postTo('/api/usage-limit', bad)
      assert.deepEqual([refused.status, refused.data.error], [400,
        'the weekly usage limit is a whole percentage from 0 to 100'], JSON.stringify(bad))
    }
    assert.deepEqual(limit(), { on: false, percent: 80 }, 'a refused value changes nothing')
    // A post from another page changes nothing either.
    const crossed = await postTo('/api/usage-limit', { on: true, percent: 10 }, { ...JSON_POST,
      origin: 'http://evil.example' })
    assert.notEqual(crossed.status, 200)
    assert.deepEqual(limit(), { on: false, percent: 80 })
  } finally {
    rmSync(process.env.CLAUDE_CONFIG_DIR, { recursive: true, force: true })
    if (signIn === undefined) {
      delete process.env.CLAUDE_CONFIG_DIR
    } else {
      process.env.CLAUDE_CONFIG_DIR = signIn
    }
  }
})

test('the comment box\'s name field saves the person\'s name, trimmed, which an empty name clears, and refuses a bad '
  + 'one', async () => {
  const saved = await postTo('/api/user-name', { name: '  Robin ' })
  assert.deepEqual([saved.status, saved.data], [200, { name: 'Robin' }])
  assert.equal(userName(), 'Robin')
  assert.deepEqual(meOf(userName()), { login: 'you', name: 'Robin' }, 'the page\'s me carries the name')
  for (const bad of [{ name: 'x'.repeat(61) }, { name: 7 }, {}]) {
    const refused = await postTo('/api/user-name', bad)
    assert.deepEqual([refused.status, refused.data.error], [400, 'a name is text of up to 60 characters'])
  }
  const crossed = await postTo('/api/user-name', { name: 'Mallory' }, { ...JSON_POST, origin: 'http://evil.example' })
  assert.notEqual(crossed.status, 200)
  assert.equal(userName(), 'Robin', 'a refused name changes nothing')
  const cleared = await postTo('/api/user-name', { name: ' ' })
  assert.deepEqual([cleared.status, cleared.data], [200, { name: null }])
  assert.equal(userName(), null)
  assert.deepEqual(meOf(userName()), { login: 'you' })
})

test('the Runners sidebar\'s steppers set a project\'s agent and gpu slots through lib/hold.py, as agent-desk slots '
  + 'does, and Reset drops the override', async () => {
  const main = mkdtempSync(join(tmpdir(), 'agent-desk-shed-'))
  writeFileSync(join(main, '.agent-desk.json'), JSON.stringify({ title: 'Shed', slots: { agent: 2 } }))
  mkdirSync(join(TEST_HOME, 'config', 'agent-desk'), { recursive: true })
  writeFileSync(join(TEST_HOME, 'config', 'agent-desk', 'projects'), `me/shed ${main}\n`)
  const desk = { id: 'shed', repo: 'me/shed', owner: 'me', title: 'Shed', main, chores: [], agentSlots: 2, board: null,
    at: 0, refreshing: false, starting: new Map(), labels: {}, models: {}, chorePrs: {}, schedulePr: null,
    modelsFor: '', known: null, refreshes: 0, commands: 0 } as Desk
  desks.set('shed', desk)
  const hold = join(TEST_HOME, 'state', 'agent-desk', 'hold.json')
  const overrides = () => JSON.parse(readFileSync(hold, 'utf8')).slots
  try {
    const lowered = await postTo('/api/slots', { desk: 'shed', agent: 0 })
    const unset = { count: null, config: null, override: false }
    assert.deepEqual([lowered.status, lowered.data],
      [200, { agent: { count: 0, config: 2, override: true }, gpu: unset }])
    assert.deepEqual(overrides(), { 'me/shed': { agent: 0 } })
    // Back at the config's count, the project follows its config again.
    const same = await postTo('/api/slots', { desk: 'shed', agent: 2 })
    assert.deepEqual(same.data.agent, { count: 2, config: 2, override: false })
    assert.equal(overrides(), undefined)
    await postTo('/api/slots', { desk: 'shed', agent: 5 })
    const reset = await postTo('/api/slots', { desk: 'shed', reset: true })
    assert.deepEqual([reset.status, reset.data.agent], [200, { count: 2, config: 2, override: false }])
    assert.equal(overrides(), undefined)
    // A gpu count stays at or under the agent count, and its Reset leaves the agent override alone.
    await postTo('/api/slots', { desk: 'shed', agent: 1 })
    const gpu = await postTo('/api/slots', { desk: 'shed', gpu: 0 })
    assert.deepEqual([gpu.status, gpu.data.gpu], [200, { count: 0, config: null, override: true }])
    assert.deepEqual(overrides(), { 'me/shed': { agent: 1, gpu: 0 } })
    const over = await postTo('/api/slots', { desk: 'shed', gpu: 2 })
    assert.deepEqual([over.status, over.data.error], [400, 'gpu slots are a whole number from 0 to 1'])
    const dropped = await postTo('/api/slots', { desk: 'shed', reset: 'gpu' })
    assert.deepEqual([dropped.status, dropped.data.gpu], [200, unset])
    assert.deepEqual(overrides(), { 'me/shed': { agent: 1 } })
    await postTo('/api/slots', { desk: 'shed', reset: 'agent' })
    assert.equal(overrides(), undefined)
    for (const bad of [{ agent: -1 }, { agent: 1.5 }, { agent: '3' }, { agent: 21 }, { reset: 'yes' }, {}]) {
      const refused = await postTo('/api/slots', { desk: 'shed', ...bad })
      assert.deepEqual([refused.status, refused.data.error], [400, 'agent slots are a whole number from 0 to 20'],
        JSON.stringify(bad))
    }
    assert.equal((await postTo('/api/slots', { desk: 'attic', agent: 1 })).status, 404)
    const crossed = await postTo('/api/slots', { desk: 'shed', agent: 1 }, { ...JSON_POST,
      origin: 'http://evil.example' })
    assert.notEqual(crossed.status, 200)
    assert.equal(overrides(), undefined, 'a refused change sets nothing')
    // The switch sets the worktree mode the same way, and Reset drops it.
    const branch = await postTo('/api/slots', { desk: 'shed', worktree: 'branch' })
    assert.deepEqual([branch.status, branch.data], [200, { worktree: { count: 'branch', config: 'worktrees',
      override: true } }])
    assert.deepEqual(overrides(), { 'me/shed': { worktree: 'branch' } })
    const back = await postTo('/api/slots', { desk: 'shed', reset: 'worktree' })
    assert.deepEqual([back.status, back.data.worktree], [200, { count: 'worktrees', config: 'worktrees',
      override: false }])
    assert.equal(overrides(), undefined)
    const odd = await postTo('/api/slots', { desk: 'shed', worktree: 'one' })
    assert.deepEqual([odd.status, odd.data.error], [400, 'the worktree mode is worktrees or branch'])
  } finally {
    desks.delete('shed')
    rmSync(join(TEST_HOME, 'config', 'agent-desk', 'projects'), { force: true })
    rmSync(main, { recursive: true, force: true })
  }
})

test('the issue runner route persists a valid choice for just one project and clears it back to config', async () => {
  const desk: Desk = { id: 'shed', repo: 'me/shed', owner: 'me', title: 'Shed', main: '', chores: [],
    issueRunner: 'codex', board: null, at: 0, refreshing: false, starting: new Map(), labels: {}, models: {},
    chorePrs: {}, schedulePr: null, modelsFor: '', known: null, refreshes: 0, commands: 0 }
  desks.set('shed', desk)
  const path = join(TEST_HOME, 'state', 'agent-desk', 'hold.json')
  const overrides = () => JSON.parse(readFileSync(path, 'utf8')).issueRunners
  try {
    assert.equal((await postTo('/api/issue-runner', { desk: 'attic', runner: 'claude' })).status, 404)
    assert.equal((await postTo('/api/issue-runner', { desk: 'shed', runner: null })).status, 400)
    assert.equal((await postTo('/api/issue-runner', { desk: 'shed', runner: 'claude' },
      { ...JSON_POST, origin: 'http://evil.example' })).status, 403)
    assert.equal((await postTo('/api/issue-runner', { desk: 'shed', runner: 'local' })).status, 200)
    assert.deepEqual(overrides(), { 'me/shed': 'local' })
    assert.deepEqual(issueRunnerOf('me/shed', 'codex'), { config: 'codex', override: 'local', effective: 'local' })
    assert.deepEqual(issueRunnerOf('me/attic', 'codex'), { config: 'codex', override: null, effective: 'codex' })

    assert.equal((await postTo('/api/issue-runner', { desk: 'shed', runner: 'default' })).status, 200)
    assert.equal(overrides(), undefined)
    assert.equal(issueRunnerOf('me/shed', 'codex').effective, 'codex')
  } finally {
    desks.delete('shed')
  }
})

test('All applies and clears runner overrides for served projects', async () => {
  const main = mkdtempSync(join(tmpdir(), 'agent-desk-runners-'))
  const desksForTest = ['shed', 'attic'].map((id, index): Desk => ({
    id, repo: `me/${id}`, owner: 'me', title: id, main, chores: [], issueRunner: index === 0 ? 'codex' : 'claude',
    board: null, at: 0, refreshing: false, starting: new Map(), labels: {}, models: {}, chorePrs: {},
    schedulePr: null, modelsFor: '', known: null, refreshes: 0, commands: 0,
  }))
  for (const desk of desksForTest) {
    desks.set(desk.id, desk)
  }
  const folder = join(TEST_HOME, 'state', 'agent-desk')
  const path = join(folder, 'hold.json')
  const before = existsSync(path) ? readFileSync(path, 'utf8') : null
  const saved = { ...JSON.parse(before ?? '{}'), state: 'running', picked: [], picked_runs: [],
    account: 'api', apiBudget: { on: true, dollars: 200 },
    issueRunners: { 'me/other': 'claude', 'me/shed': 'claude' } }
  mkdirSync(folder, { recursive: true })
  writeFileSync(path, JSON.stringify(saved))
  const state = () => JSON.parse(readFileSync(path, 'utf8'))
  try {
    assert.equal((await postTo('/api/issue-runner', { runner: 'codex' })).status, 404)
    assert.equal((await postTo('/api/issue-runner', { all: true, runner: 'mixed' })).status, 400)
    assert.deepEqual(state(), saved)
    assert.equal((await postTo('/api/issue-runner', { all: true, runner: 'codex' })).status, 200)
    assert.deepEqual(state(), { ...saved, issueRunners: { 'me/other': 'claude', 'me/shed': 'codex',
      'me/attic': 'codex' } })
    assert.equal((await postTo('/api/issue-runner', { all: true, runner: 'local' })).status, 200)
    assert.deepEqual(state(), { ...saved, issueRunners: { 'me/other': 'claude', 'me/shed': 'local',
      'me/attic': 'local' } })
    assert.equal((await postTo('/api/issue-runner', { all: true, runner: 'default' })).status, 200)
    assert.deepEqual(state(), { ...saved, issueRunners: { 'me/other': 'claude' } })
    assert.equal(issueRunnerOf('me/shed', 'codex').effective, 'codex')
    assert.equal(issueRunnerOf('me/attic', 'claude').effective, 'claude')
  } finally {
    if (before === null) {
      rmSync(path, { force: true })
    } else {
      writeFileSync(path, before)
    }
    for (const desk of desksForTest) {
      desks.delete(desk.id)
    }
    rmSync(main, { recursive: true, force: true })
  }
})

test('the issue model route saves an alias for one project or All, clears it, and the chore table takes it, while '
  + 'the default agent model stays the config\'s', async () => {
  const main = mkdtempSync(join(tmpdir(), 'agent-desk-models-'))
  writeFileSync(join(main, '.agent-desk.json'), '{ "chores": { "every": { "audit": 7 } } }\n')
  const [shed, attic] = ['shed', 'attic'].map((id, index): Desk => ({
    id, repo: `me/${id}`, owner: 'me', title: id, main, chores: ['audit'], issueRunner: index === 0 ? 'claude' : 'codex',
    board: null, at: 0, refreshing: false, starting: new Map(), labels: {}, models: {}, chorePrs: {},
    schedulePr: null, modelsFor: '', known: null, refreshes: 0, commands: 0,
  }))
  desks.set(shed.id, shed)
  desks.set(attic.id, attic)
  const path = join(TEST_HOME, 'state', 'agent-desk', 'hold.json')
  const before = existsSync(path) ? readFileSync(path, 'utf8') : null
  const saved = () => JSON.parse(readFileSync(path, 'utf8')).issueModels
  const real = host.run
  const tables: string[][] = []
  host.run = async (argv, cwd, stdin) => {
    if (argv.includes('table')) {
      tables.push(argv.slice(argv.findIndex(arg => arg.endsWith('.agent-desk.json')) + 1))
    }
    return real(argv, cwd, stdin)
  }
  try {
    assert.equal((await postTo('/api/issue-model', { desk: 'cellar', model: 'opus' })).status, 404)
    assert.equal((await postTo('/api/issue-model', { model: 'opus' })).status, 404)
    for (const model of [null, 'mixed', 'claude-opus-5-5', 'gpt-5']) {
      assert.equal((await postTo('/api/issue-model', { desk: 'shed', model })).status, 400, String(model))
    }
    assert.equal((await postTo('/api/issue-model', { desk: 'shed', model: 'haiku' },
      { ...JSON_POST, origin: 'http://evil.example' })).status, 403)
    assert.equal((await postTo('/api/issue-model', { desk: 'shed', model: 'haiku' })).status, 200)
    assert.deepEqual(saved(), { 'me/shed': 'haiku' })
    assert.deepEqual(issueModelOf('me/shed'), { override: 'haiku' })
    assert.deepEqual(issueModelOf('me/attic'), { override: null })

    await rebuild(shed)
    assert.deepEqual(shed.models.audit, { model: 'haiku', effort: 'high' }, 'the override keeps the audit\'s effort')
    assert.equal(shed.models.agent?.model, 'haiku')
    assert.equal(shed.defaultModel, 'opus', 'the default skips the override')
    assert.equal((await postTo('/api/issue-model', { all: true, model: 'fable' })).status, 200)
    assert.deepEqual(saved(), { 'me/shed': 'fable', 'me/attic': 'fable' })
    await rebuild(shed)
    await rebuild(attic)
    assert.equal(shed.models.audit?.model, 'fable')
    assert.equal(attic.models.audit?.model, 'opus', 'a Codex project\'s table keeps its models')
    assert.equal((await postTo('/api/issue-model', { desk: 'shed', model: 'default' })).status, 200)
    await rebuild(shed)
    assert.equal(shed.models.audit?.model, 'opus')
    assert.equal((await postTo('/api/issue-model', { all: true, model: 'default' })).status, 200)
    assert.equal(saved(), undefined)
    assert.deepEqual(tables, [['--model', 'haiku', 'table', 'audit'], ['--model', 'fable', 'table', 'audit'],
      ['table', 'audit'], ['table', 'audit']])

    for (const [agent, shown] of [['"sonnet"', 'sonnet'], ['""', '']]) {
      writeFileSync(join(main, '.agent-desk.json'), `{ "models": { "agent": { "model": ${agent} } } }\n`)
      shed.modelsFor = ''
      await rebuild(shed)
      assert.equal(shed.defaultModel, shown, `models.agent.model ${agent}`)
    }
  } finally {
    host.run = real
    desks.delete(shed.id)
    desks.delete(attic.id)
    if (before === null) {
      rmSync(path, { force: true })
    } else {
      writeFileSync(path, before)
    }
    rmSync(main, { recursive: true, force: true })
  }
})
