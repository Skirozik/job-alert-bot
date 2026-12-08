#!/usr/bin/env node
/**
 * Resolve which job rows are the same posting, once per new row, at write time.
 *
 * Reads the change log (job_events) from a watermark, fetches the rows those
 * events touched plus every row they could possibly pair with (same
 * application target, same normalised key, same cluster, a shared company
 * word), runs the dashboard's own matcher (lib/dupes.ts, unchanged) over that
 * small set, and writes jobs.cluster_id for the rows whose answer changed.
 * Idempotent: a re-run over the same rows plans no writes.
 *
 * Why not group at read time, as the dashboard used to: matching is pairwise
 * inside company buckets, so it is quadratic in the bucket and was 1.4-2.5 s
 * over the old 7-9k-row list on every page open. Done here it is a few
 * dozen rows per run, and every read becomes a lookup.
 *
 * Usage (from the repo root, with SUPABASE_URL and SUPABASE_SERVICE_KEY set):
 *   node web/scripts/resolve_clusters.mjs             # dry run: plans, writes nothing
 *   node web/scripts/resolve_clusters.mjs --apply     # write cluster ids, advance the watermark
 *   node web/scripts/resolve_clusters.mjs --full      # re-read the whole working set (backfill)
 *
 * Exits 0 with a message when the project has not run
 * migrations/20261214_job_events_and_clusters.sql, so a scheduled run on such
 * a project is a no-op rather than a failure.
 *
 * Never prints a key, a URL or a row's text.
 */
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { dirname, join } from 'node:path'
import ts from 'typescript'

const here = dirname(fileURLToPath(import.meta.url))
const loadTs = async (path) => {
  const src = readFileSync(join(here, path), 'utf8')
  const compiled = ts.transpileModule(src, {
    compilerOptions: { module: ts.ModuleKind.ES2022, target: ts.ScriptTarget.ES2022 },
  }).outputText
  return import(`data:text/javascript;base64,${Buffer.from(compiled).toString('base64')}`)
}
const { planClusterWrites } = await loadTs('../lib/dupes.ts')

const args = new Set(process.argv.slice(2))
const APPLY = args.has('--apply')
const FULL = args.has('--full')
const URL = (process.env.SUPABASE_URL ?? '').replace(/\/+$/, '')
const KEY = process.env.SUPABASE_SERVICE_KEY ?? ''
if (!URL || !KEY) {
  console.error('SUPABASE_URL and SUPABASE_SERVICE_KEY are required')
  process.exit(2)
}

// Bounds. Events per run caps the work a late run can pick up at once; the
// rest waits for the next run. The ilike cap bounds a company word that is
// common ("university"); the matcher skips buckets over 60 rows anyway.
const EVENT_BATCH = 2000
const WATERMARK_OVERLAP = 200          // seqs re-read each run: a row can commit after a higher seq was read
const PAGE = 999                       // PostgREST caps responses at 1,000 rows
const IN_BATCH = 80                    // ids per in.(...) request
const ILIKE_BATCH = 25                 // company words per or=(...) request
const ILIKE_CAP = 500                  // rows per company-word request
const WATERMARK_KEY = 'cluster_watermark'

const COLS = 'id,title,company,location,url,tier,reason,status,found_at,apply_url,is_easy_apply,salary,logo_url,suggested_resume,norm_key,target_key,cluster_id'
// The working set: what the dashboard can show. Positive lists on purpose so
// the partial index (migrations/20261207_dashboard_hot_set.sql) answers them.
const WORKING = 'tier=in.(APPLY,APPLY_CAVEAT)&status=in.(new,saved,applied,dismissed,heard_back,interview,offer,rejected)'

const headers = { apikey: KEY, Authorization: `Bearer ${KEY}` }
let clusterColumn = true
let requests = 0
let bytes = 0

class ApiError extends Error {
  constructor(status, body) { super(`HTTP ${status}`); this.status = status; this.body = body }
}

async function get(path, query) {
  requests++
  const res = await fetch(`${URL}/rest/v1/${path}?${query}`, { headers })
  const text = await res.text()
  bytes += text.length
  if (!res.ok) throw new ApiError(res.status, text)
  return JSON.parse(text)
}

