/**
 * The database-side view filters must agree with the client-side ones, and
 * the keyset cursor must survive a round trip byte-for-byte.
 *
 * Run: node lib/__tests__/viewQuery.test.mjs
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

const vq = await loadTs('../viewQuery.ts')
const { matchesView } = await loadTs('../jobView.ts')
const {
  VIEWS, isViewKey, viewFilter, viewsOf, cursorFilter, buildPageQuery, splitPage,
  countsFromRows, COUNT_PROBES, countProbeFilter, adjustCounts, FIRST_PAGE, SCROLL_PAGE, MAX_PAGE,
} = vq

let pass = 0, fail = 0
const check = (name, cond, detail = '') => {
  if (cond) { pass++; console.log(`  PASS  ${name}`) }
  else { fail++; console.log(`  FAIL  ${name}${detail ? ` — ${detail}` : ''}`) }
}

// ── Every view's filter matches exactly the rows matchesView accepts ─────
const statuses = ['new', 'saved', 'dismissed', 'applied', 'heard_back', 'interview', 'offer', 'rejected', 'archived']
const tiers = ['APPLY', 'APPLY_CAVEAT', 'INELIGIBLE']
const fixture = []
for (const status of statuses) for (const tier of tiers) fixture.push({ id: `${status}:${tier}`, status, tier })

/** Evaluate a PostgREST filter list the way the server would on one row. */
const serverAccepts = (filters, row) => filters.every(([col, op]) => {
  const v = row[col]
  if (op.startsWith('eq.')) return v === op.slice(3)
  if (op.startsWith('in.(')) return op.slice(4, -1).split(',').includes(v)
  throw new Error(`unexpected operator ${op}`)
})

for (const view of VIEWS) {
  const filters = viewFilter(view)
  const mismatch = fixture.filter((row) => serverAccepts(filters, row) !== matchesView(row, view))
  check(`${view}: database filter agrees with matchesView on every status x tier`,
    mismatch.length === 0, mismatch.map((r) => r.id).join(', '))
  check(`${view}: filter uses only positive operators`,
    filters.every(([, op]) => /^(eq|in)\./.test(op)), 'a not.* filter cannot use the index')
  check(`${view}: viewsOf agrees with matchesView`,
    fixture.every((row) => viewsOf(row.status, row.tier).includes(view) === matchesView(row, view)))
}
check('isViewKey rejects junk', !isViewKey('all') && !isViewKey(undefined) && isViewKey('to-apply'))
check('archived and INELIGIBLE rows belong to no view',
  viewsOf('archived', 'APPLY').length === 0 && viewsOf('new', 'INELIGIBLE').length === 0)

// ── Keyset cursor ────────────────────────────────────────────────────────
const micro = '2026-12-05T20:12:32.863165+00:00'
const [k, v] = cursorFilter({ found_at: micro, id: 'gh:929e7f9da' })
check('cursor filter is an or= over (found_at, id)', k === 'or'
  && v === `(found_at.lt."${micro}",and(found_at.eq."${micro}",id.lt."gh:929e7f9da"))`)
const q = buildPageQuery('to-apply', 'id,found_at', 100, { found_at: micro, id: 'gh:929e7f9da' })
const sp = new URLSearchParams(q)
check('the microsecond timestamp survives the query string byte-for-byte',
  sp.get('or').includes(micro), sp.get('or'))
check('page query asks for limit+1 rows', sp.get('limit') === '101')
check('page query orders by found_at desc, id desc', sp.get('order') === 'found_at.desc,id.desc')
check('page query carries the view filter', sp.get('status') === 'eq.new' && sp.get('tier') === 'eq.APPLY')
check('a quote inside an id is escaped',
  cursorFilter({ found_at: micro, id: 'x"y' })[1].includes('id.lt."x\\"y"'))
check('limit is capped below PostgREST\'s 1,000-row cap',
  new URLSearchParams(buildPageQuery('applied', 'id', 5000)).get('limit') === String(MAX_PAGE + 1)
  && FIRST_PAGE < SCROLL_PAGE && SCROLL_PAGE <= MAX_PAGE)

// ── splitPage ────────────────────────────────────────────────────────────
const rows = (n) => Array.from({ length: n }, (_, i) => ({ id: `r${i}`, found_at: `t${String(9 - i)}` }))
const full = splitPage(rows(4), 3)
check('a full page keeps `limit` rows and points at the last of them',
  full.rows.length === 3 && full.next.id === 'r2' && full.next.found_at === 't7')
const short = splitPage(rows(2), 3)
check('a short page is the last page', short.rows.length === 2 && short.next === null)
check('an exactly-limit page is also the last page', splitPage(rows(3), 3).next === null)

// ── Counts ───────────────────────────────────────────────────────────────
const counts = countsFromRows([
  { status: 'new', tier: 'APPLY', n: 10 }, { status: 'new', tier: 'APPLY_CAVEAT', n: 4 },
  { status: 'new', tier: 'INELIGIBLE', n: 999 }, { status: 'applied', tier: 'APPLY', n: 7 },
  { status: 'applied', tier: 'APPLY_CAVEAT', n: 1 }, { status: 'archived', tier: 'APPLY', n: 50 },
])
check('my-list is both review tiers', counts['my-list'] === 14 && counts['to-apply'] === 10 && counts.caveat === 4)
check('a status view sums across tiers', counts.applied === 8)
check('INELIGIBLE and archived rows count nowhere', counts.saved === 0 && Object.values(counts).reduce((a, b) => a + b) === 36)
check('the probe fallback covers every view', (() => {
  const probed = countsFromRows(COUNT_PROBES.map((p) => ({ ...p, n: 1 })))
  return VIEWS.every((view) => probed[view] >= 1)
})())
check('probe filters are positive equalities', COUNT_PROBES.every((p) => /^status=eq\.[a-z_]+(&tier=eq\.[A-Z_]+)?$/.test(countProbeFilter(p))))

const moved = adjustCounts(counts, { status: 'new', tier: 'APPLY' }, 'applied', 2)
check('a status click moves rows between views', moved['to-apply'] === 8 && moved['my-list'] === 12 && moved.applied === 10)
check('...and never below zero', adjustCounts(counts, { status: 'saved', tier: 'APPLY' }, 'new').saved === 0)
check('...and the original is untouched', counts['to-apply'] === 10)

console.log(`\n${pass} passed, ${fail} failed`)
process.exit(fail ? 1 : 0)
