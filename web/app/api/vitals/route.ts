import { NextResponse } from 'next/server'
import { requirePersonaApi } from '@/lib/auth'
import { logTiming } from '@/lib/timing'

export const dynamic = 'force-dynamic'
export const preferredRegion = 'pdx1'

/* Receives the browser's load measurements (components/Vitals.tsx) and writes
   them as one log line. Nothing is stored: Vercel's runtime logs are the
   record, searched by evt=vitals. The body is capped because a beacon is an
   unauthenticated-looking POST from the page's own JavaScript and the only
   thing it should ever carry is a handful of numbers. */
export async function POST(request: Request) {
  const persona = await requirePersonaApi()
  if (!persona) return new NextResponse(null, { status: 401 })

  const text = await request.text()
  if (text.length > 2048) return new NextResponse(null, { status: 413 })
  let body: Record<string, unknown>
  try {
    const parsed: unknown = JSON.parse(text)
    if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) throw new Error('shape')
    body = parsed as Record<string, unknown>
  } catch {
    return new NextResponse(null, { status: 400 })
  }

  const ua = request.headers.get('user-agent') ?? ''
  logTiming('vitals', { persona: persona.id, mobile: /Mobi/.test(ua), ...body })
  return new NextResponse(null, { status: 204 })
}
