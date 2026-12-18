// The browser-side replica: what it holds, how fresh it must be, and the
// checks that keep it honest. The dashboard is a replica of the working set
// (every row it can show), booted from the last snapshot in IndexedDB and
// brought current by replaying the change feed from a cursor.
//
// PURE AND IMPORT-FREE ON PURPOSE (types only): replicaState.test.mjs
// transpiles this file into a data: URL, which cannot resolve a relative
// value import. The IndexedDB side lives in replicaStore.ts; the grouping
// side (foldByCluster, applyChanges) lives in dupes.ts.
import type { Job } from '@/types/job'
import type { Grouped } from './dupes'
import type { ViewKey } from './jobView'
import type { CountRow } from './viewQuery'

/** Bump when the Job shape, the grouping rules or the snapshot layout change:
 *  an older snapshot is then discarded and the working set re-fetched. */
// 2 (2026-12-18): rows carry `terms`; older snapshots lack it.
export const REPLICA_VERSION = 2
/** A snapshot older than this is not trusted on boot. Must stay well under
 *  the change log's retention (30 days, migrations/20261214_...): a cursor
 *  older than the oldest retained event could have missed a change. */
export const REPLICA_TTL_MS = 7 * 24 * 60 * 60_000
/** Rows per snapshot page. PostgREST silently caps a response at 1,000. */
export const SNAPSHOT_PAGE = 999

export type FeedMode = 'feed' | 'found_at'

export type PersonaInfo = { id: string; label: string; username: string }

/** What is persisted between visits. `groups` is the grouped working set,
 *  exactly what the table renders before filters; `cursor` is where the
 *  change feed left off. */
export type ReplicaSnapshot = {
  version: number
  /** Last persisted; the TTL runs from here. */
  savedAt: number
  /** Last built from a full snapshot. A found_at-mode replica is rebuilt
   *  daily from this, because that mode cannot see status changes. */
  syncedAt: number
  persona: PersonaInfo
  mode: FeedMode
  cursor: string
  /** The persona's project has a cluster_id column (and so a resolver). */
  clusterMode: boolean
  groups: Grouped[]
}

export function isUsable(snap: ReplicaSnapshot | null | undefined, now: number): snap is ReplicaSnapshot {
  return !!snap
    && snap.version === REPLICA_VERSION
    && typeof snap.cursor === 'string'
    && Array.isArray(snap.groups)
    && !!snap.persona?.id
    && now - snap.savedAt >= 0
    && now - snap.savedAt < REPLICA_TTL_MS
}

/* ── Snapshot order ──────────────────────────────────────────────────────
   The working set is fetched one view at a time because that is the shape
   the partial index answers (status, tier, found_at desc): a single query
   over the whole set walks the found_at index and discards 20 rows for each
   it keeps. my-list is to-apply plus caveat, so it is never fetched itself. */
export const SNAPSHOT_VIEWS: ViewKey[] = [
  'to-apply', 'caveat', 'applied', 'saved', 'heard-back', 'interview', 'offer', 'rejected', 'dismissed',
]

/** The view on screen first, so it is complete soonest; then the rest in
 *  the order above (the review queue, then tracking, dismissed last). */
export function snapshotOrder(current: ViewKey): ViewKey[] {
  const first: ViewKey[] = current === 'my-list' ? ['to-apply', 'caveat'] : [current]
  return [...first, ...SNAPSHOT_VIEWS.filter((v) => !first.includes(v))]
}

/* ── Rows ───────────────────────────────────────────────────────────────── */

/** A row from a project whose jobs table has the cluster_id column arrives
 *  with the key present (null for a singleton). From a project without it the
 *  key is absent, because the select retried without the column. */
export function hasClusterColumn(rows: Job[]): boolean {
  return rows.some((r) => 'cluster_id' in r)
}

/** Rows the write-time resolver has not seen yet, judged by age: it runs
 *  every ten minutes. These are matched against what the browser holds so a
 *  posting that just arrived from two sources shows as one row now, rather
 *  than after the next resolver run. */
export const RESOLVER_LAG_MS = 30 * 60_000
export function recentUnclustered(rows: Job[], now: number): Job[] {
  return rows.filter((r) => !r.cluster_id && now - Date.parse(r.found_at) < RESOLVER_LAG_MS)
}

/** Every member row of every group, as the server holds them. */
export function memberRows(groups: Grouped[]): Job[] {
  const out: Job[] = []
  for (const g of groups) {
    const { duplicates, ...leader } = g
    out.push(leader as Job)
    if (duplicates) out.push(...duplicates)
  }
  return out
}

