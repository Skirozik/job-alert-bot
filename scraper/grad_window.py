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
    "Class of 2029", "Students must graduate in 2029", "Expected graduation in May 2029"

Only dates attached to a graduation phrase are read. "Undergraduate students
must be available from May 2027 to August 2027" states no graduation window:
"undergraduate" names a degree level, and the dates are when the student must
be available. Each graduation phrase is read up to the end of its clause or to
the first word about availability, the internship's own dates or a start date,
so a sentence that states both keeps only the graduation part.

A season or a bare year is widened to the months it could mean: Spring is May,
Summer is August, Fall and Winter are December; a bare year is January for a
lower bound and December for an upper one. Anything else returns None, and the
caller treats None as "this module has no opinion".

Pure: no database, no network, no model.
"""

import re
from typing import NamedTuple, Optional

# The candidate's graduation month: December 2027 by default.
CANDIDATE_GRAD = (2027, 12)
# His alternative: May 2028, if he takes a semester off for an internship (Zach,
# 2026-12-18: used with no confirmation). It is only ever checked after December
# 2027 fails, and never used to widen the six-month tolerance.
ALTERNATIVE_GRAD = (2028, 5)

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
    r"(?:(?P<m>" + _MONTH_NAMES + r")\.?(?:\s+of)?|(?P<s>" + _SEASON_NAMES + r")(?:\s+of)?)?\s*,?\s*"
    + r"(?:20(?P<y>\d\d)|'(?P<yy>\d\d))(?![\d])"
)
# "06/2028", "6 / 2028": a month number and a four-digit year (not the day in "12/15/2027")
_NUMERIC_DATE = r"(?<![\d/])(?P<nm>0?[1-9]|1[0-2])\s*/\s*20(?P<ny>\d\d)(?![\d/])"
_DATE_RE = re.compile(r"(?:" + _NUMERIC_DATE + r"|\b" + _DATE + r")", re.IGNORECASE)

_LATER = re.compile(
    r"^\s*(?:or\s+(?:later|beyond|after|thereafter)|and\s+(?:later|beyond|after)|onwards?|\+)",
    re.IGNORECASE)
_ON_OR_AFTER = re.compile(r"(?:on\s+or\s+after|no\s+earlier\s+than|no\s+sooner\s+than|from|after|"
                          r"(?:a\s+)?minimum\s+(?:of\s+)?|at\s+(?:the\s+)?(?:earliest|minimum)\s*,?\s*(?:of\s+)?|at\s+least)\s*$",
                          re.IGNORECASE)
# "after May 2028" (not "on or after") starts the month after.
_STRICT_AFTER = re.compile(r"(?<!or\s)\bafter\s*$", re.IGNORECASE)
_BY = re.compile(r"(?:\bby|no\s+later\s+than|on\s+or\s+before|before|prior\s+to|(?:a\s+)?maximum\s+(?:of\s+)?|"
                 r"at\s+(?:the\s+)?latest\s*,?\s*(?:of\s+)?|at\s+most)\s*$", re.IGNORECASE)
_EARLIER = re.compile(r"^\s*(?:or\s+(?:earlier|sooner|before))", re.IGNORECASE)
_STRICT_BEFORE = re.compile(r"(?<!or\s)\b(?:before|prior\s+to)\s*$", re.IGNORECASE)
_BETWEEN = re.compile(r"between\s*$", re.IGNORECASE)
# "not graduating before December 2027" is a floor, not a deadline, and "not
# graduating after May 2028" is a deadline. The negation may sit before the
# graduation word ("not graduating before") or after it ("graduation not before").
_NEGATED_BEFORE = re.compile(
    r"(?:\bnot\b|n't\b|\bnever\b)[^.;:]{0,30}?(?:\bbefore|\bprior\s+to|\bearlier\s+than|\buntil)\s*$", re.IGNORECASE)
_NEGATED_AFTER = re.compile(
    r"(?:\bnot\b|n't\b|\bnever\b)[^.;:]{0,30}?(?:\bafter|\blater\s+than|\bbeyond)\s*$", re.IGNORECASE)
# A date written straight after the graduation phrase, with no qualifier:
# "Class of 2029", "graduate in 2029", "Expected graduation in May 2029",
# "Grad Year: Spring 2028". Read as that month, season or whole year.
_DIRECT_GAP = re.compile(
    r"^\s*(?:date|year|term)?\s*(?:of|in|is|on|:|=|-|–|—)?\s*(?:expected\s+)?(?:in\s+)?(?:either\s+)?$",
    re.IGNORECASE)
# Alternatives after the graduation phrase: "May 2027, December 2027, or May 2028",
# "December 2026 or May 2027", "Winter 2026/Spring 2027". Each listed date is its own
# window (final review, 2026-12-18): "May 2027 or May 2028" does not admit December 2027.
_LIST_JOIN = re.compile(r"^\s*(?:,\s*(?:or|and)?|/|\bor\b|\band\b|&)\s*$", re.IGNORECASE)
_RANGE_JOIN = re.compile(r"^\s*(?:-|–|—|to|through|and)\s*", re.IGNORECASE)
# "Spring/Summer 2027", "Fall or Winter 2027": two seasons sharing one year, rewritten as two dates.
_SHARED_SEASON_YEAR = re.compile(
    r"\b(?P<s1>spring|summer|fall|autumn|winter)(?P<join>\s*(?:/|\bor\b|&|\band\b)\s*)"
    r"(?P<s2>spring|summer|fall|autumn|winter),?\s+(?P<year>20\d\d)\b", re.IGNORECASE)
# "May/June 2028", "May or June 2028": two listed months sharing one year (each its own window).
# "between January and December 2028", "May–August 2028": two months sharing one
# year. Rewritten as "January 2028 and December 2028" before reading.
_SHARED_YEAR = re.compile(
    r"\b(?P<m1>" + "|".join(sorted(_MONTHS, key=len, reverse=True)) + r")\.?(?!\s*,?\s*(?:20\d\d|'\d\d))"
    r"(?P<join>\s*(?:-|–|—|to|through|and|/|or)\s*)"
    r"(?P<m2>" + "|".join(sorted(_MONTHS, key=len, reverse=True)) + r")\.?,?\s+(?P<year>20\d\d)\b",
    re.IGNORECASE)


def _expand_shared_year(text: str) -> str:
    def one(m):
        y = int(m["year"])
        # "December - May 2028": the first month belongs to the year before
        y1 = y - 1 if _MONTHS[m["m1"].lower()] > _MONTHS[m["m2"].lower()] else y
        return f"{m['m1']} {y1}{m['join']}{m['m2']} {y}"
    text = _SHARED_SEASON_YEAR.sub(lambda m: f"{m['s1']} {m['year']}{m['join']}{m['s2']} {m['year']}", text)
    return _SHARED_YEAR.sub(one, text)


class Window(NamedTuple):
    """Inclusive (year, month) bounds; None means open on that side."""
    earliest: Optional[tuple]
    latest: Optional[tuple]

    def describe(self) -> str:
        def fmt(ym):
            return f"{ym[1]:02d}/{ym[0]}"
        if self.earliest and self.latest:
            if self.earliest[0] == self.latest[0] and (self.earliest[1], self.latest[1]) == (1, 12):
                return str(self.earliest[0])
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
    if m.group("nm"):
        return (2000 + int(m.group("ny")), int(m.group("nm")))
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
    """Every distinct graduation window stated in text, in order of appearance.

    Only dates attached to a graduation phrase count (see grad_segments)."""
    out = []
    for segment, anchor_end, anchor_start in grad_segments(text, with_start=True):
        for w in _windows(segment, anchor_end, anchor_start):
            if w not in out:
                out.append(w)
    return out


def _windows(text: str, anchor_end: Optional[int] = None, anchor_start: Optional[int] = None) -> list:
    """Windows in one piece of text that is already known to be about graduation.
    anchor_end, when given, is where the graduation phrase ends: a date written
    straight after it is read even with no qualifier."""
    if not text:
        return []
    if anchor_end is None:
        text = _expand_shared_year(text)
    else:
        text = text[:anchor_end] + _expand_shared_year(text[anchor_end:])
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
        if _NEGATED_BEFORE.search(before):
            out.append(Window(lo, None))
        elif _NEGATED_AFTER.search(before):
            out.append(Window(None, hi))
        elif _STRICT_AFTER.search(before) and not _LATER.match(after):
            y, mth = hi
            out.append(Window((y + (mth == 12), mth % 12 + 1), None))
        elif _LATER.match(after) or _ON_OR_AFTER.search(before):
            out.append(Window(lo, None))
        elif _BY.search(before) or _EARLIER.match(after):
            if _STRICT_BEFORE.search(before) and not _EARLIER.match(after):
                # "before May 2028" ends in April 2028; "by", "no later than", "on or before" include the month
                y, mth = lo
                out.append(Window(None, (y - (mth == 1), (mth - 2) % 12 + 1)))
            else:
                out.append(Window(None, hi))
        elif (anchor_end is not None and m.start() >= anchor_end
              and _DIRECT_GAP.match(text[anchor_end:m.start()])):
            # Written straight after the graduation phrase: that month or season,
            # or the whole year when only a year is given. Listed alternatives are
            # separate windows: the posting names those dates, not the gap between them.
            out.append(Window(lo, hi))
            j = i
            while j + 1 < len(dates) and _LIST_JOIN.match(text[dates[j].end():dates[j + 1].start()]):
                nxt_lo, nxt_hi = _date_at(dates[j + 1], "low"), _date_at(dates[j + 1], "high")
                if not (_plausible(nxt_lo) and _plausible(nxt_hi)):
                    break
                out.append(Window(nxt_lo, nxt_hi))
                j += 1
                used.add(j)
        elif (anchor_start is not None and m.end() <= anchor_start
              and re.fullmatch(r"\s*(?:-|–)?\s*", text[m.end():anchor_start])
              and re.match(r"grad(?:uate)?s?\b", text[anchor_start:anchor_end], re.I)):
            # "December 2027 graduates are also eligible", "2028 grads": the date names the group
            out.append(Window(lo, hi))
        # Any other date with no qualifier is not read: inside a graduation
        # clause it is still too often a program or start date.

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


# Split on sentence ends and on the bullet and line breaks job boards flatten
# into the text.
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+|[\n•*·]+|\s{2,}")

# A graduation phrase: a form of "graduate" used about finishing school, "grad
# date/year/term", or "Class of". Not "undergraduate" or "postgraduate" (the
# lookbehind), and not "graduate" naming a degree level ("graduate students",
# "graduate program", "graduate-level"), which says nothing about a date.
_GRAD_ANCHOR = re.compile(
    r"(?<![a-z])(?:"
    r"graduat(?:ing|ion)"
    r"|graduates?\b(?![-\s]+(?:students?|programs?|degrees?|school|level|studies|study|coursework|research"
    r"|assistants?|positions?|interns?|internships?|candidates?|or\s+undergrad|and\s+undergrad))"
    r"|grad(?:uation)?\s+(?:date|year|term)s?"
    r"|class\s+of(?=\s*(?:20\d\d|'\d\d))"
    r")",
    re.IGNORECASE)

# Where a graduation clause ends: clause punctuation, or a word that starts
# talking about availability, the internship's own dates, or a start date.
_CLAUSE_END = re.compile(
    r"\band\s+(?:can|could|will|is|are|be|must|able)\b|\b(?:can|able\s+to)\s+(?:intern|commit|work|start)\b|"
    r"\bon[- ]site\b|\bcommit\b|[;()]|,\s+(?!(?:or|and)\b)(?=(?-i:[a-z]))|[—–-]+\s*or\b|\bor\s+(?:must|have|has|had|be|are|is|were|recently|currently|completed)\b|\b(?:available|availability|internship|co-?op|program\s+(?:runs|dates|starts?|begins?)"
    r"|start(?:s|ing)?|begin(?:s|ning)?|work(?:ing)?\s+(?:from|between|during)|employment|duration|"
    r"session|weeks?)\b",
    re.IGNORECASE)
# How far before the graduation word to look for a negation ("not graduating
# before") or a qualifier, without crossing into the previous clause.
_LOOKBACK = 25
_CLAUSE_START = re.compile(r"[;:,()]|\b(?:available|availability|internship|start(?:s|ing)?|from|to)\b",
                           re.IGNORECASE)


# "You must be enrolled in an advanced degree program if graduating before June
# 2027" sets a condition, not a window: a December 2027 graduate is simply not
# covered by it. A graduation phrase right after "if", "unless" or "when" is skipped.
_CONDITIONAL = re.compile(r"\b(?:if|unless|when|whether)\s+(?:you\s+are\s+|you're\s+|you\s+)?$", re.IGNORECASE)


# A negation earlier in the same clause ("must not be planning to graduate before", "who are not set to
# graduate prior to"): the lookback is cut at "to", so it is carried over explicitly.
_CLAUSE_NEGATION = re.compile(r"(?:\bnot\b|n't\b|\bnever\b)[^.;:!?]*$", re.IGNORECASE)


def _segment(text: str, a) -> tuple:
    """(segment, anchor_end, end) for one graduation phrase: a little of what precedes it in the same clause,
    the phrase, and the rest of its clause."""
    start = max(0, a.start() - _LOOKBACK)
    head = text[start:a.start()]
    cut = None
    for c in _CLAUSE_START.finditer(head):
        cut = c.end()
    if cut is not None:
        start += cut
    tail = text[a.end():]
    end_m = _CLAUSE_END.search(tail)
    end = a.end() + (end_m.start() if end_m else len(tail))
    seg, anchor_end = text[start:end], a.end() - start
    raw = text[max(0, a.start() - 40):a.start()]
    if _CLAUSE_NEGATION.search(raw) and not _CLAUSE_NEGATION.search(seg[:anchor_end - len(a.group())]):
        seg, anchor_end = "not " + seg, anchor_end + 4
    return seg, anchor_end, end


def grad_segments(text: str, with_start: bool = False) -> list:
    """(segment, anchor_end) for every graduation phrase in text (see _segment). anchor_end is the phrase's
    end, as an offset into the segment. Conditional phrases ("if graduating before ...") are left out."""
    if not text:
        return []
    out = []
    for a in _GRAD_ANCHOR.finditer(text):
        if _CONDITIONAL.search(text[max(0, a.start() - 20):a.start()]):
            continue
        seg, anchor_end, _ = _segment(text, a)
        out.append((seg, anchor_end, anchor_end - len(a.group())) if with_start else (seg, anchor_end))
    return out


def grad_sentences(description: str) -> list:
    """Sentences of a posting that contain a graduation phrase."""
    if not description:
        return []
    return [s.strip() for s in _SENTENCE_SPLIT.split(description) if s and _GRAD_ANCHOR.search(s)]


# A sentence that shuts a group out ("Students graduating in May 2027 are not eligible") states an
# excluded window, not a required one.
_EXCLUSION = re.compile(
    r"(?:\bnot|n't)\s+(?:be\s+)?eligible\b|\bineligible\b|(?:\bnot|n't)\s+open\s+to\b|\bexcluded\b|"
    r"\b(?:cannot|can't|should\s+not|shouldn't|may\s+not|must\s+not|mustn't|need\s+not|needn't)\s+apply\b|"
    r"(?:\bnot|n't)\s+(?:able\s+to\s+apply|qualify)\b|\bcannot\s+be\s+considered\b|"
    r"\b(?:will\s+not|won't)\s+be\s+considered\b|\bnot\s+(?:be\s+)?considered\b|"
    r"(?:\bnot|n't)\s+(?:be\s+)?graduating\s+in\b",
    re.IGNORECASE)
# A sentence that invites, redirects or states a preference is not a requirement at all:
# "We also welcome candidates who ...", "New graduates ... should apply to our New Grad program",
# "Graduates of 2026 may apply to our analyst program", "May 2027 preferred".
# "Students graduating in December 2027 are also eligible": dates the posting accepts besides its requirement.
_PERMISSION = re.compile(
    r"\balso\s+(?:welcome|eligible|considered|encouraged)\b|\bare\s+(?:also\s+)?welcome\b|"
    r"\b(?:may|can)\s+also\s+apply\b|\bwill\s+also\s+be\s+considered\b|\bare\s+also\s+invited\b",
    re.IGNORECASE)
_NOT_A_REQUIREMENT = re.compile(
    r"\balso\s+(?:welcome|eligible|considered|encouraged)\b|\bare\s+(?:also\s+)?welcome\b|"
    r"\b(?:may|can)\s+(?:also\s+)?apply\b|\bencouraged\s+to\s+apply\b|\bshould\s+apply\s+(?:to|for)\b|"
    r"\bapply\s+to\s+our\b|\binstead\b|\bpreferred\b(?!\s+(?:qualifications?|skills?|experience|requirements?))|"
    r"\bpreference\b|\bideally\b|\ba\s+plus\b|"
    r"\bnice\s+to\s+have\b|\bwill\s+also\s+be\s+considered\b|"
    # sentences about another program or what happens after the internship
    r"\bnew\s+grad\b|\bprogram\s+is\s+for\b|\breturn\s+offer\s+program\b|\bwe\s+offer\b|\bseparate\b|\breturn\s+offers?\b|"
    r"\bfull[- ]time\s+(?:offer|conversion|role|position|opportunit)|\bconversion\b|\bcheck\s+out\b|"
    r"\bupon\s+graduation\b|\bafter\s+graduation\b|\b(?:associate|analyst|graduate)\s+program\b|"
    r"\bmay\s+be\s+considered\s+for\b|\bmay\s+receive\b",
    re.IGNORECASE)
_OTHER_PROGRAM = re.compile(
    r"\bnew\s+grad\b|\bfull[- ]time\s+(?:offer|conversion|role|position|opportunit)|\bconversion\b|"
    r"\breturn\s+offers?\b|\b(?:associate|analyst|graduate|rotation(?:al)?)\s+program\b", re.IGNORECASE)
# A capitalised word that is not a month or season starts a new statement in flattened text.
_NEW_STATEMENT = re.compile(
    r"\b(?!(?:" + "|".join(sorted(_MONTHS, key=len, reverse=True)) + r"|spring|summer|fall|autumn|winter)\b)"
    r"(?-i:[A-Z][a-z]+)", re.IGNORECASE)


def _tied_exclusion(s: str, a) -> bool:
    """Is an exclusion cue grammatically about this graduation phrase? "Students graduating in December 2027
    are not eligible" and "not open to students graduating in 2027" are; "Must graduate in 2029 Non-US
    candidates are not eligible" (a new statement) and "Rising seniors are not eligible; candidates must
    graduate in 2029" (another clause) are not."""
    after = s[a.end():a.end() + _CTX_AFTER]
    m = _EXCLUSION.search(after)
    if m:
        between = after[:m.start()]
        if (not re.search(r"[;.!?]", between) and not _NEW_STATEMENT.search(between)
                and not _OTHER_SUBJECT.search(between)):
            return True
    before = s[max(0, a.start() - _CTX_BEFORE):a.start()]
    last = None
    for m in _EXCLUSION.finditer(before):
        last = m
    if last:
        between = before[last.end():]
        if len(between) <= 30 and not re.search(r"[;.!?]", between) and not _NEW_STATEMENT.search(between):
            return True
    # "(not graduating in December 2027)": the negation is on the phrase itself
    return bool(re.search(r"(?:\bnot\b|n't\b)\s+(?:be\s+)?$", s[max(0, a.start() - 12):a.start()])
                and re.match(r"\s+in\b", s[a.end():a.end() + 4]))


