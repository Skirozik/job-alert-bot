'use client'

import { useState, useEffect, useRef } from 'react'
import { CompanyLogo } from './CompanyLogo'
import type { Job, Status } from '@/types/job'
import type { Grouped } from '@/lib/dupes'
import { hasPendingMutation } from '@/lib/statusMutations'
import {
  compactSalary, splitLocations, relativeTime, fullTimestamp, isDirect, applicationHref,
  type SortKey, type SortDir, type OptionalCol,
} from '@/lib/jobView'
import {
  IconApplyFilled, IconApplyOutline, IconApplied, IconSave, IconDismiss,
  IconReset, IconBolt, IconChevron, IconStar,
} from './icons'
import { isStarred } from '@/lib/goldStar'
import { preferredStart, START_LABEL } from '@/lib/termPref'
import { useIsMobile } from '@/lib/useMediaQuery'

const TIER_BAR: Record<string, string> = {
  APPLY: 'var(--tier-clean)', APPLY_CAVEAT: 'var(--tier-caveat)', INELIGIBLE: 'var(--tier-inelig)',
}

function IconBtn({
  label, onClick, disabled, children,
}: { label: string; onClick: (e: React.MouseEvent) => void; disabled?: boolean; children: React.ReactNode }) {
  return (
    <button
      onClick={onClick}
      disabled={disabled}
      title={label}
      aria-label={label}
      className="tap flex items-center justify-center shrink-0"
      style={{
        // 24px is a mouse target. .tap raises it to 44x44 under the mobile
        // breakpoint, where these are the row's only touchable controls.
        width: 24, height: 24, borderRadius: 'var(--radius)',
        color: 'var(--fg-subtle)', opacity: disabled ? 0.3 : 1,
        cursor: disabled ? 'default' : 'pointer',
      }}
    >
      {children}
    </button>
  )
}

function SortHead({
  label, col, sort, dir, onSort, style,
}: {
  label: string; col?: SortKey; sort: SortKey; dir: SortDir
  onSort: (c: SortKey) => void; style: React.CSSProperties
}) {
  const active = col && sort === col
  return (
    <div style={style} className="flex items-center gap-1 select-none">
      {col ? (
        <button
          onClick={() => onSort(col)}
          className="flex items-center gap-1"
          style={{ color: active ? 'var(--fg)' : 'var(--fg-subtle)', fontSize: 'var(--text-meta)' }}
          aria-sort={active ? (dir === 'asc' ? 'ascending' : 'descending') : 'none'}
        >
          {label}
          {active && <IconChevron dir={dir === 'asc' ? 'up' : 'down'} />}
        </button>
      ) : (
        <span style={{ color: 'var(--fg-subtle)', fontSize: 'var(--text-meta)' }}>{label}</span>
      )}
    </div>
  )
}

