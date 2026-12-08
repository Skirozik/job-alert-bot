'use client'

import { useState, useEffect, useMemo, useCallback, useRef } from 'react'
import { useRouter, useSearchParams, usePathname } from 'next/navigation'
import { Sidebar } from './Sidebar'
import { Toolbar } from './Toolbar'
import { JobTable } from './JobTable'
import { ApplicationStats, type StatsRow } from './ApplicationStats'
import { JobDrawer } from './JobDrawer'
import type { Job, Status } from '@/types/job'
import { APPLIED_OR_LATER } from '@/types/job'
import { mergeIncoming, type Grouped } from '@/lib/dupes'
import {
  applyGroupStatus, groupMemberIds, overlayStatusMutations,
  reconcileServerJobs, type StatusMutation,
} from '@/lib/statusMutations'
import {
  matchesView, matchesRole, matchesSource, matchesSite, matchesDate, matchesSearch,
  linkSite, visibleOptionalColumns, sortJobs, relativeTime, SITE_FILTERS,
  type ViewKey, type RoleFilter, type SourceFilter, type SiteFilter, type DateFilter,
  type SortKey, type SortDir,
} from '@/lib/jobView'
import { matchesStar, type StarFilter } from '@/lib/goldStar'
import { VIEWS, viewsOf, adjustCounts, FIRST_PAGE, SCROLL_PAGE, type Cursor } from '@/lib/viewQuery'
import { appendPage, replaceHead, flattenViews, type Pages } from '@/lib/pageState'

/* ── Cadence ──────────────────────────────────────────────────────────────
   15 s: the delta poll, which is how new rows arrive from every source.
   60 s: how often a poll also asks for the sidebar counts (nine index scans
         on a project without the counts view; one request with it).
   30 min: re-read the current view's first page, and re-read a view that
         has not been refreshed for that long when it is revisited. This used
         to be a full server render of every row; it is now one ~70 KB page.
   The delta endpoint's MAX_LOOKBACK_MS is tied to FULL_POLL_MS -- change
   them together. */
const FULL_POLL_MS = 30 * 60_000
const DELTA_POLL_MS = 15_000
const COUNTS_EVERY_MS = 60_000
const STALE_VIEW_MS = FULL_POLL_MS
// Floor between count-triggered reconcile re-reads. A systematic local/server
// count disagreement must degrade to "one extra page", never a loop.
const RECONCILE_MIN_MS = 2 * 60_000
// How long a confirmed status write keeps overriding what the server says
// for its rows. Long enough for any page response that started before the
// click to land and be overruled; short enough that the ledger empties.
const LEDGER_TTL_MS = 60_000

const EMPTY: Record<ViewKey, string> = {
  'to-apply':  'Nothing clean to apply to right now.',
  'caveat':    'No jobs with a caveat.',
  'my-list':   'Your list is empty.',
  'applied':   "You haven't marked anything as applied yet.",
  'saved':     'Nothing saved yet.',
  'dismissed': 'Nothing dismissed.',
  'heard-back': 'No replies recorded yet.',
  'interview':  'No interviews recorded yet.',
  'offer':      'No offers recorded yet.',
  'rejected':   'No rejections recorded yet.',
}

const TOASTS: Partial<Record<Status, string>> = {
  applied: 'Marked as applied',
  saved: 'Saved',
  dismissed: 'Dismissed',
  heard_back: 'Marked as heard back',
  interview: 'Marked as interview',
  offer: 'Offer recorded',
  rejected: 'Marked as rejected',
  new: 'Reset',
}

/* The views that are ABOUT what has already been sent. The stats block belongs
   on these and nowhere else -- on to-apply it would push the actual queue down
   the page to report on work that is already done. */
const TRACKING_VIEWS: ViewKey[] = ['applied','heard-back','interview','offer','rejected']

/** Keep the stats block right after a status click without refetching it:
 *  rows moving into applied-or-later are added from the group's own fields,
 *  rows moving out are dropped. */
