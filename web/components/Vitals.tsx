'use client'

import { useEffect } from 'react'

/* Browser-side measurement. Reports, once per page load, what the server
   cannot see: time to first byte, when the document became interactive, the
   largest contentful paint, the transfer size of the document, and the
   dashboard's own marks -- whether the replica was there (dash:replica:hit
   or :miss), when the first rows were on screen (dash:painted) and when the
   working set was complete and the feed live (dash:synced). JobList.tsx sets
   the marks; this reads them.

   Sent with sendBeacon when the tab is hidden (the reliable moment) and, as a
   fallback for tabs that stay open for hours, twenty seconds after mount.
   Either way it is sent once. Renders nothing. */
export function Vitals() {
  useEffect(() => {
    let lcp = 0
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

    let observer: PerformanceObserver | null = null
    try {
      observer = new PerformanceObserver((list) => {
        for (const entry of list.getEntries()) lcp = entry.startTime
      })
      observer.observe({ type: 'largest-contentful-paint', buffered: true })
    } catch {
      // Safari before 17 has no LCP entry; the rest still reports.
    }

    const onHide = () => { if (document.visibilityState === 'hidden') send() }
    document.addEventListener('visibilitychange', onHide)
    const fallback = window.setTimeout(send, 20_000)
    return () => {
      observer?.disconnect()
      document.removeEventListener('visibilitychange', onHide)
      window.clearTimeout(fallback)
    }
  }, [])

  return null
}
