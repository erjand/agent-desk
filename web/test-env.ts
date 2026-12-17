// Points the server's config and state folders at a new temporary folder before its modules read them, so a test file
// that imports this first reads and writes no projects file, store, or saved state of the person running it. The folder
// goes when the test file's process exits, whether its tests passed or not. Also drops AGENT_DESK_RUN, which each agent
// run sets, so an agent-desk command that a test starts acts as the user and isn't refused as the agent.
import { mkdtempSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'

export const TEST_HOME = mkdtempSync(join(tmpdir(), 'agent-desk-web-'))
process.env.XDG_CONFIG_HOME = join(TEST_HOME, 'config')
process.env.XDG_STATE_HOME = join(TEST_HOME, 'state')
delete process.env.AGENT_DESK_RUN
process.on('exit', () => rmSync(TEST_HOME, { recursive: true, force: true }))
