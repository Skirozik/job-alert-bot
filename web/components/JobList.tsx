'use client'

import { useState, useEffect, useLayoutEffect, useMemo, useCallback, useRef } from 'react'
import { useRouter, usePathname } from 'next/navigation'
import { Sidebar } from './Sidebar'
import { Toolbar } from './Toolbar'
import { JobTable } from './JobTable'
import { ApplicationStats } from './ApplicationStats'
import { JobDrawer } from './JobDrawer'
import type { Job, Status } from '@/types/job'
import { APPLIED_OR_LATER } from '@/types/job'
import { applyChanges, byNewest, foldByCluster, groupNearDuplicates, type Grouped } from '@/lib/dupes'
import {
  applyGroupStatus, groupMemberIds, overlayStatusMutations, type StatusMutation,
} from '@/lib/statusMutations'
import {
  matchesView, matchesRole, matchesSource, matchesSite, matchesDate, matchesSearch,
  linkSite, visibleOptionalColumns, sortJobs, relativeTime, SITE_FILTERS,
  type ViewKey, type RoleFilter, type SourceFilter, type SiteFilter, type DateFilter,
  type SortKey, type SortDir,
} from '@/lib/jobView'
import { matchesStar, type StarFilter } from '@/lib/goldStar'
import { VIEWS, viewsOf, adjustCounts, countsFromRows, FIRST_PAGE, type Cursor, type CountRow } from '@/lib/viewQuery'
import {
  REPLICA_VERSION, SNAPSHOT_PAGE, snapshotOrder, recentUnclustered, splitChanges, localCountRows,
  countsMatch, statsFrom, isUsable, cursorMode,
  type ReplicaSnapshot, type PersonaInfo, type Change, type FeedMode,
} from '@/lib/replicaState'
import { readReplica, writeReplica, clearReplica } from '@/lib/replicaStore'

/* ── The browser is a replica ─────────────────────────────────────────────
   It holds the whole working set (every row the dashboard can show, about
   8k, as duplicate groups) and keeps it current by replaying the server's
   change log from a cursor. Open: read the last snapshot from IndexedDB and
   paint, then ask what changed. No snapshot: fetch one page of the view on
   screen, paint, and stream the rest of the working set behind it. After
   that, every view, filter, search, sort and count is a local operation, and
   the only thing the server is ever asked is "what changed since <cursor>".

   Cadence.
   15 s     the change poll (an idle answer is ~60 bytes)
   1 h      integrity check: the server's counts against the replica's; two
            misses five minutes apart rebuild the replica from a snapshot
   24 h     a project WITHOUT the change feed (polling by found_at, which only
            sees new rows) rebuilds daily to pick up everything else
   7 d      a stored snapshot older than this is not trusted on open
   1.5 s    debounce before a changed replica is written back to IndexedDB */
const POLL_MS = 15_000
const VERIFY_EVERY_MS = 60 * 60_000
const VERIFY_RETRY_MS = 5 * 60_000
const FOUND_AT_REBUILD_MS = 24 * 60 * 60_000
const PERSIST_DEBOUNCE_MS = 1_500
const MAX_BATCHES_PER_POLL = 20
const BOOT_RETRY_MS = 10_000
// How long a confirmed status write keeps overriding what the server says
// for its rows. The feed echoes the write within one poll; this covers an
// answer that was already in flight when the click happened.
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

/* ── View state ───────────────────────────────────────────────────────────
   LOCAL STATE is the source of truth; the URL is a mirror written after the
   fact. It used to be the other way round, reading every filter out of
   useSearchParams() on each render, and that produced a race: a click on
   "Dismissed" could land on ?view=to-apply because a slow in-flight router
   response for the previous view resolved after the newer one and
   overwrote it. Rendering off local state cannot race -- the click applies
   synchronously and the URL catches up.

   The URL still round-trips: it seeds the state before the first paint and
   is re-read on popstate, so bookmarks and the back button work as before.
   It is read from window.location, not useSearchParams(), because the page
   is now a static shell and useSearchParams would force it dynamic. */
