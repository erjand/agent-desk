// Run with: node --test web/
// Tests of the Dependencies section's Edit on an issue's page: its Remove, Add, Set, and Clear buttons post the change
// to /api/links, a refusal shows its reason, and a box that doesn't hold an issue number sends nothing.
import assert from 'node:assert/strict'
import { test } from 'node:test'

import { editKey } from './app-edit.js'
import { editingLinks, LinksButton, LinksEdit, toggleLinks, typedNumber, writeLinks } from './app-links.js'
import { ui } from './app-state.js'

type Drawn = { type?: unknown; props?: Record<string, unknown> } | string | number | null | undefined | boolean
  | Drawn[]
type Node = { type?: unknown; props: Record<string, unknown> }

/** Every element in a drawn tree, depth first, drawing the components it names with their props. */
function all(node: Drawn): Node[] {
  if (Array.isArray(node)) {
    return node.flatMap(all)
  }
  if (node === null || typeof node !== 'object' || !node.props) {
    return []
  }
  const drawn = typeof node.type === 'function' ? all((node.type as (props: unknown) => Drawn)(node.props)) : []
  return [{ type: node.type, props: node.props }, ...drawn, ...all(node.props.children as Drawn)]
}

/** The button in a drawn tree whose label or text is `name`. */
function button(tree: Drawn, name: string): Node {
  const found = all(tree).find(one => one.type === 'button' && (one.props['aria-label'] === name
    || one.props.children === name || (Array.isArray(one.props.children) && one.props.children.includes(name))))
  assert.ok(found, `no button ${name}`)
  return found
}

/** The box in a drawn tree whose label is `name`. */
function box(tree: Drawn, name: string): Node {
  const found = all(tree).find(one => one.type === 'input' && one.props['aria-label'] === name)
  assert.ok(found, `no box ${name}`)
  return found
}

const KEY = editKey('shed', 4, 'links')
const RELATED = { parent: { number: 1, ref: '#1', title: 'Roof' }, subs: [], blocking: [],
  blockedBy: [{ number: 2, ref: '#2', title: 'Walls' }, { number: 3, ref: '#3', title: 'Door' }] }

const settle = () => new Promise(resolve => setTimeout(resolve, 10))

test('a typed issue number reads with or without its #, and anything else reads as none', () => {
  assert.equal(typedNumber('12'), 12)
  assert.equal(typedNumber(' #12 '), 12)
  for (const text of ['', '#', '0', '1.5', '-3', 'twelve', '12 13', undefined]) {
    assert.equal(typedNumber(text), null, String(text))
  }
})

test('the Dependencies section\'s Edit removes and adds blockers and sets and clears the parent through /api/links, '
  + 'and a refusal shows its reason', async () => {
  const real = globalThis.fetch
  const posts: unknown[] = []
  let answer: [number, unknown] = [200, RELATED]
  globalThis.fetch = (async (_url: string, init: { body: string }) => {
    posts.push(JSON.parse(init.body))
    return new Response(JSON.stringify(answer[1]), { status: answer[0] })
  }) as typeof fetch
  ui.server = { desks: [{ id: 'shed', title: 'Shed', labels: {} }] }
  const saved: unknown[] = []
  const draw = () => LinksEdit({ desk: 'shed', number: 4, related: RELATED, saved: (data: unknown) => saved.push(data) })
  try {
    // A closed editor writes nothing, and its button opens it.
    assert.equal(await writeLinks('shed', 4, { parent: null }, () => {}), false)
    assert.equal(editingLinks('shed', 4), false)
    ;(button(LinksButton({ desk: 'shed', number: 4 }), 'Edit #4\'s blockers and parent').props.onClick as () => void)()
    assert.equal(editingLinks('shed', 4), true)

    ;(button(draw(), 'Remove #2 from #4\'s blockers').props.onClick as () => void)()
    // The editor waits while a write runs.
    assert.equal(ui.edits.get(KEY)?.status, 'saving')
    assert.equal(button(draw(), 'Remove #3 from #4\'s blockers').props.disabled, true)
    await settle()
    assert.deepEqual(posts, [{ desk: 'shed', number: 4, removeBlockedBy: [2] }])
    assert.deepEqual(saved, [RELATED])

    ;(button(draw(), 'Clear #4\'s parent').props.onClick as () => void)()
    await settle()
    assert.deepEqual(posts[1], { desk: 'shed', number: 4, parent: null })

    // A blocker and a parent go by the number typed in their boxes, which empty once the store has them.
    ;(box(draw(), 'Add a blocker by its issue number').props.onInput as (event: unknown) => void)(
      { target: { value: '#5' } })
    ;(button(draw(), 'Add').props.onClick as () => void)()
    await settle()
    assert.deepEqual(posts[2], { desk: 'shed', number: 4, addBlockedBy: [5] })
    assert.equal(ui.drafts.has(`${KEY}:blocker`), false)
    ;(box(draw(), 'Set the parent by its issue number').props.onInput as (event: unknown) => void)(
      { target: { value: '2' } })
    ;(box(draw(), 'Set the parent by its issue number').props.onKeyDown as (event: unknown) => void)(
      { key: 'Enter', preventDefault: () => {} })
    await settle()
    assert.deepEqual(posts[3], { desk: 'shed', number: 4, parent: 2 })

    // A refusal keeps the typed number, and the toast gives the reason after the project's name.
    answer = [400, { error: '#4 can\'t block itself' }]
    ;(box(draw(), 'Add a blocker by its issue number').props.onInput as (event: unknown) => void)(
      { target: { value: '4' } })
    ;(button(draw(), 'Add').props.onClick as () => void)()
    await settle()
    assert.deepEqual(posts[4], { desk: 'shed', number: 4, addBlockedBy: [4] })
    assert.equal(saved.length, 4)
    assert.equal(ui.drafts.get(`${KEY}:blocker`), '4')
    assert.equal(ui.toasts.at(-1)?.text, 'Shed: #4 can\'t block itself.')
    assert.equal(ui.edits.get(KEY)?.status, 'ready')

    // A box that doesn't hold an issue number sends nothing and says so.
    ;(box(draw(), 'Add a blocker by its issue number').props.onInput as (event: unknown) => void)(
      { target: { value: 'the door' } })
    ;(button(draw(), 'Add').props.onClick as () => void)()
    await settle()
    assert.equal(posts.length, 5)
    assert.equal(ui.toasts.at(-1)?.text, 'Type an issue number, such as 12.')

    // Done closes it and forgets the typed numbers.
    toggleLinks('shed', 4)
    assert.equal(editingLinks('shed', 4), false)
    assert.equal(ui.drafts.has(`${KEY}:blocker`), false)
  } finally {
    globalThis.fetch = real
    ui.edits.delete(KEY)
    ui.drafts.delete(`${KEY}:blocker`)
    ui.drafts.delete(`${KEY}:parent`)
    ui.toasts = []
    ui.server = null
  }
})

test('the Edit of an issue without links says it has no blockers and no parent', () => {
  const text = all(LinksEdit({ desk: 'shed', number: 4, related: { parent: null, subs: [], blocking: [],
    blockedBy: [] }, saved: () => {} })).filter(one => one.type === 'p').map(one => one.props.children)
  assert.deepEqual(text, ['Nothing blocks it.', 'It isn\'t a sub-issue.'])
})