# A second clause with its own subject between the graduation phrase and an exclusion cue: "Must graduate in
# 2028, and applicants without work authorization are not eligible" excludes the applicants, not 2028.
_OTHER_SUBJECT = re.compile(
    r",\s*(?:and|but|while)\b|\b(?:applicants?|candidates?|students?|individuals?|those|anyone|people|persons?|"
    r"interns?|employees?|residents?|citizens?|nationals?)\b", re.IGNORECASE)


# How much text around a graduation phrase decides what kind of statement it is. Job boards flatten whole
# sections into one "sentence", so a cue far from the phrase ("will not be considered" two bullets later) must
# not count.
_CTX_BEFORE, _CTX_AFTER = 40, 70


# Section headings in flattened postings: the last one before a graduation phrase says whether it is required.
_PREFERRED_HEADING = re.compile(r"\b(?:preferred|desired|bonus|nice[- ]to[- ]have)\s+(?:qualifications?|skills?|"
                                r"experience|requirements?|points?)\b|\bnice\s+to\s+have\b|\bpluses\b", re.IGNORECASE)
_REQUIRED_HEADING = re.compile(r"\b(?:required|minimum|basic|must[- ]have)\s+(?:qualifications?|skills?|"
                               r"requirements?)\b|\bwhat\s+you\s+(?:need|bring|have)\b|\brequirements\b",
                               re.IGNORECASE)