type ViewState = {
  view: ViewKey; q: string; role: RoleFilter; src: SourceFilter; site: SiteFilter
  date: DateFilter; star: StarFilter; sort: SortKey; dir: SortDir; job: string | null
}

const DEFAULTS: ViewState = {
  view: 'to-apply', q: '', role: 'all', src: 'all', site: 'all', date: 'all', star: 'all',
  sort: 'found_at', dir: 'desc', job: null,
}

const readUrl = (sp: URLSearchParams): ViewState => ({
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
})

// Runs before the first paint in the browser; a no-op during the static
// render, where there is no URL to read and nothing to paint.
const useClientLayoutEffect = typeof window === 'undefined' ? useEffect : useLayoutEffect

type Phase = 'booting' | 'syncing' | 'live'

type SnapshotBody = {
  view: ViewKey; rows: Job[]; next: Cursor | null
  cursor?: string | null; counts?: CountRow[] | null; persona?: PersonaInfo; clusterColumn?: boolean
}
type ChangesBody = { reset?: boolean; cursor: string; rows: Change[]; more: boolean; counts?: CountRow[] | null }

export function JobList() {
  const router = useRouter()
  const pathname = usePathname()

  /* ── The replica ──────────────────────────────────────────────────────
     groupsRef is the server's truth as this browser last knew it. Every
     render composes from it (plus the local status ledger); every change
     goes through it; it is what gets written to IndexedDB. */
  const groupsRef = useRef<Grouped[]>([])
  const cursorRef = useRef<string | null>(null)
  const modeRef = useRef<FeedMode>('feed')
  const personaRef = useRef<PersonaInfo | null>(null)
  const clusterModeRef = useRef(false)
  const completeRef = useRef(false)
  const syncedAtRef = useRef(0)
  // Raw rows while a snapshot streams in; regrouped as each page lands.
  const rawBoot = useRef(new Map<string, Job>())
  // Bumped when a rebuild starts, so a snapshot or poll from before it
  // cannot write into the new replica.
  const bootGen = useRef(0)
  const pollBusy = useRef(false)
  const persistTimer = useRef<number | null>(null)
  // The integrity check starts its clock at mount, so the boot poll -- the
  // one that makes the replica current -- carries no counts request. The
  // counts view costs about a second cold (measured 2026-12-08: 1,142 ms, then
  // 28 ms), and the first hour's drift risk is nil: the replica was just built
  // or just verified.
  const lastVerify = useRef(Date.now())
  const verifyMisses = useRef(0)
  const bootstrapRef = useRef<() => Promise<void>>()
  const pollRef = useRef<(force?: boolean) => Promise<void>>()
  // The first poll after boot is when the replica is CURRENT, not merely
  // loaded; Vitals.tsx closes its measurement after it. Marked once.
  const firstPollMarked = useRef(false)

  const [phase, setPhase] = useState<Phase>('booting')
  const [doneViews, setDoneViews] = useState<ReadonlySet<ViewKey>>(() => new Set())
  const [heldRows, setHeldRows] = useState(0)
  const [persona, setPersona] = useState<PersonaInfo | null>(null)
  // The server's counts, shown only while a snapshot is still streaming.
  // Once the replica is complete the counts ARE the replica's.
  const [serverCounts, setServerCounts] = useState<Record<ViewKey, number> | null>(null)

  const [jobs, setJobs] = useState<Grouped[]>([])
  const jobsRef = useRef<Grouped[]>([])
  const statusLedger = useRef(new Map<string, StatusMutation>())
  const confirmedAt = useRef(new Map<number, number>())
  const mutationSequence = useRef(0)
  const [pendingIds, setPendingIds] = useState<Set<string>>(() => new Set())
  /* Mobile nav. Lives here rather than in Sidebar because the toggle that
     opens it sits in the Toolbar -- two siblings, so the state has to be
     above both. Always false on desktop, where Sidebar ignores it. */
  const [navOpen, setNavOpen] = useState(false)
  const [toast, setToast] = useState<string | null>(null)
  const [saveError, setSaveError] = useState<string | null>(null)
  const [lastSynced, setLastSynced] = useState<string | null>(null)

  // Every producer of client job state goes through one synchronous ref. This
  // prevents two rapid actions from both reading the same pre-click render and
  // lets async responses reconcile against the newest local list.
  const updateJobs = useCallback((updater: (current: Grouped[]) => Grouped[]) => {
    const next = updater(jobsRef.current)
    jobsRef.current = next
    setJobs(next)
  }, [])

  const pruneLedger = useCallback(() => {
    const cutoff = Date.now() - LEDGER_TTL_MS
    statusLedger.current.forEach((m, id) => {
      if (m.phase === 'confirmed' && (confirmedAt.current.get(m.mutationId) ?? Infinity) < cutoff) {
        statusLedger.current.delete(id)
      }
    })
  }, [])

  /* What the table renders: the replica with the local status ledger on top.
     The ledger is the only client-side state that is not the server's; it
     exists so a click shows instantly and survives an answer that was
     already in flight when it happened. */
  const compose = useCallback((): Grouped[] => {
    pruneLedger()
    return overlayStatusMutations(groupsRef.current, statusLedger.current)
  }, [pruneLedger])

  /* Raw rows -> groups, once per snapshot page. With a resolver (cluster_id
     on the rows) this is an O(n) fold plus a match over the few rows the
     resolver has not reached yet. Without one it is the full pairwise
     matcher, which is why projects without the resolver boot slower. */
  const derive = useCallback((rows: Job[]): Grouped[] => {
    if (!clusterModeRef.current) return groupNearDuplicates([...rows].sort(byNewest))
    const folded = foldByCluster(rows)
    const recent = recentUnclustered(rows, Date.now())
    return recent.length ? applyChanges(folded, recent, []) : folded
  }, [])

  /* ── Persistence ──────────────────────────────────────────────────────── */
  const persistNow = useCallback(async () => {
    if (persistTimer.current) { window.clearTimeout(persistTimer.current); persistTimer.current = null }
    if (!completeRef.current || !cursorRef.current || !personaRef.current) return
    const snap: ReplicaSnapshot = {
      version: REPLICA_VERSION, savedAt: Date.now(), syncedAt: syncedAtRef.current,
      persona: personaRef.current, mode: modeRef.current, cursor: cursorRef.current,
      clusterMode: clusterModeRef.current, groups: groupsRef.current,
    }
    await writeReplica(snap)
  }, [])

  const persistSoon = useCallback(() => {
    if (persistTimer.current) window.clearTimeout(persistTimer.current)
    persistTimer.current = window.setTimeout(() => { void persistNow() }, PERSIST_DEBOUNCE_MS)
  }, [persistNow])

  /* ── View state ───────────────────────────────────────────────────────── */
  const [st, setSt] = useState<ViewState>(DEFAULTS)
  const [urlReady, setUrlReady] = useState(false)
  const { view, q: search, role, src: source, site, date, star, sort, dir, job: selectedId } = st
  const patch = useCallback((p: Partial<ViewState>) => setSt(prev => ({ ...prev, ...p })), [])

  useClientLayoutEffect(() => {
    setSt(readUrl(new URLSearchParams(window.location.search)))
    setUrlReady(true)
  }, [])

  // Mirror state -> URL with history.replaceState, NOT router.replace().
  // router.replace() triggers a Next server round-trip on every click; with
  // 2262 rows mounted that queued behind the render and the address bar lagged
  // 7.2s, so copying the URL straight after a click gave the previous view.
  // Nothing here needs the server -- the URL is purely a bookmark -- so this
  // writes it synchronously instead. Not before the URL has been read, or the
  // defaults would overwrite the bookmark being opened.
  useEffect(() => {
    if (!urlReady) return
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
  }, [st, pathname, urlReady])

  // Back/forward: re-seed local state from whatever the browser restored.
  useEffect(() => {
    const h = () => setSt(readUrl(new URLSearchParams(window.location.search)))
    window.addEventListener('popstate', h)
    return () => window.removeEventListener('popstate', h)
  }, [])

  const viewRef = useRef(view)
  useEffect(() => { viewRef.current = view }, [view])

  /* ── Snapshot: build the replica from the server ──────────────────────── */
  const bootstrap = useCallback(async () => {
    const gen = ++bootGen.current
    const alive = () => gen === bootGen.current
    completeRef.current = false
    rawBoot.current.clear()
    setDoneViews(new Set())
    setHeldRows(0)
    setPhase('syncing')
    try {
      // The view on screen first, as one small page so something paints,
      // then the rest of it, then every other view, 999 rows at a time. The
      // first request waits on nothing but its page; the server's counts for
      // the sidebar ride on the second.
      let first = true
      let countsAsked = false
      for (const v of snapshotOrder(viewRef.current)) {
        let before: Cursor | null = null
        do {
          const sp = new URLSearchParams({ view: v, limit: String(first ? FIRST_PAGE : SNAPSHOT_PAGE) })
          if (before) { sp.set('before', before.found_at); sp.set('beforeId', before.id) }
          if (first) sp.set('start', '1')
          else if (!countsAsked) { sp.set('counts', '1'); countsAsked = true }
          const res = await fetch(`/api/jobs/snapshot?${sp}`, { cache: 'no-store' })
          if (!res.ok) throw new Error(`HTTP ${res.status}`)
          const body = await res.json() as SnapshotBody
          if (!alive()) return
          if (first) {
            first = false
            if (!body.persona || !body.cursor) throw new Error('incomplete snapshot header')
            if (personaRef.current && personaRef.current.id !== body.persona.id) {
              // The session is someone else's than the stored snapshot was.
              await clearReplica()
            }
            personaRef.current = body.persona
            setPersona(body.persona)
            // Captured by the server BEFORE it read any row, so a change that
            // lands while the snapshot streams is replayed by the first poll.
            cursorRef.current = body.cursor
            modeRef.current = cursorMode(body.cursor) ?? 'feed'
            clusterModeRef.current = !!body.clusterColumn
          }
          if (body.counts) setServerCounts(countsFromRows(body.counts))
          for (const r of body.rows) rawBoot.current.set(r.id, r)
          groupsRef.current = derive([...rawBoot.current.values()])
          setHeldRows(rawBoot.current.size)
          updateJobs(() => compose())
          before = body.next
        } while (before)
        setDoneViews((s) => new Set([...s, v]))
      }
      if (!alive()) return
      completeRef.current = true
      syncedAtRef.current = Date.now()
      rawBoot.current.clear()
      setServerCounts(null)
      setPhase('live')
      setLastSynced(new Date().toISOString())
      setSaveError((e) => (e?.startsWith('Could not load') ? null : e))
      performance.mark('dash:synced')
      void persistNow()
      void pollRef.current?.(true)
    } catch (err) {
      if (!alive()) return
      setSaveError(`Could not load jobs: ${err instanceof Error ? err.message : 'unknown error'}`)
      window.setTimeout(() => { if (alive()) void bootstrapRef.current?.() }, BOOT_RETRY_MS)
    }
  }, [compose, derive, persistNow, updateJobs])
  bootstrapRef.current = bootstrap

  /* ── Poll: replay the change log ──────────────────────────────────────── */
  const markPolled = useCallback((detail: Record<string, unknown>) => {
    if (firstPollMarked.current) return
    firstPollMarked.current = true
    try { performance.mark('dash:polled', { detail }) } catch { performance.mark('dash:polled') }
  }, [])

  const poll = useCallback(async (force = false) => {
    if (!completeRef.current || !cursorRef.current || pollBusy.current) return
    if (!force && document.visibilityState !== 'visible') return
    pollBusy.current = true
    const gen = bootGen.current
    const alive = () => gen === bootGen.current && completeRef.current
    let applied = 0, dropped = 0
    try {
      let verify = Date.now() - lastVerify.current >= (verifyMisses.current ? VERIFY_RETRY_MS : VERIFY_EVERY_MS)
      for (let batch = 0; batch < MAX_BATCHES_PER_POLL; batch++) {
        const sp = new URLSearchParams({ cursor: cursorRef.current! })
        if (verify) sp.set('counts', '1')
        const res = await fetch(`/api/jobs/changes?${sp}`, { cache: 'no-store' })
        if (!res.ok) { markPolled({ ok: false, status: res.status }); return }
        const body = await res.json() as ChangesBody
        if (!alive()) return
        if (body.reset) { void bootstrapRef.current?.(); return }
        const { upserts, removed } = splitChanges(body.rows ?? [])
        if (upserts.length || removed.length) {
          applied += upserts.length
          dropped += removed.length
          groupsRef.current = applyChanges(groupsRef.current, upserts, removed)
          updateJobs(() => compose())
        }
        cursorRef.current = body.cursor
        // The integrity check compares only once the replica is caught up;
        // mid-burst, the two are expected to differ.
        if (verify && body.counts !== undefined) {
          verify = false
          if (!body.more && body.counts) {
            lastVerify.current = Date.now()
            if (countsMatch(localCountRows(groupsRef.current), body.counts)) {
              verifyMisses.current = 0
            } else if (++verifyMisses.current >= 2) {
              verifyMisses.current = 0
              try {
                navigator.sendBeacon('/api/vitals', new Blob([JSON.stringify({
                  drift: true, local: localCountRows(groupsRef.current), server: body.counts,
                })], { type: 'application/json' }))
              } catch { /* the rebuild is what matters */ }
              void bootstrapRef.current?.()
              return
            }
          }
        }
        if (!body.more) break
      }
      setLastSynced(new Date().toISOString())
      markPolled({ ok: true, rows: applied, removed: dropped })
      persistSoon()
    } catch {
      // A transient failure should not flash an error or disturb rows; the
      // next tick retries from the same cursor.
      markPolled({ ok: false })
    } finally {
      pollBusy.current = false
    }
  }, [compose, markPolled, persistSoon, updateJobs])
  pollRef.current = poll

  /* ── Boot ─────────────────────────────────────────────────────────────── */
  useEffect(() => {
    let cancelled = false
    void (async () => {
      const snap = await readReplica()
      if (cancelled) return
      const now = Date.now()
      if (isUsable(snap, now)) {
        performance.mark('dash:replica:hit')
        groupsRef.current = snap.groups
        cursorRef.current = snap.cursor
        modeRef.current = snap.mode
        personaRef.current = snap.persona
        clusterModeRef.current = snap.clusterMode
        syncedAtRef.current = snap.syncedAt ?? snap.savedAt
        completeRef.current = true
        setPersona(snap.persona)
        setLastSynced(new Date(snap.savedAt).toISOString())
        updateJobs(() => compose())
        setPhase('live')
        // The replica is complete the moment it is read; the poll below only
        // brings it current. (Measured hit, 2026-12-08: painted at 459 ms.)
        performance.mark('dash:synced')
        if (snap.mode === 'found_at' && now - syncedAtRef.current > FOUND_AT_REBUILD_MS) void bootstrap()
        else void poll(true)
      } else {
        performance.mark('dash:replica:miss')
        void bootstrap()
      }
    })()
    return () => { cancelled = true }
  }, [bootstrap, compose, poll, updateJobs])

  // The first moment rows (or a confirmed empty view) are on screen.
  const painted = useRef(false)
  useEffect(() => {
    if (painted.current || (!jobs.length && phase !== 'live')) return
    painted.current = true
    performance.mark('dash:painted')
  }, [jobs, phase])

  // The poll, and what a tab does when it is hidden and shown again.
  useEffect(() => {
    const stale = () => modeRef.current === 'found_at' && completeRef.current
      && Date.now() - syncedAtRef.current > FOUND_AT_REBUILD_MS
    const onVisibility = () => {
      if (document.visibilityState !== 'visible') { void persistNow(); return }
      if (stale()) void bootstrap()
      else void poll()
    }
    const onPageHide = () => { void persistNow() }
    document.addEventListener('visibilitychange', onVisibility)
    window.addEventListener('pagehide', onPageHide)
    const tick = window.setInterval(() => { void poll() }, POLL_MS)
    const daily = window.setInterval(() => { if (stale()) void bootstrap() }, 10 * 60_000)
    return () => {
      document.removeEventListener('visibilitychange', onVisibility)
      window.removeEventListener('pagehide', onPageHide)
      window.clearInterval(tick)
      window.clearInterval(daily)
    }
  }, [poll, bootstrap, persistNow])

  const refreshNow = useCallback(() => { void poll(true) }, [poll])

  /* ── Derived ──────────────────────────────────────────────────────────── */

  // Sidebar numbers. Once the replica is complete they are simply how many
  // groups each view holds -- the same rows the table shows, so they cannot
  // disagree with it. While a snapshot streams, the server's counts stand in.
  const localCounts = useMemo(() => {
    const c = Object.fromEntries(VIEWS.map((v) => [v, 0])) as Record<ViewKey, number>
    for (const j of jobs) for (const v of viewsOf(j.status, j.tier)) c[v] += 1
    return c
  }, [jobs])
  const counts: Partial<Record<ViewKey, number>> =
    phase === 'live' ? localCounts : phase === 'syncing' ? (serverCounts ?? localCounts) : {}

  // The stats block reads every application ever sent; the replica holds
  // them all, so this is a fold, complete once the first sync finishes.
  const showStats = TRACKING_VIEWS.includes(view)
  const statsRows = useMemo(
    () => (showStats && phase === 'live' ? statsFrom(jobs, APPLIED_OR_LATER) : null),
    [jobs, phase, showStats],
  )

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
  // User C) simply never sees that column -- no per-tenant branch.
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
      // The server confirmed it, so the replica says it too, and a reload in
      // the next few seconds shows it before the feed has echoed it. If a
      // snapshot is still streaming, the raw rows are patched as well so the
      // next page's regroup does not revert it.
      groupsRef.current = applyGroupStatus(groupsRef.current, ids, status)
      for (const memberId of ids) {
        const raw = rawBoot.current.get(memberId)
        if (raw) rawBoot.current.set(memberId, { ...raw, status })
      }
      setServerCounts((c) => (c ? adjustCounts(c, before, status, ids.length) : c))
      persistSoon()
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

  // While a snapshot streams, a view is complete once its pages are in.
  const viewDone = (v: ViewKey) =>
    v === 'my-list' ? doneViews.has('to-apply') && doneViews.has('caveat') : doneViews.has(v)
  const filtered = !!search.trim() || role !== 'all' || source !== 'all' || site !== 'all'
    || date !== 'all' || star !== 'all'
  const loading = phase !== 'live' && !viewDone(view)
  const syncLabel = phase === 'live'
    ? `Synced ${relativeTime(lastSynced ?? new Date().toISOString())}`
    : phase === 'syncing' ? `Syncing ${heldRows.toLocaleString('en-US')} rows` : 'Loading…'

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
        personaLabel={persona?.label}
        personaSub={persona?.username}
        onSignOut={async () => {
          // Stop anything in flight from writing the replica back after it
          // is cleared: it is this person's data and the next session may
          // not be theirs.
          bootGen.current += 1
          completeRef.current = false
          await clearReplica()
          await fetch('/api/auth/logout', { method: 'POST' })
          router.push('/login')
          router.refresh()
        }}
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
          syncLabel={syncLabel}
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
            // Only while a snapshot streams and nothing is filtered: the
            // server's count against the rows that have arrived so far.
            total={phase === 'syncing' && !filtered && serverCounts ? serverCounts[view] : undefined}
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
                      // where this 1.2s confirmation was being painted -- so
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
