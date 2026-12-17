// Run with: node --test web/
// Tests of a picture pasted into a Markdown box, which uploads through /api/upload and swaps its mark for Markdown.
import assert from 'node:assert/strict'
import { afterEach, test } from 'node:test'

import { MarkdownBox, pastePictures, uploadingMark } from './app-edit.js'
import { ui } from './app-state.js'

const realFetch = globalThis.fetch
const PNG = new File([new Uint8Array([0x89, 0x50, 0x4e, 0x47])], 'image.png', { type: 'image/png' })

afterEach(() => {
  ui.drafts.clear()
  ui.toasts = []
  globalThis.fetch = realFetch
})

/** A text box as the page draws it, holding `value` with the cursor or selection from `start` to `end`. */
function textBox(value: string, start = value.length, end = start) {
  return { value, selectionStart: start, selectionEnd: end, isConnected: true,
    setSelectionRange(from: number, to: number) {
      this.selectionStart = from
      this.selectionEnd = to
    } }
}

/** A paste into `box` carrying `files` and `text`, which records whether its default was prevented. */
function pasteInto(box: ReturnType<typeof textBox>, files: File[], text = '') {
  return { target: box, prevented: false, clipboardData: { files, getData: () => text },
    preventDefault() {
      this.prevented = true
    } }
}

/**
 * Answers each upload with the next of `answers`, a hash or an error with its status, once `release` is called with
 * its index, and keeps each upload's body.
 */
function uploads(answers: ({ hash: string } | { status: number; error: string })[]) {
  const sent: Record<string, unknown>[] = []
  const waiting: (() => void)[] = []
  const gates = answers.map((_, at) => new Promise<void>(resolve => { waiting[at] = resolve }))
  globalThis.fetch = (async (path: string, init: { body: string }) => {
    assert.equal(path, '/api/upload')
    const at = sent.length
    sent.push(JSON.parse(init.body))
    await gates[at]
    const answer = answers[at]!
    return 'hash' in answer ? new Response(JSON.stringify(answer), { status: 201 })
      : new Response(JSON.stringify({ error: answer.error }), { status: answer.status })
  }) as typeof fetch
  return { sent, release: (at: number) => waiting[at]!() }
}

/** Lets the page's pending promises run. */
function settle(): Promise<void> {
  return new Promise(resolve => setTimeout(resolve, 10))
}

const HASH_A = 'a'.repeat(64)
const HASH_B = 'b'.repeat(64)

test('uploadingMark numbers a mark the text already holds', () => {
  assert.equal(uploadingMark('Look:'), '![Uploading image…]()')
  assert.equal(uploadingMark('![Uploading image…]()'), '![Uploading image 2…]()')
  assert.equal(uploadingMark('![Uploading image…]()\n![Uploading image 2…]()'), '![Uploading image 3…]()')
})

test('the Markdown box hands its pastes to pastePictures', () => {
  ui.previewing.clear()
  const drawn = JSON.stringify(MarkdownBox({ desk: 'yard', id: 'box', placeholder: '', label: 'Box' }),
    (key, value) => typeof value === 'function' ? `fn:${key}` : value)
  assert.match(drawn, /"onPaste":"fn:onPaste"/)
})

test('a pasted picture puts a mark at the cursor, uploads, and swaps the mark for Markdown that shows it',
  async () => {
    const box = textBox('Before after', 7)
    ui.drafts.set('box', box.value)
    const server = uploads([{ hash: HASH_A }])
    const paste = pasteInto(box, [PNG])
    const done = pastePictures('yard', 'box', paste)
    assert.equal(paste.prevented, true)
    assert.equal(ui.drafts.get('box'), 'Before ![Uploading image…]()after')
    assert.equal(box.value, ui.drafts.get('box'))
    assert.equal(box.selectionStart, 'Before ![Uploading image…]()'.length)
    // The user types on while the picture uploads.
    box.value = 'Before ![Uploading image…]()after more'
    box.setSelectionRange(box.value.length, box.value.length)
    ui.drafts.set('box', box.value)
    server.release(0)
    await done
    const markdown = `![image](/api/asset/${HASH_A})`
    assert.equal(ui.drafts.get('box'), `Before ${markdown}after more`)
    assert.equal(box.value, ui.drafts.get('box'))
    assert.equal(box.selectionStart, box.value.length)
    assert.equal(server.sent[0]!.desk, 'yard')
    assert.equal(Buffer.from(String(server.sent[0]!.data), 'base64').toString('hex'), '89504e47')
    assert.deepEqual(ui.toasts, [])
  })

test('several pasted pictures put one line each, in order, and each swaps when its own upload ends', async () => {
  const box = textBox('')
  ui.drafts.set('box', '')
  const server = uploads([{ hash: HASH_A }, { hash: HASH_B }])
  const done = pastePictures('yard', 'box', pasteInto(box, [PNG, PNG]))
  assert.equal(ui.drafts.get('box'), '![Uploading image…]()\n![Uploading image 2…]()')
  await settle()
  server.release(1)
  await settle()
  assert.equal(ui.drafts.get('box'), `![Uploading image…]()\n![image](/api/asset/${HASH_B})`)
  server.release(0)
  await done
  assert.equal(ui.drafts.get('box'), `![image](/api/asset/${HASH_A})\n![image](/api/asset/${HASH_B})`)
})

test('a failed upload takes its mark out and the toast names the problem', async () => {
  const box = textBox('Look: ')
  ui.drafts.set('box', box.value)
  const server = uploads([{ status: 415, error: 'the desk takes PNG, JPEG, GIF, and WebP pictures' },
    { hash: HASH_B }])
  const done = pastePictures('yard', 'box', pasteInto(box, [PNG, PNG]))
  server.release(0)
  server.release(1)
  await done
  assert.equal(ui.drafts.get('box'), `Look: ![image](/api/asset/${HASH_B})`)
  assert.deepEqual(ui.toasts.map(one => one.text), ['yard: the desk takes PNG, JPEG, GIF, and WebP pictures.'])
})

test('a picture over 20 MB never uploads', async () => {
  const box = textBox('')
  ui.drafts.set('box', '')
  const server = uploads([])
  const big = new File([new Uint8Array(20 * 1_048_576 + 1)], 'big.png', { type: 'image/png' })
  await pastePictures('yard', 'box', pasteInto(box, [big]))
  assert.equal(server.sent.length, 0)
  assert.equal(ui.drafts.get('box'), '')
  assert.deepEqual(ui.toasts.map(one => one.text), ['yard: a picture can be up to 20 MB.'])
})

test('a paste without pictures goes ahead as the browser does it', async () => {
  const box = textBox('Hi')
  ui.drafts.set('box', 'Hi')
  const paste = pasteInto(box, [new File(['notes'], 'notes.txt', { type: 'text/plain' })], ' there')
  await pastePictures('yard', 'box', paste)
  assert.equal(paste.prevented, false)
  assert.equal(ui.drafts.get('box'), 'Hi')
})

test('an upload that ends after its box closed leaves the closed box alone', async () => {
  const box = textBox('')
  ui.drafts.set('box', '')
  const server = uploads([{ hash: HASH_A }])
  const done = pastePictures('yard', 'box', pasteInto(box, [PNG]))
  ui.drafts.delete('box')
  box.isConnected = false
  server.release(0)
  await done
  assert.equal(ui.drafts.has('box'), false)
})
