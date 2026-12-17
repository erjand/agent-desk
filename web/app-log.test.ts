// Run with: node --test web/
import assert from 'node:assert/strict'
import { test } from 'node:test'

import { logLines } from './app-log.js'

test('the agent log draws each leading time in its own span and copies as the joined lines', () => {
  type Part = string | { type: string; props: { class: string; children: string } }
  const lines = ['15:11:10 Read web/app.js', 'continued output', '15:11:12 Waiting until 15:12:00 for checks']
  const parts = logLines(lines) as Part[]
  const shown = parts.map(part => (typeof part === 'string' ? part : `[${part.props.class}:${part.props.children}]`))
  assert.deepEqual(shown, ['[log-time:15:11:10]', ' Read web/app.js', '\n', 'continued output', '\n',
    '[log-time:15:11:12]', ' Waiting until 15:12:00 for checks'])
  const copied = parts.map(part => (typeof part === 'string' ? part : part.props.children)).join('')
  assert.equal(copied, lines.join('\n'))
  assert.deepEqual(logLines(['15:11 short stamp', '15:11:10x no space']),
    ['15:11 short stamp', '\n', '15:11:10x no space'])
})

test('the agent log draws each beat line muted, its time too, and copies it as the line', () => {
  type Part = string | { type: string; props: { class: string; children: Part | Part[] } }
  const lines = ['15:00:00 → Bash: just test', '15:05:00 Still in Bash for 5 min: just test', '15:06:00 done']
  const parts = logLines(lines, [1]) as Part[]
  const shown = (part: Part): string => typeof part === 'string' ? part
    : `[${part.props.class}:${[part.props.children].flat().map(shown).join('')}]`
  assert.deepEqual(parts.map(shown), ['[log-time:15:00:00]', ' → Bash: just test', '\n',
    '[log-beat:[log-time:15:05:00] Still in Bash for 5 min: just test]', '\n', '[log-time:15:06:00]', ' done'])
  const copied = (part: Part): string => typeof part === 'string' ? part
    : [part.props.children].flat().map(copied).join('')
  assert.equal(parts.map(copied).join(''), lines.join('\n'))
})
