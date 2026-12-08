// Request-path instrumentation for the dashboard's server code.
//
// Every phase of the fast-boot work is judged by numbers, so every server
// entry point (the page render and the /api/jobs routes) times its segments
// with this and logs them as ONE JSON line. Vercel's runtime log search can
// then filter on `evt` ("page.timing", "backlog.timing", ...) and the same
// segments go out as a Server-Timing header, which DevTools shows under the
// request's Timing tab.
//
// Segments are measured back to back: mark('db') is the time since the
// previous mark (or construction), not since the start. `total` is added by
// entries() so a log line always carries the end-to-end figure too.

export type Timing = {
  /** Close the current segment under `name` and start the next one. */
  mark(name: string): void
  /** Server-Timing header value, e.g. "auth;dur=1.2, db;dur=340.5". */
  header(): string
  /** Every segment in ms, plus `total` since construction. */
  entries(): Record<string, number>
}

const ms = (n: number) => Math.round(n * 10) / 10

export function timer(): Timing {
  const t0 = performance.now()
  let last = t0
  const out: Record<string, number> = {}
  return {
    mark(name) {
      const now = performance.now()
      out[name] = ms(now - last)
      last = now
    },
    header() {
      return Object.entries(out).map(([k, v]) => `${k};dur=${v}`).join(', ')
    },
    entries() {
      return { ...out, total: ms(performance.now() - t0) }
    },
  }
}

/** One JSON line per event. Never put a key, a URL or a row's text in here:
 *  these lines are the project's performance record and get quoted. */
export function logTiming(evt: string, fields: Record<string, unknown>): void {
  console.log(JSON.stringify({ evt, at: new Date().toISOString(), ...fields }))
}
