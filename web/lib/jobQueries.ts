// Server-side job queries shared by the page render and the /api/jobs routes.
// NODE RUNTIME ONLY: these carry a persona's service key.
import type { Job } from '@/types/job'
import { APPLIED_OR_LATER } from '@/types/job'
import type { ViewKey } from './jobView'
import {
  buildPageQuery, splitPage, countsFromRows, COUNT_PROBES, countProbeFilter, MAX_PAGE,
  type Cursor,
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
export const COLS_FULL = `${COLS_BASE},suggested_resume,cluster_id`
/** Columns a persona's schema may lack. A 42703 naming one of these is
 *  answered by retrying without it; anything else is a real error. */
export const OPTIONAL_COLS: readonly string[] = ['suggested_resume', 'cluster_id']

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
   Sidebar numbers. One request to the jobs_dashboard_counts view when the
   project has it (migrations/20261207_dashboard_counts.sql); otherwise one
   count request per bucket, in parallel. The choice is remembered per persona
   for the life of the process. PostgREST's own aggregates would be one request
   with no view, but they are disabled on these projects (PGRST123). */
const countMode = new Map<string, 'view' | 'probes'>()

export async function fetchViewCounts(url: string, key: string, personaId: string): Promise<Record<ViewKey, number> | null> {
  if ((countMode.get(personaId) ?? 'view') === 'view') {
    try {
      const res = await fetch(`${url}/rest/v1/jobs_dashboard_counts?select=status,tier,n`, {
        headers: headersFor(key), cache: 'no-store',
      })
      if (res.ok) return countsFromRows(await res.json())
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
  return countsFromRows(rows.map((r) => ({ ...r, n: r.n as number })))
}

/* ── Stats ───────────────────────────────────────────────────────────────
   The few columns ApplicationStats reads, for every application ever sent.
   Fetched once, the first time a tracking view is shown, instead of being
   derived from a list that no longer holds every row. */
export type StatsRow = Pick<Job, 'id' | 'status' | 'url' | 'apply_url'> & Pick<Job, 'suggested_resume'>

export async function fetchStatsRows(url: string, key: string, personaId: string): Promise<StatsRow[]> {
  const cols = colsFor(personaId, 'id,status,url,apply_url,suggested_resume')
  const all: StatsRow[] = []
  // PostgREST caps a response at 1,000 rows without erroring. Walk pages
  // until a short one; 900 sent applications is one page today.
  for (let offset = 0; offset < 20_000; offset += MAX_PAGE) {
    const sp = new URLSearchParams({
      select: cols, status: `in.(${APPLIED_OR_LATER.join(',')})`,
      order: 'found_at.desc,id.desc', limit: String(MAX_PAGE), offset: String(offset),
    })
    const page = await fetchJobs(url, key, sp.toString(), personaId) as unknown as StatsRow[]
    all.push(...page)
    if (page.length < MAX_PAGE) break
  }
  return all
}
