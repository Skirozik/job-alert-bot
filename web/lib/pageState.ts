// What the browser holds of each view, and how pages combine.
//
// Every view the user has opened keeps the rows fetched for it so far, in
// server order (found_at desc, id desc), plus the cursor of the next page.
// These operations are pure so pageState.test.mjs can run them directly;
// JobList.tsx owns the refs and the fetches.
//
// IMPORT-FREE ON PURPOSE, like viewQuery.ts: the tests transpile this file
// into a data: URL, which cannot resolve a relative value import.
import type { Grouped } from './dupes'
import type { ViewKey } from './jobView'
import type { Cursor } from './viewQuery'

export type ViewPages = {
  rows: Grouped[]
  /** Where the next page starts, or null when every row of the view is held. */
  next: Cursor | null
  /** When the newest page was fetched; stale views are re-read on revisit. */
  loadedAt: number
}

export type Pages = Partial<Record<ViewKey, ViewPages>>

export const cursorOf = (row: { found_at: string; id: string }): Cursor =>
  ({ found_at: row.found_at, id: row.id })

/** Strictly before in page order: newer found_at, or the same found_at and
 *  a greater id. String comparison is exact because PostgREST returns ISO
 *  timestamps of equal width in UTC. */
export function isBefore(a: Cursor, b: Cursor): boolean {
  return a.found_at > b.found_at || (a.found_at === b.found_at && a.id > b.id)
}

/** Add an older page. A row already held (by id) is dropped from the new page
 *  rather than duplicated: the boundary row can arrive twice when the cursor
 *  row's status changed between requests. */
export function appendPage(cur: ViewPages | undefined, rows: Grouped[], next: Cursor | null, now: number): ViewPages {
  if (!cur) return { rows, next, loadedAt: now }
  const held = new Set(cur.rows.map((r) => r.id))
  return {
    rows: [...cur.rows, ...rows.filter((r) => !held.has(r.id))],
    next,
    loadedAt: now,
  }
}

/** Replace the newest slice of a view with a fresh first page.
 *
 *  Everything the new page covers, from the top of the order down to its last
 *  row, is replaced; rows older than that boundary are kept as they were. If
 *  the new page has no next cursor the view fits in one page, so it is
 *  replaced wholesale. This is what a refresh does now: one small request
 *  instead of re-downloading every view. */
export function replaceHead(cur: ViewPages | undefined, rows: Grouped[], next: Cursor | null, now: number): ViewPages {
  if (!cur || next === null) return { rows, next, loadedAt: now }
  const boundary = next
  const fresh = new Set(rows.map((r) => r.id))
  const older = cur.rows.filter((r) => !fresh.has(r.id) && isBefore(boundary, cursorOf(r)))
  return {
    rows: [...rows, ...older],
    // The old cursor still points at the oldest page fetched; keep it unless
    // nothing older is held, in which case the new page's cursor is the edge.
    next: older.length ? cur.next : next,
    loadedAt: now,
  }
}

/** Every held row across views, deduplicated by id. The same posting sits in
 *  two views when both are loaded (to-apply and my-list); the first copy wins
 *  and the rest are dropped, which is harmless because both copies came from
 *  the same table. */
export function flattenViews(pages: Pages): Grouped[] {
  const seen = new Set<string>()
  const out: Grouped[] = []
  for (const key of Object.keys(pages) as ViewKey[]) {
    const view = pages[key]
    if (!view) continue
    for (const row of view.rows) {
      if (seen.has(row.id)) continue
      seen.add(row.id)
      out.push(row)
    }
  }
  return out
}
