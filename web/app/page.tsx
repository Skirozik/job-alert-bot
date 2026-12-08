import { JobList } from '@/components/JobList'
import { Vitals } from '@/components/Vitals'
import { requirePersonaPage } from '@/lib/auth'
import { groupNearDuplicates, type Grouped } from '@/lib/dupes'
import type { Job } from '@/types/job'
import type { ViewKey } from '@/lib/jobView'
import { fetchViewPage } from '@/lib/jobQueries'
import { FIRST_PAGE, isViewKey, type Cursor } from '@/lib/viewQuery'
import { logTiming, timer } from '@/lib/timing'

// Must stay force-dynamic. A cached render would serve one person's jobs to
// another.
export const dynamic = 'force-dynamic'
// Run next to the database. The Supabase project is in us-west-2 and Vercel's
// default function region is iad1, so every Supabase round trip crossed the
// country twice (~80 ms each) before this was set.
export const preferredRegion = 'pdx1'

/**
 * Drop `description` before the data crosses to the browser.
 *
 * Descriptions are up to 12,000 chars each (scraper/linkedin.py MAX_LEN) and
 * NOTHING on the client reads them: not JobTable, not JobDrawer, not the
 * jobView filters (search matches company + title only). Duplicate grouping
 * deliberately uses compact fields instead.
 *
 * Measured on this data: a 300-row slice is 1,739,434 B with descriptions and
 * 276,390 B without — 6.3x. That weight was being serialised twice, once into
 * the RSC payload and again into the hydration data, for every row AND every
 * nested duplicates[] entry. It also re-shipped on every 60s router.refresh().
 *
 * The query no longer selects description at all, so this is a belt to that
 * brace: should the column ever come back into the select, it still never
 * reaches the browser. Sets null rather than deleting the key: `description`
 * is already `string | null` in types/job.ts, so the Job type stays untouched
 * and the "columns must degrade safely across personas" rule there holds.
 *
 * Returns new objects — never mutates the grouped array, which the server
 * still holds a reference to.
 */
function stripForClient(grouped: Grouped[]): Grouped[] {
  return grouped.map((j) => ({
    ...j,
    description: null,
    duplicates: j.duplicates?.map((d: Job) => ({ ...d, description: null })),
  }))
}

export default async function HomePage({ searchParams }: { searchParams?: { view?: string | string[] } }) {
  const t = timer()
  const persona = await requirePersonaPage()
  const { supabaseUrl: url, serviceKey: key, id } = persona
  t.mark('auth')

  // The first render carries ONE page of ONE view: the one in the URL, or To
  // apply. Everything else — other views, older pages, the sidebar counts —
  // is fetched by the browser on demand, so the first paint waits for exactly
  // one Supabase request of about 100 rows. Before this, every open fetched
  // every tracked row and two weeks of the review queue (2.2 MB of HTML),
  // then a second request pulled the remaining ~6k rows in the background.
  //
  // INELIGIBLE is deliberately never fetched. It used to load the 500 most
  // recent for an Archive view to browse 518 of 51,151 rows with search
  // running client-side over just that slice. It looked like a way to catch
  // a wrongly-rejected job and could not be one. Auditing that pile wants a
  // query against Supabase, not a truncated browse list.
  const requested = Array.isArray(searchParams?.view) ? searchParams?.view[0] : searchParams?.view
  const view: ViewKey = isViewKey(requested) ? requested : 'to-apply'

  let rows: Job[] = []
  let next: Cursor | null = null
  let initialError: string | undefined
  try {
    ;({ rows, next } = await fetchViewPage(url, key, view, FIRST_PAGE, null, id))
  } catch (err) {
    // Render the shell with the error visible rather than an empty queue that
    // reads as "nothing to do". The browser's own fetches retry on the next
    // poll or click.
    initialError = `Could not load jobs: ${err instanceof Error ? err.message : 'unknown error'}`
  }
  t.mark('db')

  // Collapse high-confidence duplicate postings into one row. The same job
  // arrives from up to three sources with different ids and title wording,
  // which the scrapers' per-source norm_key cannot catch. This GROUPS rather
  // than deletes: every source stays reachable from the drawer. Grouping runs
  // over one page (~100 rows, a few ms), not the whole working set.
  const grouped = groupNearDuplicates(rows)
  t.mark('group')
  const initialJobs = stripForClient(grouped)
  t.mark('strip')

  // What the browser is about to receive, before React serialises it (twice:
  // RSC payload and hydration data). This is the number the fast-boot work is
  // measured against.
  const bytes = JSON.stringify(initialJobs).length
  t.mark('measure')
  const server = t.entries()
  logTiming('page.timing', { persona: id, view, rows: rows.length, groups: grouped.length, bytes, ...server })

  return (
    // The table is the layout — full bleed. The old max-w-3xl centred column
    // existed for a card list and would defeat the point of a dense table.
    <>
      <JobList
        initialView={view}
        initialJobs={initialJobs}
        initialNext={next}
        initialError={initialError}
        personaLabel={persona.label}
        personaSub={persona.username}
      />
      <Vitals server={server} />
    </>
  )
}
