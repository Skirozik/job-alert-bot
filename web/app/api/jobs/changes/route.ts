import { NextResponse } from 'next/server'
import { requirePersonaApi } from '@/lib/auth'
import { stripForClient } from '@/lib/clientPayload'
import { fetchChanges, fetchCountRows } from '@/lib/jobQueries'
import { CURSOR_RE, isRemoval } from '@/lib/replicaState'
import { logTiming, timer } from '@/lib/timing'

export const dynamic = 'force-dynamic'
export const preferredRegion = 'pdx1'

/* What changed since a cursor. GET /api/jobs/changes?cursor=<c>[&limit=500][&counts=1]

   The browser polls this every 15 seconds with the cursor the last answer
   gave it, and applies the rows: a row in its current state replaces what
   was held, {id, removed: true} drops it. That is the whole sync protocol.
   An idle answer is about 60 bytes.

   On a project with migrations/20261215_dashboard_change_feed.sql this is
   the job_events log read by transaction id (lib/jobQueries.ts fetchChanges),
   and it carries EVERY change: a status set on another device, a row promoted
   from PENDING, an archive, a delete. Without it the server falls back to
   found_at, which only ever sees new rows; the browser then rebuilds its
   replica once a day to catch the rest.

   No cursor: "where is the log now", for a browser about to take a snapshot.
   `reset: true` tells the browser its cursor cannot be served (the project
   gained or lost the feed under it) and to rebuild from a snapshot.
   `counts=1` adds the server's (status, tier, n) rows; the browser compares
   them with its own once an hour and rebuilds if they differ. */
const DEFAULT_LIMIT = 500
const MAX_LIMIT = 2000

export async function GET(request: Request) {
  const persona = await requirePersonaApi()
  if (!persona) return NextResponse.json({ error: 'Unauthorized' }, { status: 401 })

  const sp = new URL(request.url).searchParams
  const cursor = sp.get('cursor')
  if (cursor !== null && !CURSOR_RE.test(cursor)) {
    return NextResponse.json({ error: 'Bad cursor' }, { status: 400 })
  }
  const limitRaw = Number(sp.get('limit'))
  const limit = Number.isFinite(limitRaw) && limitRaw > 0 ? Math.min(Math.floor(limitRaw), MAX_LIMIT) : DEFAULT_LIMIT
  const wantCounts = sp.get('counts') === '1'

  const { supabaseUrl: url, serviceKey: key, id } = persona
  const t = timer()
  try {
    const [feed, counts] = await Promise.all([
      fetchChanges(url, key, cursor, limit, id),
      wantCounts ? fetchCountRows(url, key, id) : Promise.resolve(undefined),
    ])
    t.mark('db')
    if (feed === 'reset') {
      logTiming('changes.timing', { persona: id, reset: true, ...t.entries() })
      return NextResponse.json({ reset: true }, { headers: { 'Cache-Control': 'no-store' } })
    }
    const rows = feed.rows.map((c) => (isRemoval(c) ? c : stripForClient([c])[0]))
    const body: Record<string, unknown> = { cursor: feed.cursor, rows, more: feed.more }
    if (counts !== undefined) body.counts = counts
    if (cursor === null) body.persona = { id, label: persona.label, username: persona.username }
    logTiming('changes.timing', {
      persona: id, mode: feed.cursor.startsWith('x:') ? 'feed' : 'found_at', start: cursor === null,
      rows: rows.length, removed: feed.rows.filter(isRemoval).length, more: feed.more, counts: wantCounts,
      ...t.entries(),
    })
    return NextResponse.json(body, {
      headers: { 'Server-Timing': t.header(), 'Cache-Control': 'no-store' },
    })
  } catch (err) {
    console.error(`[changes] persona=${id}:`, err)
    return NextResponse.json({ error: 'Could not fetch changes' }, { status: 502 })
  }
}
