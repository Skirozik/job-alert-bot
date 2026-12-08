/**
 * How fetched pages combine in the browser: appending older pages, replacing
 * the newest slice on refresh, and flattening views into one list.
 *
 * Run: node lib/__tests__/pageState.test.mjs
 */
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { dirname, join } from 'node:path'
import ts from 'typescript'

const here = dirname(fileURLToPath(import.meta.url))
const loadTs = async (path) => {
  const src = readFileSync(join(here, path), 'utf8')
  const compiled = ts.transpileModule(src, {
    compilerOptions: { module: ts.ModuleKind.ES2022, target: ts.ScriptTarget.ES2022 },
  }).outputText
  return import(`data:text/javascript;base64,${Buffer.from(compiled).toString('base64')}`)
}
const { appendPage, replaceHead, flattenViews, isBefore, cursorOf } = await loadTs('../pageState.ts')

let pass = 0, fail = 0
const check = (name, cond, detail = '') => {
  if (cond) { pass++; console.log(`  PASS  ${name}`) }
  else { fail++; console.log(`  FAIL  ${name}${detail ? ` — ${detail}` : ''}`) }
}

// Rows in page order: t9 is newest. Equal timestamps break ties on id desc.
const row = (id, t) => ({ id, found_at: `2026-12-0${t}T00:00:00.000000+00:00`, status: 'new', tier: 'APPLY' })
const ids = (p) => p.rows.map((r) => r.id).join(',')

check('isBefore: newer found_at comes first', isBefore(row('a', 9), row('b', 8)))
check('isBefore: same found_at, greater id first', isBefore(row('b', 5), row('a', 5)) && !isBefore(row('a', 5), row('b', 5)))

const page1 = { rows: [row('e', 9), row('d', 8), row('c', 7)], next: cursorOf(row('c', 7)), loadedAt: 1 }
const after2 = appendPage(page1, [row('c', 7), row('b', 6), row('a', 5)], null, 2)
check('appendPage adds the older page after the held rows', ids(after2) === 'e,d,c,b,a')
check('appendPage drops a boundary row that arrived twice', after2.rows.filter((r) => r.id === 'c').length === 1)
check('appendPage records completeness via next=null', after2.next === null && after2.loadedAt === 2)
check('appendPage on an empty view is the page itself', ids(appendPage(undefined, page1.rows, page1.next, 3)) === 'e,d,c')

// A refresh: two new rows appeared (g, f), e moved out (applied elsewhere),
// the new first page is [g, f, d] with cursor at d. c, b, a are older than d
// and stay; e is inside the refreshed range and absent, so it is gone.
const refreshed = replaceHead(after2, [row('g', 9), row('f', 9), row('d', 8)], cursorOf(row('d', 8)), 4)
check('replaceHead replaces the covered range and keeps older rows', ids(refreshed) === 'g,f,d,c,b,a', ids(refreshed))
check('replaceHead keeps the older cursor when older rows remain', refreshed.next === after2.next)
const small = replaceHead(after2, [row('z', 9)], null, 5)
check('a one-page view is replaced wholesale', ids(small) === 'z' && small.next === null)
const firstEver = replaceHead(undefined, page1.rows, page1.next, 6)
check('replaceHead on an empty view is the page itself', ids(firstEver) === 'e,d,c' && firstEver.next.id === 'c')
const partialOld = { rows: [row('e', 9), row('d', 8), row('c', 7)], next: cursorOf(row('c', 7)), loadedAt: 1 }
const deeper = replaceHead(partialOld, [row('e', 9), row('d', 8), row('c', 7), row('b', 6)], cursorOf(row('b', 6)), 7)
check('a refresh that reaches past everything held adopts the new cursor', ids(deeper) === 'e,d,c,b' && deeper.next.id === 'b')

const flat = flattenViews({
  'to-apply': { rows: [row('e', 9), row('d', 8)], next: null, loadedAt: 1 },
  'my-list': { rows: [row('e', 9), row('x', 8)], next: null, loadedAt: 1 },
  applied: undefined,
})
check('flattenViews dedupes a row held by two views', flat.map((r) => r.id).join(',') === 'e,d,x')

console.log(`\n${pass} passed, ${fail} failed`)
process.exit(fail ? 1 : 0)
