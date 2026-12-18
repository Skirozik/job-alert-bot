"""Graduation windows, read from text and compared in code.

The classifier is asked to rule a posting INELIGIBLE when the candidate's
graduation date falls outside the posting's stated window. It reads the window
correctly and then compares it backwards: "Expected graduation December 2025 or
later; you graduate December 2027" came back INELIGIBLE. Of 14 graduation-date
rejections in 60 days (to 2026-12-17), 8 were inside the posting's own window.

So the model's comparison is not trusted. This module reads the window out of a
piece of text (a sentence of the posting, or the model's reason) and does the
comparison itself. It reads only the shapes that actually appear in postings:

    "Expected graduation date of December 2025 or later"
    "with a graduation date on or after December 2026"
    "graduating between December 2027 – May 2028"
    "with plans to graduate by Spring 2029"
    "Graduation date of 2029 or later"

A season or a bare year is widened to the months it could mean: Spring is May,
Summer is August, Fall and Winter are December; a bare year is January for a
lower bound and December for an upper one. Anything else returns None, and the
caller treats None as "this module has no opinion".

Pure: no database, no network, no model.
"""

import re
from typing import NamedTuple, Optional

# The candidate's graduation month.
CANDIDATE_GRAD = (2027, 12)

_MONTHS = {
    "jan": 1, "january": 1, "feb": 2, "february": 2, "mar": 3, "march": 3,
    "apr": 4, "april": 4, "may": 5, "jun": 6, "june": 6, "jul": 7, "july": 7,
    "aug": 8, "august": 8, "sep": 9, "sept": 9, "september": 9,
    "oct": 10, "october": 10, "nov": 11, "november": 11, "dec": 12, "december": 12,
}
_SEASONS = {"spring": 5, "summer": 8, "fall": 12, "autumn": 12, "winter": 12}

_MONTH_NAMES = "|".join(sorted(_MONTHS, key=len, reverse=True))
_SEASON_NAMES = "|".join(_SEASONS)
_YEAR = r"(?:20(\d\d)|'(\d\d))"

# One date: "December 2027", "Dec. 2027", "Spring 2029", "Spring '29", "2029".
_DATE = (
    r"(?:(?P<m>" + _MONTH_NAMES + r")\.?|(?P<s>" + _SEASON_NAMES + r"))?\s*,?\s*"
    + r"(?:20(?P<y>\d\d)|'(?P<yy>\d\d))(?![\d])"
)
_DATE_RE = re.compile(r"\b" + _DATE, re.IGNORECASE)

_LATER = re.compile(
    r"^\s*(?:or\s+(?:later|beyond|after|thereafter)|and\s+(?:later|beyond|after)|onwards?|\+)",
    re.IGNORECASE)
_ON_OR_AFTER = re.compile(r"(?:on\s+or\s+after|no\s+earlier\s+than|from|after)\s*$", re.IGNORECASE)
_BY = re.compile(r"(?:\bby|no\s+later\s+than|on\s+or\s+before|before|prior\s+to)\s*$", re.IGNORECASE)
_EARLIER = re.compile(r"^\s*(?:or\s+(?:earlier|sooner|before))", re.IGNORECASE)
_BETWEEN = re.compile(r"between\s*$", re.IGNORECASE)
_RANGE_JOIN = re.compile(r"^\s*(?:-|–|—|to|through|and)\s*", re.IGNORECASE)


class Window(NamedTuple):
    """Inclusive (year, month) bounds; None means open on that side."""
    earliest: Optional[tuple]
    latest: Optional[tuple]

    def describe(self) -> str:
        def fmt(ym):
            return f"{ym[1]:02d}/{ym[0]}"
        if self.earliest and self.latest:
            if self.earliest == self.latest:
                return fmt(self.earliest)
            return f"{fmt(self.earliest)} to {fmt(self.latest)}"
        if self.earliest:
            return f"{fmt(self.earliest)} or later"
        if self.latest:
            return f"by {fmt(self.latest)}"
        return "any"


