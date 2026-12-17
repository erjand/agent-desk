// Run with: node --test web/
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { test } from 'node:test'

// Each rule's selector and its z-index, from the page's style sheets.
function zIndexes(): Map<string, number> {
  const found = new Map<string, number>()
  for (const file of ['app.css', 'app-header.css', 'app-detail.css', 'app-diff.css', 'app-merging.css', 'app-chat.css']) {
    const css = readFileSync(new URL(file, import.meta.url), 'utf8').replace(/\/\*[\s\S]*?\*\//g, '')
    for (const [, selector, body] of css.matchAll(/([^{}]+)\{([^{}]*)\}/g)) {
      const z = /(?:^|;)\s*z-index:\s*(-?\d+)/.exec(body)
      if (z) {
        found.set(selector.trim(), Number(z[1]))
      }
    }
  }
  return found
}

// The body of the first rule in `file` whose selector is exactly `selector`.
function rule(selector: string, file = 'app.css'): string {
  const css = readFileSync(new URL(file, import.meta.url), 'utf8').replace(/\/\*[\s\S]*?\*\//g, '')
  for (const [, found, body] of css.matchAll(/([^{}]+)\{([^{}]*)\}/g)) {
    if (found.trim() === selector) {
      return body
    }
  }
  throw new Error(`no ${selector} rule in ${file}`)
}

test("a list group's heading sticks below the search box, over its rows and under the search box", () => {
  const head = rule('.box > .box-head, .box > .box-heading')
  assert.match(head, /(?:^|;)\s*position:\s*sticky\s*;/, 'the heading sticks')
  const search = rule('.search')
  const searchTop = Number(/(?:^|;)\s*top:\s*(-?\d+)px\s*;/.exec(search)![1])
  // The search box stands 57px tall: 12px of padding over and under a 32px field, and a 1px border under it.
  const top = Number(/(?:^|;)\s*top:\s*(-?\d+)px\s*;/.exec(head)![1])
  assert.equal(top, searchTop + 57, 'the heading sticks where the search box ends')
  const z = zIndexes()
  const heading = z.get('.box > .box-head, .box > .box-heading')!
  assert.ok(heading >= 1, 'the heading paints over the rows')
  assert.ok(heading < z.get('.search')!, 'the heading paints under the search box')
  // A box that hides or scrolls its overflow becomes the heading's scroller, where it never sticks.
  assert.match(rule('.box'), /(?:^|;)\s*overflow:\s*clip\s*;/, '.box clips its corners without scrolling')
})

test("a card the keys reveal stops below the search box and its group's stuck heading", () => {
  const padding = /(?:^|;)\s*scroll-padding-top:\s*(\d+)px\s*;/.exec(rule('.list'))
  assert.ok(padding, '.list sets scroll-padding-top in pixels')
  // The search box shows 57px of itself and a heading with its counter stands 38px tall.
  assert.ok(Number(padding[1]) >= 57 + 38, `${padding[1]}px clears the search box and a heading`)
})

test('the keyboard help scrolls inside its backdrop when the window is too short for its sheet', () => {
  const help = rule('.help:modal')
  assert.match(help, /(?:^|;)\s*overflow:\s*auto\s*;/, '.help scrolls its overflow')
  assert.match(help, /(?:^|;)\s*overscroll-behavior:\s*contain\s*;/, '.help keeps its scrolling from the page')
  assert.match(help, /(?:^|;)\s*place-items:\s*safe center\s*;/, '.help centres the sheet only while it fits')
})

test("the pressed mode button takes its mode's color, the one its project tabs name it in", () => {
  for (const mode of ['running', 'manual', 'held']) {
    const body = rule(`.modes button[data-mode="${mode}"][aria-pressed="true"]`, 'app-header.css')
    assert.match(body, new RegExp(`(?:^|;)\\s*color:\\s*var\\(--mode-${mode}\\)\\s*;`), `${mode} text`)
    assert.match(body, new RegExp(`(?:^|;)\\s*border-color:\\s*var\\(--mode-${mode}\\)\\s*;`), `${mode} border`)
    assert.match(rule(`.tab-mode.${mode}`, 'app-header.css'), new RegExp(`color:\\s*var\\(--mode-${mode}\\)`), `${mode} tab`)
  }
  assert.match(rule('.bar button[aria-pressed="true"]', 'app-header.css'), /color:\s*var\(--accent\)/, 'other pressed buttons')
})

test('the Refresh icon turns once a second while it refreshes, and stays still under reduced motion', () => {
  assert.match(rule('.refresh.spinning .icon', 'app-header.css'), /animation:\s*spin 1s linear infinite\s*;/)
  const css = readFileSync(new URL('app-header.css', import.meta.url), 'utf8')
  assert.match(css, /@media \(prefers-reduced-motion: reduce\) \{\s*\.refresh\.spinning \.icon \{ animation: none; \}/)
})

test("the file tree's rows are tall enough for the descenders its names' ellipsis would clip", () => {
  const row = rule('.tree-row', 'app-diff.css')
  const font = /(?:^|;)\s*font:\s*\d+\s+(\d+)px\/(\d+)px\s/.exec(row)
  assert.ok(font, '.tree-row sets its font size and a line height in pixels')
  assert.ok(Number(font[2]) >= Number(font[1]) * 1.4, `a ${font[2]}px line holds ${font[1]}px text's descenders`)
  assert.ok(Number(font[2]) <= 28, 'the line fits in the 28px row')
  assert.match(rule('.tree-name', 'app-diff.css'), /overflow:\s*hidden/, '.tree-name clips its overflow for the ellipsis')
})

// The value a token takes in `:root` in the light theme, or in the dark theme's `:root`.
function token(name: string, dark: boolean): string {
  const css = readFileSync(new URL('app.css', import.meta.url), 'utf8').replace(/\/\*[\s\S]*?\*\//g, '')
  const darkStart = css.indexOf('@media (prefers-color-scheme: dark) {')
  const block = dark ? css.slice(darkStart) : css.slice(0, darkStart)
  const root = /:root\s*\{([^{}]*)\}/.exec(block)
  assert.ok(root, `a ${dark ? 'dark' : 'light'} :root block`)
  const value = new RegExp(`(?:^|;)\\s*${name}:\\s*([^;]+);`).exec(root[1])
  assert.ok(value, `${name} is defined in the ${dark ? 'dark' : 'light'} theme`)
  return value[1].trim()
}

const lightness = (value: string): number => Number(/^oklch\(([\d.]+)/.exec(value)![1])

test('the header, the tab band, and the list search sit on three surfaces, the header deepest', () => {
  assert.match(rule('header', 'app-header.css'), /(?:^|;)\s*background:\s*var\(--chrome\)\s*;/, 'header')
  assert.match(rule('header > nav', 'app-header.css'), /(?:^|;)\s*background:\s*var\(--panel\)\s*;/, 'header > nav')
  assert.match(rule('.search'), /(?:^|;)\s*background:\s*var\(--bg\)\s*;/, '.search')
  assert.match(rule('header > nav button[aria-current="true"]', 'app-header.css'), /color-mix\(in srgb, var\(--tab-hue\) \d+%, var\(--panel\)\)/)
  assert.match(rule('.history .search'), /(?:^|;)\s*background:\s*var\(--panel\)\s*;/, "History's search keeps --panel")
  const [chrome, panel, bg] = ['--chrome', '--panel', '--bg'].map(name => lightness(token(name, false)))
  assert.ok(chrome < panel && panel < bg, 'in light, --chrome < --panel < --bg')
  const [darkChrome, darkPanel, darkBg] = ['--chrome', '--panel', '--bg'].map(name => lightness(token(name, true)))
  assert.ok(darkChrome < darkBg && darkBg < darkPanel, 'in dark, --chrome < --bg < --panel')
  const css = readFileSync(new URL('app-header.css', import.meta.url), 'utf8')
  assert.match(css, /@media \(prefers-color-scheme: dark\) \{\s*header > nav button\[aria-current="true"\] \{ background: color-mix\(in srgb, var\(--tab-hue\) \d+%, var\(--panel\)\); \}/)
})

// An `oklch(L C h)` color as linear sRGB channels, clipped to the gamut.
function linearSrgb(value: string): number[] {
  const [L, C, h] = /^oklch\(([\d.]+) ([\d.]+) ([\d.]+)\)$/.exec(value)!.slice(1).map(Number)
  const x = C * Math.cos(h * Math.PI / 180)
  const y = C * Math.sin(h * Math.PI / 180)
  const l = (L + 0.3963377774 * x + 0.2158037573 * y) ** 3
  const m = (L - 0.1055613458 * x - 0.0638541728 * y) ** 3
  const s = (L - 0.0894841775 * x - 1.291485548 * y) ** 3
  return [
    4.0767416621 * l - 3.3077115913 * m + 0.2309699292 * s,
    -1.2684380046 * l + 2.6097574011 * m - 0.3413193965 * s,
    -0.0041960863 * l - 0.7034186147 * m + 1.707614701 * s,
  ].map(v => Math.min(1, Math.max(0, v)))
}

// `color-mix(in srgb, a share%, b)` of two `oklch(L C h)` colors, as linear sRGB channels. The mix runs on the
// gamma-encoded channels, the way the browser does it.
function mixSrgb(a: string, share: number, b: string): number[] {
  const encode = (v: number): number => v <= 0.0031308 ? 12.92 * v : 1.055 * v ** (1 / 2.4) - 0.055
  const decode = (v: number): number => v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4
  const [ca, cb] = [linearSrgb(a), linearSrgb(b)]
  return ca.map((v, i) => decode(share * encode(v) + (1 - share) * encode(cb[i])))
}

// The WCAG contrast ratio of two colors, each an `oklch(L C h)` value or linear sRGB channels.
function contrast(a: string | number[], b: string | number[]): number {
  const luminance = (color: string | number[]): number => {
    const [r, g, bl] = typeof color === 'string' ? linearSrgb(color) : color
    return 0.2126 * r + 0.7152 * g + 0.0722 * bl
  }
  const [ya, yb] = [luminance(a), luminance(b)]
  return (Math.max(ya, yb) + 0.05) / (Math.min(ya, yb) + 0.05)
}

test("in light, the group headings' tones and the warning tone keep AA contrast on --panel and --bg", () => {
  for (const name of ['--runners', '--needs', '--merging', '--queued', '--open', '--ideas', '--chores', '--warning']) {
    for (const surface of ['--panel', '--bg']) {
      const ratio = contrast(token(name, false), token(surface, false))
      assert.ok(ratio >= 4.5, `${name} on ${surface} is ${ratio.toFixed(2)}:1`)
    }
  }
})

test("in light, the success tone keeps AA contrast on --panel, --bg, and a selected row's tint", () => {
  const success = token('--success', false)
  // A selected row in History, the list, and Chores: `color-mix(in srgb, var(--accent) 12%, var(--bg))`.
  const selected = mixSrgb(token('--accent', false), 0.12, token('--bg', false))
  for (const [surface, color] of [['--panel', token('--panel', false)], ['--bg', token('--bg', false)],
    ['the selected tint', selected]] as const) {
    const ratio = contrast(success, color)
    assert.ok(ratio >= 4.5, `--success on ${surface} is ${ratio.toFixed(2)}:1`)
  }
})

test("in light, the header's notices, disconnected status, gauges, usage limit, and GitHub count take deeper warning, "
  + 'error, and green tones', () => {
  const css = readFileSync(new URL('app-header.css', import.meta.url), 'utf8').replace(/\/\*[\s\S]*?\*\//g, '')
  const block = /@media \(prefers-color-scheme: light\) \{\s*header \.notice, header \.code-notice, header \.offline, header \.gauges, header \.usage, header \.counter \{([^{}]*)\}/.exec(css)
  assert.ok(block, 'a light-only rule for the header text on --chrome')
  for (const name of ['--warning', '--error', '--gauge-ok']) {
    const value = new RegExp(`(?:^|;)\\s*${name}:\\s*([^;]+);`).exec(block[1])
    assert.ok(value, `the header rule sets ${name}`)
    assert.ok(lightness(value[1].trim()) < lightness(token(name, false)), `the header's ${name} is deeper than the page's`)
  }
  assert.doesNotMatch(block[0], /hold-state/, "the held pill's fill keeps the page's warning")
})

// A selector's specificity as [ids, classes, types], counting attributes and pseudo-classes as classes.
function specificity(selector: string): [number, number, number] {
  const plain = selector.replace(/::[\w-]+/g, ' x').replace(/\[[^\]]*\]/g, '.a')
  return [
    (plain.match(/#[\w-]+/g) ?? []).length,
    (plain.match(/[.:][\w-]+/g) ?? []).length,
    (plain.match(/(?:^|[\s>+~])[a-z][\w-]*/gi) ?? []).length,
  ]
}

test('the picture viewer centres itself above any rule that sets the margin of whatever child it sits beside', () => {
  const viewer = rule('.picture-viewer:modal', 'app-detail.css')
  assert.match(viewer, /(?:^|;)\s*margin:\s*auto\s*;/, 'the viewer restates the margin that centres a modal dialog')
  const own = specificity('.picture-viewer:modal')
  for (const file of ['app.css', 'app-header.css', 'app-detail.css', 'app-diff.css', 'app-merging.css', 'app-chat.css']) {
    const css = readFileSync(new URL(file, import.meta.url), 'utf8').replace(/\/\*[\s\S]*?\*\//g, '')
    for (const [, selectors, body] of css.matchAll(/([^{}]+)\{([^{}]*)\}/g)) {
      if (!/(?:^|;)\s*margin(?:-top|-bottom|-block[\w-]*)?\s*:/.test(body)) {
        continue
      }
      // A selector whose subject is any element, such as `.markdown-parts > * + *`, can match the viewer's dialog.
      for (const selector of selectors.split(',').map(part => part.trim()).filter(part => /(?:^|[\s>+~])\*$/.test(part))) {
        const other = specificity(selector)
        const index = own.findIndex((count, at) => count !== other[at])
        assert.ok(index !== -1 && own[index] > other[index], `.picture-viewer:modal outranks ${selector} in ${file}`)
      }
    }
  }
})

test("a diff line's thread fits the width the diff shows, up to 820px, and stays in view while the diff scrolls", () => {
  assert.match(rule('.diff-scroll', 'app-diff.css'), /(?:^|;)\s*container-type:\s*inline-size\s*;/,
    '.diff-scroll is the container the thread measures')
  const thread = rule('.line-thread', 'app-diff.css')
  const margin = /(?:^|;)\s*margin:\s*\d+px\s+(\d+)px\s+\d+px\s+(\d+)px\s*;/.exec(thread)
  assert.ok(margin, '.line-thread sets its four margins in pixels')
  const sides = Number(margin[1]) + Number(margin[2])
  assert.match(thread, new RegExp(`(?:^|;)\\s*max-width:\\s*min\\(820px,\\s*100cqi - ${sides}px\\)\\s*;`),
    `.line-thread caps at 820px and at the diff's width less its ${sides}px of margins`)
  assert.match(thread, /(?:^|;)\s*position:\s*sticky\s*;/, '.line-thread sticks')
  assert.match(thread, /(?:^|;)\s*left:\s*0\s*;/, "to the diff's left edge")
})

test('a diff line wraps only while Wrap Lines is on, and its wrapped part starts under its text, past the sign', () => {
  const white = /(?:^|;)\s*white-space:\s*([\w-]+)\s*;/
  assert.equal(white.exec(rule('.diff .code', 'app-diff.css'))?.[1], 'pre', 'a line keeps its length when off')
  const on = rule('.diff-scroll.wrap .code', 'app-diff.css')
  assert.equal(white.exec(on)?.[1], 'pre-wrap', 'a line wraps with its spaces kept when on')
  assert.match(on, /(?:^|;)\s*overflow-wrap:\s*anywhere\s*;/, 'a word wider than the diff breaks')
  // No other rule wraps a diff's lines or lets it break inside words.
  for (const file of ['app-detail.css', 'app-diff.css']) {
    const css = readFileSync(new URL(file, import.meta.url), 'utf8').replace(/\/\*[\s\S]*?\*\//g, '')
    for (const [, selector, body] of css.matchAll(/([^{}]+)\{([^{}]*)\}/g)) {
      if (/\.diff\b/.test(selector) && /white-space:\s*pre-wrap|overflow-wrap|word-break/.test(body)) {
        assert.equal(selector.trim(), '.diff-scroll.wrap .code', `${selector.trim()} wraps a diff's lines`)
      }
    }
  }
  const padding = /(?:^|;)\s*padding-left:\s*calc\(10px \+ (\d+)ch\)\s*;/.exec(
    rule('.diff-scroll.wrap .code:has(> .sign)', 'app-diff.css'))
  assert.ok(padding, 'a signed line indents past the sign')
  assert.match(rule('.diff .sign', 'app-diff.css'), new RegExp(`(?:^|;)\\s*width:\\s*${padding[1]}ch\\s*;`),
    'by the sign\'s width')
  const sign = rule('.diff-scroll.wrap .sign', 'app-diff.css')
  assert.match(sign, /(?:^|;)\s*position:\s*absolute\s*;/, 'the sign sits in the padding')
  assert.match(sign, /(?:^|;)\s*left:\s*10px\s*;/, "at the cell's own padding")
})

test("a card's note in the warning tone takes the warning color and border", () => {
  const css = readFileSync(new URL('app.css', import.meta.url), 'utf8').replace(/\/\*[\s\S]*?\*\//g, '')
  const rule = /(?:^|\})\s*\.note\.warning \{([^{}]*)\}/.exec(css)
  assert.ok(rule, 'a rule for .note.warning')
  assert.match(rule[1], /color: var\(--warning\)/)
  assert.match(rule[1], /border-color: currentColor/)
})

test("the Chat's rows keep their height once the log overflows, a tool call's clipped line included", () => {
  assert.match(rule('.chat-log > *', 'app-chat.css'), /(?:^|;)\s*flex:\s*none\s*;/)
  assert.match(rule('.chat-tool', 'app-chat.css'), /overflow:\s*hidden/)
})

test("the header's styles load right after the page's, so the cascade keeps the order the two files split", () => {
  const page = readFileSync(new URL('index.html', import.meta.url), 'utf8')
  const sheets = [...page.matchAll(/<link rel="stylesheet" href="([^"]+)">/g)].map(found => found[1])
  assert.deepEqual(sheets.slice(0, 2), ['app.css', 'app-header.css'])
})

test("a toast's left edge is green for success, red for an error, and blue for a notice, and its text keeps the "
  + "page's color", () => {
  assert.match(rule('.toast.success'), /(?:^|;)\s*border-left-color:\s*var\(--success\)\s*;/)
  assert.match(rule('.toast.error'), /(?:^|;)\s*border-left-color:\s*var\(--error\)\s*;/)
  assert.match(rule('.toast.info'), /(?:^|;)\s*border-left-color:\s*var\(--accent\)\s*;/)
  // The .success and .error classes color text, and .toast comes after them, so its color wins.
  assert.match(rule('.toast'), /(?:^|;)\s*color:\s*var\(--fg\)\s*;/)
  const css = readFileSync(new URL('app.css', import.meta.url), 'utf8')
  assert.ok(css.indexOf('\n.toast {') > css.indexOf('\n.error {'), '.toast follows .error')
})

test("a comment box's buttons sit together at the right, on the line they wrap to as well", () => {
  const foot = rule('.comment-foot', 'app-detail.css')
  assert.match(foot, /(?:^|;)\s*justify-content:\s*flex-end\s*;/, 'the footer packs its items at the right')
  assert.match(rule('.comment-foot > .muted', 'app-detail.css'), /(?:^|;)\s*margin-right:\s*auto\s*;/,
    'the note takes the free space on its line')
  // A button's own auto margin would split the free space and set Send to Agent apart from Comment.
  for (const file of ['app-detail.css', 'app-diff.css']) {
    const css = readFileSync(new URL(file, import.meta.url), 'utf8').replace(/\/\*[\s\S]*?\*\//g, '')
    for (const [, selector, body] of css.matchAll(/([^{}]+)\{([^{}]*)\}/g)) {
      if (selector.includes('.comment-foot')) {
        assert.doesNotMatch(body, /margin-left:\s*auto/, `${selector.trim()} sets no auto left margin`)
      }
    }
  }
})

test("a Markdown table's cells don't take `overflow-wrap: anywhere`, so a column of short words keeps them whole", () => {
  const cells = rule('.markdown th, .markdown td', 'app-detail.css')
  assert.match(cells, /(?:^|;)\s*overflow-wrap:\s*(?:break-word|normal)\s*;/, 'cells break only a word too long')
  const table = rule('.markdown table', 'app-detail.css')
  assert.match(table, /(?:^|;)\s*display:\s*block\s*;/, 'the table is a box of its own')
  assert.match(table, /(?:^|;)\s*overflow:\s*auto\s*;/, 'a table wider than the panel scrolls')
  // No later rule hands a Markdown cell, or the chat's Markdown, `anywhere` again.
  for (const file of ['app.css', 'app-header.css', 'app-detail.css', 'app-diff.css', 'app-merging.css', 'app-chat.css']) {
    const css = readFileSync(new URL(file, import.meta.url), 'utf8').replace(/\/\*[\s\S]*?\*\//g, '')
    for (const [, selector, body] of css.matchAll(/([^{}]+)\{([^{}]*)\}/g)) {
      if (/overflow-wrap:\s*anywhere/.test(body) && selector.trim() !== '.markdown') {
        assert.doesNotMatch(selector, /\.markdown\b/, `${selector.trim()} in ${file}`)
      }
    }
  }
})

test("a Compact row hides a label chip whole when it doesn't fit, and Detailed keeps every label on its line 2", () => {
  const tags = rule('.item .tags')
  const px = (body: string, prop: string) =>
    Number(new RegExp(`(?:^|;)\\s*${prop}:\\s*(-?\\d+)(?:px)?\\s*;`).exec(body)?.[1])
  // A chip stands as tall as its 18px line and the 1px border over and under it.
  const label = rule('.label')
  assert.equal(px(tags, 'height'), px(label, 'line-height') + 2, 'the labels box is one chip tall')
  assert.match(tags, /(?:^|;)\s*flex-wrap:\s*wrap\s*;/, 'a label that does not fit wraps to the hidden line')
  assert.match(tags, /(?:^|;)\s*overflow:\s*hidden\s*;/, 'the wrapped line stays hidden')
  // The empty first item lets the first label wrap too, and its negative margin cancels the gap after it.
  const spacer = rule('.item .tags::before')
  assert.equal(px(spacer, 'width'), 0)
  assert.equal(px(spacer, 'margin-right'), -px(tags, 'gap'), 'the spacer cancels the gap')
  const detailed = rule('.list.detailed .item .tags')
  assert.match(detailed, /(?:^|;)\s*flex-wrap:\s*nowrap\s*;/, 'Detailed keeps its labels on one line')
  assert.match(detailed, /(?:^|;)\s*height:\s*auto\s*;/)
  assert.match(rule('.list.detailed .item .tags::before'), /(?:^|;)\s*content:\s*none\s*;/)
})

test("the narrow detail sidebar lines up its sections' headings and first lines, and ends with Delete Issue", () => {
  // The Labels section's 24px Edit overhangs its heading's 18px line by 3px above and below, so the head row is as
  // tall as the other sections' headings.
  assert.match(rule('button.small'), /(?:^|;)\s*height:\s*24px\s*;/, 'a small button stands 24px tall')
  assert.match(rule('.side-section .side-head .small', 'app-detail.css'), /(?:^|;)\s*margin-block:\s*-3px\s*;/,
    "the Edit button overhangs its heading's line")
  // The Project chip takes a label pill's box, so it starts on the line where the first label does.
  assert.match(rule('.side-section > .chip', 'app-detail.css'), /(?:^|;)\s*display:\s*inline-block\s*;/,
    'the Project chip is a box like a label')
  // Where the sidebar lays its sections out as a wrapping row, Delete Issue takes a line of its own.
  const css = readFileSync(new URL('app-detail.css', import.meta.url), 'utf8').replace(/\/\*[\s\S]*?\*\//g, '')
  const narrow = /@container \(max-width: 760px\) \{((?:[^{}]*\{[^{}]*\})*)\s*\}/.exec(css)
  assert.ok(narrow, 'a container query for the narrow detail panel')
  assert.match(narrow[1], /\.gh-side \{[^}]*flex-wrap:\s*wrap\s*;/, 'the sidebar wraps its sections into rows')
  assert.match(narrow[1], /\.side-delete \{[^}]*flex-basis:\s*100%\s*;/, 'Delete Issue starts its own line')
})

test("History's Time cell and heading start past the selected row's bar, lined up with each other", () => {
  const px = (body: string, property: string) => Number(new RegExp(`(?:^|;)\\s*${property}:\\s*(\\d+)px`).exec(body)![1])
  const bar = Number(/inset\s+(\d+)px\s+0/.exec(rule('.history-table tbody tr.selected'))![1])
  const first = rule('.history-table td:first-child, .history-table th:first-child button')
  assert.ok(px(first, 'padding-left') > bar, "the Time cell's text starts past the bar")
  // The heading's cell drops the browser's own padding, so the heading's text starts where its cells' text does.
  assert.match(rule('.history-table th'), /(?:^|;)\s*padding-inline:\s*0\s*;/)
  const inline = (body: string) => /(?:^|;)\s*padding:\s*\d+px\s+(\d+)px\s*;/.exec(body)![1]
  assert.equal(inline(rule('.history-table th button')), inline(rule('.history-table td')),
    'the headings pad their sides as their cells do')
})

test('shadows, backdrops, and dark edges read their black tints from the tokens in app.css', () => {
  const black = /(?:rgba?|oklch)\(\s*0[\s,]+0[\s,]+0\b/
  for (const file of ['app.css', 'app-header.css', 'app-detail.css', 'app-diff.css', 'app-merging.css', 'app-chat.css', 'app-resources.css']) {
    const css = readFileSync(new URL(file, import.meta.url), 'utf8').replace(/\/\*[\s\S]*?\*\//g, '')
    for (const [, selector, body] of css.matchAll(/([^{}]+)\{([^{}]*)\}/g)) {
      if (selector.trim() === ':root') {
        continue
      }
      assert.doesNotMatch(body, black, `${selector.trim()} in ${file} writes a black tint by hand`)
    }
  }
  // The keys sheet dims the page as the dialogs do, and the picture viewer more deeply.
  assert.match(rule('.help::backdrop'), /(?:^|;)\s*background:\s*var\(--backdrop\)\s*;/)
  assert.match(rule('.server-dialog::backdrop', 'app-header.css'), /(?:^|;)\s*background:\s*var\(--backdrop\)\s*;/)
  assert.match(rule('.delete-dialog::backdrop', 'app-detail.css'), /(?:^|;)\s*background:\s*var\(--backdrop\)\s*;/)
  assert.match(rule('.picture-viewer::backdrop', 'app-detail.css'),
    /(?:^|;)\s*background:\s*var\(--backdrop-deep\)\s*;/)
})

test("the picture viewer's arrows sit at the window's sides, dimmer than its close button until hovered", () => {
  const arrow = rule('.picture-arrow', 'app-detail.css')
  assert.match(arrow, /(?:^|;)\s*position:\s*fixed\s*;/)
  assert.match(arrow, /(?:^|;)\s*background:\s*var\(--backdrop\)\s*;/)
  assert.match(arrow, /(?:^|;)\s*color:\s*oklch\(1 0 0 \/ 0\.\d+\)\s*;/)
  assert.match(rule('.picture-arrow.previous', 'app-detail.css'), /(?:^|;)\s*left:/)
  assert.match(rule('.picture-arrow.next', 'app-detail.css'), /(?:^|;)\s*right:/)
  const hover = rule('.picture-arrow:hover, .picture-arrow:focus-visible', 'app-detail.css')
  assert.match(hover, /(?:^|;)\s*background:\s*var\(--backdrop-deep\)\s*;/)
  assert.match(hover, /(?:^|;)\s*color:\s*#fff\s*;/)
})
