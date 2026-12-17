// Run with: node --test web/
// Tests of the routes that write the store through the server: a review's buttons and line comments, the New Issue
// form and its template, a comment's Edit, a close as a duplicate, and Delete Issue. The queue, hold, and runner routes
// are in server-holds.test.ts.
// First, so the server's modules read the temporary folders it sets.
import './test-env.ts'
import assert from 'node:assert/strict'
import { execFileSync } from 'node:child_process'
import { createHash } from 'node:crypto'
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { DatabaseSync } from 'node:sqlite'
import { test } from 'node:test'

import { rebuild } from './server.ts'
import { getFrom, JSON_POST, postTo } from './server-fixture.ts'
import { desks, host } from './state.ts'
import type { Desk } from './state.ts'
import { storeFixture } from './store-fixture.ts'
import { storePath } from './store.ts'

test('a review\'s buttons and line comments act on an open review in the store, and a bad or cross-origin post '
  + 'does nothing', async () => {
  const main = mkdtempSync(join(tmpdir(), 'agent-desk-review-'))
  const git = (...args: string[]) => execFileSync('git', ['-C', main, '-c', 'user.name=Test', '-c',
    'user.email=test@localhost', '-c', 'commit.gpgsign=false', ...args], { encoding: 'utf8' }).trim()
  git('init', '-q', '-b', 'main')
  writeFileSync(join(main, 'lawn.txt'), 'grass\n')
  git('add', '.')
  git('commit', '-q', '-m', 'Sow')
  const base = git('rev-parse', 'HEAD')
  git('switch', '-q', '-c', 'agent/issue-1')
  writeFileSync(join(main, 'lawn.txt'), 'grass\nmore grass\nstripes\n')
  git('commit', '-q', '-am', 'Grow')
  const head = git('rev-parse', 'HEAD')
  git('switch', '-q', 'main')
  storeFixture(['p = "me/yard"', 'store.create(p, "issue", "Mow the lawn")',
    `store.create(p, "review", "Mow it", branch="agent/issue-1", head_sha="${head}")`,
    'store.create(p, "review", "Old try", branch="agent/issue-1")', 'store.set_state(p, 3, "closed")',
    'store.create(p, "review", "By hand", branch="mine/edge")'].join('\n'), storePath())
  const desk = { id: 'yard', repo: 'me/yard', owner: 'me', title: 'Yard', main, chores: [], board: null, at: 0,
    refreshing: false, starting: new Map(), labels: {}, models: {}, chorePrs: {},
    schedulePr: null, modelsFor: '', known: null, refreshes: 0, commands: 0 } as Desk
  desks.set('yard', desk)
  const ran: string[][] = []
  let answer: string | null = ''
  const real = host.run
  // git reads the checkout, and every other command answers `answer`.
  host.run = async (argv, cwd, stdin) => {
    if (argv[0] === 'git') {
      return real(argv, cwd, stdin)
    }
    ran.push(argv)
    return argv[2]?.includes('board --json') ? null : answer
  }
  const comments = () => {
    const db = new DatabaseSync(storePath(), { readOnly: true })
    try {
      return db.prepare('SELECT body, path, line, head_sha, to_agent FROM comments WHERE project = ? ORDER BY id')
        .all('me/yard').map(row => ({ ...row }))
    } finally {
      db.close()
    }
  }
  // The commands the actions ran, leaving out the board's reads that follow them.
  const actions = () => ran.filter(argv => argv[0] === 'bash' && !argv[2]?.includes('board --json'))
    .map(argv => argv.slice(2).join(' '))
  try {
    // A line comment keeps its file, its line, and the head the page showed, and waits for Send to agent.
    const line = { desk: 'yard', number: 2, path: 'lawn.txt', line: 3, head, text: 'Mow in stripes.' }
    const posted = await postTo('/api/line-comment', line)
    assert.equal(posted.status, 201)
    assert.deepEqual(comments(), [{ body: 'Mow in stripes.', path: 'lawn.txt', line: 3, head_sha: head,
      to_agent: 0 }])
    for (const bad of [{ line: 0 }, { line: 1.5 }, { path: '' }, { path: 'a\nb' }, { text: ' ' }, { number: 1 },
      { head: '--output=x' }]) {
      assert.notEqual((await postTo('/api/line-comment', { ...line, ...bad })).status, 201, JSON.stringify(bad))
    }
    // A file the diff doesn't change, a head that isn't one of the review's commits, and a closed review take none.
    for (const [bad, error] of [[{ path: 'shed.txt' }, '#2 doesn\'t change shed.txt'],
      [{ head: base }, `${base.slice(0, 7)} isn't a commit of #2; reload the review`],
      [{ head: 'f'.repeat(40) }, 'fffffff isn\'t a commit of #2; reload the review'],
      [{ number: 3 }, '#3 is closed']] as const) {
      assert.deepEqual(await postTo('/api/line-comment', { ...line, ...bad }), { status: 409, data: { error } })
    }
    assert.equal(comments().length, 1)

    // Send to agent posts the box's text and the unsent line comment as one comment to the agent, once, which the
    // store starts with @agent.
    assert.equal((await postTo('/api/review', { desk: 'yard', number: 2, action: 'send', text: '' })).status, 200)
    const sent = comments().at(-1)
    assert.equal(sent?.to_agent, 1)
    assert.equal(sent?.body, '@agent Please address my line comments on the diff.\n\n**Line comments**\n\n'
      + '- `lawn.txt` line 3:\n\n  > Mow in stripes.')
    assert.deepEqual(await postTo('/api/review', { desk: 'yard', number: 2, action: 'send', text: '' }),
      { status: 400, data: { error: 'write a comment or a line comment to send' } })
    assert.equal((await postTo('/api/review', { desk: 'yard', number: 2, action: 'send', text: 'Go on.' })).status,
      200)
    assert.equal(comments().at(-1)?.body, '@agent Go on.')
    // No agent works a branch outside agent/, so Send to agent there sends nothing and says so.
    assert.deepEqual(await postTo('/api/review', { desk: 'yard', number: 4, action: 'send', text: 'Please.' }),
      { status: 409, data: { error: 'no agent works on mine/edge, so the comment wasn\'t sent. Only agent/<slug> '
        + 'branches have an agent' } })
    assert.equal(comments().length, 3)

    // Ready, Merge, and Close run their agent-desk commands on the review.
    for (const action of ['ready', 'merge', 'close']) {
      assert.equal((await postTo('/api/review', { desk: 'yard', number: 2, action })).status, 200, action)
    }
    assert.deepEqual(actions(), [`exec "\${AGENT_DESK_HOME:+$AGENT_DESK_HOME/bin/}agent-desk" "$@" _ review ready 2`,
      `exec "\${AGENT_DESK_HOME:+$AGENT_DESK_HOME/bin/}agent-desk" merges add 2`,
      `exec "\${AGENT_DESK_HOME:+$AGENT_DESK_HOME/bin/}agent-desk" "$@" _ review close 2`])

    // A command that fails reports why, for the page's toast.
    answer = null
    assert.deepEqual(await postTo('/api/review', { desk: 'yard', number: 2, action: 'ready' }),
      { status: 502, data: { error: 'Couldn\'t mark #2 ready' } })
    answer = ''

    // A closed review, an issue, an unknown review or action, and a post from another site do nothing.
    ran.length = 0
    assert.equal((await postTo('/api/review', { desk: 'yard', number: 3, action: 'merge' })).status, 409)
    assert.equal((await postTo('/api/review', { desk: 'yard', number: 1, action: 'merge' })).status, 404)
    assert.equal((await postTo('/api/review', { desk: 'yard', number: 99, action: 'close' })).status, 404)
    assert.equal((await postTo('/api/review', { desk: 'yard', number: 2, action: 'delete' })).status, 404)
    const crossSite = { ...JSON_POST, origin: 'https://attacker.example' }
    assert.deepEqual(await postTo('/api/review', { desk: 'yard', number: 2, action: 'merge' }, crossSite),
      { status: 403, data: { error: 'cross-origin request' } })
    assert.equal((await postTo('/api/line-comment', line, { ...JSON_POST, 'content-type': 'text/plain' })).status,
      403)
    assert.deepEqual(actions(), [])
    assert.equal(comments().length, 3)
    // The board reads each action set off finish before the stand-in goes.
    await new Promise(resolve => setTimeout(resolve, 50))
  } finally {
    host.run = real
    desks.delete('yard')
    rmSync(main, { recursive: true, force: true })
  }
})

