import { NextResponse } from 'next/server'
import { requirePersonaApi } from '@/lib/auth'
import { stripForClient } from '@/lib/clientPayload'
import { COLS_FULL, colsFor, fetchChanges, fetchCountRows, fetchViewPage } from '@/lib/jobQueries'
import { SNAPSHOT_PAGE } from '@/lib/replicaState'
import { isViewKey, MAX_PAGE, type Cursor } from '@/lib/viewQuery'
import { logTiming, timer } from '@/lib/timing'

export const dynamic = 'force-dynamic'
export const preferredRegion = 'pdx1'

/* One page of one view, as RAW rows, for building the browser's replica.
   GET /api/jobs/snapshot?view=to-apply[&before=<found_at>&beforeId=<id>][&limit=999][&start=1]

   The browser walks every view this way on a first visit (or after its
   snapshot expired), then never again: from then on it asks /api/jobs/changes
   what changed. `start=1` goes on the very first request and adds what a
   snapshot needs to be resumable -- the change feed's position BEFORE any row
   was read (so a change that lands mid-snapshot is replayed, not lost), who
   the session belongs to, and whether this project stores cluster ids.
   `counts=1` adds the server's counts for the sidebar while rows are still
   arriving; the browser asks for it on its SECOND request, so the first paint
   waits on exactly one query.

   Rows are not grouped here. The browser groups them: by cluster_id in O(n)
   when the project has a resolver, by the full matcher otherwise. */
const JOB_ID = /^[A-Za-z0-9:_-]{1,128}$/
const TIMESTAMP = /^\d{4}-\d{2}-\d{2}T[0-9:.]+(?:Z|[+-]\d{2}:\d{2})$/

export async function GET(request: Request) {
  const persona = await requirePersonaApi()
  if (!persona) return NextResponse.json({ error: 'Unauthorized' }, { status: 401 })

  const sp = new URL(request.url).searchParams
  const view = sp.get('view')
  if (!isViewKey(view)) return NextResponse.json({ error: 'Unknown view' }, { status: 400 })

  const limitRaw = Number(sp.get('limit'))
  const limit = Number.isFinite(limitRaw) && limitRaw > 0 ? Math.min(Math.floor(limitRaw), MAX_PAGE) : SNAPSHOT_PAGE
  const start = sp.get('start') === '1'
  const wantCounts = sp.get('counts') === '1'

  const before = sp.get('before')
  const beforeId = sp.get('beforeId')
  let cursor: Cursor | null = null
  if (before || beforeId) {
    if (!before || !beforeId || !TIMESTAMP.test(before) || !JOB_ID.test(beforeId)) {
      return NextResponse.json({ error: 'Bad cursor' }, { status: 400 })
    }
    cursor = { found_at: before, id: beforeId }
  }

  const { supabaseUrl: url, serviceKey: key, id } = persona
  const t = timer()
  try {
    const [page, feed, counts] = await Promise.all([
      fetchViewPage(url, key, view, limit, cursor, id),
      start ? fetchChanges(url, key, null, 1, id) : null,
      wantCounts ? fetchCountRows(url, key, id) : undefined,
    ])
    t.mark('db')
    const rows = stripForClient(page.rows)
    const body: Record<string, unknown> = { view, rows, next: page.next }
    if (counts !== undefined) body.counts = counts
    if (feed) {
      body.cursor = feed === 'reset' ? null : feed.cursor
      body.persona = { id, label: persona.label, username: persona.username }
      // Learned by the page fetch above (a 42703 retry drops the column), so
      // it is right even on a cold function.
      body.clusterColumn = colsFor(id, COLS_FULL).split(',').includes('cluster_id')
    }
    logTiming('snapshot.timing', {
      persona: id, view, limit, start, counts: wantCounts, paged: cursor !== null, rows: rows.length, ...t.entries(),
    })
    return NextResponse.json(body, {
      headers: { 'Server-Timing': t.header(), 'Cache-Control': 'no-store' },
    })
  } catch (err) {
    console.error(`[snapshot] persona=${id} view=${view}:`, err)
    return NextResponse.json({ error: 'Could not load jobs' }, { status: 502 })
  }
}