# Any other section heading ends a preferred section ("Preferred Qualifications ... Benefits").
_OTHER_HEADING = re.compile(
    r"\b(?:responsibilities|what\s+you(?:'|’)?ll\s+do|about\s+(?:the\s+|this\s+)?(?:role|team|job|position|us|company)|"
    r"benefits|compensation|pay\s+range|salary\s+range|perks|why\s+join|equal\s+opportunity|"
    r"(?:basic|minimum|required)\s+qualifications?|qualifications\s*:)", re.IGNORECASE)


def _under_preferred_heading(text: str, pos: int) -> bool:
    """Is position pos of the posting inside a preferred-qualifications section? The section runs from its heading
    through line breaks, bullets and any intervening text until another section heading (final review,
    2026-12-18: "Preferred Qualifications" on one line and "Graduating in May 2028" on the next bullet is a
    preference, not a requirement)."""
    head = text[:pos]
    pref = [m.end() for m in _PREFERRED_HEADING.finditer(head)]
    if not pref:
        return False
    other = [m.end() for m in _REQUIRED_HEADING.finditer(head)] + [m.end() for m in _OTHER_HEADING.finditer(head)]
    # the preferred heading's own words ("Preferred Qualifications:") also match _OTHER_HEADING's
    # "qualifications:"; only a heading that starts after the preferred one ends it
    other = [e for e in other if not any(p - 40 <= e <= p + 2 for p in pref)]
    return not other or max(pref) > max(other)