test('the New Issue form files an issue as you with its body, labels, Agent-Ready, parent, and blockers, and refuses '
  + 'a bad one with a reason',
  async () => {
    const main = mkdtempSync(join(tmpdir(), 'agent-desk-porch-'))
    storeFixture('store.create("me/porch", "issue", "Sweep the steps")', storePath())
    const desk = { id: 'porch', repo: 'me/porch', owner: 'me', title: 'Porch', main, chores: [], board: null, at: 0,
      refreshing: false, starting: new Map(), labels: {}, models: {}, chorePrs: {},
      schedulePr: null, modelsFor: '', known: null, refreshes: 0, commands: 0 } as Desk
    desks.set('porch', desk)
    // The board's read after a create answers nothing, which leaves the board as it was.
    const real = host.run
    host.run = async () => null
    const stored = () => {
      const db = new DatabaseSync(storePath(), { readOnly: true })
      try {
        return db.prepare('SELECT number, title, body, author FROM items WHERE project = ? ORDER BY number')
          .all('me/porch').map(row => ({ ...row, labels: db.prepare(
            'SELECT name FROM labels WHERE project = ? AND number = ? ORDER BY name').all('me/porch', row.number)
            .map(one => one.name) }))
      } finally {
        db.close()
      }
    }
    try {
      const issue = { desk: 'porch', title: '  Paint\nthe rail ', body: 'Two coats.\n\n- [ ] Sand it',
        labels: ['paint', '-outside', 'paint'] }
      assert.deepEqual(await postTo('/api/issue-create', issue), { status: 201, data: { number: 2 } })
      // A body and labels may be left out.
      assert.deepEqual(await postTo('/api/issue-create', { desk: 'porch', title: 'Oil the hinge' }),
        { status: 201, data: { number: 3 } })
      assert.deepEqual(stored().slice(1), [
        { number: 2, title: 'Paint the rail', body: 'Two coats.\n\n- [ ] Sand it', author: 'you',
          labels: ['-outside', 'paint'] },
        { number: 3, title: 'Oil the hinge', body: '', author: 'you', labels: [] }])

      // Agent-Ready queues the issue, and Parent and Blocked By link it, a repeated blocker once.
      assert.deepEqual(await postTo('/api/issue-create', { desk: 'porch', title: 'Fix the latch', agentReady: true,
        parent: 1, blockedBy: [2, 3, 2] }), { status: 201, data: { number: 4 } })
      assert.deepEqual(await postTo('/api/issue-create', { desk: 'porch', title: 'Wax the latch', agentReady: false,
        parent: null, blockedBy: [] }), { status: 201, data: { number: 5 } })
      const db = new DatabaseSync(storePath(), { readOnly: true })
      try {
        assert.deepEqual(db.prepare('SELECT number, state FROM items WHERE project = ? AND number >= 4 ORDER BY number')
          .all('me/porch').map(row => ({ ...row })), [{ number: 4, state: 'queued' }, { number: 5, state: 'open' }])
        assert.deepEqual(db.prepare('SELECT from_number, to_number, kind FROM links WHERE project = ?'
          + ' ORDER BY kind, from_number').all('me/porch').map(row => ({ ...row })), [
          { from_number: 2, to_number: 4, kind: 'blocks' }, { from_number: 3, to_number: 4, kind: 'blocks' },
          { from_number: 4, to_number: 1, kind: 'parent' }])
      } finally {
        db.close()
      }

      for (const [bad, status, error] of [
        [{ title: ' \n ' }, 400, 'a new issue needs a title'],
        [{ title: 'x'.repeat(257) }, 400, 'a title can be up to 256 characters long'],
        [{ body: 'x'.repeat(65_537) }, 400, 'a description can be up to 65536 characters long'],
        [{ body: 7 }, 400, 'a description is text'],
        [{ labels: 'paint' }, 400, 'labels must be a list of names'],
        ...[['two\nlines'], ['a,b'], [''], [' padded'], ['x'.repeat(51)], [7]].map(labels => [{ labels }, 400,
          'a label is one line of up to 50 characters, without commas'] as const),
        [{ desk: 'attic' }, 404, 'no such project'],
        [{ agentReady: 'yes' }, 400, 'Agent-Ready must be on or off'],
        ...[0, -2, 1.5, '1', [1], 'one two'].map(parent => [{ parent }, 400,
          'the parent must be one issue number'] as const),
        ...[1, [0], ['#1'], [1, 'x']].map(blockedBy => [{ blockedBy }, 400,
          'Blocked By must list issue numbers'] as const),
        // The store holds no #99, so it files nothing and says why.
        [{ parent: 99 }, 409, "#99 isn't an issue in me/porch"],
        [{ blockedBy: [1, 99] }, 409, "#99 isn't an issue in me/porch"],
      ] as const) {
        assert.deepEqual(await postTo('/api/issue-create', { ...issue, ...bad }), { status, data: { error } },
          JSON.stringify(bad))
      }
      assert.equal(stored().length, 5)
      // The board reads each create set off finish before the stand-in goes.
      await new Promise(resolve => setTimeout(resolve, 50))
    } finally {
      host.run = real
      desks.delete('porch')
      rmSync(main, { recursive: true, force: true })
    }
  })