/** GET with the two schema fallbacks: a project without the migration lacks
 *  job_events (404 PGRST205) and cluster_id (400 42703). */
async function getJobs(query) {
  try {
    return await get('jobs', query)
  } catch (err) {
    if (err instanceof ApiError && err.status === 400 && /cluster_id does not exist/.test(err.body)) {
      clusterColumn = false
      return get('jobs', query.replace(',cluster_id', ''))
    }
    throw err
  }
}

const quote = (v) => `"${String(v).replace(/\\/g, '\\\\').replace(/"/g, '\\"')}"`
const inList = (values) => `in.(${values.map(quote).join(',')})`
const chunks = (arr, n) => Array.from({ length: Math.ceil(arr.length / n) }, (_, i) => arr.slice(i * n, i * n + n))

async function byColumn(column, values) {
  const out = []
  for (const batch of chunks(values, IN_BATCH)) {
    out.push(...await getJobs(`select=${COLS}&${WORKING}&${column}=${encodeURIComponent(inList(batch))}&limit=${PAGE}`))
  }
  return out
}

/** The longest word of three letters or more in a company name, lower-cased:
 *  the same bucket key the matcher uses (companyBucketKeys), approximated for
 *  a database filter. */
function companyWord(company) {
  const words = String(company ?? '').toLowerCase().replace(/[^a-z0-9 ]+/g, ' ').split(/\s+/).filter((w) => w.length >= 3)
  if (!words.length) return null
  return words.sort((a, b) => b.length - a.length)[0]
}

async function byCompanyWords(words) {
  const out = []
  for (const batch of chunks(words, ILIKE_BATCH)) {
    const or = `(${batch.map((w) => `company.ilike.${quote(`*${w}*`)}`).join(',')})`
    out.push(...await getJobs(`select=${COLS}&${WORKING}&or=${encodeURIComponent(or)}&limit=${ILIKE_CAP}`))
  }
  return out
}

/** Every working-set row, by keyset, for --full. */
async function wholeWorkingSet() {
  const rows = []
  let cursor = null
  for (;;) {
    let q = `select=${COLS}&${WORKING}&order=found_at.desc,id.desc&limit=${PAGE}`
    if (cursor) q += `&or=${encodeURIComponent(`(found_at.lt.${quote(cursor.found_at)},and(found_at.eq.${quote(cursor.found_at)},id.lt.${quote(cursor.id)}))`)}`
    const page = await getJobs(q)
    rows.push(...page)
    if (page.length < PAGE) return rows
    const last = page[page.length - 1]
    cursor = { found_at: last.found_at, id: last.id }
  }
}

async function readWatermark() {
  const rows = await get('bot_state', `select=value&key=eq.${WATERMARK_KEY}`)
  const n = Number(rows[0]?.value)
  return Number.isFinite(n) ? n : 0
}

async function writeWatermark(seq) {
  requests++
  const res = await fetch(`${URL}/rest/v1/bot_state`, {
    method: 'POST',
    headers: { ...headers, 'Content-Type': 'application/json', Prefer: 'resolution=merge-duplicates,return=minimal' },
    body: JSON.stringify({ key: WATERMARK_KEY, value: String(seq) }),
  })
  if (!res.ok) throw new ApiError(res.status, await res.text())
}

async function patchCluster(ids, clusterId) {
  let done = 0
  for (const batch of chunks(ids, IN_BATCH)) {
    requests++
    const res = await fetch(`${URL}/rest/v1/jobs?id=${encodeURIComponent(inList(batch))}`, {
      method: 'PATCH',
      headers: { ...headers, 'Content-Type': 'application/json', Prefer: 'return=minimal' },
      body: JSON.stringify({ cluster_id: clusterId }),
    })
    if (!res.ok) throw new ApiError(res.status, await res.text())
    done += batch.length
  }
  return done
}

function dedupe(rows) {
  const byId = new Map()
  for (const r of rows) if (r?.id && !byId.has(r.id)) byId.set(r.id, r)
  return [...byId.values()]
}

