"""Does a posting start in the owner's preferred term (Spring 2027 or January 2027)?

The owner is available from January 2027 (decided 2026-12-09) and wants those
postings to reach him first (2026-12-17). Gold stars ignore start dates, so
Eulerity's January-start web internship and Angi's January data internship sat
unstarred and arrived as silent pushes.

A preferred start is NOT a gold star. notifier.push_job sends it at the starred
priority with a "SPRING" title, and the dashboard shows a badge, but the apply
agent selects on gold_star.is_starred only, so nothing here makes it apply.

Mirrored by web/lib/termPref.ts; both assert every case in
web/lib/term_rules.json.
"""

import json
import re
from pathlib import Path
from typing import Optional

_RULES_PATH = Path(__file__).parent.parent / "web" / "lib" / "term_rules.json"

# Years that can still start: 2027, written "2027", "'27" or "27".
_YEAR = r"(?:20|'|’)?27"
_OLD_YEAR = re.compile(r"(?:20|'|’)2[0-6]\b")

_SPRING_WORD = re.compile(r"\bspring\b", re.I)
_JANUARY_WORD = re.compile(r"\bjan(?:uary)?\b", re.I)
# A title that also names the fall runs through his last semester ("Fall/Spring").
_FALL_WORD = re.compile(r"\b(?:fall|autumn)\b", re.I)

_SPRING_TERM = re.compile(r"\bspring\s*" + _YEAR + r"\b", re.I)
_JANUARY_TERM = re.compile(r"\bjan(?:uary)?\.?\s*" + _YEAR + r"\b", re.I)

# In a description, a term counts only in a sentence that is about the role's
# timing: a start, a term, a session, a program.
_TIMING_WORD = re.compile(
    r"\b(?:start|starts|starting|begin|begins|beginning|terms?|semesters?|sessions?|cohorts?"
    r"|interns?|internships?|co-?ops?|programs?|programmes?)\b", re.I)
_SENTENCE = re.compile(r"(?<=[.!?])\s+|\n+")


def _from_title(title: str) -> Optional[str]:
    if not title or _FALL_WORD.search(title):
        return None
    has_old_year = bool(_OLD_YEAR.search(title)) and not re.search(_YEAR + r"\b", title)
    if _JANUARY_TERM.search(title):
        return "january"
    if _SPRING_TERM.search(title):
        return "spring"
    if _SPRING_WORD.search(title) and not has_old_year:
        return "spring"
    if _JANUARY_WORD.search(title) and re.search(r"\bstart", title, re.I) and not has_old_year:
        return "january"
    return None


def _from_terms(terms: str) -> Optional[str]:
    if not terms:
        return None
    if _JANUARY_TERM.search(terms):
        return "january"
    if _SPRING_TERM.search(terms):
        return "spring"
    return None


def _from_description(description: str) -> Optional[str]:
    if not description:
        return None
    for sentence in _SENTENCE.split(description):
        if not _TIMING_WORD.search(sentence):
            continue
        if _JANUARY_TERM.search(sentence):
            return "january"
        if _SPRING_TERM.search(sentence):
            return "spring"
    return None


def preferred_start(job: dict) -> Optional[str]:
    """'january', 'spring', or None. Title first, then the tracker's terms,
    then a timing sentence in the description."""
    return (_from_title(job.get("title") or "")
            or _from_terms(job.get("terms") or "")
            or _from_description(job.get("description") or ""))


def cases() -> list:
    return json.loads(_RULES_PATH.read_text(encoding="utf-8"))["cases"]
