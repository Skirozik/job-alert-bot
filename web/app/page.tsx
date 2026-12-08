import { JobList } from '@/components/JobList'
import { Vitals } from '@/components/Vitals'

/* A STATIC SHELL.
 *
 * This page reads no cookie and fetches no data, so Next.js renders it once
 * at build time and Vercel serves the HTML from its edge cache: no function
 * cold start and no database round trip stand between the request and the
 * first paint. middleware.ts still gates it -- an unauthenticated request is
 * redirected to /login before the cached page is ever served -- and nothing
 * in the HTML is anyone's data, so one copy is safe to share.
 *
 * The rows come from the browser's own replica of the working set
 * (components/JobList.tsx, lib/replicaState.ts): read from IndexedDB on open,
 * then brought current from /api/jobs/changes. A first visit, with nothing
 * stored yet, fetches one page of the requested view from /api/jobs/snapshot
 * and streams the rest in the background.
 *
 * History, for the measurement: this page used to be force-dynamic and
 * inlined every row the user could see (2.2 MB of HTML after 14 s), then one
 * 100-row page (384 KB after ~0.3 s warm, 1.2 s cold). It now inlines none.
 */
export default function HomePage() {
  return (
    <>
      <JobList />
      <Vitals />
    </>
  )
}
