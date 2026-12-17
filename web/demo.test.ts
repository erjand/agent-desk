// Run with: node --test web/
import assert from 'node:assert/strict'
import { execFileSync } from 'node:child_process'
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { DatabaseSync } from 'node:sqlite'
import { type TestContext, test } from 'node:test'

import { choreLogOf } from './agent-log.ts'
import { buildDemo, DEMO_PROJECTS, DEMO_SESSION } from './demo.ts'
import type { Desk } from './state.ts'
import { storePath, useStore } from './store.ts'
import { logOf } from './web-service.ts'

const DESK = join(import.meta.dirname, '..', 'bin', 'agent-desk')

/** A new temporary folder, removed when the test `t` ends. */
function scratch(t: TestContext): string {
  const folder = mkdtempSync(join(tmpdir(), 'agent-desk-demo-test-'))
  t.after(() => rmSync(folder, { recursive: true, force: true }))
  return folder
}

test('the demo lists only its made-up projects, and each one\'s board reads cards from the demo\'s own store', t => {
  const root = join(scratch(t), 'demo')
  const { config, state } = buildDemo(root)
  const listed = readFileSync(join(config, 'agent-desk', 'projects'), 'utf8').trim().split('\n').map(line => {
    const [repo = '', path = ''] = line.split(' ')
    return { repo, path }
  })
  assert.deepEqual(listed.map(one => one.repo), DEMO_PROJECTS.map(one => one.repo))

  // The server's programs run without the variables that point them at another repository, as childEnv leaves them.
  const env = Object.fromEntries(Object.entries(process.env).filter(([name]) =>
    !['GH_REPO', 'AGENT_DESK_RUN', 'AGENT_DESK_AUTHOR'].includes(name)))
  const boards = listed.map(({ path }) => JSON.parse(execFileSync(DESK, ['board', '--json'],
    { cwd: path, env: { ...env, XDG_CONFIG_HOME: config, XDG_STATE_HOME: state }, encoding: 'utf8' })))
  assert.deepEqual(boards.map(board => board.repo), listed.map(one => one.repo))
  for (const board of boards) {
    assert.ok(board.issues.length > 0, `${board.repo} has issues`)
    assert.ok(board.reviews.length > 0, `${board.repo} has reviews`)
  }
  const states = new Set(boards.flatMap(board => board.issues.map((one: { status: string }) => one.status)))
  assert.deepEqual([...states].sort(), ['in-progress', 'needs-design', 'on-hold', 'open', 'queued'])
  assert.deepEqual(boards.flatMap(board => board.runs.map((one: { kind: string; status: string }) =>
    `${one.kind} ${one.status}`)).sort(), ['agent failed', 'agent requested', 'agent requested', 'agent requested',
    'agent requested', 'agent running', 'agent running', 'agent timed-out', 'chore running', 'fix failed',
    'fix requested'])
  // Lighthouse's review #9 waits in the merge queue on its auto-fix, which waits for Start, #11 behind it runs its own
  // check, which holds a check slot past its usual time, and #13 only waits its turn.
  assert.deepEqual(boards[1]?.queue.queue.map(({ since, check, ...one }: { since: number
    check?: { done: number; total: number; late: boolean } }) => ({ ...one, timed: since > 0,
    ...(check ? { check: [check.done, check.total, check.late] } : {}) })), [
    { pr: 9, note: 'conflicts with main; auto-fix resolving', state: 'merging', timed: true },
    { pr: 11, note: 'waiting', state: 'waiting', timed: true, check: [290, 412, true] },
    { pr: 13, note: 'waiting', state: 'waiting', timed: true }])
  assert.deepEqual(boards[1]?.queue.slots, [
    { text: 'check slot 1: #11 own check, running 18 min, past its usual 11 min, 290/412 tests', late: true },
    { text: 'check slot 2: free', late: false }])
  assert.deepEqual(boards[1]?.runs.filter((one: { kind: string }) => one.kind === 'fix')
    .map((one: { target: string; gate: string }) => [one.target, one.gate]), [['9', 'mode']])
  // Kiln's run on #8 stalled 14 minutes ago in a deadlocked test.
  const stalled = boards[2]?.runs.find((one: { stalled?: unknown }) => one.stalled)
  assert.deepEqual([stalled?.target, stalled?.stalled?.tool, stalled?.stalled?.summary],
    ['8', 'Bash', 'pytest tests/test_logger.py -x'])
  // Kiln's auto-fix failed on an open review, whose card in Needs You says so.
  const fixed = boards[2]?.runs.find((one: { kind: string }) => one.kind === 'fix')
  assert.ok(boards[2]?.reviews.some((one: { number: number }) => String(one.number) === fixed?.target))
  assert.equal(boards[0]?.merged.length, 1)
  // Orchard's overrides lower its agent slots below its config's and cap its gpu runs, as `agent-desk slots` reads
  // them.
  const slots = execFileSync('python3', ['-B', join(import.meta.dirname, '..', 'lib', 'hold.py'), 'slots',
    'demo/orchard'], { env: { ...env, XDG_CONFIG_HOME: config, XDG_STATE_HOME: state }, encoding: 'utf8' })
  assert.match(slots, /agent\s+2\s+config\s+3\s+override/)
  assert.match(slots, /gpu\s+1\s+config\s+-\s+override/)
  assert.deepEqual(boards.map(board => [board.slots.agent, board.slots.gpu]), [[2, 1], [3, null], [3, null]])
  // The store's backup failed its push, so every board's GitHub rows end with the backup's in the warning tone.
  assert.deepEqual(boards.map(board => board.backup?.error?.startsWith('the push to')), [true, true, true])
  // The header's account control reads the subscription's week and the API key's month, with no key set.
  const account = JSON.parse(execFileSync('python3', ['-B', join(import.meta.dirname, '..', 'lib', 'account.py'),
    'json'], { env: { ...env, XDG_CONFIG_HOME: config, XDG_STATE_HOME: state }, encoding: 'utf8' }))
  assert.deepEqual(account, { account: 'subscription', spent: 63.2, budget: { on: true, dollars: 200 }, held: false,
    key: { set: false, ending: null } })
  assert.equal(JSON.parse(readFileSync(join(state, 'agent-desk', 'usage.json'), 'utf8')).percent, 41.3)
})