test('the New Issue form\'s template is the project\'s task template without its front matter and comments, or the '
  + 'create-issue skill\'s sections', async () => {
  const main = mkdtempSync(join(tmpdir(), 'agent-desk-porch-'))
  desks.set('porch', { id: 'porch', repo: 'me/porch', main } as Desk)
  const template = async (desk = 'porch') => {
    const got = await getFrom(`/api/issue-template?desk=${desk}`)
    return { status: got.status, data: JSON.parse(got.body.toString()) }
  }
  try {
    const fallback = { status: 200, data: { template: '## Problem\n\n## Done When\n\n## Notes\n' } }
    assert.deepEqual(await template(), fallback)
    mkdirSync(join(main, '.github', 'ISSUE_TEMPLATE'), { recursive: true })
    writeFileSync(join(main, '.github', 'ISSUE_TEMPLATE', 'task.md'), [
      '---', 'name: Task', 'about: A bug or feature', '---', '<!-- markdownlint-disable-file MD041 -->', '',
      '<!--', 'Add a `## Decisions Needed` section when the issue needs an answer.', '-->', '', '## Problem', '',
      '<!-- What should be true. -->', '', '## Done When', '', '  <!-- Checks a reviewer can confirm. -->', '',
      '- [ ]', '', '## Notes', '', '<!-- Repro steps. -->', ''].join('\r\n'))
    assert.deepEqual(await template(), { status: 200,
      data: { template: '## Problem\n\n## Done When\n\n- [ ]\n\n## Notes\n' } })
    // A template of front matter and comments alone leaves nothing, so the skill's sections stand in.
    writeFileSync(join(main, '.github', 'ISSUE_TEMPLATE', 'task.md'), '---\nname: Task\n---\n<!-- Nothing. -->\n')
    assert.deepEqual(await template(), fallback)
    assert.deepEqual(await template('attic'), { status: 404, data: { error: 'no such project' } })
  } finally {
    desks.delete('porch')
    rmSync(main, { recursive: true, force: true })
  }
})

