"""Is this text really the posting's description?

An HTTP 200 proves only that a server answered. Career sites answer with login
walls, "this job is no longer available" pages, access-denied and CAPTCHA pages,
JavaScript shells ("please enable JavaScript", "unsupported browser"), generic
careers landing pages and, after a redirect, some other job. Each of those used
to be stored as the description of the job that was asked for, or silently
dropped with nothing recorded.

assess(text, title) answers (ok, reason), and the reason names the failure the
same way description_status does:

  ok          the posting's own text
  closed      the site says the job is closed or gone
  blocked     a login, access-denied or CAPTCHA page
  invalid     too short, a JavaScript shell, a landing page, or text that never
              names the role the row is for

The 200-character floor is the one the classifier already uses
(classifier._MIN_REAL_DESCRIPTION); test_description_recovery.py keeps them equal.
Text from a tracker (job["terms"]) is never part of what is assessed.

Pure: no network, no database.
"""

import re

MIN_REAL_DESCRIPTION = 200

# Checked on the start of the text, where these pages put their message. A
# real posting can mention "sign in" or "cookies" further down without being
# a login wall.
_HEAD = 600

_CLOSED = re.compile(
    r"no longer (?:available|accepting|open|active|posted)|(?:job|position|posting|requisition|opening)"
    r" (?:is|has been) (?:closed|filled|removed|expired)|has expired|page (?:you are looking for |you requested )?"
    r"(?:could not be found|does not exist|was not found|cannot be found)|\b404\b.{0,20}not found"
    r"|job not found|position not found|this job has been (?:closed|filled|removed)",
    re.I)
_BLOCKED = re.compile(
    r"access denied|request (?:blocked|rejected)|verify you are (?:a )?human|are you a robot|captcha"
    r"|unusual traffic|attention required|forbidden\b|you don't have permission|not authori[sz]ed"
    r"|(?:sign|log) ?in to (?:continue|view|apply|see)|please (?:sign|log) ?in\b",
    re.I)
_SHELL = re.compile(
    r"(?:enable|turn on) javascript|javascript (?:is )?(?:required|disabled)|unsupported browser"
    r"|browser (?:is )?not supported|loading\.\.\.\s*$",
    re.I)
_LANDING = re.compile(
    r"search (?:all )?jobs|browse (?:all )?(?:jobs|openings)|join our talent (?:community|network)"
    r"|view all (?:jobs|openings|positions)|explore (?:careers|opportunities)",
    re.I)

# Words a title carries that say nothing about the role.
_TITLE_NOISE = {
    "intern", "interns", "internship", "co", "op", "coop", "the", "and", "of", "for", "a", "an", "in", "to",
    "with", "on", "at", "or", "spring", "summer", "fall", "autumn", "winter", "remote", "hybrid", "onsite",
    "program", "student", "undergraduate", "graduate", "temporary", "part", "time", "full", "i", "ii", "iii",
    "us", "usa", "new", "level", "entry",
}


def _role_words(title: str) -> set:
    words = re.findall(r"[a-z][a-z0-9+#]*", (title or "").lower())
    return {w[:5] for w in words if w not in _TITLE_NOISE and not re.fullmatch(r"(?:19|20)\d\d", w) and len(w) > 1}


def names_the_role(text: str, title: str) -> bool:
    """Does the text name any of the title's role words? Deliberately loose: on
    600 stored descriptions of recent APPLY jobs (2026-12-18), "at least half of
    the words" rejected 23 real postings ("SWE Intern" whose text says "software
    engineer", plant and energy roles that never repeat their title). A redirect
    to another job or a company biography usually names none of them. Titles
    with fewer than two role words are not judged."""
    want = _role_words(title)
    if len(want) < 2:
        return True
    have = {w[:5] for w in re.findall(r"[a-z][a-z0-9+#]*", (text or "").lower())}
    return bool(want & have)


def assess(text, title: str = "") -> tuple:
    """(ok, reason) for text offered as the description of a job titled title."""
    body = (text or "").strip()
    head = body[:_HEAD]
    if _CLOSED.search(head):
        return False, "closed"
    if _BLOCKED.search(head) and len(body) < 3000:
        return False, "blocked"
    if len(body) < MIN_REAL_DESCRIPTION:
        return False, "invalid:too_short"
    if _SHELL.search(head) and len(body) < 3000:
        return False, "invalid:javascript_shell"
    if title and not names_the_role(body, title):
        if _LANDING.search(body[:2000]):
            return False, "invalid:landing_page"
        return False, "invalid:other_role"
    return True, "ok"
