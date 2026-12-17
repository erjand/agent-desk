// The page's pasted pictures: POST /api/upload takes a picture's bytes, base64 in JSON, with the project it goes to,
// and saves it the way `agent-desk shots` does, through lib/assets.py with no review, so the page can show it at
// /api/asset/<hash>.
import { execFile } from 'node:child_process'
import { mkdtemp, rm, writeFile } from 'node:fs/promises'
import type { IncomingMessage } from 'node:http'
import { tmpdir } from 'node:os'
import { join } from 'node:path'

import { logFailed } from './log.ts'
import { childEnv, desks, HERE } from './state.ts'

const ASSETS = join(HERE, '..', 'lib', 'assets.py')

// The largest picture a paste may send, and the largest body that carries it: base64 grows every 3 bytes to 4, and
// the project's id and the field names fit in the rest.
export const MAX_PICTURE = 20 * 1_048_576
export const MAX_UPLOAD = Math.ceil(MAX_PICTURE / 3) * 4 + 4_096

// The pictures the desk takes, by the bytes each kind starts with; a WebP file starts RIFF, its size, then WEBP.
const KINDS: { kind: string; starts: (bytes: Buffer) => boolean }[] = [
  { kind: 'png', starts: bytes => bytes.subarray(0, 8).equals(Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a,
    0x0a])) },
  { kind: 'jpg', starts: bytes => bytes.subarray(0, 3).equals(Buffer.from([0xff, 0xd8, 0xff])) },
  { kind: 'gif', starts: bytes => ['GIF87a', 'GIF89a'].includes(bytes.subarray(0, 6).toString('latin1')) },
  { kind: 'webp', starts: bytes => bytes.subarray(0, 4).toString('latin1') === 'RIFF'
    && bytes.subarray(8, 12).toString('latin1') === 'WEBP' },
]

/** The extension of the picture `bytes` hold, by their first bytes: png, jpg, gif, or webp, or null for anything else. */
export function pictureKind(bytes: Buffer): string | null {
  return KINDS.find(one => one.starts(bytes))?.kind ?? null
}

type Answer = { status: number; data: { hash: string } | { error: string }; desk?: unknown }

/** A request's body as a JSON object, or why not: 413 past MAX_UPLOAD, 400 when it isn't a JSON object. */
async function uploadBody(req: IncomingMessage): Promise<{ sent: Record<string, unknown> } | { refused: Answer }> {
  const chunks: Buffer[] = []
  let size = 0
  for await (const chunk of req) {
    const bytes = Buffer.from(chunk as Buffer | string)
    size += bytes.length
    if (size > MAX_UPLOAD) {
      return { refused: { status: 413, data: { error: `a picture can be up to ${MAX_PICTURE / 1_048_576} MB` } } }
    }
    chunks.push(bytes)
  }
  try {
    const parsed: unknown = JSON.parse(Buffer.concat(chunks).toString('utf8') || '{}')
    if (typeof parsed === 'object' && parsed !== null) {
      return { sent: parsed as Record<string, unknown> }
    }
  } catch {
    // Answered below, as a body that isn't an object.
  }
  return { refused: { status: 400, data: { error: 'bad request' } } }
}

/**
 * Runs lib/assets.py's `save` on one picture with no review: its hash, or the reason it gave. A failure logs an entry
 * to the journal.
 */
function saveAsset(repo: string, picture: string): Promise<{ hash: string } | { error: string }> {
  return new Promise(resolve => {
    const argv = ['python3', '-B', ASSETS, 'save', '--repo', repo, '--', picture]
    const started = Date.now()
    execFile(argv[0] ?? '', argv.slice(1), { env: childEnv(), timeout: 60_000 },
      (error, stdout, stderr) => {
        if (error) {
          logFailed(argv, undefined, started, error, stderr)
        }
        const hash = stdout.trim()
        resolve(error === null && /^[\da-f]{64}$/.test(hash) ? { hash }
          : { error: stderr.trim().split('\n').at(-1)?.replace(/^agent-desk: /, '').replace(/\.$/, '')
            || 'the desk couldn\'t save that picture' })
      }).stdin?.end()
  })
}

/**
 * Saves the picture a POST /api/upload sends, as `{ desk, data }` with `data` its bytes in base64, into the project's
 * assets with no review, and answers its hash. Refuses a body past MAX_UPLOAD, a project the server doesn't serve, a
 * picture past MAX_PICTURE, and anything but PNG, JPEG, GIF, and WebP, by its bytes, each with a reason the page shows.
 * The answer names the project the body sent, for the server's log.
 */
export async function upload(req: IncomingMessage): Promise<Answer> {
  const body = await uploadBody(req)
  if ('refused' in body) {
    return body.refused
  }
  const sent = body.sent
  const answer = (status: number, data: Answer['data']): Answer => ({ status, data, desk: sent.desk })
  const desk = desks.get(String(sent.desk ?? ''))
  if (!desk) {
    return answer(404, { error: 'no such project' })
  }
  if (typeof sent.data !== 'string' || !/^[A-Za-z\d+/]*={0,2}$/.test(sent.data)) {
    return answer(400, { error: 'a picture comes as base64' })
  }
  const bytes = Buffer.from(sent.data, 'base64')
  if (bytes.length > MAX_PICTURE) {
    return answer(413, { error: `a picture can be up to ${MAX_PICTURE / 1_048_576} MB` })
  }
  const kind = pictureKind(bytes)
  if (kind === null) {
    return answer(415, { error: 'the desk takes PNG, JPEG, GIF, and WebP pictures' })
  }
  const folder = await mkdtemp(join(tmpdir(), 'agent-desk-upload-'))
  try {
    const picture = join(folder, `pasted.${kind}`)
    await writeFile(picture, bytes)
    const saved = await saveAsset(desk.repo, picture)
    return answer('hash' in saved ? 201 : 422, saved)
  } finally {
    await rm(folder, { recursive: true, force: true })
  }
}
