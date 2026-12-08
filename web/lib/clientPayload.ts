// The last thing a row passes through before it leaves the server.
//
// IMPORT-FREE ON PURPOSE: clientPayload.test.mjs extracts stripForClient from
// this file's source and evaluates it in plain Node.
import type { Job } from '@/types/job'
import type { Grouped } from './dupes'

/**
 * Drop `description` before the data crosses to the browser.
 *
 * Descriptions are up to 12,000 chars each (scraper/linkedin.py MAX_LEN) and
 * NOTHING on the client reads them: not JobTable, not JobDrawer, not the
 * jobView filters (search matches company + title only). Duplicate grouping
 * deliberately uses compact fields instead.
 *
 * Measured on this data: a 300-row slice is 1,739,434 B with descriptions and
 * 276,390 B without — 6.3x. With the browser now keeping every row it has
 * seen in IndexedDB, a description that slipped through would also be stored
 * 8,000 times over.
 *
 * The queries no longer select description at all, so this is a belt to that
 * brace: should the column ever come back into the select, it still never
 * reaches the browser. Sets null rather than deleting the key: `description`
 * is already `string | null` in types/job.ts, so the Job type stays untouched
 * and the "columns must degrade safely across personas" rule there holds.
 *
 * Returns new objects — never mutates the input, which the server may still
 * hold a reference to.
 */
export function stripForClient(grouped: Grouped[]): Grouped[] {
  return grouped.map((j) => ({
    ...j,
    description: null,
    duplicates: j.duplicates?.map((d: Job) => ({ ...d, description: null })),
  }))
}
