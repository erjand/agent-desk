// Run with: node --test web/
// Tests of POST /api/upload, which saves a picture pasted into a Markdown box with no review, and of pictureKind.
// First, so the server's modules read the temporary folders it sets.
import './test-env.ts'
import assert from 'node:assert/strict'
import { createHash } from 'node:crypto'
import { chmodSync, existsSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { DatabaseSync } from 'node:sqlite'
import { test } from 'node:test'

import { getFrom, JSON_POST, postTo } from './server-fixture.ts'
import { desks } from './state.ts'
import type { Desk } from './state.ts'
import { storeFixture } from './store-fixture.ts'
import { storePath } from './store.ts'
import { TEST_HOME } from './test-env.ts'
import { MAX_PICTURE, pictureKind } from './upload.ts'

// A 1x1 PNG's bytes.
const PNG = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR4nGP4z8DwHwAFAAH/iZk9HQAAAABJRU5ErkJggg==',
  'base64')

/**
 * Serves the project `me/yard` as `yard` from a new store, with a magick on PATH that records its arguments, each
 * ended by a NUL, and copies its input to the last argument, or with `failing` exits 1.
 */
function setUp(failing = false): { args: () => string[] } {
  storeFixture('store.create("me/yard", "issue", "Mow the lawn")', storePath())
  desks.set('yard', { id: 'yard', repo: 'me/yard', owner: 'me', title: 'Yard', main: TEST_HOME, chores: [],
    board: null, at: 0, refreshing: false, starting: new Map(), labels: {}, models: {}, chorePrs: {},
    schedulePr: null, modelsFor: '', known: null, refreshes: 0, commands: 0 } as Desk)
  const bin = join(TEST_HOME, 'bin')
  mkdirSync(bin, { recursive: true })
  const log = join(TEST_HOME, 'magick-args')
  writeFileSync(join(bin, 'magick'), failing ? '#!/usr/bin/env bash\nexit 1\n'
    : `#!/usr/bin/env bash\nprintf '%s\\0' "$@" >${JSON.stringify(log)}\ncp -- "$1" "\${!#}"\n`)
  chmodSync(join(bin, 'magick'), 0o755)
  if (!process.env.PATH?.startsWith(`${bin}:`)) {
    process.env.PATH = `${bin}:${process.env.PATH}`
  }
  return { args: () => readFileSync(log, 'utf8').split('\0').slice(0, -1) }
}

function assetRows(): Record<string, unknown>[] {
  const db = new DatabaseSync(storePath(), { readOnly: true })
  try {
    return db.prepare('SELECT hash, project, number FROM assets ORDER BY hash').all().map(row => ({ ...row }))
  } finally {
    db.close()
  }
}

test('pictureKind reads PNG, JPEG, GIF, and WebP by their first bytes, and nothing else', () => {
  assert.equal(pictureKind(PNG), 'png')
  assert.equal(pictureKind(Buffer.from([0xff, 0xd8, 0xff, 0xe0, 0, 0x10])), 'jpg')
  assert.equal(pictureKind(Buffer.from('GIF89a\x01\x00')), 'gif')
  assert.equal(pictureKind(Buffer.from('RIFF\x24\x00\x00\x00WEBPVP8 ')), 'webp')
  assert.equal(pictureKind(Buffer.from('RIFF\x24\x00\x00\x00WAVEfmt ')), null)
  assert.equal(pictureKind(Buffer.from('<svg xmlns="http://www.w3.org/2000/svg"/>')), null)
  assert.equal(pictureKind(Buffer.alloc(0)), null)
})

test('a pasted PNG saves as the project\'s picture with no review, and the page shows it at its hash', async () => {
  const magick = setUp()
  const posted = await postTo('/api/upload', { desk: 'yard', data: PNG.toString('base64') })
  const hash = createHash('sha256').update(PNG).digest('hex')
  assert.equal(posted.status, 201, JSON.stringify(posted.data))
  assert.deepEqual(posted.data, { hash })
  assert.deepEqual(assetRows(), [{ hash, project: 'me/yard', number: null }])
  const args = magick.args()
  assert.match(args[0] ?? '', /\/pasted\.png$/)
  assert.deepEqual(args.slice(1, -1), ['-flatten', '-resize', '2560x>', '-quality', '85'])
  // The upload's temporary folder goes once the picture is saved.
  assert.equal(existsSync(args[0] ?? ''), false)
  const shown = await getFrom(`/api/asset/${hash}`)
  assert.equal(shown.status, 200)
  assert.equal(shown.headers['Content-Type'], 'image/jpeg')
  assert.deepEqual(shown.body, PNG)
})

test('an upload refuses a wrong type, an oversized body or picture, an unknown project, and bad base64, '
  + 'and saves nothing', async () => {
  setUp()
  const before = assetRows()
  const svg = Buffer.from('<svg xmlns="http://www.w3.org/2000/svg"/>').toString('base64')
  const cases: [unknown, number, string][] = [
    [{ desk: 'yard', data: svg }, 415, 'the desk takes PNG, JPEG, GIF, and WebP pictures'],
    [{ desk: 'yard', data: 'A'.repeat(MAX_PICTURE * 2) }, 413, 'a picture can be up to 20 MB'],
    [{ desk: 'yard', data: Buffer.concat([PNG, Buffer.alloc(MAX_PICTURE)]).toString('base64') }, 413,
      'a picture can be up to 20 MB'],
    [{ desk: 'shed', data: PNG.toString('base64') }, 404, 'no such project'],
    [{ desk: 'yard', data: 'not base64!' }, 400, 'a picture comes as base64'],
    [{ desk: 'yard' }, 400, 'a picture comes as base64'],
    ['just text', 400, 'bad request'],
  ]
  for (const [sent, status, error] of cases) {
    const posted = await postTo('/api/upload', sent)
    assert.equal(posted.status, status, error)
    assert.deepEqual(posted.data, { error }, error)
  }
  assert.deepEqual(assetRows(), before)
})

test('an upload from another origin or not as JSON is refused before it is read', async () => {
  setUp()
  const before = assetRows()
  const data = { desk: 'yard', data: PNG.toString('base64') }
  const crossOrigin = await postTo('/api/upload', data, { ...JSON_POST, origin: 'http://evil.example' })
  assert.deepEqual(crossOrigin, { status: 403, data: { error: 'cross-origin request' } })
  const form = await postTo('/api/upload', data, { ...JSON_POST, 'content-type': 'multipart/form-data' })
  assert.deepEqual(form, { status: 403, data: { error: 'not JSON' } })
  assert.deepEqual(assetRows(), before)
})

test('a picture magick can\'t read answers the reason and saves nothing', async () => {
  setUp(true)
  const before = assetRows()
  const posted = await postTo('/api/upload', { desk: 'yard', data: PNG.toString('base64') })
  assert.deepEqual(posted, { status: 422, data: { error: 'magick couldn\'t read pasted.png as a picture' } })
  assert.deepEqual(assetRows(), before)
})