test('a comment\'s Edit reads its Markdown and writes it through the store as you, which refuses another writer\'s '
  + 'comment and one sent to the agent with its reason', async () => {
  const main = mkdtempSync(join(tmpdir(), 'agent-desk-shed-'))
  const answer = (anchor: string) => `Answers to the Decisions Needed in [the description](#${anchor}):\n\n- **1.** A`
  storeFixture(['import os', 'p = "me/shed"', 'n = store.create(p, "issue", "Fix the shed")',
    'store.comment(p, n, "Use *blue* paint")', 'store.comment(p, n, "Paint it", to_agent=True)',
    `store.comment(p, n, ${JSON.stringify(answer('issue-body'))})`, 'os.environ["AGENT_DESK_RUN"] = "9"',
    'store.comment(p, n, "Painted")'].join('\n'), storePath())
  const ids = (() => {
    const db = new DatabaseSync(storePath(), { readOnly: true })
    try {
      return db.prepare('SELECT id FROM comments WHERE project = ? ORDER BY id').all('me/shed')
        .map(row => Number(row.id))
    } finally {
      db.close()
    }
  })()
  const [mine, sent, answered, agents] = ids
  const desk = { id: 'shed', repo: 'me/shed', owner: 'me', title: 'Shed', main, chores: [], board: null, at: 0,
    refreshing: false, starting: new Map(), labels: {}, models: {}, chorePrs: {},
    schedulePr: null, modelsFor: '', known: null, refreshes: 0, commands: 0 } as Desk
  desks.set('shed', desk)
  const real = host.run
  host.run = async () => null
  const version = (text: string) => createHash('sha256').update(text).digest('hex').slice(0, 16)
  const source = async (id: unknown) => {
    const read = await getFrom(`/api/source?desk=shed&comment=${id}`)
    return { status: read.status, data: JSON.parse(read.body.toString()) }
  }
  const preview = async () => JSON.parse((await getFrom('/api/issue?desk=shed&number=1')).body.toString()) as
    { comments: { id: number; html: string; edited?: string; toAgent?: true; answers?: { anchor: string } }[] }
  try {
    assert.deepEqual(await source(mine), { status: 200, data: { id: mine, number: 1, body: 'Use *blue* paint',
      version: version('Use *blue* paint') } })
    assert.deepEqual(await source(9999), { status: 404, data: { error: 'no such comment' } })
    assert.deepEqual(await postTo('/api/comment-edit', { desk: 'shed', number: 1, id: mine, body: 'Use *green* paint',
      version: version('Use *blue* paint') }), { status: 200, data: { version: version('Use *green* paint') } })
    const [edited, toAgent] = (await preview()).comments
    assert.equal(edited?.html, '<p>Use <em>green</em> paint</p>\n')
    assert.match(edited?.edited ?? '', /^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$/)
    assert.equal(toAgent?.toAgent, true)
    assert.equal(toAgent?.edited, undefined)

    // An answer comment you edit ties to the section its new first line names.
    assert.equal((await preview()).comments[2]?.answers?.anchor, 'issue-body')
    assert.equal((await postTo('/api/comment-edit', { desk: 'shed', number: 1, id: answered,
      body: answer(`comment-${mine}`), version: version(answer('issue-body')) })).status, 200)
    assert.equal((await preview()).comments[2]?.answers?.anchor, `comment-${mine}`)

    const edit = { desk: 'shed', number: 1, id: mine, body: 'Use red paint', version: version('Use *green* paint') }
    for (const [bad, status, error] of [
      [{ id: agents, version: version('Painted') }, 409, `Comment ${agents} is by agent, and only its writer edits it`],
      [{ id: sent, version: version('@agent Paint it') }, 409,
        `Comment ${sent} went to the agent, so it stays as the agent read it`],
      [{ body: ' \n ' }, 409, 'A comment needs a body'],
      [{ version: version('Use *blue* paint') }, 409, 'the comment changed since the page read it'],
      [{ id: 9999 }, 404, 'no such comment'],
      [{ number: 2 }, 404, 'no such comment'],
      [{ body: 'x'.repeat(65_537) }, 400, 'a comment can be up to 65536 characters long'],
      [{ id: '' }, 400, 'an edit needs the comment, its new text, and the version it replaces'],
      [{ version: undefined }, 400, 'an edit needs the comment, its new text, and the version it replaces'],
      [{ desk: 'attic' }, 404, 'no such project'],
    ] as const) {
      assert.deepEqual(await postTo('/api/comment-edit', { ...edit, ...bad }), { status, data: { error } },
        JSON.stringify(bad))
    }
    assert.equal((await source(mine)).data.body, 'Use *green* paint')
    // The board reads each edit set off finish before the stand-in goes.
    await new Promise(resolve => setTimeout(resolve, 50))
  } finally {
    host.run = real
    desks.delete('shed')
    rmSync(main, { recursive: true, force: true })
  }
})

