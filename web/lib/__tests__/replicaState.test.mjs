/**
 * The browser-side replica's pure helpers: snapshot freshness and order, the
 * change batch split, cursor shapes, and the integrity check that compares
 * the replica with the server's own counts.
 *
 * Run: node lib/__tests__/replicaState.test.mjs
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
const {
  REPLICA_VERSION, REPLICA_TTL_MS, SNAPSHOT_VIEWS, snapshotOrder, hasClusterColumn, recentUnclustered,
  RESOLVER_LAG_MS, memberRows, splitChanges, isRemoval, CURSOR_RE, cursorMode, localCountRows, countsMatch,
  statsFrom, isUsable,
} = await loadTs('../replicaState.ts')

let pass = 0, fail = 0
const check = (name, cond, detail = '') => {
  if (cond) { pass++; console.log(`  PASS  ${name}`) }
  else { fail++; console.log(`  FAIL  ${name}${detail ? ` — ${detail}` : ''}`) }
}

const NOW = Date.UTC(2026, 11, 8, 12)
const row = (id, over = {}) => ({
  id, title: 'Intern', company: 'Acme', location: 'NYC', url: `https://x/${id}`, tier: 'APPLY', reason: '',
  status: 'new', found_at: new Date(NOW - 3_600_000).toISOString(), apply_url: null, is_easy_apply: false,
  salary: null, logo_url: null, ...over,
})

console.log('-- snapshot order --')
check('my-list is never fetched itself', !SNAPSHOT_VIEWS.includes('my-list'))
check('the nine disjoint views are all there', SNAPSHOT_VIEWS.length === 9)
check('the current view comes first', snapshotOrder('applied')[0] === 'applied')
check('my-list expands to its two halves first', snapshotOrder('my-list').slice(0, 2).join() === 'to-apply,caveat')
check('every view appears exactly once', new Set(snapshotOrder('dismissed')).size === 9 && snapshotOrder('dismissed').length === 9)
check('dismissed is last unless it is on screen', snapshotOrder('to-apply').at(-1) === 'dismissed' && snapshotOrder('dismissed')[0] === 'dismissed')

console.log('\n-- rows --')
check('a project with the column sends the key, null for singletons', hasClusterColumn([row('a', { cluster_id: null })]))
check('a project without it sends no key', !hasClusterColumn([row('a')]))
const young = row('y', { found_at: new Date(NOW - 60_000).toISOString() })
const youngClustered = row('yc', { found_at: new Date(NOW - 60_000).toISOString(), cluster_id: 'k' })
const old = row('o', { found_at: new Date(NOW - RESOLVER_LAG_MS - 1).toISOString() })
check('recentUnclustered keeps young rows without a cluster', recentUnclustered([young, youngClustered, old], NOW).map((r) => r.id).join() === 'y')
const groups = [
  { ...row('lead', { status: 'applied', cluster_id: 'lead' }), duplicates: [row('dup', { status: 'new', cluster_id: 'lead', tier: 'APPLY_CAVEAT' })] },
  row('solo', { status: 'saved' }),
]
check('memberRows flattens leaders and duplicates without the duplicates key',
  memberRows(groups).map((r) => r.id).join() === 'lead,dup,solo' && memberRows(groups).every((r) => !('duplicates' in r)))

console.log('\n-- change batches --')
const batch = [row('a'), { id: 'b', removed: true }, row('c', { status: 'archived' })]
const split = splitChanges(batch)
check('isRemoval recognises a tombstone and nothing else', isRemoval(batch[1]) && !isRemoval(batch[0]))
check('splitChanges separates upserts from removals', split.upserts.map((r) => r.id).join() === 'a,c' && split.removed.join() === 'b')

console.log('\n-- cursors --')
check('a feed cursor is x:<xid>:<seq>', cursorMode('x:1118172:1701') === 'feed')
check('a found_at cursor is t:<iso>', cursorMode('t:2026-12-08T06:39:11.807139+00:00') === 'found_at' && cursorMode('t:2026-12-08T06:39:11.807Z') === 'found_at')
check('anything else is rejected', cursorMode('1118172:1701') === null && cursorMode('x:abc:1') === null && cursorMode('') === null && !CURSOR_RE.test('t:2026-12-08'))

console.log('\n-- integrity check --')
const local = localCountRows(groups)
check('local counts mirror count(distinct coalesce(cluster_id, id)) per (status, tier)',
  JSON.stringify(local) === JSON.stringify([
    { status: 'applied', tier: 'APPLY', n: 1 },
    { status: 'new', tier: 'APPLY_CAVEAT', n: 1 },
    { status: 'saved', tier: 'APPLY', n: 1 },
  ]), JSON.stringify(local))
check('a cluster spanning two rows of one status counts once',
  localCountRows([{ ...row('p', { cluster_id: 'p' }), duplicates: [row('q', { cluster_id: 'p' })] }])[0].n === 1)
check('rows without a cluster count by id',
  localCountRows([{ ...row('p'), duplicates: [row('q')] }])[0].n === 2)
const server = [
  { status: 'saved', tier: 'APPLY', n: '1' },
  { status: 'new', tier: 'APPLY_CAVEAT', n: 1 },
  { status: 'applied', tier: 'APPLY', n: 1 },
  { status: 'offer', tier: 'APPLY', n: 0 },
]
check('countsMatch ignores order, numeric strings and zero rows', countsMatch(local, server))
check('one row off is a mismatch', !countsMatch(local, [...server.slice(1), { status: 'saved', tier: 'APPLY', n: 2 }]))
check('a missing bucket is a mismatch', !countsMatch(local, server.slice(1)))
// Probe-shaped server counts (projects without the counts view): tracked
// statuses come back with tier null and count rows across tiers.
const probeShaped = [
  { status: 'saved', tier: null, n: 1 },
  { status: 'new', tier: 'APPLY_CAVEAT', n: 1 },
  { status: 'applied', tier: null, n: 1 },
]
check('probe-shaped counts compare per status for tracked rows', countsMatch(local, probeShaped))
check('…and still catch a difference', !countsMatch(local, [{ ...probeShaped[0], n: 3 }, ...probeShaped.slice(1)]))

console.log('\n-- stats --')
const stats = statsFrom(groups, ['applied', 'heard_back', 'interview', 'offer', 'rejected'])
check('statsFrom keeps sent applications only, from every member', stats.length === 1 && stats[0].id === 'lead')
check('…with just the columns the block reads', Object.keys(stats[0]).sort().join() === 'apply_url,id,status,suggested_resume,url')

console.log('\n-- snapshot freshness --')
const snap = { version: REPLICA_VERSION, savedAt: NOW - 1000, persona: { id: 'owner', label: 'O', username: 'owner' }, mode: 'feed', cursor: 'x:1:0', clusterMode: true, groups: [], syncedAt: NOW - 1000 }
check('a fresh snapshot of the current version is usable', isUsable(snap, NOW))
check('an older version is not', !isUsable({ ...snap, version: REPLICA_VERSION - 1 }, NOW))
check('a snapshot past the TTL is not', !isUsable({ ...snap, savedAt: NOW - REPLICA_TTL_MS - 1 }, NOW))
check('a snapshot from the future is not', !isUsable({ ...snap, savedAt: NOW + 60_000 }, NOW))
check('null, or one without a persona, is not', !isUsable(null, NOW) && !isUsable({ ...snap, persona: undefined }, NOW))
check('the TTL is well inside the log retention of 30 days', REPLICA_TTL_MS <= 7 * 24 * 3_600_000)

console.log(`\n${pass} passed, ${fail} failed`)
process.exit(fail ? 1 : 0)
