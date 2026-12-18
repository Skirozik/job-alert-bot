// Server-side job queries shared by the page render and the /api/jobs routes.
// NODE RUNTIME ONLY: these carry a persona's service key.
import type { Job } from '@/types/job'
import type { ViewKey } from './jobView'
import { cursorMode, type Change, type FeedMode } from './replicaState'
import {
  buildPageQuery, splitPage, COUNT_PROBES, countProbeFilter, MAX_PAGE,
  type CountRow, type Cursor,
} from './viewQuery'

if (typeof window !== 'undefined') {
  throw new Error('lib/jobQueries.ts was pulled into a client bundle — it uses service keys')
}

/**
 * The columns the dashboard actually renders — everything EXCEPT description.
 *
 * description is up to 12,000 chars and is 90% of the compressed bytes leaving
 * Supabase: 4.38 MB of a 4.86 MB refresh. Nothing displays it. Duplicate
 * grouping uses canonical application targets plus compact company/title/
 * location guards, so descriptions stay out of both the query and payload.
 *
 * norm_key, search_term and posted_at are omitted too — nothing reads them.
 *
 * NOT a single fixed list, because the personas' schemas differ: only the
 * original has suggested_resume (scraper_user_a/schema.sql and
 * scraper_user_c/schema.sql omit it). PostgREST answers a request for a
 * missing column with a hard 400, not a silent omission — verified — so one
 * wrong column name would render an entire persona's dashboard empty. Hence
 * OPTIONAL_COLS and the retry in fetchJobs rather than a list that has to be
 * kept in sync by hand.
 */
export const COLS_BASE = 'id,title,company,location,url,tier,reason,status,found_at,apply_url,is_easy_apply,salary,logo_url'
export const COLS_FULL = `${COLS_BASE},suggested_resume,cluster_id,terms`
/** Columns a persona's schema may lack. A 42703 naming one of these is
 *  answered by retrying without it; anything else is a real error.
 *  terms (migrations/20261218_jobs_terms.sql) is on the original project only:
 *  the internship terms a tracker lists ("Spring 2027, Summer 2027"). */
export const OPTIONAL_COLS: readonly string[] = ['suggested_resume', 'cluster_id', 'terms']

/** Swap `select=*` for the explicit list, leaving every other param alone. */
export function slimSelect(query: string, cols: string): string {
  return query.replace(/(^|&)select=\*/, `$1select=${cols}`)
}

const headersFor = (key: string) => ({ apikey: key, Authorization: `Bearer ${key}` })

/* ── Missing optional columns ────────────────────────────────────────────
   Learned once per persona from PostgREST's 42703 ("column jobs.suggested_resume
   does not exist") and remembered for the life of the process, so the retry
   costs one extra round trip per cold function, not one per request. */
const missingCols = new Map<string, Set<string>>()

export function colsFor(personaId: string, cols: string): string {
  const missing = missingCols.get(personaId)
  if (!missing?.size) return cols
  return cols.split(',').filter((c) => !missing.has(c)).join(',')
}

/** The column a PostgREST 400 complains about, if it is one we can drop. */
export function missingColumn(body: string): string | null {
  const m = /column (?:jobs\.)?([a-z_]+) does not exist/i.exec(body)
  const col = m?.[1] ?? null
  return col && OPTIONAL_COLS.includes(col) ? col : null
}

/** The same query without one column in its select list. */
export function dropColumn(query: string, col: string): string {
  const sp = new URLSearchParams(query)
  const sel = sp.get('select')
  if (!sel) return query
  sp.set('select', sel.split(',').filter((c) => c !== col).join(','))
  return sp.toString()
}

/**
 * One request against the jobs table.
 *
 * `strict` callers get an exception on a failed response. The old behaviour
 * of returning [] made a wrong service key or URL render as "Nothing clean to
 * apply to right now", which is indistinguishable from an empty queue.
 */