test('the comment box\'s close as a duplicate names another issue of the project, comments, links the original, and '
  + 'cancels the requests that wait for the issue', async () => {
  const main = mkdtempSync(join(tmpdir(), 'agent-desk-coop-'))
  storeFixture(['p = "me/coop"', 'store.create(p, "issue", "Fix the roost")',
    'q = store.create(p, "issue", "Mend the roost")', 'store.request_run(p, "agent", str(q))',
    'store.create(p, "review", "Fix it", branch="agent/issue-1")'].join('\n'), storePath())
  const desk = { id: 'coop', repo: 'me/coop', owner: 'me', title: 'Coop', main, chores: [], board: null, at: 0,
    refreshing: false, starting: new Map(), labels: {}, models: {}, chorePrs: {},
    schedulePr: null, modelsFor: '', known: null, refreshes: 0, commands: 0 } as Desk
  desks.set('coop', desk)
  const real = host.run
  const asked: string[][] = []
  host.run = async (argv, _cwd, stdin) => {
    if (argv[0] !== 'bash') {
      return null
    }
    if (argv[4] === 'issue') {
      asked.push(argv.slice(4))
    }
    try {
      return execFileSync(argv[0], argv.slice(1), { cwd: main, encoding: 'utf8', input: stdin, stdio: 'pipe',
        env: { ...process.env, AGENT_DESK_HOME: join(import.meta.dirname, '..'), GH_REPO: 'me/coop' } })
    } catch {
      return null
    }
  }
  const stored = () => {
    const db = new DatabaseSync(storePath(), { readOnly: true })
    try {
      return { item: { ...db.prepare('SELECT state, state_reason AS reason FROM items WHERE project = ? AND number = 2')
        .get('me/coop') },
      comments: db.prepare('SELECT body FROM comments WHERE project = ? AND number = 2 ORDER BY id').all('me/coop')
        .map(row => row.body),
      links: db.prepare('SELECT from_number, to_number, kind FROM links WHERE project = ?').all('me/coop')
        .map(row => [row.from_number, row.to_number, row.kind]),
      runs: db.prepare('SELECT target, status FROM runs WHERE project = ?').all('me/coop')
        .map(row => [row.target, row.status]) }
    } finally {
      db.close()
    }
  }
  const close = (fields: Record<string, unknown>) => postTo('/api/act', { desk: 'coop', key: 'next-2',
    action: 'close', reason: 'duplicate', comment: 'Same roost.', ...fields })
  try {
    await rebuild(desk)
    assert.ok(desk.board?.next.find(row => row.key === 'next-2')?.actions.includes('close'))
    // A missing, self, review, or unknown original is refused before the store, which changes nothing.
    for (const [duplicateOf, error] of [[undefined, 'enter the number of the issue this one duplicates'],
      ['two', 'enter the number of the issue this one duplicates'], ['#2', '#2 can\'t be a duplicate of itself'],
      [3, 'me/coop has no issue #3'], [99, 'me/coop has no issue #99']] as const) {
      assert.deepEqual(await close({ duplicateOf }), { status: 400, data: { error } }, String(duplicateOf))
    }
    assert.deepEqual(asked, [])
    assert.deepEqual(stored(), { item: { state: 'open', reason: null }, comments: [], links: [],
      runs: [['2', 'requested']] })
    assert.equal((await close({ duplicateOf: '#1' })).status, 200)
    assert.deepEqual(asked.at(-1), ['issue', 'close', '2', '--duplicate-of', '1', '--comment-file', '-'])
    assert.deepEqual(stored(), { item: { state: 'closed', reason: 'duplicate' },
      comments: ['Duplicate of #1', 'Same roost.'], links: [[2, 1, 'duplicate']], runs: [['2', 'cancelled']] })
  } finally {
    host.run = real
    desks.delete('coop')
    rmSync(main, { recursive: true, force: true })
  }
})

