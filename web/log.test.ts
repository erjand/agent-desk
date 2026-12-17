// Run with: node --test web/
// First, so the server's modules read the temporary folders it sets.
import { TEST_HOME } from './test-env.ts'
import assert from 'node:assert/strict'
import { mkdirSync, mkdtempSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { test } from 'node:test'

import type { Board, Row } from '../inbox/types'
import { act } from './card-actions.ts'
import { pendingOf, scheduleWorktree } from './chores.ts'
import { expected, JOURNAL_HINT, requestEntry, TAG } from './log.ts'
import { loop, readDesks, rebuild } from './server.ts'
import { postTo } from './server-fixture.ts'
import { desks, host, runnerFor } from './state.ts'
import type { Desk } from './state.ts'

/** Runs `work` and returns what it wrote with console.error, one string per call. */
async function logged(work: () => Promise<unknown>): Promise<string[]> {
  const lines: string[] = []
  const real = console.error
  console.error = (...args: unknown[]) => { lines.push(args.map(String).join(' ')) }
  try {
    await work()
  } finally {
    console.error = real
  }
  return lines
}

test('a command that fails logs its argv, folder, exit code, time, and the last 20 lines of its stderr', async () => {
  const script = 'for n in $(seq 1 25); do echo "line $n" >&2; done; exit 3'
  const entries = await logged(() => host.run(['sh', '-c', script], TEST_HOME))
  assert.equal(entries.length, 1)
  const [head = '', ...tail] = (entries[0] ?? '').split('\n')
  assert.match(head, new RegExp(`^${TAG} error: command failed \\(exit 3, \\d+\\.\\ds\\) in ${TEST_HOME}: sh -c '`))
  assert.ok(head.includes(script), head)
  // The tail keeps the stderr's last 20 lines, indented, after a line that counts the 5 it dropped.
  assert.deepEqual(tail, ['    (5 earlier lines dropped)',
    ...Array.from({ length: 20 }, (_, index) => `    line ${index + 6}`)])
})

test('a command whose stderr fits keeps all of it, and one that wrote none logs its line alone', async () => {
  const short = await logged(() => host.run(['sh', '-c', 'echo "agent-desk: database is locked" >&2; exit 1']))
  assert.deepEqual(short[0]?.split('\n').slice(1), ['    agent-desk: database is locked'])
  const quiet = await logged(() => host.run(['false']))
  assert.match(quiet[0] ?? '', /^agent-desk-web: error: command failed \(exit 1, [\d.]+s\) in .*: false$/)
})

test('a command past its time limit logs that it timed out, and one that can\'t start says why', async () => {
  const timed = await logged(() => runnerFor(200)(['sh', '-c', 'echo started >&2; sleep 5']))
  assert.equal(timed.length, 1)
  assert.match(timed[0] ?? '', /^agent-desk-web: error: command failed \(timed out, 0\.[2-9]s\) in .*: sh -c 'echo/)
  assert.ok(timed[0]?.endsWith('\n    started'), timed[0])
  const missing = await logged(() => host.run(['agent-desk-no-such-program']))
  assert.match(missing[0] ?? '', /command failed \(couldn't start: ENOENT, /)
})

test('a command that works, and a question the server expects a no to, log nothing', async () => {
  assert.deepEqual(await logged(async () => {
    assert.equal(await host.run(['sh', '-c', 'echo fine; echo chatter >&2']), 'fine\n')
    assert.equal(await host.run(['ps', '-p', '999999999', '-o', 'args=']), null)
  }), [])
  const failure = { cwd: '/', signal: null, timedOut: false, ms: 5, stderr: '' }
  assert.equal(expected({ ...failure, argv: ['git', '-C', 'x', 'merge-base', '--is-ancestor', 'a', 'b'], code: 1 }),
    true)
  assert.equal(expected({ ...failure, argv: ['git', 'rev-parse', '--verify', '--quiet', 'x'], code: 1 }), true)
  assert.equal(expected({ ...failure, argv: ['nvidia-smi'], code: 'ENOENT' }), true)
  // A picture or file a review asks git for, at a ref or path that isn't there.
  const blob = { ...failure, argv: ['git', 'cat-file', 'blob', 'x'], code: 128 }
  for (const said of ["fatal: invalid object name 'refs/remotes/origin/pr-assets'.",
    'fatal: Not a valid object name main:shot.png', "fatal: path '6/shot.png' does not exist in 'main'",
    "fatal: path 'shot.png' exists on disk, but not in 'main'"]) {
    assert.equal(expected({ ...blob, stderr: `${said}\n` }), true, said)
  }
  // A question that fails another way, or says why on stderr, is a failure.
  assert.equal(expected({ ...failure, argv: ['git', 'merge-base', '--is-ancestor', 'a', 'b'], code: 128 }), false)
  assert.equal(expected({ ...failure, argv: ['ps', '-p', '1'], code: 1, stderr: 'ps: bad' }), false)
  assert.equal(expected({ ...failure, argv: ['git', 'log'], code: 1 }), false)
  assert.equal(expected({ ...blob, stderr: 'fatal: not a git repository (or any of the parent directories): .git' }),
    false)
  assert.equal(expected({ ...blob, code: 'ERR_CHILD_PROCESS_STDIO_MAXBUFFER', stderr: '' }), false)
})

test('the store refusing the Delete Issue check logs nothing, and a refused delete or a failed check logs', () => {
  const failure = { cwd: '/', signal: null, timedOut: false, ms: 5, code: 1 }
  const probe = ['python3', '-B', '/desk/lib/store_cli.py', 'issue', 'delete', '10', '--repo', 'me/orchard']
  const refused = 'agent-desk: #10 has review #11; the branch agent/issue-10, so it can\'t be deleted. Close it '
    + 'instead with `agent-desk issue close 10 --reason not-planned`.\n'
  assert.equal(expected({ ...failure, argv: probe, stderr: refused }), true)
  // The delete itself, refused the same way, is a write that failed.
  assert.equal(expected({ ...failure, argv: [...probe, '--yes'], stderr: refused }), false)
  assert.equal(expected({ ...failure, argv: [...probe, '-y'], stderr: refused }), false)
  // The check failing for another reason: a locked database, a crash, a time limit, or a number with no issue.
  for (const stderr of ['agent-desk: database is locked\n',
    `Traceback (most recent call last):\n  File "store_cli.py"\n${refused}`,
    'agent-desk: me/orchard has no issue #10.\n']) {
    assert.equal(expected({ ...failure, argv: probe, stderr }), false, stderr)
  }
  assert.equal(expected({ ...failure, argv: probe, stderr: refused, code: null, signal: 'SIGTERM', timedOut: true }),
    false)
})

test('a write the server refuses logs its method, path, project, item, status, and error, and none of its text',
  async () => {
    const entries = await logged(async () => {
      const answer = await postTo('/api/comment', { desk: 'nowhere', number: 12, text: 'my private words' })
      assert.equal(answer.status, 404)
    })
    assert.deepEqual(entries, [`${TAG} warning: POST /api/comment in nowhere #12 answered 404: no such project`])
    // A failure from 500 is an error, and names the error of the command behind it.
    assert.equal(requestEntry('POST', '/api/act', { desk: 'game', key: 'next-80' }, 502,
      'the store refused the close', ['exit 1: agent-desk: database is locked']),
    'POST /api/act in game (card next-80) answered 502: the store refused the close'
      + ' (command: exit 1: agent-desk: database is locked)')
    // A project or card of another shape than a name stays out.
    assert.equal(requestEntry('POST', '/api/edit', { desk: 'a b\nc', number: '7', key: {} }, 400, 'bad'),
      'POST /api/edit answered 400: bad')
  })

test('a write that works logs nothing', async () => {
  assert.deepEqual(await logged(async () => {
    assert.equal((await postTo('/api/chat-stop', {})).status, 200)
  }), [])
})

test('a card action that fails logs the command error behind it, and its toast says where to look', async () => {
  const row: Row = { key: 'queued-1217', text: 'queued    Fix', number: 1217, request: 2658, title: 'Fix',
    state: 'queued', actions: ['cancel'] }
  const board: Board = { at: '', runners: [], needs: [], merging: [], design: [], designTotal: 0, queued: [row],
    next: [], blocked: [], backlog: [], ideas: [], merged: [], chores: [], error: null }
  const desk = { id: 'mountain', repo: 'me/mountain', owner: 'me', title: 'Mountain', main: TEST_HOME, chores: [],
    board, at: 0, refreshing: false, starting: new Map(), labels: {}, models: {}, chorePrs: {}, modelsFor: '',
    schedulePr: null, known: null, refreshes: 0, commands: 0 } as Desk
  const real = { run: host.run, fail: loop.fail, refresh: loop.refresh }
  const toasts: string[] = []
  // The cancel's command runs as a script that fails the way the dispatcher does when the store is locked.
  host.run = () => real.run(['sh', '-c', 'echo "agent-desk: database is locked" >&2; exit 1'])
  loop.fail = (_desk, text) => { toasts.push(text) }
  loop.refresh = async () => {}
  desks.set(desk.id, desk)
  try {
    const entries = await logged(() => act(loop, desk, row, 'cancel'))
    assert.equal(entries.length, 2)
    assert.match(entries[0] ?? '', /^agent-desk-web: error: command failed \(exit 1, /)
    assert.equal(entries[1], `${TAG} error: card action cancel failed in mountain on #1217: exit 1: agent-desk:`
      + ' database is locked')
    assert.deepEqual(toasts, [`Couldn't cancel the queued run for #1217. It may have started already. ${JOURNAL_HINT}`])
  } finally {
    host.run = real.run
    loop.fail = real.fail
    loop.refresh = real.refresh
    desks.clear()
  }
})

/** A desk for a project whose main checkout is a new folder, with no board read yet. */
function deskIn(id: string): Desk {
  const main = mkdtempSync(join(TEST_HOME, `${id}-`))
  return { id, repo: `me/${id}`, owner: 'me', title: id, main, chores: [], board: null, at: 0, refreshing: false,
    starting: new Map(), labels: {}, models: {}, chorePrs: {}, modelsFor: '', schedulePr: null, known: null,
    refreshes: 0, commands: 0 } as Desk
}

test('a project whose config doesn\'t parse logs once that it was skipped, and one without a config logs nothing',
  async () => {
    const [broken, bare, good] = ['broken', 'bare', 'good'].map(name => mkdtempSync(join(TEST_HOME, `${name}-`)))
    const config = join(broken ?? '', '.agent-desk.json')
    writeFileSync(config, '{ "title": "Broken", }\n')
    writeFileSync(join(good ?? '', '.agent-desk.json'), '{ "title": "Good" }\n')
    mkdirSync(join(TEST_HOME, 'config', 'agent-desk'), { recursive: true })
    writeFileSync(join(TEST_HOME, 'config', 'agent-desk', 'projects'),
      `me/broken ${broken}\nme/bare ${bare}\nme/good ${good}\n`)
    try {
      const first = await logged(readDesks)
      assert.deepEqual([...desks.keys()], ['good'])
      assert.equal(first.length, 1)
      assert.match(first[0] ?? '', new RegExp(`^${TAG} error: skipped project me/broken: couldn't read ${config}: \\S`))
      // The server reads the projects again on each change to the store, and the same error logs no second line.
      assert.deepEqual(await logged(readDesks), [])
      // Once the config reads cleanly, the next time it breaks logs again.
      writeFileSync(config, '{ "title": "Broken" }\n')
      assert.deepEqual(await logged(readDesks), [])
      assert.ok(desks.has('broken'))
      writeFileSync(config, '{')
      assert.equal((await logged(readDesks)).length, 1)
    } finally {
      desks.clear()
    }
  })

test('a board read that fails logs once until its error changes or it reads cleanly, and so does a model table',
  async () => {
    const desk = deskIn('stale')
    const real = { run: host.run, now: host.now }
    let failure: string | null = 'database is locked'
    let table = 'Traceback (most recent call last):'
    host.now = async () => {
      if (failure !== null) {
        throw new Error(failure)
      }
      return Date.now()
    }
    // A clean read of an empty store, a model table as python prints it, and the project's default agent model.
    host.run = async argv => (argv.includes('table') ? table : argv.includes('agent') ? 'opus\n'
      : JSON.stringify({ repo: desk.repo, issues: [], reviews: [], merged: [], runs: [] }))
    try {
      const read = async () => {
        desk.modelsFor = ''
        return logged(() => rebuild(desk))
      }
      assert.deepEqual(await read(), [`${TAG} error: couldn't read the board of me/stale: database is locked`])
      assert.equal(desk.board?.error, 'Couldn\'t read the board: Error: database is locked')
      assert.deepEqual(await read(), [])
      failure = 'disk I/O error'
      assert.deepEqual(await read(), [`${TAG} error: couldn't read the board of me/stale: disk I/O error`])
      // The board reads cleanly, and the model table Python printed isn't JSON, so the desk keeps the last one.
      failure = null
      desk.models = { audit: { model: 'sonnet', effort: 'low' } }
      const kept = await read()
      assert.equal(desk.board?.error, null)
      assert.equal(kept.length, 1)
      assert.match(kept[0] ?? '', new RegExp(`^${TAG} error: kept the last model table of me/stale: couldn't read `
        + 'the new one: \\S'))
      assert.deepEqual(desk.models, { audit: { model: 'sonnet', effort: 'low' } })
      assert.deepEqual(await read(), [])
      // After a clean read, the same failure logs again.
      table = '{}'
      assert.deepEqual(await read(), [])
      failure = 'disk I/O error'
      assert.equal((await read()).length, 1)
      failure = null
      table = 'Traceback (most recent call last):'
      assert.equal((await read()).length, 1)
    } finally {
      host.run = real.run
      host.now = real.now
    }
  })

test('a chore schedule config that doesn\'t parse logs once, and a missing schedule worktree logs nothing',
  async () => {
    const desk = deskIn('chores')
    desk.schedulePr = 9
    writeFileSync(join(desk.main, '.agent-desk.json'), '{ "chores": { "every": { "audit": 14 } } }\n')
    assert.deepEqual(await logged(async () => assert.deepEqual(pendingOf(desk), {})), [])
    const branch = join(scheduleWorktree(desk.main), '.agent-desk.json')
    mkdirSync(scheduleWorktree(desk.main))
    writeFileSync(branch, '{ "chores": { "every": { "audit": 3 }, } }\n')
    const entries = await logged(async () => assert.deepEqual(pendingOf(desk), {}))
    assert.equal(entries.length, 1)
    assert.match(entries[0] ?? '', new RegExp(`^${TAG} error: couldn't read the chore schedule of me/chores in `
      + `${branch}: \\S`))
    // The page reads the schedule on each state it sends, and the same error logs no second line.
    assert.deepEqual(await logged(async () => pendingOf(desk)), [])
    writeFileSync(branch, '{ "chores": { "every": { "audit": 3 } } }\n')
    assert.deepEqual(await logged(async () => assert.deepEqual(pendingOf(desk), { audit: { every: 3, pr: 9 } })), [])
  })
