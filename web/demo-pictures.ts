// The demo's pictures: a barn's doors before, during, and after painting. They're drawn from rectangles and written as
// PNG files, so the demo needs no image tool and no picture from a real project.
import { mkdirSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { crc32, deflateSync } from 'node:zlib'

/** A filled rectangle: its left, top, width, and height in pixels, and its color as 0xRRGGBB. */
type Rect = [x: number, y: number, width: number, height: number, color: number]

function chunk(type: string, data: Buffer): Buffer {
  const body = Buffer.concat([Buffer.from(type, 'latin1'), data])
  const ends = Buffer.alloc(8)
  ends.writeUInt32BE(data.length, 0)
  ends.writeUInt32BE(crc32(body), 4)
  return Buffer.concat([ends.subarray(0, 4), body, ends.subarray(4)])
}

/** A PNG of `rects` drawn in order, each over the ones before it, on black. */
export function png(width: number, height: number, rects: Rect[]): Buffer {
  // Each row starts with its filter byte, 0 for none, and holds three bytes a pixel.
  const stride = width * 3 + 1
  const pixels = Buffer.alloc(stride * height)
  for (const [left, top, wide, high, color] of rects) {
    for (let y = Math.max(0, top); y < Math.min(height, top + high); y++) {
      for (let x = Math.max(0, left); x < Math.min(width, left + wide); x++) {
        pixels.writeUIntBE(color, y * stride + 1 + x * 3, 3)
      }
    }
  }
  const header = Buffer.alloc(13)
  header.writeUInt32BE(width, 0)
  header.writeUInt32BE(height, 4)
  // Eight bits a channel, in RGB.
  header.set([8, 2], 8)
  return Buffer.concat([Buffer.from('\x89PNG\r\n\x1a\n', 'latin1'), chunk('IHDR', header),
    chunk('IDAT', deflateSync(pixels)), chunk('IEND', Buffer.alloc(0))])
}

/** One door at `left`, with its planks and a crossbar in `trim`. */
function door(left: number, paint: number, trim: number): Rect[] {
  return [[left, 220, 150, 260, paint],
    ...[1, 2, 3, 4].map((plank): Rect => [left + plank * 30, 220, 2, 260, 0x3a2a20]),
    [left, 240, 150, 14, trim], [left, 340, 150, 14, trim], [left, 446, 150, 14, trim]]
}

/** The barn from the yard, with its left and right doors painted as given. */
function barn(left: number, right: number, trim: number): Buffer {
  const roof = Array.from({ length: 12 }, (_, at): Rect => [180 - at * 8, 60 + at * 8, 440 + at * 16, 8, 0x4a4f57])
  return png(800, 560, [[0, 0, 800, 560, 0xa9c7dd], [0, 440, 800, 120, 0x7d9a58], ...roof,
    [130, 156, 540, 324, 0x8f6f52], ...door(246, left, trim), ...door(404, right, trim)])
}

const BARE = 0x9c8f80
const RED = 0xa63a2b
const CREAM = 0xefe6d2

const PICTURES: Record<string, () => Buffer> = {
  before: () => barn(BARE, BARE, 0x857868),
  after: () => barn(RED, RED, CREAM),
  'first-coat': () => barn(RED, BARE, 0x857868),
  // A close view of one hinge, taller than it is wide.
  hinge: () => png(420, 620, [[0, 0, 420, 620, RED], [104, 0, 4, 620, 0x3a2a20], [312, 0, 4, 620, 0x3a2a20],
    [0, 250, 420, 110, CREAM], [0, 280, 300, 50, 0x2b2d31], [30, 296, 18, 18, 0x8a8f98], [130, 296, 18, 18, 0x8a8f98],
    [240, 296, 18, 18, 0x8a8f98]]),
}

/** Writes the demo's pictures in `folder`, and returns each one's file by its name. */
export function writePictures(folder: string): Record<string, string> {
  mkdirSync(folder, { recursive: true })
  return Object.fromEntries(Object.entries(PICTURES).map(([name, draw]) => {
    const file = join(folder, `${name}.png`)
    writeFileSync(file, draw())
    return [name, file]
  }))
}
