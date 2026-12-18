import type { Job } from '@/types/job'

/* Spring 2027 / January 2027 starts. Mirror of scraper/term_pref.py; both
 * assert every case in term_rules.json, so the push and the badge agree.
 *
 * NOT a gold star. The owner chose (2026-12-17) to have these pushed at the
 * star's priority and badged here, without the apply agent running on them.
 *
 * The list rows carry no description, so the table badge reads the title and
 * the tracker's `terms` only. A start stated only in the description still
 * reaches the phone (the scraper has the description when it pushes). */

export type PreferredStart = 'spring' | 'january'

const YEAR = String.raw`(?:20|'|’)?27`
const OLD_YEAR = /(?:20|'|’)2[0-6]\b/i
const YEAR_RE = new RegExp(YEAR + String.raw`\b`, 'i')

const SPRING_WORD = /\bspring\b/i
const JANUARY_WORD = /\bjan(?:uary)?\b/i
const FALL_WORD = /\b(?:fall|autumn)\b/i

const SPRING_TERM = new RegExp(String.raw`\bspring\s*` + YEAR + String.raw`\b`, 'i')
const JANUARY_TERM = new RegExp(String.raw`\bjan(?:uary)?\.?\s*` + YEAR + String.raw`\b`, 'i')

const TIMING_WORD = /\b(?:start|starts|starting|begin|begins|beginning|terms?|semesters?|sessions?|cohorts?|interns?|internships?|co-?ops?|programs?|programmes?)\b/i
const SENTENCE = /(?<=[.!?])\s+|\n+/

function fromTitle(title: string): PreferredStart | null {
  if (!title || FALL_WORD.test(title)) return null
  const hasOldYear = OLD_YEAR.test(title) && !YEAR_RE.test(title)
  if (JANUARY_TERM.test(title)) return 'january'
  if (SPRING_TERM.test(title)) return 'spring'
  if (SPRING_WORD.test(title) && !hasOldYear) return 'spring'
  if (JANUARY_WORD.test(title) && /\bstart/i.test(title) && !hasOldYear) return 'january'
  return null
}

function fromTerms(terms: string): PreferredStart | null {
  if (!terms) return null
  if (JANUARY_TERM.test(terms)) return 'january'
  if (SPRING_TERM.test(terms)) return 'spring'
  return null
}

function fromDescription(description: string): PreferredStart | null {
  if (!description) return null
  for (const sentence of description.split(SENTENCE)) {
    if (!TIMING_WORD.test(sentence)) continue
    if (JANUARY_TERM.test(sentence)) return 'january'
    if (SPRING_TERM.test(sentence)) return 'spring'
  }
  return null
}

type TermInput = Pick<Job, 'title'> & { terms?: string | null; description?: string | null }

export function preferredStart(job: TermInput): PreferredStart | null {
  return fromTitle(job.title ?? '') ?? fromTerms(job.terms ?? '') ?? fromDescription(job.description ?? '')
}

export const START_LABEL: Record<PreferredStart, string> = {
  spring: 'Spring 2027 start',
  january: 'January 2027 start',
}