/* ── Change feed ────────────────────────────────────────────────────────── */

export type Change = Job | { id: string; removed: true }

export function isRemoval(c: Change): c is { id: string; removed: true } {
  return (c as { removed?: unknown }).removed === true
}

export function splitChanges(changes: Change[]): { upserts: Job[]; removed: string[] } {
  const upserts: Job[] = []
  const removed: string[] = []
  for (const c of changes) (isRemoval(c) ? removed.push(c.id) : upserts.push(c))
  return { upserts, removed }
}

/** Cursors are opaque to the browser; the server reads them. Two shapes:
 *  "x:<xid>:<seq>" from the change feed, "t:<iso timestamp>" when the project
 *  has no feed and the server falls back to found_at. */
export const CURSOR_RE = /^(x:\d{1,20}:\d{1,20}|t:\d{4}-\d{2}-\d{2}T[0-9:.]+(?:Z|[+-]\d{2}:\d{2}))$/

export function cursorMode(cursor: string): FeedMode | null {
  if (!CURSOR_RE.test(cursor)) return null
  return cursor.startsWith('x:') ? 'feed' : 'found_at'
}

/* ── Integrity check ────────────────────────────────────────────────────
   The server's sidebar counts are count(distinct coalesce(cluster_id, id))
   per (status, tier) over the working set. The same number computed over the
   replica's member rows must match exactly; a difference means the replica
   has drifted and is rebuilt. Computed from each member's OWN status and
   tier, not the group's effective ones, so it mirrors the SQL. */
export function localCountRows(groups: Grouped[]): CountRow[] {
  const sets = new Map<string, Set<string>>()
  for (const r of memberRows(groups)) {
    const key = `${r.status ?? 'new'}\u0000${r.tier ?? ''}`
    let s = sets.get(key)
    if (!s) { s = new Set(); sets.set(key, s) }
    s.add(r.cluster_id ?? r.id)
  }
  return [...sets.entries()]
    .map(([key, s]) => {
      const [status, tier] = key.split('\u0000')
      return { status, tier: tier || null, n: s.size }
    })
    .sort((a, b) => a.status.localeCompare(b.status) || (a.tier ?? '').localeCompare(b.tier ?? ''))
}

/** Equal as multisets of (status, tier, n), ignoring zero rows.
 *
 *  `server` comes in one of two shapes. The counts view gives one row per
 *  (status, tier). The nine probes, on a project without the view, count
 *  tracked statuses across tiers (tier null) and only split the review
 *  queue by tier; the local rows are collapsed the same way before comparing.
 *  Summing distinct clusters across tiers is exact there because a project
 *  without the view has no cluster_id column either -- they arrive in the
 *  same migration -- so every "cluster" is one row. */
export function countsMatch(local: CountRow[], server: CountRow[]): boolean {
  const probeShaped = server.some((r) => r.status !== 'new' && (r.tier ?? null) === null)
  const shape = (rows: CountRow[]): CountRow[] => {
    if (!probeShaped) return rows
    const sums = new Map<string, number>()
    for (const r of rows) {
      const key = r.status === 'new' ? `new|${r.tier ?? ''}` : `${r.status}|`
      sums.set(key, (sums.get(key) ?? 0) + Number(r.n))
    }
    return [...sums.entries()].map(([key, n]) => {
      const [status, tier] = key.split('|')
      return { status, tier: tier || null, n }
    })
  }
  const norm = (rows: CountRow[]) => shape(rows)
    .filter((r) => Number(r.n) > 0)
    .map((r) => `${r.status}|${r.tier ?? ''}|${Number(r.n)}`)
    .sort()
    .join(';')
  return norm(local) === norm(server)
}

/* ── Stats ──────────────────────────────────────────────────────────────
   ApplicationStats used to fetch every sent application separately; the
   replica holds them all. Only the columns the block reads. */
export type StatsRow = Pick<Job, 'id' | 'status' | 'url' | 'apply_url'> & Pick<Job, 'suggested_resume'>

export function statsFrom(groups: Grouped[], sent: readonly string[]): StatsRow[] {
  const out: StatsRow[] = []
  for (const r of memberRows(groups)) {
    if (!sent.includes(r.status ?? 'new')) continue
    out.push({ id: r.id, status: r.status, url: r.url, apply_url: r.apply_url, suggested_resume: r.suggested_resume ?? null })
  }
  return out
}
