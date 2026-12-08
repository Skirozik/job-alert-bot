// The dashboard's views as the DATABASE sees them.
//
// jobView.ts answers "does this row belong in this view" for rows the browser
// already holds. This file answers the same question for rows it does not
// hold yet, as PostgREST filters, so a view can be fetched one page at a time
// instead of the whole working set being downloaded and filtered client-side.
// The two must agree; viewQuery.test.mjs checks every view against
// matchesView on a fixture.
//
// PURE AND IMPORT-FREE ON PURPOSE. The tests transpile this file into a
// data: URL, and a data: URL cannot resolve a relative value import.
import type { Job, Status, Tier } from '@/types/job'
import type { ViewKey } from './jobView'

export const VIEWS: ViewKey[] = ['to-apply', 'caveat', 'my-list', 'applied', 'saved', 'dismissed',
                                 'heard-back', 'interview', 'offer', 'rejected']

export function isViewKey(v: unknown): v is ViewKey {
  return typeof v === 'string' && (VIEWS as string[]).includes(v)
}

/** Rows inlined into the HTML on the first render. A screen shows 15-30 rows;
 *  100 keeps the document small (about 70 KB of JSON before React serialises
 *  it) while covering the first few screens of scrolling. */
export const FIRST_PAGE = 100
/** Rows per on-demand page when scrolling or filling a view for a filter. */
export const SCROLL_PAGE = 400
/** PostgREST silently caps a response at 1,000 rows. Pages ask for limit+1
 *  to learn whether a next page exists, so the limit itself stays below. */
export const MAX_PAGE = 999

const STATUS_VIEW: Partial<Record<Status, ViewKey>> = {
  applied: 'applied', saved: 'saved', dismissed: 'dismissed',
  heard_back: 'heard-back', interview: 'interview', offer: 'offer', rejected: 'rejected',
}

/** Every filter is a POSITIVE equality or list. A `not.in` on status cannot
 *  be answered from an index range: measured 2026-12-07, the old
 *  `status=not.in.(new,dismissed,archived)` walked all 188k index entries
 *  (5.3 s) where `status=in.(...)` over the same rows took 0.49 s, and the
 *  partial index in migrations/20261207_dashboard_hot_set.sql only applies
 *  when the planner can prove the filter implies its predicate. */
export function viewFilter(view: ViewKey): [string, string][] {
  switch (view) {
    case 'to-apply':   return [['status', 'eq.new'], ['tier', 'eq.APPLY']]
    case 'caveat':     return [['status', 'eq.new'], ['tier', 'eq.APPLY_CAVEAT']]
    case 'my-list':    return [['status', 'eq.new'], ['tier', 'in.(APPLY,APPLY_CAVEAT)']]
    case 'applied':    return [['status', 'eq.applied']]
    case 'saved':      return [['status', 'eq.saved']]
    case 'dismissed':  return [['status', 'eq.dismissed']]
    case 'heard-back': return [['status', 'eq.heard_back']]
    case 'interview':  return [['status', 'eq.interview']]
    case 'offer':      return [['status', 'eq.offer']]
    case 'rejected':   return [['status', 'eq.rejected']]
  }
}

/** The views a row with this status and tier appears in. The client-side twin
 *  of viewFilter, used to keep sidebar counts right between server answers. */
export function viewsOf(status: Status | null | undefined, tier: Tier | string | null | undefined): ViewKey[] {
  const s = status ?? 'new'
  if (s === 'new') {
    if (tier === 'APPLY') return ['to-apply', 'my-list']
    if (tier === 'APPLY_CAVEAT') return ['caveat', 'my-list']
    return []
  }
  const v = STATUS_VIEW[s]
  return v ? [v] : []
}

/* ── Keyset pagination ──────────────────────────────────────────────────── */

/** Where a page ends: the last row's sort key. Both fields are the RAW strings
 *  PostgREST returned. found_at carries microseconds
 *  ("2026-12-05T20:12:32.863165+00:00"); a round trip through a JS Date keeps
 *  milliseconds only, and a cursor truncated that way skips or repeats every
 *  row that shares the millisecond. */