def grad_sentence_spans(description: str) -> list:
    """(sentence, offset) for every sentence of a posting that contains a graduation phrase."""
    out, pos = [], 0
    if not description:
        return out
    for m in list(_SENTENCE_SPLIT.finditer(description)) + [None]:
        end = m.start() if m else len(description)
        raw = description[pos:end]
        if raw and _GRAD_ANCHOR.search(raw):
            lead = len(raw) - len(raw.lstrip())
            out.append((raw.strip(), pos + lead))
        if m:
            pos = m.end()
    return out


def _merge_bounds(windows: list) -> list:
    """"no earlier than May 2028 and no later than December 2028" in one clause: one window, not two."""
    floors = [w for w in windows if w.earliest and not w.latest]
    caps = [w for w in windows if w.latest and not w.earliest]
    if len(floors) == 1 and len(caps) == 1 and floors[0].earliest <= caps[0].latest:
        rest = [w for w in windows if w not in (floors[0], caps[0])]
        return rest + [Window(floors[0].earliest, caps[0].latest)]
    return windows


def _classified_windows(description: str) -> tuple:
    """(required, excluded): the graduation windows the posting requires, and the ones it shuts out. A phrase
    with an exclusion cue close by ("Students graduating in May 2027 are not eligible") is excluded; one with an
    invitation, redirect or preference close by ("... should apply to our New Grad program", "May 2027
    preferred") is neither; anything else is required. Only dates attached to the phrase count."""
    return _read_requirements(description)[:3]


