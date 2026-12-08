'use client'

import { useEffect } from 'react'

/* Browser-side half of the measurement. Reports, once per page load, what the
   server cannot see: time to first byte, when the document became
   interactive, the largest contentful paint, and the transfer size of the
   document itself. The server's own segment times ride along so one log line
   holds the whole picture.

   Sent with sendBeacon when the tab is hidden (the reliable moment) and, as a
   fallback for tabs that stay open for hours, ten seconds after mount. Either
   way it is sent once. Renders nothing. */
export function Vitals({ server }: { server?: Record<string, number> }) {
  useEffect(() => {
    let lcp = 0
    let sent = false
    const nav = performance.getEntriesByType('navigation')[0] as PerformanceNavigationTiming | undefined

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
        server,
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
    const fallback = window.setTimeout(send, 10_000)
    return () => {
      observer?.disconnect()
      document.removeEventListener('visibilitychange', onHide)
      window.clearTimeout(fallback)
    }
  }, [server])

  return null
}
