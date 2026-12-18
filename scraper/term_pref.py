"""Does a posting start in the owner's preferred term (Spring 2027 or January 2027)?

The owner is available from January 2027 (decided 2026-12-09) and wants those
postings to reach him first (2026-12-17). Gold stars ignore start dates, so
Eulerity's January-start web internship and Angi's January data internship sat
unstarred and arrived as silent pushes.

A preferred start is NOT a gold star. notifier.push_job sends it at the starred
priority with a "SPRING" title, and the dashboard shows a badge, but the apply
agent selects on gold_star.is_starred only, so nothing here makes it apply.

What counts is the role's START, never another date that names the same term:
  - a graduation date ("Spring 2027 graduates", "a January 2027 graduation
    date") is about the candidate, not the internship;
  - "Spring Boot", "Spring Cloud" and the rest of the Java framework family are
    technologies, not seasons;
  - "January 27, 2026" is a day, not a year. A month needs its year written as
    2027 or '27; a season, which has no days, may also be written "Spring 27".

Mirrored by web/lib/termPref.ts; both assert every case in
web/lib/term_rules.json.
"""

import json
import re
from pathlib import Path
from typing import Optional

_RULES_PATH = Path(__file__).parent.parent / "web" / "lib" / "term_rules.json"

# The Spring framework family. Blanked out before any season is looked for.
_SPRING_TECH = re.compile(
    r"\bspring[\s-]*(?:boot|framework|cloud|mvc|batch|security|data|integration|webflux|ai|"
    r"jpa|kafka|shell|native|tool\s*suite|sts)\b", re.I)

# Each mention of the term, with its year. Seasons take "2027", "'27" or "27";
# months take "2027" or "'27" only ("January 27" is a day).
_SEASON = re.compile(r"\bspring\b(?:\s*,?\s*(?P<year>(?:20|'|’)?\d\d)\b)?", re.I)
_MONTH = re.compile(r"\bjan(?:uary)?\b\.?(?:\s*,?\s*(?P<year>(?:20\d\d|['’]\d\d))\b)?", re.I)
_YEAR_OK = re.compile(r"^(?:20|'|’)?27$")

# A mention is about graduation when a graduation word sits just before it in
# the same clause, or right after it ("Spring 2027 graduates").
_GRAD_BEFORE = re.compile(
    r"(?:graduat\w*|\bgrads?\b|class of|degree|commencement|complet\w+ (?:your |their |a |the )?(?:degree|studies))"
    r"[^.;,\n]{0,40}$", re.I)
_GRAD_AFTER = re.compile(r"^\W{0,3}(?:grad\w*|class\b|degree|commencement)", re.I)

# In a description, a term counts only in a sentence about the role's timing.
_TIMING_WORD = re.compile(
    r"\b(?:start|starts|starting|begin|begins|beginning|terms?|semesters?|sessions?|cohorts?"
    r"|interns?|internships?|co-?ops?|programs?|programmes?)\b", re.I)
_SENTENCE = re.compile(r"(?<=[.!?])\s+|\n+")
# A title that also names the fall runs through his last semester ("Fall/Spring").
_FALL_WORD = re.compile(r"\b(?:fall|autumn)\b", re.I)
_ANY_YEAR = re.compile(r"(?:20|'|’)(\d\d)\b")


def _about_graduation(text: str, m: re.Match) -> bool:
    return bool(_GRAD_BEFORE.search(text[:m.start()]) or _GRAD_AFTER.search(text[m.end():]))


def _mentions(text: str, need_year: bool) -> Optional[str]:
    """'january' or 'spring' for the first start-like mention in text, or None.

    need_year: a description must state 2027; a title may name the season alone
    when it carries no other year."""
    text = _SPRING_TECH.sub(" ", text)
    other_year = any(y != "27" for y in _ANY_YEAR.findall(text))
    for kind, pattern in (("january", _MONTH), ("spring", _SEASON)):
        for m in pattern.finditer(text):
            year = m.group("year")
            if year is not None and not _YEAR_OK.match(year):
                continue
            if year is None and (need_year or other_year):
                continue
            if kind == "january" and year is None and not re.search(r"\bstart", text, re.I):
                continue
            if _about_graduation(text, m):
                continue
            return kind
    return None


def _from_title(title: str) -> Optional[str]:
    if not title or _FALL_WORD.search(title):
        return None
    return _mentions(title, need_year=False)


def _from_terms(terms: str) -> Optional[str]:
    # A tracker's Terms cell is only ever about the role's term.
    return _mentions(terms, need_year=True) if terms else None


def _from_description(description: str) -> Optional[str]:
    if not description:
        return None
    for sentence in _SENTENCE.split(description):
        if _TIMING_WORD.search(sentence):
            found = _mentions(sentence, need_year=True)
            if found:
                return found
    return None


def preferred_start(job: dict) -> Optional[str]:
    """'january', 'spring', or None. Title first, then the tracker's terms,
    then a timing sentence in the description."""
    return (_from_title(job.get("title") or "")
            or _from_terms(job.get("terms") or "")
            or _from_description(job.get("description") or ""))


def cases() -> list:
    return json.loads(_RULES_PATH.read_text(encoding="utf-8"))["cases"]