export async function fetchJobs(
  url: string, key: string, query: string, personaId: string, strict = false,
): Promise<Job[]> {
  const res = await fetch(`${url}/rest/v1/jobs?${query}`, { headers: headersFor(key), cache: 'no-store' })
  if (res.ok) return res.json()

  const detail = await res.text().catch(() => '')
  if (res.status === 400) {
    const col = missingColumn(detail)
    const selected = new URLSearchParams(query).get('select')?.split(',') ?? []
    if (col && selected.includes(col)) {
      const missing = missingCols.get(personaId) ?? new Set<string>()
      missing.add(col)
      missingCols.set(personaId, missing)
      console.warn(`[jobs] persona "${personaId}" has no ${col} column; retrying without it`)
      return fetchJobs(url, key, dropColumn(query, col), personaId, strict)
    }
  }
  console.error(`[jobs] fetch failed for persona "${personaId}": HTTP ${res.status} ${res.statusText} — ${detail.slice(0, 300)}`)
  if (strict) throw new Error(`jobs fetch failed: HTTP ${res.status}`)
  return []
}

/**
 * Exact row count for a filter, without downloading the rows. Returns null
 * when the server declines to count, which is a valid response and must not
 * be mistaken for zero.
 */
export async function fetchCount(url: string, key: string, filter: string, personaId: string): Promise<number | null> {
  try {
    const res = await fetch(`${url}/rest/v1/jobs?select=id&limit=1&${filter}`, {
      headers: { ...headersFor(key), Prefer: 'count=exact', Range: '0-0', 'Range-Unit': 'items' },
      cache: 'no-store',
    })
    if (!res.ok && res.status !== 206) return null
    // "0-0/48863" — the total is after the slash. "*" means the server declined
    // to count, which is a valid response and must not render as a number.
    const total = (res.headers.get('content-range') || '').split('/')[1]
    return total && total !== '*' ? Number(total) : null
  } catch (err) {
    console.error(`[jobs] count failed for persona "${personaId}":`, err)
    return null
  }
}

/* ── Pages ───────────────────────────────────────────────────────────────
   One view, one page, newest first, by keyset. This is the ONLY way rows reach
   the dashboard now. Before, every open fetched every row the user could ever
   see (count request, then N parallel 1,000-row pages, twice over) and the
   browser filtered; now the database filters, sorts and pages, and the browser
   holds what it has shown. */
export async function fetchViewPage(
  url: string, key: string, view: ViewKey, limit: number, before: Cursor | null, personaId: string,
): Promise<{ rows: Job[]; next: Cursor | null }> {
  const lim = Math.max(1, Math.min(limit, MAX_PAGE))
  const rows = await fetchJobs(url, key, buildPageQuery(view, colsFor(personaId, COLS_FULL), lim, before), personaId, true)
  return splitPage(rows, lim)
}

/* ── Counts ──────────────────────────────────────────────────────────────
   (status, tier, n) rows. One request to the jobs_dashboard_counts view when
   the project has it (migrations/20261214_job_events_and_clusters.sql: one
   row per status and tier, counting distinct clusters); otherwise one count
   request per bucket, in parallel, counting rows. The choice is remembered
   per persona for the life of the process. PostgREST's own aggregates would
   be one request with no view, but they are disabled on these projects
   (PGRST123).

   Two readers: the sidebar sums them per view while a snapshot is still
   streaming, and the browser's replica compares them with its own rows once
   an hour to catch drift (lib/replicaState.ts localCountRows). */
const countMode = new Map<string, 'view' | 'probes'>()

export async function fetchCountRows(url: string, key: string, personaId: string): Promise<CountRow[] | null> {
  if ((countMode.get(personaId) ?? 'view') === 'view') {
    try {
      const res = await fetch(`${url}/rest/v1/jobs_dashboard_counts?select=status,tier,n`, {
        headers: headersFor(key), cache: 'no-store',
      })
      if (res.ok) {
        const rows = await res.json() as CountRow[]
        return rows.map((r) => ({ status: r.status, tier: r.tier ?? null, n: Number(r.n) || 0 }))
      }
      if (res.status === 404) {
        // PGRST205: the view is not on this project. Fall back for good.
        countMode.set(personaId, 'probes')
      } else {
        console.error(`[counts] view failed for persona "${personaId}": HTTP ${res.status}`)
        return null
      }
    } catch (err) {
      console.error(`[counts] view failed for persona "${personaId}":`, err)
      return null
    }
  }
  const rows = await Promise.all(COUNT_PROBES.map(async (p) => ({
    status: p.status, tier: p.tier, n: await fetchCount(url, key, countProbeFilter(p), personaId),
  })))
  if (rows.some((r) => r.n === null)) return null
  return rows.map((r) => ({ ...r, n: r.n as number }))
}

