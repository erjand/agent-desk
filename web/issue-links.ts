// An issue's blockers and parent as its Dependencies section's Edit changes them: the write POST /api/links posts,
// which goes through the store's `issue edit` as `you`, after the checks that keep the links sound.
import { relationsOf, runStore } from './review.ts'
import type { Refusal } from './review.ts'
import type { Desk } from './state.ts'
import { storedItem, storedLinked } from './store.ts'

/** Whether `value` is an issue number: a positive integer. */
function issueNumber(value: unknown): value is number {
  return Number.isInteger(value) && (value as number) > 0
}

/** Whether `number` is an issue, not a review, in `desk`'s store. */
function isIssue(desk: Desk, number: number): boolean {
  return storedItem(desk.repo, number)?.kind === 'issue'
}

/** The number of issue `number`'s parent, or null when it isn't a sub-issue. */
function parentOf(desk: Desk, number: number): number | null {
  return storedLinked(desk.repo, number, 'parent', true)[0]?.number ?? null
}

/** Whether `under` is `number` or sits below it in the sub-issue tree, as its sub-issue or one of theirs. */
function within(desk: Desk, under: number, number: number): boolean {
  const seen = new Set<number>()
  for (let at: number | null = under; at !== null && !seen.has(at); at = parentOf(desk, at)) {
    if (at === number) {
      return true
    }
    seen.add(at)
  }
  return false
}

/**
 * Changes issue `number`'s links as the page sent them: adds the blockers `sent.addBlockedBy` names, removes those
 * `sent.removeBlockedBy` names, and, when `sent.parent` is given, makes the issue a sub-issue of that issue, or takes
 * it out from under its parent when it is null. The change goes through the store's `issue edit` as `you`, and the
 * issue's relations after it come back. A link the issue has already, or one it lacks, writes nothing. Why not when
 * there is no such issue, a number isn't one of the project's issues, a blocker is the issue itself, a blocker is both
 * added and removed, the parent would make a loop of sub-issues, or the store refuses.
 */
export async function editLinks(desk: Desk, number: number, sent: { addBlockedBy?: unknown;
  removeBlockedBy?: unknown; parent?: unknown }): Promise<NonNullable<ReturnType<typeof relationsOf>> | Refusal> {
  if (!issueNumber(number) || !isIssue(desk, number)) {
    return { status: 404, error: 'no such issue' }
  }
  const lists = [sent.addBlockedBy ?? [], sent.removeBlockedBy ?? []]
  if (!lists.every(list => Array.isArray(list) && list.every(issueNumber))) {
    return { status: 400, error: 'blockers are issue numbers' }
  }
  const [add, remove] = lists as number[][]
  if (sent.parent !== undefined && sent.parent !== null && !issueNumber(sent.parent)) {
    return { status: 400, error: 'the parent must be one issue number, or none' }
  }
  const parent = sent.parent as number | null | undefined
  if (add.length + remove.length === 0 && parent === undefined) {
    return { status: 400, error: 'a links edit needs a blocker to add or remove, or a parent to set or clear' }
  }
  if (add.some(one => remove.includes(one))) {
    return { status: 400, error: "you can't add and remove the same blocker" }
  }
  const unknown = [...add, ...parent ? [parent] : []].find(one => !isIssue(desk, one))
  if (unknown !== undefined) {
    return { status: 400, error: `#${unknown} isn't an issue in ${desk.repo}` }
  }
  if (add.includes(number)) {
    return { status: 400, error: `#${number} can't block itself` }
  }
  if (parent === number) {
    return { status: 400, error: `#${number} can't be its own parent` }
  }
  if (parent && within(desk, parent, number)) {
    return { status: 400, error: `#${parent} is under #${number} among its sub-issues, so making it the parent would`
      + ' make a loop' }
  }
  const blockers = new Set(storedLinked(desk.repo, number, 'blocks', false).map(one => one.number))
  const had = parentOf(desk, number)
  const flags = [...new Set(add)].filter(one => !blockers.has(one)).map(one => `--add-blocked-by=${one}`)
    .concat([...new Set(remove)].filter(one => blockers.has(one)).map(one => `--remove-blocked-by=${one}`))
    .concat(parent === undefined || parent === had ? [] : parent === null ? ['--remove-parent'] : [`--parent=${parent}`])
  if (flags.length > 0) {
    const done = await runStore(desk, ['issue', 'edit', String(number), '--repo', desk.repo, ...flags], '')
    if ('error' in done) {
      return { status: 409, error: done.error }
    }
  }
  return relationsOf(desk, number) ?? { status: 404, error: 'no such issue' }
}
