import { NextResponse } from 'next/server'
import { requirePersonaApi } from '@/lib/auth'
import { groupNearDuplicates } from '@/lib/dupes'
import { fetchViewPage } from '@/lib/jobQueries'
import { isViewKey, MAX_PAGE, SCROLL_PAGE, type Cursor } from '@/lib/viewQuery'
import { logTiming, timer } from '@/lib/timing'

export const dynamic = 'force-dynamic'
export const preferredRegion = 'pdx1'

/* One page of one view, newest first.
   GET /api/jobs/page?view=to-apply[&before=<found_at>&beforeId=<id>][&limit=400]

   `before`/`beforeId` is the cursor the previous page returned as `next`, and
   both must be passed together. Rows come back grouped by near-duplicate,
   which is cheap at this size: grouping is pairwise inside company buckets,
   and a page never holds more than a few rows of any one company. */
const JOB_ID = /^[A-Za-z0-9:_-]{1,128}$/
const TIMESTAMP = /^\d{4}-\d{2}-\d{2}T[0-9:.]+(?:Z|[+-]\d{2}:\d{2})$/

export async function GET(request: Request) {
  const persona = await requirePersonaApi()
  if (!persona) return NextResponse.json({ error: 'Unauthorized' }, { status: 401 })

  const sp = new URL(request.url).searchParams
  const view = sp.get('view')
  if (!isViewKey(view)) return NextResponse.json({ error: 'Unknown view' }, { status: 400 })

  const limitRaw = Number(sp.get('limit'))
  const limit = Number.isFinite(limitRaw) && limitRaw > 0 ? Math.min(Math.floor(limitRaw), MAX_PAGE) : SCROLL_PAGE

  const before = sp.get('before')
  const beforeId = sp.get('beforeId')
  let cursor: Cursor | null = null
  if (before || beforeId) {
    if (!before || !beforeId || !TIMESTAMP.test(before) || !JOB_ID.test(beforeId)) {
      return NextResponse.json({ error: 'Bad cursor' }, { status: 400 })
    }
    cursor = { found_at: before, id: beforeId }
  }

  const t = timer()
  try {
    const page = await fetchViewPage(persona.supabaseUrl, persona.serviceKey, view, limit, cursor, persona.id)
    t.mark('db')
    const rows = groupNearDuplicates(page.rows)
    t.mark('group')
    logTiming('viewpage.timing', {
      persona: persona.id, view, limit, paged: cursor !== null,
      rows: page.rows.length, groups: rows.length, ...t.entries(),
    })
    return NextResponse.json(
      { view, rows, next: page.next },
      { headers: { 'Server-Timing': t.header(), 'Cache-Control': 'no-store' } },
    )
  } catch (err) {
    console.error(`[page] persona=${persona.id} view=${view}:`, err)
    return NextResponse.json({ error: 'Could not load jobs' }, { status: 502 })
  }
}