def _read_requirements(description: str) -> tuple:
    """(required, excluded, permitted, unread, groups). unread counts required-looking graduation phrases that
    carry a date but yielded no window: a mandatory date this reader could not establish. groups holds the required
    windows sentence by sentence: the dates one sentence lists are alternatives ("May 2027 or May 2028"), and
    separate required sentences must all be met ("Must graduate in 2028. Must graduate before May 2027." admits
    neither date)."""
    required, excluded, permitted, unread, groups = [], [], [], 0, []
    for s, offset in grad_sentence_spans(description):
        group = []
        if s.rstrip().endswith("?"):
            continue        # "Graduating in December 2026? Check out our New Grad role.": a question, not a rule
        for a in _GRAD_ANCHOR.finditer(s):
            if _CONDITIONAL.search(s[max(0, a.start() - 20):a.start()]):
                continue
            seg, anchor_end, end = _segment(s, a)
            clause_before = re.split(r"[;.!?:]", s[max(0, a.start() - _CTX_BEFORE):a.start()])[-1]
            near = clause_before + s[a.start():min(len(s), end + 25, a.start() + 150)]
            if _tied_exclusion(s, a):
                # "... are not eligible for full-time conversion / our New Grad program": about another program
                if re.search(r"(?:eligible|considered|open)\s+(?:to|for)\b", near, re.I) and _OTHER_PROGRAM.search(near):
                    continue
                if re.match(r"not ", seg) and not re.match(r"not ", s[max(0, a.start() - 40):]):
                    seg, anchor_end = seg[4:], anchor_end - 4   # the cue's own "not" is not a floor
                target = excluded
            elif _PERMISSION.search(near):
                target = permitted
            elif _NOT_A_REQUIREMENT.search(near) or _under_preferred_heading(description, offset + a.start()):
                continue
            else:
                target = required
            found = _merge_bounds(_windows(seg, anchor_end, anchor_end - len(a.group())))
            if (target is required and not found
                    and any(_plausible(_date_at(d, "low")) for d in _DATE_RE.finditer(seg))):
                unread += 1
            for w in found:
                if w not in target:
                    target.append(w)
                if target is required and w not in group:
                    group.append(w)
        if group:
            groups.append(group)
    return required, excluded, permitted, unread, groups


