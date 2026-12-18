import type { Job } from '@/types/job'

/* Spring 2027 / January 2027 starts. Mirror of scraper/term_pref.py; both
 * assert every case in term_rules.json, so the push and the badge agree.
 *
 * NOT a gold star. The owner chose (2026-12-17) to have these pushed at the
 * star's priority and badged here, without the apply agent running on them.
 *
 * Only the role's START counts: a graduation date naming the term ("Spring
 * 2027 graduates"), the Spring framework family ("Spring Boot") and a day of
 * the month ("January 27") are not starts. A season may be written "Spring 27";
 * a month needs 2027 or '27.
 *
 * The list rows carry no description, so the table badge reads the title and
 * the tracker's `terms`. A start stated only in the description still reaches
 * the phone (the scraper has the description when it pushes). */

export type PreferredStart = 'spring' | 'january'

const SPRING_TECH = /\bspring[\s-]*(?:boot|framework|cloud|mvc|batch|security|data|integration|webflux|ai|jpa|kafka|shell|native|tool\s*suite|sts)\b/gi

const SEASON = /\bspring\b(?:\s*,?\s*((?:20|'|’)?\d\d)\b)?/gi
const MONTH = /\bjan(?:uary)?\b\.?(?:\s*,?\s*((?:20\d\d|['’]\d\d))\b)?/gi
const YEAR_OK = /^(?:20|'|’)?27$/

const GRAD_BEFORE = /(?:graduat\w*|\bgrads?\b|class of|degree|commencement|complet\w+ (?:your |their |a |the )?(?:degree|studies))[^.;,\n]{0,40}$/i
const GRAD_AFTER = /^\W{0,3}(?:grad\w*|class\b|degree|commencement)/i

const TIMING_WORD = /\b(?:start|starts|starting|begin|begins|beginning|terms?|semesters?|sessions?|cohorts?|interns?|internships?|co-?ops?|programs?|programmes?)\b/i
const SENTENCE = /(?<=[.!?])\s+|\n+/
const FALL_WORD = /\b(?:fall|autumn)\b/i
const ANY_YEAR = /(?:20|'|’)(\d\d)\b/g

function mentions(raw: string, needYear: boolean): PreferredStart | null {
  const text = raw.replace(SPRING_TECH, ' ')
  const otherYear = [...text.matchAll(ANY_YEAR)].some((m) => m[1] !== '27')
  const kinds: [PreferredStart, RegExp][] = [['january', MONTH], ['spring', SEASON]]
  for (const [kind, pattern] of kinds) {
    for (const m of text.matchAll(pattern)) {
      const year = m[1]
      if (year !== undefined && !YEAR_OK.test(year)) continue
      if (year === undefined && (needYear || otherYear)) continue
      if (kind === 'january' && year === undefined && !/\bstart/i.test(text)) continue
      const start = m.index ?? 0
      if (GRAD_BEFORE.test(text.slice(0, start)) || GRAD_AFTER.test(text.slice(start + m[0].length))) continue
      return kind
    }
  }
  return null
}

function fromTitle(title: string): PreferredStart | null {
  if (!title || FALL_WORD.test(title)) return null
  return mentions(title, false)
}

function fromTerms(terms: string): PreferredStart | null {
  return terms ? mentions(terms, true) : null
}

function fromDescription(description: string): PreferredStart | null {
  if (!description) return null
  for (const sentence of description.split(SENTENCE)) {
    if (!TIMING_WORD.test(sentence)) continue
    const found = mentions(sentence, true)
    if (found) return found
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
