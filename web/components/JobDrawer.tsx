'use client'

import { useEffect, useRef } from 'react'
import type { Job, Status } from '@/types/job'
import { TailoredResume } from './TailoredResume'
import { APPLIED_OR_LATER } from '@/types/job'
import type { Grouped } from '@/lib/dupes'
import { splitLocations, isLocationCountOnly, fullTimestamp, isDirect, applicationHref } from '@/lib/jobView'
import { IconApplyFilled, IconApplyOutline, IconClose, IconBolt, IconStar } from './icons'
import { starReasons, REASON_LABEL } from '@/lib/goldStar'
import { preferredStart, START_LABEL } from '@/lib/termPref'
import { greenhouseFormUrl } from '@/lib/greenhouseForm'

const TIER_LABEL: Record<string, string> = {
  APPLY: 'Apply', APPLY_CAVEAT: 'Apply — caveat', INELIGIBLE: 'Ineligible',
}
const TIER_COLOR: Record<string, string> = {
  APPLY: 'var(--tier-clean)', APPLY_CAVEAT: 'var(--tier-caveat)', INELIGIBLE: 'var(--tier-inelig)',
}

function Action({
  label, onClick, disabled, primary,
}: { label: string; onClick: () => void; disabled?: boolean; primary?: boolean }) {
  return (
    <button
      onClick={onClick}
      disabled={disabled}
      className="w-full"
      style={{
        // minHeight, not height: 32px is under the 44px touch floor, and a
        // label that wraps must grow the button instead of spilling out of it.
        minHeight: 44, padding: '0 var(--s2)',
        fontSize: 'var(--text-data)', borderRadius: 'var(--radius)',
        // The primary action is one of the three sanctioned accent uses.
        color: primary ? 'var(--accent)' : 'var(--fg-muted)',
        background: primary ? 'var(--accent-bg)' : 'var(--bg-active)',
        border: `1px solid ${primary ? 'var(--accent-border)' : 'var(--border)'}`,
        opacity: disabled ? 0.4 : 1,
        cursor: disabled ? 'default' : 'pointer',
      }}
    >
      {label}
    </button>
  )
}