export function JobTable({
  rows, cols, selectedId, pendingIds, onSelect, onStatus, sort, dir, onSort, emptyMessage,
  loading = false, hasMore = false, total, onNearEnd,
}: {
  rows: Grouped[]
  cols: Record<OptionalCol, boolean>
  selectedId: string | null
  pendingIds: ReadonlySet<string>
  onSelect: (id: string) => void
  onStatus: (id: string, s: Status) => void
  sort: SortKey; dir: SortDir; onSort: (c: SortKey) => void
  emptyMessage: string
  /** A page of this view is on its way. */
  loading?: boolean
  /** The view has rows older than the ones held; scrolling near the end asks
   *  for them through onNearEnd. */
  hasMore?: boolean
  /** The server's count for the view, for the "N of M" footer. Omitted when
   *  a filter is on, because the visible rows are then a subset. */
  total?: number
  onNearEnd?: () => void
}) {
  const isMobile = useIsMobile()
  // Refs so the scroll listener below never has to be re-bound when these
  // change; it reads them at scroll time.
  const onNearEndRef = useRef(onNearEnd)
  onNearEndRef.current = onNearEnd
  const hasMoreRef = useRef(hasMore)
  hasMoreRef.current = hasMore

  // Fixed column widths per the spec; Role takes the remainder.
  const W = {
    company: '200px',
    role: 'minmax(0,1fr)',
    location: '160px',
    source: cols.source ? '90px' : '0px',
    salary: cols.salary ? '90px' : '0px',
    resume: cols.resume ? '120px' : '0px',
    found: '110px',
    actions: '120px',
  }
  /* Desktop is eight columns. Their fixed tracks alone total 590px — 890px
     once the optional ones are on — so on a 390px screen the row cannot be
     narrowed, only overflowed, and html{overflow-x:hidden} turns that
     overflow into permanently unreachable content rather than a scrollbar.

     Mobile therefore uses a different SHAPE, not a squeezed version of the
     same one: two columns and three rows, with each cell placed explicitly
     below. Same DOM, same order, same components — only the placement
     changes, so nothing here needs a parallel mobile component to drift out
     of sync with this one. */
  const grid = isMobile
    ? 'minmax(0,1fr) auto'
    : [W.company, W.role, W.location, W.source, W.salary, W.resume, W.found, W.actions].join(' ')

  /* Windowing. "All postings" mounted all 2262 rows: 76,545 DOM nodes, a
     99,592px document and 3.25s to render, well past the ~15,000 nodes where
     Chrome degrades. Rows are a FIXED height per breakpoint, which makes the
     visible slice pure arithmetic — no measurement pass, no library.
     Everything above and below is replaced by a single spacer div, so scroll
     height and scrollbar position stay exact.

     ROW_PX must equal the rendered row height + the 1px divider, and must
     agree with --row-h in globals.css at the same breakpoint. Desktop 44+1;
     mobile 96+1 for the three stacked lines. Get this wrong and the list does
     not look mis-sized — the scroll position drifts and rows vanish, which is
     a much harder bug to recognise. This is also why the mobile row pins
     gridTemplateRows instead of letting content size it: a title that wrapped
     to two lines would silently break the arithmetic. */
  const ROW_PX = isMobile ? 97 : 45
  const OVERSCAN = 8
  const scrollRef = useRef<HTMLElement | null>(null)
  const [range, setRange] = useState({ start: 0, end: 60 })

  useEffect(() => {
    // The scroll container is the ancestor that actually overflows.
    const el = (scrollRef.current?.closest('[data-scroll-root]') as HTMLElement) ?? null
    const recompute = () => {
      const top = el ? el.scrollTop : 0
      const h = el ? el.clientHeight : 800
      const start = Math.max(0, Math.floor(top / ROW_PX) - OVERSCAN)
      const end = Math.min(rows.length, Math.ceil((top + h) / ROW_PX) + OVERSCAN)
      setRange(prev => (prev.start === start && prev.end === end ? prev : { start, end }))
      // The window has reached the last held rows and the view has older
      // ones: ask for the next page. The caller ignores repeats while one
      // is in flight, and a page landing changes rows.length, which re-runs
      // this and asks again if the user is still at the bottom.
      if (hasMoreRef.current && end >= rows.length - OVERSCAN) onNearEndRef.current?.()
    }
    recompute()
    el?.addEventListener('scroll', recompute, { passive: true })
    window.addEventListener('resize', recompute)
    return () => { el?.removeEventListener('scroll', recompute); window.removeEventListener('resize', recompute) }
    // ROW_PX is a dependency, not a constant: it changes when the breakpoint
    // is crossed (rotation, desktop window resize). Without it here the
    // window keeps computing against the previous layout's row height and
    // the visible slice silently stops matching the scroll offset.
  }, [rows.length, ROW_PX])

  const visible = rows.slice(range.start, range.end)
  const padTop = range.start * ROW_PX
  const padBottom = Math.max(0, (rows.length - range.end) * ROW_PX)
  const cell: React.CSSProperties = { padding: '0 var(--s3)', minWidth: 0 }

  if (!rows.length) {
    return (
      <div style={{ padding: 'var(--s8) var(--s4)', fontSize: 'var(--text-data)', color: 'var(--fg-subtle)' }}>
        {loading || hasMore ? 'Loading…' : emptyMessage}
      </div>
    )
  }

  return (
    <div role="table" aria-label="Jobs" ref={scrollRef as any}>
      {/* Header. 28px so it costs as little vertical space as possible.
          Dropped entirely on mobile: column headers describe columns, and
          there are no columns there — a stacked row makes them meaningless
          labels sitting above content they no longer align with. Sorting
          stays reachable, since the sort controls are these same headers on
          desktop and the mobile list keeps the sort applied from the URL. */}
      {!isMobile && (
      <div
        role="row"
        className="grid sticky top-0 z-10 items-center"
        style={{
          gridTemplateColumns: grid, height: 24,
          background: 'var(--bg)', borderBottom: '1px solid var(--border)',
          paddingLeft: 3, // matches the tier bar so headers line up with cells
        }}
      >
        <SortHead label="Company"    col="company"  sort={sort} dir={dir} onSort={onSort} style={cell} />
        <SortHead label="Role"       col="title"    sort={sort} dir={dir} onSort={onSort} style={cell} />
        <SortHead label="Location"   col="location" sort={sort} dir={dir} onSort={onSort} style={cell} />
        {cols.source && <SortHead label="Source" sort={sort} dir={dir} onSort={onSort} style={cell} />}
        {cols.salary && <SortHead label="Salary" col="salary" sort={sort} dir={dir} onSort={onSort} style={{ ...cell, textAlign: 'right' }} />}
        {cols.resume && <SortHead label="Resume" sort={sort} dir={dir} onSort={onSort} style={cell} />}
        <SortHead label="Discovered" col="found_at" sort={sort} dir={dir} onSort={onSort} style={cell} />
        <span />
      </div>
      )}

      {padTop > 0 && <div style={{ height: padTop }} aria-hidden />}
      {visible.map(job => {
        const locs = splitLocations(job.location)
        const status = job.status ?? 'new'
        const easy = job.is_easy_apply
        const applyHref = applicationHref(job)
        const inelig = job.tier === 'INELIGIBLE'
        const starred = isStarred(job)
        const start = preferredStart(job)
        const pending = hasPendingMutation(job, pendingIds)
        // Muted FOREGROUND, not an opacity filter — 40% opacity on a dark
        // theme is close to unreadable, and these rows still need to be
        // readable when deliberately opened.
        const fg = inelig ? 'var(--fg-dim)' : 'var(--fg)'
        const fgMuted = inelig ? 'var(--fg-dim)' : 'var(--fg-muted)'

        return (
          <div
            key={job.id}
            role="row"
            tabIndex={0}
            data-selected={selectedId === job.id}
            data-job-row={job.id}
            onClick={() => onSelect(job.id)}
            onKeyDown={e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); onSelect(job.id) } }}
            className={isMobile
              ? 'row-hit grid cursor-default'
              : 'row-hit grid items-center cursor-default'}
            style={{
              gridTemplateColumns: grid,
              height: 'var(--row-h)',
              borderBottom: '1px solid var(--border)',
              borderLeft: `3px solid ${TIER_BAR[job.tier] ?? 'transparent'}`,
              ...(isMobile ? {
                // 3 lines: identity / role / meta+actions. Fixed rows rather
                // than auto, so the height stays exactly --row-h and ROW_PX
                // above stays true no matter how long a title is.
                gridTemplateRows: '20px 22px 44px',
                alignItems: 'center',
                columnGap: 'var(--s2)',
                padding: '4px var(--s3) 4px var(--s2)',
              } : null),
            }}
          >
            {/* Company */}
            <div style={{ ...cell, ...(isMobile ? { gridColumn: 1, gridRow: 1, padding: 0 } : null) }}
                 className="flex items-center gap-2 min-w-0">
              <CompanyLogo src={job.logo_url} company={job.company} />
              <span className="truncate" style={{ color: fg }} title={job.company}>{job.company}</span>
              {status === 'new' && (
                <span aria-label="New" title="New" className="shrink-0"
                      style={{ width: 5, height: 5, borderRadius: '50%', background: 'var(--status-new)' }} />
              )}
              {/* The company cell is the only place with slack in BOTH layouts,
                  and the New dot is the precedent: a shrink-0 sibling that costs
                  the company name some truncation. No new column or grid row is
                  available -- row height is pinned in three coupled places
                  (--row-h twice, ROW_PX here) and the mobile grid already spends
                  95px of its 96px box. */}
              {starred && (
                <span aria-label="Worth a custom resume"
                      title="Gold star — worth writing a custom resume for"
                      className="shrink-0 flex items-center"
                      style={{ color: 'var(--star)' }}>
                  <IconStar />
                </span>
              )}
              {/* Spring / January start: a word, not a second icon, so it is
                  never mistaken for the star. Same shrink-0 sibling idiom. */}
              {start && !inelig && (
                <span aria-label={START_LABEL[start]} title={START_LABEL[start]}
                      className="shrink-0"
                      style={{ fontSize: 'var(--text-meta)', color: 'var(--accent)',
                               letterSpacing: '0.04em', textTransform: 'uppercase' }}>
                  {start === 'january' ? 'Jan' : 'Spring'}
                </span>
              )}
            </div>

            {/* Role — truncates, full title in the tooltip.
                Spans both columns on mobile: the title is the thing being
                scanned for, so it gets the full width rather than sharing a
                line with metadata. */}
            <div style={{ ...cell, ...(isMobile ? { gridColumn: '1 / -1', gridRow: 2, padding: 0 } : null) }}>
              <span className="block truncate"
                    style={{ color: fg, fontWeight: isMobile ? 500 : undefined }}
                    title={job.title}>{job.title}</span>
            </div>

            {/* Location — first + overflow count, full list in the drawer */}
            <div style={{ ...cell, ...(isMobile ? { gridColumn: 1, gridRow: 3, padding: 0 } : null) }}
                 className="flex items-center gap-1 min-w-0">
              <span className="truncate" style={{ color: fgMuted }} title={locs.join(' · ')}>
                {locs[0] ?? '—'}
              </span>
              {locs.length > 1 && (
                <span className="shrink-0" style={{ color: 'var(--fg-subtle)', fontSize: 'var(--text-meta)' }}
                      title={locs.join(' · ')}>+{locs.length - 1}</span>
              )}
              {/* Mobile has no Salary column, so pay rides on the location line, the same
                  way the +N count does: shrink-0, so the location truncates first and the
                  pinned 96px row never grows. Without it a phone showed salary only in the
                  drawer -- over half of a persona's postings carried one, unseen. */}
              {isMobile && job.salary && (
                <span className="shrink-0" title={job.salary}
                      style={{ color: fgMuted, fontSize: 'var(--text-meta)', fontVariantNumeric: 'tabular-nums',
                               whiteSpace: 'nowrap' }}>
                  · {compactSalary(job.salary)}
                </span>
              )}
            </div>

            {!isMobile && cols.source && (
              <div style={cell}>
                {isDirect(job) && (
                  <span className="inline-flex items-center gap-1"
                        style={{ fontSize: 'var(--text-meta)', color: 'var(--fg-muted)',
                                 background: 'var(--bg-active)', border: '1px solid var(--border)',
                                 borderRadius: 'var(--radius)', padding: '1px 6px' }}
                        title="Caught directly from the company's own ATS, ahead of LinkedIn">
                    <IconBolt /> Direct
                  </span>
                )}
              </div>
            )}

            {!isMobile && cols.salary && (
              <div style={{ ...cell, textAlign: 'right' }}>
                <span className="truncate inline-block max-w-full"
                      style={{ color: fgMuted, fontVariantNumeric: 'tabular-nums', whiteSpace: 'nowrap' }}
                      title={job.salary ?? ''}>
                  {compactSalary(job.salary)}
                </span>
              </div>
            )}

            {!isMobile && cols.resume && (
              <div style={cell}>
                {job.suggested_resume && (
                  <span className="truncate inline-block max-w-full"
                        style={{ fontSize: 'var(--text-meta)', color: 'var(--fg-muted)',
                                 background: 'var(--bg-active)', border: '1px solid var(--border)',
                                 borderRadius: 'var(--radius)', padding: '1px 6px' }}>
                    {job.suggested_resume}
                  </span>
                )}
              </div>
            )}

            <div style={{ ...cell, ...(isMobile ? { gridColumn: 2, gridRow: 1, padding: 0 } : null) }}
                 className={isMobile ? 'shrink-0 text-right' : undefined}>
              <span style={{ color: 'var(--fg-subtle)', fontSize: isMobile ? 'var(--text-meta)' : undefined,
                             whiteSpace: 'nowrap' }}
                    title={fullTimestamp(job.found_at)}>
                {relativeTime(job.found_at)}
              </span>
            </div>

            {/* Actions: hidden until hover, always painted on the selected row,
                always keyboard-reachable (focus-within keeps them visible). */}
            <div style={{ ...cell, ...(isMobile ? { gridColumn: 2, gridRow: 3, padding: 0 } : null) }}
                 className="row-actions flex items-center justify-end gap-1 shrink-0"
                 onClick={e => e.stopPropagation()}>
              <a href={applyHref} target="_blank" rel="noopener noreferrer"
                 title={easy ? 'Easy Apply' : 'Apply (external)'}
                 aria-label={easy ? 'Easy Apply' : 'Apply (external)'}
                 className="tap flex items-center justify-center shrink-0"
                 style={{ width: 24, height: 24, borderRadius: 'var(--radius)', color: 'var(--accent)' }}>
                {easy ? <IconApplyFilled /> : <IconApplyOutline />}
              </a>
              <IconBtn label={pending ? 'Saving status' : 'Mark applied'} disabled={pending || status === 'applied'}
                       onClick={() => onStatus(job.id, 'applied')}><IconApplied /></IconBtn>
              <IconBtn label={pending ? 'Saving status' : 'Save'} disabled={pending || status === 'saved'}
                       onClick={() => onStatus(job.id, 'saved')}><IconSave /></IconBtn>
              <IconBtn label={pending ? 'Saving status' : 'Dismiss'} disabled={pending || status === 'dismissed'}
                       onClick={() => onStatus(job.id, 'dismissed')}><IconDismiss /></IconBtn>
              {status !== 'new' && (
                <IconBtn label={pending ? 'Saving status' : 'Reset to new'} disabled={pending}
                         onClick={() => onStatus(job.id, 'new')}><IconReset /></IconBtn>
              )}
            </div>
          </div>
        )
      })}
      {padBottom > 0 && <div style={{ height: padBottom }} aria-hidden />}
      {/* Footer, OUTSIDE the windowed arithmetic (it sits after the bottom
          spacer), so ROW_PX stays exact. Says how much of the view is held
          and whether more is on its way. */}
      {(hasMore || loading || (total !== undefined && total > rows.length)) && (
        <div role="status" aria-live="polite" className="flex items-center"
             style={{ height: 'var(--row-h)', padding: '0 var(--s4)', fontSize: 'var(--text-meta)',
                      color: 'var(--fg-subtle)', borderBottom: '1px solid var(--border)' }}>
          {loading
            ? 'Loading more…'
            : total !== undefined
              // A fixed locale: the server and the browser must print the same
              // digits or React reports a hydration mismatch.
              ? `Showing ${rows.length.toLocaleString('en-US')} of ${total.toLocaleString('en-US')}`
              : hasMore ? 'Scroll for older rows' : ''}
        </div>
      )}
    </div>
  )
}