def requirements(description: str) -> tuple:
    """(required, excluded, permitted, groups) for timeline(..., groups=groups)."""
    req, excl, perm, _, groups = _read_requirements(description or "")
    return req, excl, perm, groups


def description_windows(description: str) -> list:
    """Distinct graduation windows the posting itself requires (see _classified_windows)."""
    return _classified_windows(description)[0]


def excluded_windows(description: str) -> list:
    """Graduation windows the posting shuts out ("... graduating in May 2027 are not eligible")."""
    return _classified_windows(description)[1]


def permitted_windows(description: str) -> list:
    """Graduation windows the posting also accepts ("... graduating in December 2027 are also eligible")."""
    return _classified_windows(description)[2]


# A class standing the candidate holds in 2027: a rising senior finishing in
# December 2027. Postings often give a year and a standing together ("will
# graduate in 2028 (rising senior)"); the standing then says he is who they want
# even though the year misses by a month, so the date alone is not clear evidence.
_CANDIDATE_STAGE = re.compile(
    r"\brising\s+seniors?\b|\bsenior\s+(?:year|standing)\b|\bfinal[- ]year\b|\bfourth[- ]year\b"
    r"|\bjuniors?\s+(?:and|or)\s+seniors?\b",
    re.IGNORECASE)


def names_candidate_stage(description: str) -> bool:
    """Does a graduation sentence of the posting also name a class standing the candidate holds, as someone it
    wants? "Not open to rising seniors" and "rising seniors are not eligible" do not count."""
    for s in grad_sentences(description):
        for m in _CANDIDATE_STAGE.finditer(s):
            pre = s[max(0, m.start() - 30):m.start()]
            post = s[m.end():m.end() + 30]
            if re.search(r"not\s+open\s+to|n't\s+open\s+to|not\s+for|excluding|except|other\s+than", pre, re.I):
                continue
            if re.match(r"\s*(?:are|is)\s+(?:not\s+eligible|ineligible|excluded)", post, re.I):
                continue
            return True
    return False