test('the demo\'s Orchard #2 has an agent session whose beats and crash fall between its transcript\'s lines', t => {
  const root = join(scratch(t), 'demo')
  const { state, transcripts } = buildDemo(root)
  const worktree = join(root, 'projects', 'orchard-issue-2').replace(/[^a-zA-Z0-9]/g, '-')
  const log = execFileSync('python3', ['-B', join(import.meta.dirname, '..', 'lib', 'agent_log.py'),
    join(state, 'agent-desk', 'beats', DEMO_SESSION)],
  { input: readFileSync(join(transcripts, worktree, `${DEMO_SESSION}.jsonl`)), encoding: 'utf8' }).split('\n')
  const beats = log.flatMap((line, at) => (line.startsWith('\x1e') ? [at] : []))
  assert.equal(beats.length, 9)
  assert.ok(beats[0]! > 0 && beats.at(-1)! < log.filter(Boolean).length - 1, 'agent lines come before and after')
  // The lint run failed, the test and bench runs took minutes, and a crash goes in plain among them.
  assert.ok(log.some(line => / ← Bash \d+ s, failed: error: line too long/.test(line)))
  assert.ok(log.some(line => / ← Bash 16 min$/.test(line)))
  assert.ok(log.some(line => /^\d\d:\d\d:\d\d A process under the run crashed: tally-native \(SIGSEGV\)$/.test(line)))
})

test('the demo\'s running Lighthouse chore has an agent session its Agent Log finds on its branch\'s worktree',
  async t => {
  const root = join(scratch(t), 'demo')
  const { state, transcripts } = buildDemo(root)
  const kept = process.env.AGENT_DESK_TRANSCRIPTS
  process.env.AGENT_DESK_TRANSCRIPTS = transcripts
  const database = join(state, 'agent-desk', 'desk.sqlite')
  useStore(database)
  t.after(() => {
    useStore(storePath())
    if (kept === undefined) {
      delete process.env.AGENT_DESK_TRANSCRIPTS
    } else {
      process.env.AGENT_DESK_TRANSCRIPTS = kept
    }
  })
  const db = new DatabaseSync(database, { readOnly: true })
  const { id } = db.prepare("SELECT id FROM runs WHERE project = 'demo/lighthouse' AND kind = 'chore'").get() as
    { id: number }
  db.close()
  const main = join(root, 'projects', 'lighthouse')
  const log = await choreLogOf({ id: 'lighthouse', repo: 'demo/lighthouse', main } as Desk, id)
  assert.equal(log?.session, '5e8b3a71-2c4d-4f6e-9a0b-7c1d2e3f4a5b')
  assert.match(log?.worktree ?? '', /\/lighthouse-chore-add-tests-\d{8}-\d{4}$/)
  assert.ok(log?.lines.some(line => / → Bash: Run the new tests · pytest tests\/test_rotation\.py$/.test(line)))
})

test('the demo\'s journal reads as the service\'s log, and adds a line after its cursor', t => {
  const root = scratch(t)
  buildDemo(root)
  const journal = (...args: string[]) => logOf(execFileSync(join(root, 'bin', 'journalctl'), args, { encoding: 'utf8' }))
  const first = journal('--user', '--unit', 'agent-desk-web.service', '--lines', '200')
  assert.equal(first.lines.length, 7)
  assert.match(first.lines[0] ?? '', /^\S+ demo systemd\[1061\]: Started agent-desk web page/)
  assert.ok(first.cursor)
  const next = journal('--after-cursor', first.cursor ?? '')
  assert.equal(next.lines.length, 1)
  assert.ok(next.cursor)
})

test("the demo's barn review shows four pictures across its description and comments, from its own store", t => {
  const { state } = buildDemo(join(scratch(t), 'demo'))
  const db = new DatabaseSync(join(state, 'agent-desk', 'desk.sqlite'), { readOnly: true })
  const { body } = db.prepare("SELECT body FROM items WHERE project = 'demo/orchard' AND number = 9").get() as
    { body: string }
  const comments = (db.prepare("SELECT body FROM comments WHERE project = 'demo/orchard' AND number = 9 ORDER BY id")
    .all() as { body: string }[]).map(one => one.body)
  const paths = new Map((db.prepare('SELECT hash, path FROM assets').all() as { hash: string; path: string }[])
    .map(one => [one.hash, one.path]))
  db.close()
  const shown = [body, ...comments].map(text => [...text.matchAll(/\/api\/asset\/([0-9a-f]{64})/g)]
    .map(one => one[1]!))
  assert.deepEqual(shown.map(hashes => hashes.length), [2, 1, 1])
  for (const hash of shown.flat()) {
    const path = paths.get(hash) ?? ''
    assert.ok(path.startsWith(join(state, 'agent-desk', 'assets')), path)
    assert.equal(readFileSync(path).subarray(1, 4).toString('latin1'), 'PNG')
  }
})

test('the demo builds only in an empty or new folder', t => {
  const root = scratch(t)
  writeFileSync(join(root, 'notes.txt'), 'mine')
  assert.throws(() => buildDemo(root), /isn't empty/)
})
