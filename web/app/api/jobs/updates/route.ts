import { NextResponse } from 'next/server'
import { requirePersonaApi } from '@/lib/auth'
import { COLS_FULL, colsFor, fetchJobs, fetchViewCounts } from '@/lib/jobQueries'
import { timer } from '@/lib/timing'
import type { Job } from '@/types/job'

export const dynamic = 'force-dynamic'
export const preferredRegion = 'pdx1'

/* The cheap poll. Every 15 seconds the dashboard asks for rows FIRST SEEN
   since its cursor (found_at, stamped at insert), from EVERY source, and
   merges them client-side. It began as a LinkedIn-only fast path (1414b5e);
   the id filter that kept ATS and GitHub-tracker rows out was the feature's
   original remit, not a constraint — the merge never cared where a row came
   from. An empty delta response is under 100 bytes.

   found_at CANNOT SEE A PROMOTION. A row parked as PENDING and promoted to
   APPLY by a later run keeps its original found_at (update_job_classification
   deliberately never touches it), so it is invisible to this query forever —
   found 2026-09-13 in review. Nor can it see a status changed on another
   device, or a row archived. Those travel through `counts`: when the client
   asks (counts=1, once a minute), the response carries the server's count of
   every view, and a count the client cannot explain from what it has seen
   triggers one re-read of the current view's first page. */
const MAX_LOOKBACK_MS = 30 * 60_000
const LIMIT = 100

export async function GET(request: Request) {
  const persona = await requirePersonaApi()
  if (!persona) return NextResponse.json({ error: 'Unauthorized' }, { status: 401 })

  const sp = new URL(request.url).searchParams
  const raw = sp.get('after')
  const parsed = raw ? new Date(raw).getTime() : NaN
  if (!Number.isFinite(parsed)) {
    return NextResponse.json({ error: 'Invalid after timestamp' }, { status: 400 })
  }
  const wantCounts = sp.get('counts') === '1'

  // A backgrounded tab can be days old. The focus listener reconciles that
  // case with a page re-read; cap this endpoint to the delta it is designed
  // for so waking a phone never downloads a second full dashboard.
  const after = new Date(Math.max(parsed, Date.now() - MAX_LOOKBACK_MS)).toISOString()
  // Capture before the query. A row committed while the query is running has a
  // later found_at and is guaranteed to be eligible on the next poll.
  const checkedAt = new Date().toISOString()
  const t = timer()

  const query = new URLSearchParams({
    select: colsFor(persona.id, COLS_FULL),
    status: 'eq.new',
    tier: 'in.(APPLY,APPLY_CAVEAT)',
    found_at: `gt.${after}`,
    order: 'found_at.asc',
    limit: String(LIMIT),
  })
  let jobs: Job[]
  try {
    jobs = await fetchJobs(persona.supabaseUrl, persona.serviceKey, query.toString(), persona.id, true)
  } catch {
    return NextResponse.json({ error: 'Could not fetch updates' }, { status: 502 })
  }
  t.mark('db')

  // A full page means there may be more. The client answers that with a
  // re-read of its view rather than paging here: it is rare (a burst of 100+
  // new rows inside one lookback window).
  const truncated = jobs.length >= LIMIT

  let counts: Record<string, number> | null = null
  if (wantCounts) {
    counts = await fetchViewCounts(persona.supabaseUrl, persona.serviceKey, persona.id)
    t.mark('counts')
  }

  return NextResponse.json(
    { checkedAt, jobs, truncated, counts },
    { headers: { 'Server-Timing': t.header(), 'Cache-Control': 'no-store' } },
  )
}