def timeline(windows: list, excluded: list = (), permitted: list = (), groups: list = None) -> Optional[str]:
    """Which graduation date a posting accepts, checked in order: "default" (December 2027
    fits the requirement, or there is none, and no excluded window covers it),
    "alternative" (only May 2028 does), "neither", or None when the posting states neither
    a required nor an excluded window. With groups (one list of windows per required sentence), a date
    fits the requirement only when it fits a window of every group; without them, any window."""
    if not windows and not excluded:
        return None

    def required_ok(grad):
        if groups:
            return all(any(fits(w, grad) for w in g) for g in groups)
        return not windows or any(fits(w, grad) for w in windows)

    def ok(grad):
        return ((required_ok(grad) or any(fits(p, grad) for p in permitted))
                and not any(fits(e, grad) for e in excluded))
    if ok(CANDIDATE_GRAD):
        return "default"
    if ok(ALTERNATIVE_GRAD):
        return "alternative"
    return "neither"


# What the posting's graduation requirement says about his two dates (final review, 2026-12-18). Carried through
# the apply agent's queue, the résumé builder and the form step, so "neither date qualifies" and "the requirement
# could not be read" never turn into the same December default as a verified fit.
DECISIONS = ("default_fits", "alternative_only", "neither", "no_evidence", "no_requirement")