async function main() {
  const mode = FULL ? 'full' : 'incremental'
  console.log(`resolve_clusters: ${mode} ${APPLY ? 'APPLY' : 'dry run'}`)

  // Is the log there? An incremental run on a project without the migration
  // is a clean no-op. A --full run can still plan (and, with the column, write)
  // without the log, since it reads the working set directly.
  let latestSeq = 0
  let haveLog = true
  try {
    const rows = await get('job_events', 'select=seq&order=seq.desc&limit=1')
    latestSeq = Number(rows[0]?.seq ?? 0)
  } catch (err) {
    if (!(err instanceof ApiError && err.status === 404)) throw err
    haveLog = false
    if (!FULL) {
      console.log('job_events is not on this project (migrations/20261214_job_events_and_clusters.sql not applied). Nothing to do.')
      return
    }
    console.log('job_events is not on this project; --full reads the working set directly.')
  }

  let rows
  let candidates = []
  let processedSeq = latestSeq
  if (FULL) {
    rows = await wholeWorkingSet()
    console.log(`working set: ${rows.length} rows`)
  } else {
    const watermark = await readWatermark()
    const since = Math.max(0, watermark - WATERMARK_OVERLAP)
    const events = await get('job_events', `select=seq,job_id,op&seq=gt.${since}&order=seq.asc&limit=${EVENT_BATCH}`)
    if (!events.length) {
      console.log(`no events past seq ${watermark}. Nothing to do.`)
      return
    }
    processedSeq = Number(events[events.length - 1].seq)
    const ids = [...new Set(events.filter((e) => e.op !== 'delete').map((e) => e.job_id))]
    console.log(`events: ${events.length} (seq ${events[0].seq}..${processedSeq}), ${ids.length} distinct rows`)
    rows = ids.length ? await byColumn('id', ids) : []
    console.log(`in the working set: ${rows.length}`)
    if (rows.length) {
      const targets = [...new Set(rows.map((r) => r.target_key).filter(Boolean))]
      const norms = [...new Set(rows.map((r) => r.norm_key).filter(Boolean))]
      const clusters = [...new Set(rows.map((r) => r.cluster_id).filter(Boolean))]
      const words = [...new Set(rows.map((r) => companyWord(r.company)).filter(Boolean))]
      candidates = [
        ...(targets.length ? await byColumn('target_key', targets) : []),
        ...(norms.length ? await byColumn('norm_key', norms) : []),
        ...(clusters.length && clusterColumn ? await byColumn('cluster_id', clusters) : []),
        ...(words.length ? await byCompanyWords(words) : []),
      ]
    }
  }

  const all = dedupe([...rows, ...candidates])
  console.log(`matching over ${all.length} rows (${candidates.length} candidates fetched)`)
  const plan = planClusterWrites(all)
  console.log(`clusters: ${plan.clusters}, rows to write: ${plan.changed} in ${plan.writes.length} patch(es)`)
  for (const w of plan.writes.slice(0, 5)) {
    console.log(`  ${w.cluster_id === null ? 'clear' : 'set ' + w.cluster_id.slice(0, 20)} -> ${w.ids.length} row(s)`)
  }
  if (plan.writes.length > 5) console.log(`  ... and ${plan.writes.length - 5} more`)

  if (!APPLY) {
    console.log(`dry run: nothing written. ${requests} requests, ${(bytes / 1024).toFixed(0)} KB read`)
    return
  }
  if (!clusterColumn) {
    console.log('jobs.cluster_id is not on this project; cannot write. Apply the migration first.')
    return
  }
  let written = 0
  for (const w of plan.writes) written += await patchCluster(w.ids, w.cluster_id)
  if (haveLog) await writeWatermark(processedSeq)
  console.log(`wrote ${written} row(s); watermark -> ${processedSeq}. ${requests} requests, ${(bytes / 1024).toFixed(0)} KB read`)
}

main().catch((err) => {
  // ApiError bodies can quote a row; print the status, not the body.
  console.error(err instanceof ApiError ? `resolve_clusters failed: ${err.message}` : err)
  process.exit(1)
})
