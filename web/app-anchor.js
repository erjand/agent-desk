// Holds the list's rows still across a redraw. Before a draw, listMarks() notes where the rows sit in the list's own
// box; after it, holdList() scrolls the list so the first noted row still there sits where it did. Positions are
// measured from the list's top, so a header that grows or shrinks above the list moves the whole list without
// scrolling it.

/**
 * Where the list's rows sit: `hovered`, the row under the pointer, first, then each one in view, top down. A stuck
 * heading stays put whatever moves above it, so it marks nothing.
 */
export function listMarks(list, hovered) {
  const view = list.getBoundingClientRect()
  const shown = [...list.querySelectorAll('[data-key]')].filter(node => {
    const box = node.getBoundingClientRect()
    return box.bottom > view.top && box.top < view.bottom
  })
  return (hovered ? [hovered, ...shown.filter(node => node !== hovered)] : shown).filter(node => !stuck(node))
    .map(node => markOf(node, list))
}

/** A list row's mark: its key, its group, and how far its top sits below the list's top. */
export function markOf(node, list) {
  return { key: node.dataset.key, group: groupOf(node), top: topIn(node, list) }
}

/** Whether a list row is a group's heading that sticks below the search box, away from the top of its box. */
export function stuck(node) {
  const box = node.closest('.box')
  return node.matches('.box-head') && box !== null
    && node.getBoundingClientRect().top - box.getBoundingClientRect().top > box.clientTop + 0.5
}

/** The group a list row sits in, by its heading's key. */
function groupOf(node) {
  return node.closest('.box')?.querySelector('.box-head')?.dataset.key
}

/** How far a row's top sits below the top of the list's box. */
function topIn(node, list) {
  return node.getBoundingClientRect().top - list.getBoundingClientRect().top
}

/**
 * Scrolls the list so the first marked row still there sits where it did in the list's box, whatever moved above it. A
 * row that moved to another group, as an issue does from Open to Queued, holds nothing still; the next marked row keeps
 * the list in place.
 */
export function holdList(list, marks) {
  if (!list || marks.length === 0) {
    return
  }
  const rows = [...list.querySelectorAll('[data-key]')]
  for (const mark of marks) {
    const node = rows.find(row => row.dataset.key === mark.key)
    if (node && groupOf(node) === mark.group) {
      list.scrollTop += topIn(node, list) - mark.top
      return
    }
  }
}