def graduation_decision(description: str) -> dict:
    """{"graduation_status": one of DECISIONS, "graduation_timeline": "default" | "alternative", "windows": [...]}.

      default_fits      December 2027 meets every stated requirement (or a permitted window) and no exclusion
                        covers it. Printed date December 2027.
      alternative_only  December 2027 fails and May 2028 (his semester-off date) meets it. Printed May 2028.
      neither           Neither date qualifies. Printed December 2027; the conflict stays visible and nothing is
                        submitted automatically.
      no_evidence       A required-looking graduation phrase carries a date this reader could not establish.
                        Printed December 2027; held like "neither".
      no_requirement    No graduation date restriction. Printed December 2027.
    """
    req, excl, perm, unread, groups = _read_requirements(description or "")
    tl = timeline(req, excl, perm, groups)
    if tl == "neither":
        status = "neither"
    elif unread:
        # a mandatory graduation date this reader could not establish: whatever the readable sentences say, the
        # requirement as a whole is unresolved (independent verification, 2026-12-19)
        status = "no_evidence"
    elif tl == "default":
        status = "default_fits"
    elif tl == "alternative":
        status = "alternative_only"
    else:
        status = "no_requirement"
    return {"graduation_status": status,
            "graduation_timeline": "alternative" if status == "alternative_only" else "default",
            "windows": [w.describe() for w in req]}


def resume_timeline(description: str) -> str:
    """The graduation date to print and answer for this posting: "alternative" (May 2028) when the posting's
    requirement fails December 2027 and May 2028 meets it, otherwise "default" (December 2027; never a third
    date). The apply agent passes this to the résumé builder, so the star, the résumé and every form answer
    come from one reading of the posting."""
    return graduation_decision(description)["graduation_timeline"]


def months_outside(window: Window, grad: tuple = CANDIDATE_GRAD) -> int:
    """How many months grad falls outside window; 0 when it fits."""
    def n(ym):
        return ym[0] * 12 + ym[1]
    if window.earliest and grad < window.earliest:
        return n(window.earliest) - n(grad)
    if window.latest and grad > window.latest:
        return n(grad) - n(window.latest)
    return 0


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
    # The reason is the model's own sentence about graduation: read it like a posting
    # first ("Must graduate May 2028"), then without requiring a graduation phrase next
    # to each date ("Requires May 2028 or later"), then, as a last resort, its one date
    # ("Requires Spring 2028 graduation").
    found = windows_in(head) or _windows(_expand_shared_year(head))
    if not found:
        dates = [m for m in _DATE_RE.finditer(head) if _plausible(_date_at(m, "low"))]
        if len(dates) == 1:
            found = [Window(_date_at(dates[0], "low"), _date_at(dates[0], "high"))]
    return found[0] if len(found) == 1 else None