def _date_at(m: re.Match, bound: str) -> Optional[tuple]:
    """(year, month) for one matched date. bound is 'low' or 'high' and decides
    which month a bare year means."""
    yy = m.group("y") or m.group("yy")
    if yy is None:
        return None
    year = 2000 + int(yy)
    if m.group("m"):
        return (year, _MONTHS[m.group("m").lower()])
    if m.group("s"):
        return (year, _SEASONS[m.group("s").lower()])
    return (year, 1 if bound == "low" else 12)


def _plausible(ym: Optional[tuple]) -> bool:
    return ym is not None and 2020 <= ym[0] <= 2035


def parse_window(text: str) -> Optional[Window]:
    """The one graduation window stated in text, or None.

    None when no date is found next to a qualifier this module understands, or
    when the text states two different windows (the caller decides what a
    conflict means; see windows_in).
    """
    found = windows_in(text)
    return found[0] if len(found) == 1 else None


def windows_in(text: str) -> list:
    """Every distinct graduation window stated in text, in order of appearance."""
    if not text:
        return []
    out = []
    dates = list(_DATE_RE.finditer(text))
    used = set()
    for i, m in enumerate(dates):
        if i in used:
            continue
        before = text[max(0, m.start() - 40):m.start()]
        after = text[m.end():m.end() + 40]

        # Range: "between A and B", "A – B", "A to B".
        if i + 1 < len(dates):
            nxt = dates[i + 1]
            gap = text[m.end():nxt.start()]
            if _RANGE_JOIN.match(gap) and len(gap.strip()) <= 12 and (
                    _BETWEEN.search(before) or gap.strip() in ("-", "–", "—", "to", "through")):
                lo, hi = _date_at(m, "low"), _date_at(nxt, "high")
                if _plausible(lo) and _plausible(hi) and lo <= hi:
                    out.append(Window(lo, hi))
                    used.update({i, i + 1})
                    continue

        lo, hi = _date_at(m, "low"), _date_at(m, "high")
        if not _plausible(lo):
            continue
        if _LATER.match(after) or _ON_OR_AFTER.search(before):
            out.append(Window(lo, None))
        elif _BY.search(before) or _EARLIER.match(after):
            out.append(Window(None, hi))
        # A date with no qualifier ("graduating in May 2027") is too often a
        # program date or a start date in the same sentence; it is not read.

    distinct = []
    for w in out:
        if w not in distinct:
            distinct.append(w)
    return distinct


def fits(window: Window, grad: tuple = CANDIDATE_GRAD) -> bool:
    """Is grad inside window? Month level, inclusive on both ends."""
    if window.earliest and grad < window.earliest:
        return False
    if window.latest and grad > window.latest:
        return False
    return True


# A sentence of a posting is a graduation sentence when it names graduation.
# Split on sentence ends and on the bullet and line breaks job boards flatten
# into the text.
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+|[\n•*·]+|\s{2,}")
_GRAD_WORD = re.compile(r"graduat", re.IGNORECASE)


def grad_sentences(description: str) -> list:
    if not description:
        return []
    return [s.strip() for s in _SENTENCE_SPLIT.split(description) if s and _GRAD_WORD.search(s)]


def description_windows(description: str) -> list:
    """Distinct graduation windows the posting itself states."""
    seen = []
    for s in grad_sentences(description):
        for w in windows_in(s):
            if w not in seen:
                seen.append(w)
    return seen


# The model's reason usually restates the candidate's own date ("you graduate
# December 2027"). That clause is cut before reading the posting's window.
_CANDIDATE_CLAUSE = re.compile(
    r"[;.,]?\s*(?:but\s+)?(?:you|candidate|he|the\s+candidate)\s+(?:graduates?|will\s+graduate|are|is)\b.*$",
    re.IGNORECASE | re.DOTALL)


def reason_window(reason: str) -> Optional[Window]:
    """The window the model's reason cites, with the candidate's own date cut off."""
    if not reason:
        return None
    head = _CANDIDATE_CLAUSE.sub("", reason, count=1)
    return parse_window(head)
