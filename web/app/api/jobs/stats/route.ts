import { NextResponse } from 'next/server'
import { requirePersonaApi } from '@/lib/auth'
import { fetchStatsRows } from '@/lib/jobQueries'
import { logTiming, timer } from '@/lib/timing'

export const dynamic = 'force-dynamic'
export const preferredRegion = 'pdx1'

/* The rows ApplicationStats needs: every application ever sent, five columns
   each. Fetched the first time a tracking view is opened, not on every load:
   the stats block used to derive from a list that held every row, and the
   list no longer does. */
export async function GET() {
  const persona = await requirePersonaApi()
  if (!persona) return NextResponse.json({ error: 'Unauthorized' }, { status: 401 })

  const t = timer()
  const rows = await fetchStatsRows(persona.supabaseUrl, persona.serviceKey, persona.id)
  t.mark('db')
  logTiming('stats.timing', { persona: persona.id, rows: rows.length, ...t.entries() })
  return NextResponse.json({ rows }, { headers: { 'Server-Timing': t.header(), 'Cache-Control': 'no-store' } })
}
