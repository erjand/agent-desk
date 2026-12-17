// Run with: node --test web/
// Tests of the Dependencies section's Edit on the server: adding and removing an issue's blockers and setting or
// clearing its parent through the store as you, and the refusals that keep the links sound.
// First, so the server's modules read the temporary folders it sets.
import { TEST_HOME } from './test-env.ts'
import assert from 'node:assert/strict'
import { mkdirSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { DatabaseSync } from 'node:sqlite'
import { after, test } from 'node:test'

import { editLinks } from './issue-links.ts'
import { runStore } from './review.ts'
import { postTo } from './server-fixture.ts'
import { desks, host } from './state.ts'
import type { Desk } from './state.ts'
import { storeFixture } from './store-fixture.ts'
import { storePath } from './store.ts'

const REPO = 'me/shed'
const MAIN = join(TEST_HOME, 'shed')
mkdirSync(MAIN, { recursive: true })
mkdirSync(dirname(storePath()), { recursive: true })
// #1 to #5 are issues, and #6 is a review.
storeFixture([`p = ${JSON.stringify(REPO)}`, ...['Roof', 'Walls', 'Door', 'Paint', 'Floor']
  .map(title => `store.create(p, "issue", ${JSON.stringify(title)}, labels=["agent-ready"])`),
'store.create(p, "review", "Hang the door", branch="agent/issue-3")'].join('\n'), storePath())
const desk = { id: 'shed', repo: REPO, owner: 'me', title: 'Shed', main: MAIN, chores: [], board: null, at: 0,
  refreshing: false, starting: new Map(), labels: {}, models: {}, chorePrs: {}, schedulePr: null, modelsFor: '',
  known: null, refreshes: 0, commands: 0 } as Desk
desks.set('shed', desk)

// The board each write refreshes reads nothing, and its reads are counted.
const real = host.run
let boardReads = 0
host.run = async argv => {
  boardReads += argv.some(arg => arg.includes('board --json')) ? 1 : 0
  return null
}
after(async () => {
  // The board reads each write set off finish before the stand-in goes.
  await new Promise(resolve => setTimeout(resolve, 50))
  host.run = real
  desks.delete('shed')
})

/** The project's `blocks` and `parent` links as the store holds them, each as `<from> <kind> <to>`. */
function links(): string[] {
  const db = new DatabaseSync(storePath(), { readOnly: true })
  try {
    return (db.prepare('SELECT from_number, kind, to_number FROM links WHERE project = ? ORDER BY kind, from_number,'
      + ' to_number').all(REPO) as { from_number: number; kind: string; to_number: number }[])
      .map(one => `${one.from_number} ${one.kind} ${one.to_number}`)
  } finally {
    db.close()
  }
}

/** The numbers of an issue's relations of each kind, as the edit answers with them. */
function numbers(done: Awaited<ReturnType<typeof editLinks>>) {
  assert.ok(!('error' in done), JSON.stringify(done))
  return { parent: done.parent?.number ?? null, blockedBy: done.blockedBy.map(one => one.number),
    blocking: done.blocking.map(one => one.number), subs: done.subs.map(one => one.number) }
}

test('an edit adds and removes an issue\'s blockers and sets, moves, and clears its parent through the store',
  async () => {
  assert.deepEqual(numbers(await editLinks(desk, 4, { addBlockedBy: [2, 3, 2] })),
    { parent: null, blockedBy: [2, 3], blocking: [], subs: [] })
  assert.deepEqual(links(), ['2 blocks 4', '3 blocks 4'])
  // The start order the store sorts puts the new blockers ahead of what they block.
  const sorted = await runStore(desk, ['queue', 'order', '--sort', '--repo', REPO], '')
  assert.ok('out' in sorted)
  assert.deepEqual(sorted.out.trim().split('\n').map(line => line.split('\t')[1]), ['#1', '#2', '#3', '#5', '#4'])
  // A blocker it has already, and one it lacks, write nothing.
  assert.deepEqual(numbers(await editLinks(desk, 4, { addBlockedBy: [3], removeBlockedBy: [2, 5] })),
    { parent: null, blockedBy: [3], blocking: [], subs: [] })
  assert.deepEqual(numbers(await editLinks(desk, 4, { parent: 1 })),
    { parent: 1, blockedBy: [3], blocking: [], subs: [] })
  assert.deepEqual(numbers(await editLinks(desk, 4, { parent: 2, removeBlockedBy: [3] })),
    { parent: 2, blockedBy: [], blocking: [], subs: [] })
  assert.deepEqual(links(), ['4 parent 2'])
  assert.deepEqual(numbers(await editLinks(desk, 4, { parent: null })),
    { parent: null, blockedBy: [], blocking: [], subs: [] })
  // Clearing the parent of an issue without one writes nothing.
  assert.deepEqual(numbers(await editLinks(desk, 4, { parent: null })),
    { parent: null, blockedBy: [], blocking: [], subs: [] })
  assert.deepEqual(links(), [])
})

test('an edit refuses a number that isn\'t one of the project\'s issues, a blocker that is the issue, and a parent '
  + 'that would make a loop, and says why', async () => {
  await editLinks(desk, 2, { parent: 1 })
  await editLinks(desk, 3, { parent: 2 })
  const before = links()
  for (const [number, sent, status, error] of [
    [4, { addBlockedBy: [99] }, 400, `#99 isn't an issue in ${REPO}`],
    [4, { addBlockedBy: [6] }, 400, `#6 isn't an issue in ${REPO}`],
    [4, { parent: 99 }, 400, `#99 isn't an issue in ${REPO}`],
    [4, { addBlockedBy: [4] }, 400, '#4 can\'t block itself'],
    [4, { parent: 4 }, 400, '#4 can\'t be its own parent'],
    // #2 is #1's sub-issue and #3 is #2's, so neither can hold #1.
    [1, { parent: 2 }, 400, '#2 is under #1 among its sub-issues, so making it the parent would make a loop'],
    [1, { parent: 3 }, 400, '#3 is under #1 among its sub-issues, so making it the parent would make a loop'],
    [4, { addBlockedBy: [5], removeBlockedBy: [5] }, 400, 'you can\'t add and remove the same blocker'],
    [4, {}, 400, 'a links edit needs a blocker to add or remove, or a parent to set or clear'],
    [4, { addBlockedBy: 5 }, 400, 'blockers are issue numbers'],
    [4, { removeBlockedBy: ['#5'] }, 400, 'blockers are issue numbers'],
    [4, { addBlockedBy: [0] }, 400, 'blockers are issue numbers'],
    [4, { parent: '1' }, 400, 'the parent must be one issue number, or none'],
    [6, { parent: 1 }, 404, 'no such issue'],
    [99, { parent: 1 }, 404, 'no such issue'],
  ] as const) {
    assert.deepEqual(await editLinks(desk, number, sent), { status, error }, JSON.stringify([number, sent]))
  }
  assert.deepEqual(links(), before)
  // Moving #3 out from under #1 lets #1 go under it.
  await editLinks(desk, 3, { parent: null })
  assert.equal(numbers(await editLinks(desk, 1, { parent: 3 })).parent, 3)
  await editLinks(desk, 1, { parent: null })
  await editLinks(desk, 2, { parent: null })
})

test('POST /api/links answers with the issue\'s relations and reads the board again, or refuses with the reason',
  async () => {
  const reads = boardReads
  const done = await postTo('/api/links', { desk: 'shed', number: 5, addBlockedBy: [1] })
  assert.equal(done.status, 200)
  assert.deepEqual((done.data.blockedBy as { ref: string }[]).map(one => one.ref), ['#1'])
  await new Promise(resolve => setTimeout(resolve, 20))
  assert.ok(boardReads > reads)
  assert.deepEqual(await postTo('/api/links', { desk: 'shed', number: 5, addBlockedBy: [5] }),
    { status: 400, data: { error: '#5 can\'t block itself' } })
  assert.deepEqual(await postTo('/api/links', { desk: 'attic', number: 5, parent: 1 }),
    { status: 404, data: { error: 'no such project' } })
  await editLinks(desk, 5, { removeBlockedBy: [1] })
})