function patchStats(rows: StatsRow[], group: Grouped | undefined, ids: string[], status: Status): StatsRow[] {
  const members = group ? [group, ...(group.duplicates ?? [])] : []
  const touched = new Set(ids)
  const kept = rows.filter((r) => !touched.has(r.id))
  if (!APPLIED_OR_LATER.includes(status)) return kept
  const added: StatsRow[] = ids.map((id) => {
    const m = members.find((j) => j.id === id)
    const prev = rows.find((r) => r.id === id)
    return {
      id, status,
      url: m?.url ?? prev?.url ?? '',
      apply_url: m?.apply_url ?? prev?.apply_url ?? null,
      suggested_resume: m?.suggested_resume ?? prev?.suggested_resume ?? null,
    }
  })
  return [...added, ...kept]
}

export function JobList({
  initialView, initialJobs, initialNext, initialError, personaLabel, personaSub,
}: {
  /** The view the server rendered: the one in the URL, or To apply. */
  initialView: ViewKey
  /** Its first page, grouped and stripped. */
  initialJobs: Grouped[]
  /** Where that page ends, or null when the whole view fit in it. */
  initialNext: Cursor | null
  initialError?: string
  personaLabel?: string
  personaSub?: string
}) {
  const router = useRouter()
  const pathname = usePathname()
  const params = useSearchParams()

  /* ── What the browser holds ───────────────────────────────────────────
     One entry per view the user has opened: the rows fetched so far, newest
     first, and the cursor of the next page. The server rendered page 1 of
     initialView; everything else arrives through /api/jobs/page on demand
     (first visit to a view, scrolling near the end, a filter that needs the
     whole view). Nothing is ever downloaded that was not asked for. */
  const pagesRef = useRef<Pages>({
    [initialView]: { rows: initialJobs, next: initialNext, loadedAt: Date.now() },
  })
  // Rows the 15 s poll brought in since the view they belong to was last
  // read. Merged on top of the pages; pruned when a page re-read holds them.
  const deltaRef = useRef<Job[]>([])
  const inFlight = useRef(new Set<ViewKey>())

  const [jobs, setJobs] = useState<Grouped[]>(initialJobs)
  const jobsRef = useRef<Grouped[]>(initialJobs)
  const statusLedger = useRef(new Map<string, StatusMutation>())
  const confirmedAt = useRef(new Map<number, number>())
  const mutationSequence = useRef(0)
  const [pendingIds, setPendingIds] = useState<Set<string>>(() => new Set())
  const [loadingViews, setLoadingViews] = useState<ReadonlySet<ViewKey>>(() => new Set())
  // The server's own count of every view, from the poll. Null until the
  // first poll answers (about a second after mount); the sidebar shows the
  // count of held rows until then.
  const [serverCounts, setServerCounts] = useState<Record<ViewKey, number> | null>(null)
  // What the server's counts SHOULD be, given everything seen since they
  // were last read: delta rows add, status clicks move. A server answer that
  // disagrees means something happened that the poll cannot carry.
  const expectedCounts = useRef<Record<ViewKey, number> | null>(null)
  const countsAskedAt = useRef(0)
  const [statsRows, setStatsRows] = useState<StatsRow[] | null>(null)
  /* Mobile nav. Lives here rather than in Sidebar because the toggle that
     opens it sits in the Toolbar — two siblings, so the state has to be
     above both. Always false on desktop, where Sidebar ignores it. */
  const [navOpen, setNavOpen] = useState(false)
  const [toast, setToast] = useState<string | null>(null)
  const [saveError, setSaveError] = useState<string | null>(initialError ?? null)
  const [lastSynced, setLastSynced] = useState(() => new Date().toISOString())
  const deltaCursor = useRef(new Date(Date.now() - 60_000).toISOString())

  // Every producer of client job state goes through one synchronous ref. This
  // prevents two rapid actions from both reading the same pre-click render and
  // lets async poll/page responses reconcile against the newest local list.
  const updateJobs = useCallback((updater: (current: Grouped[]) => Grouped[]) => {
    const next = updater(jobsRef.current)
    jobsRef.current = next
    setJobs(next)
  }, [])

  // A confirmed status write stays pinned over server answers for
  // LEDGER_TTL_MS, then lets go. Before, it stayed until a full server render
  // reported the new status for every id; there is no full render any more,
  // and a row that left its view never shows up in that view's page again.
  const pruneLedger = useCallback(() => {
    const cutoff = Date.now() - LEDGER_TTL_MS
    statusLedger.current.forEach((m, id) => {
      if (m.phase === 'confirmed' && (confirmedAt.current.get(m.mutationId) ?? Infinity) < cutoff) {
        statusLedger.current.delete(id)
      }
    })
  }, [])

  /* The list is rebuilt from its sources whenever one changes: every view's
     pages, deduplicated by id, then the delta rows merged into whichever
     groups they can pair with, then the status ledger on top. Rebuilding
     from sources rather than patching is what lets a page re-read replace
     only its own slice without disturbing the rest. */
  const compose = useCallback((): Grouped[] => {
    pruneLedger()
    let next = flattenViews(pagesRef.current)
    if (deltaRef.current.length) next = mergeIncoming(next, deltaRef.current)
    return overlayStatusMutations(next, statusLedger.current)
  }, [pruneLedger])

  const pruneDelta = useCallback(() => {
    if (!deltaRef.current.length) return
    const held = new Set<string>()
    for (const row of flattenViews(pagesRef.current)) for (const id of groupMemberIds(row)) held.add(id)
    deltaRef.current = deltaRef.current.filter((j) => !held.has(j.id))
  }, [])

  const setLoading = useCallback((view: ViewKey, on: boolean) => {
    setLoadingViews((s) => {
      if (s.has(view) === on) return s
      const n = new Set(s)
      if (on) n.add(view); else n.delete(view)
      return n
    })
  }, [])

  /** Fetch one page of a view. 'head' re-reads the newest slice and replaces
   *  it; 'more' appends the page after the view's cursor. One request per
   *  view at a time. */
  const loadPage = useCallback(async (view: ViewKey, mode: 'head' | 'more'): Promise<void> => {
    const cur = pagesRef.current[view]
    if (mode === 'more' && (!cur || !cur.next)) return
    if (inFlight.current.has(view)) return
    inFlight.current.add(view)
    setLoading(view, true)
    try {
      const sp = new URLSearchParams({ view, limit: String(mode === 'head' ? FIRST_PAGE : SCROLL_PAGE) })
      if (mode === 'more' && cur?.next) {
        sp.set('before', cur.next.found_at)
        sp.set('beforeId', cur.next.id)
      }
      const res = await fetch(`/api/jobs/page?${sp}`, { cache: 'no-store' })
      if (!res.ok) throw new Error(`HTTP ${res.status}`)
      const body = await res.json() as { rows: Grouped[]; next: Cursor | null }
      const reconciled = reconcileServerJobs(body.rows, statusLedger.current)
      if (reconciled.acknowledgedMutationIds.size) {
        statusLedger.current.forEach((mutation, id) => {
          if (reconciled.acknowledgedMutationIds.has(mutation.mutationId)) statusLedger.current.delete(id)
        })
      }
      const now = Date.now()
      const latest = pagesRef.current[view]
      pagesRef.current[view] = mode === 'head'
        ? replaceHead(latest, reconciled.jobs, body.next, now)
        : appendPage(latest, reconciled.jobs, body.next, now)
      pruneDelta()
      updateJobs(() => compose())
      setLastSynced(new Date(now).toISOString())
      setSaveError((e) => (e?.startsWith('Could not load') ? null : e))
    } catch (err) {
      setSaveError(`Could not load jobs: ${err instanceof Error ? err.message : 'unknown error'}`)
    } finally {
      inFlight.current.delete(view)
      setLoading(view, false)
    }
  }, [compose, pruneDelta, setLoading, updateJobs])

  /* ── View state ───────────────────────────────────────────────────────
     LOCAL STATE is the source of truth; the URL is a mirror written after the
     fact. It used to be the other way round, reading every filter out of
     useSearchParams() on each render, and that produced a race: a click on
     "Dismissed" could land on ?view=to-apply because a slow in-flight router
     response for the previous view resolved after the newer one and
     overwrote it. Rendering off local state cannot race — the click applies
     synchronously and the URL catches up.

     The URL still round-trips: it seeds the initial state and is re-read on
     popstate, so bookmarks and the back button work as before. */
  type ViewState = {
    view: ViewKey; q: string; role: RoleFilter; src: SourceFilter; site: SiteFilter
    date: DateFilter; star: StarFilter; sort: SortKey; dir: SortDir; job: string | null
  }

  const DEFAULTS: ViewState = {
    view: 'to-apply', q: '', role: 'all', src: 'all', site: 'all', date: 'all', star: 'all',
    sort: 'found_at', dir: 'desc', job: null,
  }

  const readUrl = useCallback((sp: URLSearchParams): ViewState => ({
    view: (VIEWS.includes(sp.get('view') as ViewKey) ? sp.get('view') : DEFAULTS.view) as ViewKey,
    q:    sp.get('q') ?? '',
    role: (sp.get('role') ?? 'all') as RoleFilter,
    src:  (sp.get('src') ?? 'all') as SourceFilter,
    site: (SITE_FILTERS.includes(sp.get('site') as SiteFilter) ? sp.get('site') : 'all') as SiteFilter,
    date: (sp.get('date') ?? 'all') as DateFilter,
    star: (sp.get('star') ?? 'all') as StarFilter,
    sort: (sp.get('sort') ?? 'found_at') as SortKey,
    dir:  (sp.get('dir') ?? 'desc') as SortDir,
    job:  sp.get('job'),
  }), [])

  const [st, setSt] = useState<ViewState>(() => readUrl(new URLSearchParams(params.toString())))
  const { view, q: search, role, src: source, site, date, star, sort, dir, job: selectedId } = st

  const patch = useCallback((p: Partial<ViewState>) => setSt(prev => ({ ...prev, ...p })), [])

  // Mirror state -> URL with history.replaceState, NOT router.replace().
  // router.replace() triggers a Next server round-trip on every click; with
  // 2262 rows mounted that queued behind the render and the address bar lagged
  // 7.2s, so copying the URL straight after a click gave the previous view.
  // Nothing here needs the server — the URL is purely a bookmark — so this
  // writes it synchronously instead.
  useEffect(() => {
    const sp = new URLSearchParams()
    ;(Object.keys(DEFAULTS) as (keyof ViewState)[]).forEach(k => {
      const v = st[k]
      if (v != null && v !== '' && v !== DEFAULTS[k]) sp.set(k, String(v))
    })
    const qs = sp.toString()
    const next = qs ? pathname + '?' + qs : pathname
    if (next !== window.location.pathname + window.location.search) {
      window.history.replaceState(null, '', next)
    }
  }, [st, pathname])

  // Back/forward: re-seed local state from whatever the browser restored.
  useEffect(() => {
    const h = () => setSt(readUrl(new URLSearchParams(window.location.search)))
    window.addEventListener('popstate', h)
    return () => window.removeEventListener('popstate', h)
  }, [readUrl])

  const viewRef = useRef(view)
  useEffect(() => { viewRef.current = view }, [view])

  // One re-read of the current view's first page, stamped so the focus
  // listener below can rate-limit against it. The next poll re-counts too.
  const lastRefresh = useRef(Date.now())
  const refreshNow = useCallback(() => {
    lastRefresh.current = Date.now()
    countsAskedAt.current = 0
    void loadPage(viewRef.current, 'head')
  }, [loadPage])

  // First visit to a view fetches its first page; a view left alone for
  // STALE_VIEW_MS is re-read when it is shown again.
  useEffect(() => {
    const cur = pagesRef.current[view]
    if (!cur || Date.now() - cur.loadedAt > STALE_VIEW_MS) void loadPage(view, 'head')
  }, [view, loadPage])

  /* A filter, a search or a sort other than newest-first runs over rows the
     browser holds, and the browser holds only the pages it has fetched. So
     while any of those is active and the view has more pages, keep fetching
     them (400 at a time) until the whole view is here. The alternative was
     to silently filter 100 rows and call it an answer. */
  const needsFullView = !!search.trim() || role !== 'all' || source !== 'all' || site !== 'all'
    || date !== 'all' || star !== 'all' || sort !== 'found_at' || dir !== 'desc'
  useEffect(() => {
    if (!needsFullView) return
    const cur = pagesRef.current[view]
    if (cur?.next && !inFlight.current.has(view)) void loadPage(view, 'more')
    // `jobs` is a dependency on purpose: each page that lands changes it, which
    // re-runs this and fetches the next one until `next` is null.
  }, [needsFullView, view, jobs, loadPage])

  // The stats block reads every application ever sent, which the list no
  // longer holds. Fetched once, the first time a tracking view is shown.
  const showStats = TRACKING_VIEWS.includes(view)
  useEffect(() => {
    if (!showStats || statsRows !== null) return
    let cancelled = false
    fetch('/api/jobs/stats', { cache: 'no-store' })
      .then((r) => (r.ok ? r.json() : null))
      .then((body: { rows: StatsRow[] } | null) => { if (!cancelled && body) setStatsRows(body.rows) })
      .catch(() => { /* the block stays hidden; the next tracking view retries */ })
    return () => { cancelled = true }
  }, [showStats, statsRows])

  // Delta polling, every source. This endpoint returns rows FIRST SEEN since
  // the cursor and merges them into the current duplicate groups. Applied
  // state wins during merging, so an in-flight "new" response cannot
  // resurrect a job the user just marked Applied.
  //
  // This is how freshly-scraped rows reach the table -- from LinkedIn, the
  // ATS watcher and the GitHub trackers alike, within 15 seconds.
  //
  // What the found_at cursor CANNOT see: a row whose tier changed in place (a
  // PENDING park promoted to APPLY keeps its original found_at), a status
  // changed on another device, a row archived. Those arrive through the
  // counts: once a minute the poll also carries the server's count of every
  // view. The local expectation is the last count plus every delta row and
  // status click since; a server count that disagrees means something the
  // delta cannot carry, and one re-read of the current view's first page
  // answers it. Guarded against looping: never while a status write is in
  // flight (the optimistic overlay makes counts disagree on purpose) and never
  // more than once per RECONCILE_MIN_MS.
  useEffect(() => {
    let cancelled = false
    let inFlightPoll = false

    const pollDelta = async () => {
      if (cancelled || inFlightPoll || document.visibilityState !== 'visible') return
      inFlightPoll = true
      try {
        const wantCounts = Date.now() - countsAskedAt.current >= COUNTS_EVERY_MS
        const sp = new URLSearchParams({ after: deltaCursor.current })
        if (wantCounts) sp.set('counts', '1')
        const res = await fetch(`/api/jobs/updates?${sp}`, { cache: 'no-store' })
        if (!res.ok) return
        const body = await res.json() as {
          checkedAt: string, jobs: Job[], truncated?: boolean, counts?: Record<ViewKey, number> | null,
        }
        if (cancelled) return
        if (body.jobs.length) {
          const known = new Set<string>()
          for (const row of jobsRef.current) for (const id of groupMemberIds(row)) known.add(id)
          const fresh = body.jobs.filter((j) => !known.has(j.id))
          deltaRef.current = [...deltaRef.current, ...body.jobs]
          updateJobs(current => overlayStatusMutations(
            mergeIncoming(current, body.jobs),
            statusLedger.current,
          ))
          if (expectedCounts.current) {
            const next = { ...expectedCounts.current }
            for (const j of fresh) for (const v of viewsOf(j.status, j.tier)) next[v] += 1
            expectedCounts.current = next
          }
        }
        deltaCursor.current = body.checkedAt
        setLastSynced(body.checkedAt)
        // The endpoint caps a response at 100 rows. A full page means a burst
        // it could not carry in one answer -- rare, and the one case where a
        // re-read is worth its cost rather than waiting for the interval.
        if (body.truncated) refreshNow()
        if (body.counts) {
          countsAskedAt.current = Date.now()
          const pending = [...statusLedger.current.values()].some((m) => m.phase === 'pending')
          const unexplained = expectedCounts.current !== null && !pending
            && VIEWS.some((v) => body.counts![v] !== expectedCounts.current![v])
          expectedCounts.current = { ...body.counts }
          setServerCounts(body.counts)
          if (unexplained && !body.truncated && Date.now() - lastRefresh.current >= RECONCILE_MIN_MS) {
            refreshNow()
          }
        }
      } catch {
        // A transient delta failure should not flash an error or disturb rows.
      } finally {
        inFlightPoll = false
      }
    }

    void pollDelta()
    const id = window.setInterval(() => { void pollDelta() }, DELTA_POLL_MS)
    return () => { cancelled = true; window.clearInterval(id) }
  }, [updateJobs, refreshNow])

  // Poll instead of subscribing: NEXT_PUBLIC_* is build-time-inlined and so
  // single-valued, which cannot work on a multi-tenant deployment.
  //
  // 30 MINUTES re-reads the current view's first page. Freshness is not what
  // this buys -- new rows arrive through the delta poll within 15 seconds.
  // What a re-read does is reconcile: a status changed on another device, a
  // row Reset back to new, a row older than the delta's lookback.
  /* The focus path is rate-limited to the same FULL_POLL_MS as the interval.
     On a phone it fires on every app switch, every lock and unlock, and
     every return from the browser's own UI. Rate-limiting rather than
     dropping the listener: coming back to the tab after longer than
     FULL_POLL_MS still refreshes immediately, and the delta's lookback
     (MAX_LOOKBACK_MS in app/api/jobs/updates/route.ts) is sized to cover any
     shorter absence. */
  useEffect(() => {
    const tick = () => { if (document.visibilityState === 'visible') refreshNow() }
    const onFocus = () => {
      if (document.visibilityState !== 'visible') return
      if (Date.now() - lastRefresh.current < FULL_POLL_MS) return
      refreshNow()
    }
    const id = setInterval(tick, FULL_POLL_MS)
    window.addEventListener('focus', onFocus)
    return () => { clearInterval(id); window.removeEventListener('focus', onFocus) }
  }, [refreshNow])

  // Sidebar numbers: the server's counts once the first poll has answered,
  // the held rows' counts until then (a lower bound for a partly loaded view).
  const localCounts = useMemo(() => {
    const c = Object.fromEntries(VIEWS.map((v) => [v, 0])) as Record<ViewKey, number>
    for (const j of jobs) for (const v of viewsOf(j.status, j.tier)) c[v] += 1
    return c
  }, [jobs])
  const counts = serverCounts ?? localCounts

  // A persona whose rows all land on one site (User A and User C are
  // LinkedIn-only scrapers) gets no Site dropdown: every option but one would
  // empty the table. Mirrors showSource below. Early-exit `some`, not a Set --
  // on the main persona this stops within the first few rows.
  const showSite = useMemo(() => {
    if (!jobs.length) return false
    const first = linkSite(jobs[0])
    return jobs.some(j => linkSite(j) !== first)
  }, [jobs])
  const showSource = useMemo(() => jobs.some(j => j.id.startsWith('ats:')), [jobs])

  const rows = useMemo(() => {
    // matchesSite parses a URL per row, so it sits after the cheap tests and
    // only runs on what survives them.
    const filtered = jobs.filter(j =>
      matchesView(j, view) && matchesRole(j, role) &&
      matchesSource(j, source) && matchesDate(j, date) && matchesStar(j, star)
    && matchesSite(j, site) && matchesSearch(j, search)
    )
    return sortJobs(filtered, sort, dir) as Grouped[]
  }, [jobs, view, role, source, site, date, star, search, sort, dir])

  // The optional-column rule: one implementation, three columns. Computed from
  // the CURRENT filtered set, so a persona with no resume variants (User A,
  // User C) simply never sees that column — no per-tenant branch.
  const cols = useMemo(() => visibleOptionalColumns(rows), [rows])

  const selected = useMemo(() => rows.find(j => j.id === selectedId) ?? null, [rows, selectedId])

  async function onStatus(id: string, status: Status) {
    setSaveError(null)
    const group = jobsRef.current.find(j => groupMemberIds(j).includes(id))
    const ids = group ? groupMemberIds(group) : [id]
    const before = { status: group?.status ?? 'new', tier: group?.tier ?? 'APPLY' } as const

    // The ref is updated before React paints the disabled controls, closing
    // the tiny double-click window where two writes for one group could race
    // and reach Supabase out of order.
    if (ids.some((memberId) => statusLedger.current.get(memberId)?.phase === 'pending')) return

    const mutation: StatusMutation = {
      mutationId: ++mutationSequence.current,
      ids,
      desiredStatus: status,
      previousStatus: group?.status ?? 'new',
      phase: 'pending',
    }
    ids.forEach((memberId) => statusLedger.current.set(memberId, mutation))
    setPendingIds(current => {
      const next = new Set(current)
      ids.forEach((memberId) => next.add(memberId))
      return next
    })
    updateJobs(current => applyGroupStatus(current, ids, status))

    const settlePending = () => setPendingIds(current => {
      const next = new Set(current)
      ids.forEach((memberId) => {
        if (statusLedger.current.get(memberId)?.phase !== 'pending') next.delete(memberId)
      })
      return next
    })

    try {
      const res = await fetch(`/api/jobs/${id}/status`, {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ status, ids }),
      })
      const body = await res.json().catch(() => null) as {
        error?: string
        updatedRows?: Array<{ id: string, status: Status }>
      } | null
      if (!res.ok) throw new Error(body?.error ?? `HTTP ${res.status}`)

      const actual = new Map((body?.updatedRows ?? []).map(row => [row.id, row.status]))
      if (ids.some((memberId) => actual.get(memberId) !== status)) {
        throw new Error('The database response did not confirm every duplicate')
      }

      // A newer mutation would own these ids. This should be unreachable
      // because pending controls are disabled, but retaining the sequence
      // check makes late network responses harmless.
      if (ids.some((memberId) => statusLedger.current.get(memberId)?.mutationId !== mutation.mutationId)) {
        return
      }
      const confirmed = { ...mutation, phase: 'confirmed' as const }
      ids.forEach((memberId) => statusLedger.current.set(memberId, confirmed))
      confirmedAt.current.set(mutation.mutationId, Date.now())
      settlePending()
      // Move the rows between sidebar counts now; the next counted poll will
      // say the same thing (or, if the server widened the write to siblings
      // the browser never held, a slightly different thing, which is exactly
      // the disagreement the reconcile re-read exists for).
      setServerCounts((c) => (c ? adjustCounts(c, before, status, ids.length) : c))
      if (expectedCounts.current) expectedCounts.current = adjustCounts(expectedCounts.current, before, status, ids.length)
      setStatsRows((rows) => (rows ? patchStats(rows, group, ids, status) : rows))
      setToast(TOASTS[status] ?? 'Updated')
      setTimeout(() => setToast(null), 1200)
    } catch (error) {
      // Roll back this group only, and only if this request is still its newest
      // mutation. One failed job can no longer resurrect other successful
      // actions by restoring a captured whole-list snapshot.
      if (ids.every((memberId) => statusLedger.current.get(memberId)?.mutationId === mutation.mutationId)) {
        ids.forEach((memberId) => statusLedger.current.delete(memberId))
        updateJobs(current => applyGroupStatus(current, ids, mutation.previousStatus))
      }
      settlePending()
      setSaveError(`Failed to save: ${error instanceof Error ? error.message : 'unknown error'}`)
    }
  }

  // Up/Down move between rows while the drawer is open, so a queue can be
  // triaged without touching the mouse.
  useEffect(() => {
    const h = (e: KeyboardEvent) => {
      if (e.key !== 'ArrowDown' && e.key !== 'ArrowUp') return
      const t = e.target as HTMLElement
      if (t.tagName === 'INPUT' || t.tagName === 'TEXTAREA') return
      if (!rows.length) return
      e.preventDefault()
      const i = rows.findIndex(j => j.id === selectedId)
      const next = e.key === 'ArrowDown'
        ? Math.min(i < 0 ? 0 : i + 1, rows.length - 1)
        : Math.max(i < 0 ? 0 : i - 1, 0)
      const id = rows[next].id
      patch({ job: id })
      document.querySelector<HTMLElement>(`[data-job-row="${CSS.escape(id)}"]`)
        ?.scrollIntoView({ block: 'nearest' })
    }
    window.addEventListener('keydown', h)
    return () => window.removeEventListener('keydown', h)
  }, [rows, selectedId, patch])

  const page = pagesRef.current[view]
  const hasMore = !!page?.next
  const loading = loadingViews.has(view)

  return (
    /* This must be a HEIGHT, not a minimum height. With min-h-screen the
       flex column grows to the full table, so [data-scroll-root] never
       overflows and JobTable's windowing silently renders the whole data set.
       .h-dvh supplies the 100vh -> 100dvh fallback used by the two drawers. */
    <div className="flex h-dvh overflow-hidden" style={{ background: 'var(--bg)' }}>
      <Sidebar
        view={view}
        counts={counts}
        onSelect={v => patch({ view: v, job: null })}
        personaLabel={personaLabel}
        personaSub={personaSub}
        onSignOut={async () => { await fetch('/api/auth/logout', { method: 'POST' }); router.push('/login'); router.refresh() }}
        open={navOpen}
        onClose={() => setNavOpen(false)}
      />

      <main className="flex-1 min-w-0 flex flex-col">
        <Toolbar
          search={search} onSearch={v => patch({ q: v })}
          role={role} onRole={v => patch({ role: v })}
          source={source} onSource={v => patch({ src: v })}
          site={site} onSite={v => patch({ site: v })}
          date={date} onDate={v => patch({ date: v })}
          star={star} onStar={v => patch({ star: v })}
          onRefresh={refreshNow}
          lastSynced={relativeTime(lastSynced)}
          showSource={showSource}
          showSite={showSite}
          onMenu={() => setNavOpen(true)}
        />

        {saveError && (
          <div style={{ padding: 'var(--s2) var(--s4)', fontSize: 'var(--text-data)', color: 'var(--danger)',
                        borderBottom: '1px solid var(--border)' }}>
            {saveError}
          </div>
        )}

        {showStats && <ApplicationStats rows={statsRows} />}

        <div data-scroll-root className="flex-1 overflow-y-auto" style={{ background: 'var(--bg-surface)' }}>
          <JobTable
            rows={rows}
            cols={cols}
            selectedId={selectedId}
            pendingIds={pendingIds}
            onSelect={id => patch({ job: id === selectedId ? null : id })}
            onStatus={onStatus}
            sort={sort}
            dir={dir}
            onSort={c => patch({ sort: c, dir: sort === c && dir === 'desc' ? 'asc' : 'desc' })}
            emptyMessage={EMPTY[view]}
            loading={loading}
            hasMore={hasMore}
            // Only the server's own count is worth printing, and only when the
            // visible rows are the whole view: with a filter on they are a
            // subset, and before the first poll the local count is just the
            // rows held. (Also keeps the server render and hydration identical:
            // the server never has counts.)
            total={needsFullView || !serverCounts ? undefined : serverCounts[view]}
            onNearEnd={() => { void loadPage(view, 'more') }}
          />
        </div>
      </main>

      {selected && (
        <JobDrawer
          job={selected}
          pending={groupMemberIds(selected).some(id => pendingIds.has(id))}
          onClose={() => patch({ job: null })}
          onStatus={onStatus}
        />
      )}

      {toast && (
        <div role="status" className="fixed left-1/2 -translate-x-1/2 z-50"
             style={{ // iOS Safari's bottom toolbar overlays ~50-90px, which is
                      // where this 1.2s confirmation was being painted — so
                      // Save/Dismiss appeared to do nothing on a phone.
                      bottom: 'calc(var(--s6) + env(safe-area-inset-bottom))',
                      padding: 'var(--s2) var(--s4)', fontSize: 'var(--text-data)',
                      color: 'var(--fg)', background: 'var(--bg-raised)',
                      border: '1px solid var(--border-strong)', borderRadius: 'var(--radius)' }}>
          {toast}
        </div>
      )}
    </div>
  )
}