export type Cursor = { found_at: string; id: string }

export const PAGE_ORDER = 'found_at.desc,id.desc'

const quote = (v: string) => `"${v.replace(/\\/g, '\\\\').replace(/"/g, '\\"')}"`

/** Rows strictly after the cursor in PAGE_ORDER. Offset paging was the old
 *  way and is wrong here: a batch upsert stamps many rows with one found_at,
 *  and a status click moves rows out from under an offset between pages. */
export function cursorFilter(c: Cursor): [string, string] {
  const fa = quote(c.found_at), id = quote(c.id)
  return ['or', `(found_at.lt.${fa},and(found_at.eq.${fa},id.lt.${id}))`]
}

/** The full query string for one page of a view. Asks for limit+1 rows: the
 *  extra one, if present, is the proof that a next page exists. */
export function buildPageQuery(view: ViewKey, cols: string, limit: number, before?: Cursor | null): string {
  const sp = new URLSearchParams()
  sp.set('select', cols)
  for (const [k, v] of viewFilter(view)) sp.set(k, v)
  if (before) {
    const [k, v] = cursorFilter(before)
    sp.set(k, v)
  }
  sp.set('order', PAGE_ORDER)
  sp.set('limit', String(Math.min(limit, MAX_PAGE) + 1))
  return sp.toString()
}

/** Split a limit+1 answer into the page and the cursor for the one after it. */
export function splitPage<T extends Cursor>(rows: T[], limit: number): { rows: T[]; next: Cursor | null } {
  const lim = Math.min(limit, MAX_PAGE)
  if (rows.length <= lim) return { rows, next: null }
  const page = rows.slice(0, lim)
  const last = page[page.length - 1]
  return { rows: page, next: { found_at: last.found_at, id: last.id } }
}

/* ── Counts ─────────────────────────────────────────────────────────────── */

export type CountRow = { status: string; tier: string | null; n: number }

/** The buckets the sidebar needs, each one an indexable equality. One request
 *  each when the jobs_dashboard_counts view is missing on a persona's
 *  project; the view returns the same rows in one request. */
export const COUNT_PROBES: { status: Status; tier: Tier | null }[] = [
  { status: 'new', tier: 'APPLY' },
  { status: 'new', tier: 'APPLY_CAVEAT' },
  { status: 'applied', tier: null },
  { status: 'saved', tier: null },
  { status: 'dismissed', tier: null },
  { status: 'heard_back', tier: null },
  { status: 'interview', tier: null },
  { status: 'offer', tier: null },
  { status: 'rejected', tier: null },
]

export function countProbeFilter(p: { status: Status; tier: Tier | null }): string {
  return p.tier ? `status=eq.${p.status}&tier=eq.${p.tier}` : `status=eq.${p.status}`
}

/** Per-view counts from (status, tier, n) rows. my-list is the two review
 *  tiers together, which is exactly what matchesView says. */
export function countsFromRows(rows: CountRow[]): Record<ViewKey, number> {
  const c = Object.fromEntries(VIEWS.map((v) => [v, 0])) as Record<ViewKey, number>
  for (const r of rows) {
    for (const v of viewsOf(r.status as Status, r.tier)) c[v] += Number(r.n) || 0
  }
  return c
}

/** Move `n` rows from the views their current status/tier puts them in to the
 *  views `to` puts them in. Keeps the sidebar honest between polls after a
 *  status click, without waiting for the server to count again. */
export function adjustCounts(
  counts: Record<ViewKey, number>,
  job: Pick<Job, 'status' | 'tier'>,
  to: Status,
  n = 1,
): Record<ViewKey, number> {
  const next = { ...counts }
  for (const v of viewsOf(job.status, job.tier)) next[v] = Math.max(0, next[v] - n)
  for (const v of viewsOf(to, job.tier)) next[v] += n
  return next
}