test('an issue\'s preview says whether the store would delete it, and Delete Issue removes it through the store, '
  + 'which refuses an issue with work behind it', async () => {
  const main = mkdtempSync(join(tmpdir(), 'agent-desk-cellar-'))
  const git = (...args: string[]) => execFileSync('git', ['-C', main, '-c', 'user.name=Test', '-c',
    'user.email=test@localhost', '-c', 'commit.gpgsign=false', ...args], { encoding: 'utf8' }).trim()
  git('init', '-q', '-b', 'main')
  git('commit', '-q', '--allow-empty', '-m', 'Start')
  git('branch', 'agent/issue-4')
  storeFixture(['p = "me/cellar"', 'store.create(p, "issue", "Tidy the cellar")',
    'store.create(p, "issue", "Filed by mistake", labels=["bug"], blocked_by=[1])', 'store.comment(p, 2, "Oops")',
    'store.create(p, "issue", "Sort the shelves", parent=1)', 'store.create(p, "issue", "Oil the saw")'].join('\n'),
  storePath())
  const desk = { id: 'cellar', repo: 'me/cellar', owner: 'me', title: 'Cellar', main, chores: [], board: null, at: 0,
    refreshing: false, starting: new Map(), labels: {}, models: {}, chorePrs: {},
    schedulePr: null, modelsFor: '', known: null, refreshes: 0, commands: 0 } as Desk
  desks.set('cellar', desk)
  // The board's read after a delete answers nothing, which leaves the board as it was.
  const real = host.run
  host.run = async () => null
  const deletable = async (number: number) => JSON.parse((await getFrom(`/api/issue?desk=cellar&number=${number}`))
    .body.toString()).deletable
  const count = (sql: string) => {
    const db = new DatabaseSync(storePath(), { readOnly: true })
    try {
      return Number(Object.values(db.prepare(sql).get('me/cellar') ?? {})[0])
    } finally {
      db.close()
    }
  }
  // The server's log entries, which console.error writes.
  const entries: string[] = []
  const realError = console.error
  console.error = (...args: unknown[]) => { entries.push(args.map(String).join(' ')) }
  try {
    // #1 has a sub-issue and #4 a branch, so only #2 and #3 show Delete Issue, and the check logs nothing for them.
    assert.deepEqual([await deletable(1), await deletable(2), await deletable(3), await deletable(4)],
      [false, true, true, false])
    assert.deepEqual(entries, [])
    assert.deepEqual(await postTo('/api/issue-delete', { desk: 'cellar', number: 2 }),
      { status: 200, data: { number: 2 } })
    assert.equal(count('SELECT COUNT(*) FROM items WHERE project = ? AND number = 2'), 0)
    for (const table of ['labels', 'comments']) {
      assert.equal(count(`SELECT COUNT(*) FROM ${table} WHERE project = ? AND number = 2`), 0, table)
    }
    assert.equal(count('SELECT COUNT(*) FROM links WHERE project = ? AND 2 IN (from_number, to_number)'), 0)
    assert.equal(count('SELECT next_number FROM projects WHERE slug = ?'), 5)
    assert.equal((await getFrom('/api/issue?desk=cellar&number=2')).status, 404)
    for (const [sent, status, error] of [
      [{ number: 2 }, 404, '#2 isn\'t an issue in this project'],
      [{ number: 1 }, 409, '#1 has sub-issue #3, so it can\'t be deleted. Close it instead with `agent-desk issue '
        + 'close 1 --reason not-planned`'],
      [{ number: 4 }, 409, '#4 has the branch agent/issue-4, so it can\'t be deleted. Close it instead with '
        + '`agent-desk issue close 4 --reason not-planned`'],
      ...[0, -1, 1.5, '3', null].map(number => [{ number }, 400, 'a delete needs one issue number'] as const),
      [{ desk: 'attic', number: 3 }, 404, 'no such project'],
    ] as const) {
      assert.deepEqual(await postTo('/api/issue-delete', { desk: 'cellar', ...sent }), { status, data: { error } },
        JSON.stringify(sent))
    }
    assert.equal(count('SELECT COUNT(*) FROM items WHERE project = ?'), 3)
    // Each delete the store refused logs the command that failed, besides the request's warning.
    const failed = entries.filter(entry => entry.includes('command failed') && entry.includes(' issue delete '))
    assert.deepEqual(failed.map(entry => entry.match(/ issue delete (\d+) .* --yes\n/)?.[1]), ['1', '4'])
    // The board reads each delete set off finish before the stand-in goes.
    await new Promise(resolve => setTimeout(resolve, 50))
  } finally {
    console.error = realError
    host.run = real
    desks.delete('cellar')
    rmSync(main, { recursive: true, force: true })
  }
})
