'use client'

import { useEffect } from 'react'

/* Browser-side measurement. Reports, once per page load, what the server
   cannot see: time to first byte, when the document became interactive, the
   largest contentful paint (and WHICH element it was, with the trail of
   candidates that led there), the transfer size of the document, and the
   dashboard's own marks -- whether the replica was there (dash:replica:hit
   or :miss), when the first rows were on screen (dash:painted) and when the
   working set was complete and the feed live (dash:synced). JobList.tsx sets
   the marks; this reads them.

   Sent once: when the tab is hidden (the reliable moment), or two seconds
   after dash:synced so the first poll's repaint is inside the measurement,
   or after a minute for a sync that never finishes. The fixed 20 s used
   before cut a first-visit bootstrap short and reported synced as null.
   Renders nothing. */
type LcpEntry = PerformanceEntry & { size?: number; url?: string; element?: Element | null }
type LcpCandidate = { t: number; size: number; el: string }

function describe(entry: LcpEntry): string {
  const el = entry.element
  if (!el) return entry.url ? 'img' : '?'
  const row = el.closest?.('[data-job-row]') ? ' in-row' : ''
  const text = (el.textContent ?? '').trim().replace(/\s+/g, ' ').slice(0, 30)
  return `${el.tagName.toLowerCase()}${entry.url ? ' img' : ''}${row} "${text}"`
}

export function Vitals() {
  useEffect(() => {
    let lcp = 0
    const trail: LcpCandidate[] = []
    let sent = false
    const nav = performance.getEntriesByType('navigation')[0] as PerformanceNavigationTiming | undefined
    const mark = (name: string) => {
      const m = performance.getEntriesByName(name, 'mark')[0]
      return m ? Math.round(m.startTime) : null
    }

    const send = () => {
      if (sent) return
      sent = true
      const body = JSON.stringify({
        ttfb: nav ? Math.round(nav.responseStart) : null,
        domInteractive: nav ? Math.round(nav.domInteractive) : null,
        loadEnd: nav ? Math.round(nav.loadEventEnd) : null,
        lcp: Math.round(lcp),
        lcpTrail: trail.slice(-4),
        transferBytes: nav?.transferSize ?? null,
        decodedBytes: nav?.decodedBodySize ?? null,
        replica: mark('dash:replica:hit') !== null ? 'hit' : mark('dash:replica:miss') !== null ? 'miss' : null,
        painted: mark('dash:painted'),
        synced: mark('dash:synced'),
      })
      try {
        navigator.sendBeacon('/api/vitals', new Blob([body], { type: 'application/json' }))
      } catch {
        // A blocked beacon is not worth a retry; the next load reports.
      }
    }

    let lcpObserver: PerformanceObserver | null = null
    try {
      lcpObserver = new PerformanceObserver((list) => {
        for (const entry of list.getEntries() as LcpEntry[]) {
          lcp = entry.startTime
          trail.push({ t: Math.round(entry.startTime), size: entry.size ?? 0, el: describe(entry) })
        }
      })
      lcpObserver.observe({ type: 'largest-contentful-paint', buffered: true })
    } catch {
      // Safari before 17 has no LCP entry; the rest still reports.
    }

    let settle: number | null = null
    let markObserver: PerformanceObserver | null = null
    try {
      markObserver = new PerformanceObserver((list) => {
        if (!list.getEntries().some((e) => e.name === 'dash:synced')) return
        markObserver?.disconnect()
        settle = window.setTimeout(send, 2_000)
      })
      markObserver.observe({ type: 'mark', buffered: true })
    } catch {
      // Without mark observation the minute-long fallback below still sends.
    }

    const onHide = () => { if (document.visibilityState === 'hidden') send() }
    document.addEventListener('visibilitychange', onHide)
    const fallback = window.setTimeout(send, 60_000)
    return () => {
      lcpObserver?.disconnect()
      markObserver?.disconnect()
      document.removeEventListener('visibilitychange', onHide)
      if (settle) window.clearTimeout(settle)
      window.clearTimeout(fallback)
    }
  }, [])

  return null
}