export function JobDrawer({
  job, pending = false, onClose, onStatus, resumeHref,
}: {
  job: Grouped
  pending?: boolean
  onClose: () => void
  onStatus: (id: string, s: Status) => void
  resumeHref?: string
}) {
  const ref = useRef<HTMLDivElement>(null)
  const locations = splitLocations(job.location)
  const status = job.status ?? 'new'
  const easy = job.is_easy_apply
  const applyHref = applicationHref(job)
  const greenhouseForm = greenhouseFormUrl(job)
  const stars = starReasons(job)
  const start = preferredStart(job)

  // Escape closes. Arrow keys are handled by the table so they keep working
  // while the drawer is open — that is the whole point of the drawer, triage
  // without touching the mouse.
  useEffect(() => {
    const h = (e: KeyboardEvent) => { if (e.key === 'Escape') { e.stopPropagation(); onClose() } }
    window.addEventListener('keydown', h)
    return () => window.removeEventListener('keydown', h)
  }, [onClose])

  return (
    <aside
      ref={ref}
      role="complementary"
      aria-label="Job detail"
      className="drawer h-dvh fixed right-0 top-0 z-40 flex flex-col safe-b"
      style={{
        // Never wider than the viewport. --drawer-w is 100vw under the mobile
        // breakpoint, but min() also covers the desktop window being dragged
        // narrower than 420px, which had the same clipping bug.
        width: 'min(var(--drawer-w), 100vw)',
        maxWidth: '100vw',
        // Height comes from .h-dvh in globals.css, not from here: it needs the
        // two-declaration vh -> dvh fallback, and a TS object literal cannot
        // carry the same key twice.
        background: 'var(--bg-raised)',
        borderLeft: '1px solid var(--border-strong)',
        // The one shadow in the app. It floats; nothing else does.
        boxShadow: '-16px 0 40px rgba(0,0,0,0.45)',
      }}
    >
      <div
        className="flex items-start gap-2 shrink-0"
        style={{ padding: 'var(--s4)', borderBottom: '1px solid var(--border)' }}
      >
        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-2" style={{ marginBottom: 'var(--s1)' }}>
            <span style={{ fontSize: 'var(--text-data)', color: 'var(--fg-muted)' }}>{job.company}</span>
            {isDirect(job) && (
              <span
                className="inline-flex items-center gap-1"
                style={{ fontSize: 'var(--text-meta)', color: 'var(--accent)' }}
                title="Caught directly from the company's own ATS, ahead of LinkedIn"
              >
                <IconBolt /> Direct
              </span>
            )}
          </div>
          <h2 style={{ fontSize: 'var(--text-head)', fontWeight: 600, color: 'var(--fg)', lineHeight: 1.35 }}>
            {job.title}
          </h2>
        </div>
        <button onClick={onClose} aria-label="Close" title="Close (Esc)"
                className="tap shrink-0 flex items-center justify-center"
                style={{ color: 'var(--fg-subtle)', padding: 'var(--s1)',
                         // Pull the enlarged box back so the glyph stays
                         // optically aligned with the title on desktop.
                         margin: 'calc(var(--s1) * -1)' }}>
          <IconClose />
        </button>
      </div>

      <div className="flex-1 overflow-y-auto"
           style={{ padding: 'var(--s4)', overscrollBehavior: 'contain' }}>
        <dl className="grid grid-cols-[92px_minmax(0,1fr)]"
            style={{ gap: 'var(--s2) var(--s3)', fontSize: 'var(--text-data)',
                     overflowWrap: 'anywhere' }}>
          <dt style={{ color: 'var(--fg-subtle)' }}>
            {locations.length > 1 ? `Locations (${locations.length})` : 'Location'}
          </dt>
          <dd style={{ color: 'var(--fg)' }}>
            {isLocationCountOnly(job.location) ? (
              // The posting stored a bare count and no list — there is nothing
              // to expand. Say so rather than repeat the count as if it were
              // an address.
              <span style={{ color: 'var(--fg-subtle)' }}>
                {job.location} — individual locations were not captured for this posting
              </span>
            ) : locations.length ? (
              <ul style={{ display: 'grid', gap: '2px' }}>
                {locations.map((l, i) => <li key={`${l}-${i}`}>{l}</li>)}
              </ul>
            ) : '—'}
          </dd>

          <dt style={{ color: 'var(--fg-subtle)' }}>Discovered</dt>
          <dd style={{ color: 'var(--fg)' }}>{fullTimestamp(job.found_at)}</dd>

          {job.salary && (<>
            <dt style={{ color: 'var(--fg-subtle)' }}>Salary</dt>
            {/* The original string, verbatim — the table's compact form is for
                scanning and is not a replacement for the source. */}
            <dd style={{ color: 'var(--fg)' }}>{job.salary}</dd>
          </>)}

          {job.suggested_resume && (<>
            <dt style={{ color: 'var(--fg-subtle)' }}>Resume</dt>
            <dd>
              {resumeHref
                ? <a href={resumeHref} target="_blank" rel="noopener noreferrer"
                     style={{ color: 'var(--accent)' }}>{job.suggested_resume} — open PDF</a>
                : <span style={{ color: 'var(--fg)' }}>{job.suggested_resume}</span>}
            </dd>
          </>)}
        </dl>

        <TailoredResume jobId={job.id} />


        {/* Why this is starred. Follows the tier block's idiom below -- colour
            chip, uppercase meta label, prose -- because it answers the same
            kind of question. Listing the REASONS rather than just showing a
            star is the difference between a badge that is trusted and one that
            gets ignored. */}
        {stars.length > 0 && (
          <div style={{ marginTop: 'var(--s5)' }}>
            <div className="flex items-center gap-2" style={{ marginBottom: 'var(--s2)' }}>
              <span style={{ color: 'var(--star)', display: 'flex' }} aria-hidden><IconStar /></span>
              <span style={{ fontSize: 'var(--text-meta)', letterSpacing: '0.06em',
                             textTransform: 'uppercase', color: 'var(--star)' }}>
                Gold — write a custom resume
              </span>
            </div>
            <ul style={{ fontSize: 'var(--text-data)', lineHeight: 1.6,
                         color: 'var(--fg-muted)', display: 'grid', gap: '2px' }}>
              {stars.map(r => <li key={r}>{REASON_LABEL[r]}</li>)}
            </ul>
          </div>
        )}

        {/* Spring / January start. Not a star: it raises the phone alert but
            does not make the apply agent run (owner's choice, 2026-12-17). */}
        {(start || job.terms) && (
          <div style={{ marginTop: 'var(--s5)' }}>
            {start && (
              <span style={{ fontSize: 'var(--text-meta)', letterSpacing: '0.06em',
                             textTransform: 'uppercase', color: 'var(--accent)' }}>
                {START_LABEL[start]}
              </span>
            )}
            {/* The terms the tracker lists, when the row came from one. */}
            {job.terms && (
              <div style={{ fontSize: 'var(--text-data)', color: 'var(--fg-muted)',
                            marginTop: start ? 'var(--s1)' : undefined }}>
                Terms (from tracker): {job.terms}
              </div>
            )}
          </div>
        )}

        {/* Reasoning now shows for EVERY tier, including INELIGIBLE. Under the
            old taxonomy ineligible meant discarded so it was hidden; now it is
            how a wrong ruling gets caught. */}
        <div style={{ marginTop: 'var(--s5)' }}>
          <div className="flex items-center gap-2" style={{ marginBottom: 'var(--s2)' }}>
            <span style={{ width: 3, height: 12, background: TIER_COLOR[job.tier], borderRadius: 1 }} aria-hidden />
            <span style={{ fontSize: 'var(--text-meta)', letterSpacing: '0.06em', textTransform: 'uppercase', color: 'var(--fg-subtle)' }}>
              {TIER_LABEL[job.tier] ?? job.tier}
            </span>
          </div>
          <p style={{ fontSize: 'var(--text-data)', lineHeight: 1.6, color: 'var(--fg-muted)' }}>
            {job.reason || 'No reasoning recorded.'}
          </p>
        </div>

        {job.duplicates && job.duplicates.length > 0 && (
          <div style={{ marginTop: 'var(--s5)' }}>
            <div style={{ fontSize: 'var(--text-meta)', letterSpacing: '0.06em', textTransform: 'uppercase', color: 'var(--fg-subtle)', marginBottom: 'var(--s2)' }}>
              {job.duplicates.length} duplicate posting{job.duplicates.length > 1 ? 's' : ''}
            </div>
            {job.duplicates.map(d => (
              <a key={d.id} href={d.url} target="_blank" rel="noopener noreferrer" title={d.title}
                 className="flex items-center truncate"
                 style={{ fontSize: 'var(--text-data)', color: 'var(--fg-muted)',
                          // Each of these opens a DIFFERENT external posting,
                          // so adjacent 22px strips 4px apart are a mis-tap
                          // that cannot be undone in place.
                          minHeight: 44 }}>
                {d.id.startsWith('gh:') ? 'GitHub tracker' : d.id.startsWith('ats:') ? 'company ATS' : 'LinkedIn'} version
              </a>
            ))}
          </div>
        )}
      </div>

      <div className="shrink-0" style={{ padding: 'var(--s4)', borderTop: '1px solid var(--border)' }}>
        <a
          href={applyHref}
          target="_blank"
          rel="noopener noreferrer"
          className="w-full flex items-center justify-center gap-2"
          style={{
            minHeight: 44, fontSize: 'var(--text-data)', borderRadius: 'var(--radius)',
            color: 'var(--accent)', background: 'var(--accent-bg)',
            border: '1px solid var(--accent-border)', marginBottom: 'var(--s2)',
          }}
        >
          {easy ? <IconApplyFilled /> : <IconApplyOutline />}
          {easy ? 'Easy Apply on LinkedIn' : 'Open original posting'}
        </a>
        {/* The same backup link the phone alert carries: the company's own page
            can lag Greenhouse's listing by a while, and Greenhouse's embedded
            form is live as soon as the board lists the posting. */}
        {greenhouseForm && (
          <a
            href={greenhouseForm}
            target="_blank"
            rel="noopener noreferrer"
            title="Greenhouse's own application form, in case the company's page is not up yet"
            className="w-full flex items-center justify-center gap-2"
            style={{
              minHeight: 44, fontSize: 'var(--text-data)', borderRadius: 'var(--radius)',
              color: 'var(--fg-muted)', background: 'var(--bg-active)',
              border: '1px solid var(--border)', marginBottom: 'var(--s2)',
            }}
          >
            Greenhouse form ↗
          </a>
        )}
        <div className="grid grid-cols-3" style={{ gap: 'var(--s2)' }}>
          <Action label={pending ? 'Saving…' : 'Applied'} onClick={() => onStatus(job.id, 'applied')}
                  disabled={pending || status === 'applied'} />
          <Action label={pending ? 'Saving…' : 'Save'} onClick={() => onStatus(job.id, 'saved')}
                  disabled={pending || status === 'saved'} />
          <Action label={pending ? 'Saving…' : 'Dismiss'} onClick={() => onStatus(job.id, 'dismissed')}
                  disabled={pending || status === 'dismissed'} />
        </div>
        {/* Outcomes appear only once something actually went out. Showing
            "Interview" on a job you have not applied to is noise, and it would
            make outcome buttons the bulk of this panel for every job in the
            queue -- which is nearly all of them. */}
        {APPLIED_OR_LATER.includes(status) && (
          <div style={{ marginTop: 'var(--s3)' }}>
            <div style={{ fontSize: 'var(--text-meta)', letterSpacing: '0.06em',
                          textTransform: 'uppercase', color: 'var(--fg-subtle)',
                          marginBottom: 'var(--s2)' }}>
              What happened
            </div>
            <div className="grid grid-cols-2" style={{ gap: 'var(--s2)' }}>
              <Action label={pending ? 'Saving…' : 'Heard back'}
                      onClick={() => onStatus(job.id, 'heard_back')}
                      disabled={pending || status === 'heard_back'} />
              <Action label={pending ? 'Saving…' : 'Interview'}
                      onClick={() => onStatus(job.id, 'interview')}
                      disabled={pending || status === 'interview'} />
              <Action label={pending ? 'Saving…' : 'Offer'}
                      onClick={() => onStatus(job.id, 'offer')}
                      disabled={pending || status === 'offer'} />
              <Action label={pending ? 'Saving…' : 'Rejected'}
                      onClick={() => onStatus(job.id, 'rejected')}
                      disabled={pending || status === 'rejected'} />
            </div>
          </div>
        )}
        {status !== 'new' && (
          <div style={{ marginTop: 'var(--s2)' }}>
            <Action label={pending ? 'Saving…' : 'Reset to new'}
                    onClick={() => onStatus(job.id, 'new')} disabled={pending} />
          </div>
        )}
      </div>
    </aside>
  )
}