/* ── Change feed ─────────────────────────────────────────────────────────
   "What changed since this cursor", as current row state. Two sources, one
   answer shape, chosen per persona for the life of the process:

   feed      the job_events log, read by transaction id through the
             dashboard_changes function (migrations/20261215_dashboard_change_feed.sql).
             Sees every change. Cursor "x:<xid>:<seq>".
   found_at  for a project without that function (PGRST202): rows whose
             found_at is past the cursor, i.e. new rows only -- the poll the
             dashboard had before Phase 3. Cursor "t:<iso>". The browser
             compensates with a daily rebuild.

   `reset` means the cursor belongs to the other mode (the project gained or
   lost the function under a running tab) and the browser must re-snapshot. */
export type FeedPage = { cursor: string; rows: Change[]; more: boolean }

const feedMode = new Map<string, FeedMode>()
/** Re-read this much before a found_at cursor. found_at is stamped by the
 *  writer, and a row committed just after a poll can carry a found_at just
 *  before it; the merge is idempotent, so an overlap costs nothing. */
const FOUND_AT_OVERLAP_MS = 60_000

export async function fetchChanges(
  url: string, key: string, cursor: string | null, limit: number, personaId: string,
): Promise<FeedPage | 'reset'> {
  const mode = feedMode.get(personaId) ?? 'feed'
  if (cursor && cursorMode(cursor) !== mode) return 'reset'

  if (mode === 'feed') {
    const [, xid, seq] = cursor ? cursor.split(':') : [null, null, null]
    const res = await fetch(`${url}/rest/v1/rpc/dashboard_changes`, {
      method: 'POST',
      headers: { ...headersFor(key), 'Content-Type': 'application/json' },
      body: JSON.stringify({ p_xid: xid, p_seq: seq ? Number(seq) : 0, p_limit: Math.max(1, Math.min(limit, 2000)) }),
      cache: 'no-store',
    })
    if (res.ok) {
      const body = await res.json() as { cursor: string; rows: Change[] | null; more: boolean }
      return { cursor: `x:${body.cursor}`, rows: body.rows ?? [], more: !!body.more }
    }
    if (res.status === 404) {
      console.warn(`[changes] persona "${personaId}" has no dashboard_changes function; polling by found_at`)
      feedMode.set(personaId, 'found_at')
      return fetchChanges(url, key, cursor, limit, personaId)
    }
    const detail = await res.text().catch(() => '')
    console.error(`[changes] feed failed for persona "${personaId}": HTTP ${res.status} — ${detail.slice(0, 300)}`)
    throw new Error(`changes feed failed: HTTP ${res.status}`)
  }

  // found_at fallback. checkedAt is captured BEFORE the query so a row that
  // commits while it runs is eligible next time.
  const checkedAt = new Date().toISOString()
  if (!cursor) return { cursor: `t:${checkedAt}`, rows: [], more: false }
  const sinceMs = Date.parse(cursor.slice(2))
  if (!Number.isFinite(sinceMs)) return 'reset'
  const lim = Math.max(1, Math.min(limit, MAX_PAGE))
  const sp = new URLSearchParams({
    select: colsFor(personaId, COLS_FULL),
    status: 'eq.new',
    tier: 'in.(APPLY,APPLY_CAVEAT)',
    found_at: `gte.${new Date(sinceMs - FOUND_AT_OVERLAP_MS).toISOString()}`,
    order: 'found_at.asc,id.asc',
    limit: String(lim + 1),
  })
  const rows = await fetchJobs(url, key, sp.toString(), personaId, true)
  const more = rows.length > lim
  const page = more ? rows.slice(0, lim) : rows
  return { cursor: more ? `t:${page[page.length - 1].found_at}` : `t:${checkedAt}`, rows: page, more }
}
