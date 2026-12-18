"""Daily coverage audit: what did the bot fail to find, and how did it treat what it found?

The bot knows how many jobs it found; it does not know how many it missed.
This answers four questions for a recent sample of published internships:

  1. Did we discover it?
  2. How quickly?
  3. If we rejected it, why (title gate, co-op, graduation date, location, other)?
  4. If it was worth applying to, how loud was the push?

Two measurements, reported separately:

  internal  Rows from the trackers the bot watches (github_sources._SOURCES).
            A miss here is a processing failure, not a coverage gap.
  external  Rows from a tracker the bot does NOT watch
            (vanshb03/Summer2027-Internships). A miss here is a real gap.
            It must stay out of _SOURCES, or it stops being independent.

Tracker dates are whole days ("2d", "Dec 17"), so delay against a tracker is
reported in days and is an estimate. Minute-level discovery time comes only
from boards that publish a real timestamp (Ashby, SmartRecruiters).

Read-only on jobs: one batched unknown-candidates call per sample, then small
batches by norm_key. Writes only bot_state (coverage_audit_last,
coverage_audit_history). No model calls. One low-priority push when misses
pass a threshold or a rejection bucket doubles against its weekly average.

    cd scraper && python coverage_audit.py           # report, store, maybe push
    cd scraper && python coverage_audit.py --dry-run # report only
"""

import hashlib
import json
import re
import statistics
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from dotenv import load_dotenv
load_dotenv(Path(__file__).parent.parent / ".env")

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

import requests

import classifier
import github_sources
import gold_star
import main
from config import NTFY_TOPIC
from db import find_unknown_candidates, get_client, get_state, job_norm_key, norm_company, set_state
from term_pref import preferred_start

SAMPLE_DAYS = 3
CAP = 150                      # rows per measurement; truncation is logged
MISS_ALERT = 5                 # external misses that earn a push
HISTORY_DAYS = 8
EXTERNAL = ("https://raw.githubusercontent.com/vanshb03/Summer2027-Internships/dev/README.md",
            "vanshb03/Summer2027-Internships")

_MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}
_PIPE_ROW = re.compile(r"^\|(.+)\|\s*$")
_HREF = re.compile(r'href="([^"]+)"')
_TAG = re.compile(r"<[^>]+>")
_MONTH_DAY = re.compile(r"^([A-Za-z]{3})[a-z]*\.?\s+(\d{1,2})$")


def relevant(row: dict) -> bool:
    """Software or data internship in the US (or with no location stated)."""
    if not main._SOFTWARE_TOKEN_RE.search(row.get("title") or ""):
        return False
    loc = row.get("location") or ""
    if loc and not (classifier._US_STATE_RE.search(loc) or classifier._US_WORD_RE.search(loc)):
        if classifier._FOREIGN_RE.search(loc):
            return False
    return True


def _posted_day(text: str, today: date):
    m = _MONTH_DAY.match(text.strip())
    if not m or m.group(1).lower() not in _MONTHS:
        return None
    month, day = _MONTHS[m.group(1).lower()], int(m.group(2))
    year = today.year if month <= today.month else today.year - 1
    try:
        return date(year, month, day)
    except ValueError:
        return None


def parse_external(markdown: str, today: date) -> list:
    """Rows of a markdown pipe table: Company | Role | Location | link | "Dec 17"."""
    rows, last_company = [], None
    for line in markdown.splitlines():
        m = _PIPE_ROW.match(line)
        if not m:
            continue
        cells = [c.strip() for c in m.group(1).split("|")]
        if len(cells) < 5 or cells[0].lower() == "company" or set(cells[0]) <= set("-: "):
            continue
        company = _TAG.sub("", cells[0]).strip().strip("*")
        if company in ("↳", "") and last_company:
            company = last_company
        last_company = company
        link = _HREF.search(cells[-2])
        posted = _posted_day(_TAG.sub("", cells[-1]), today)
        if not (company and link and posted):
            continue
        title = _TAG.sub("", cells[1]).strip()
        rows.append({
            # A gh: id keys the row as an internship whatever its title says,
            # exactly as the watched trackers' rows are keyed (db.job_norm_key).
            "id": "gh:x" + hashlib.sha1(link.group(1).encode()).hexdigest()[:14],
            "company": company, "title": title,
            "location": _TAG.sub(" ", cells[2]).strip(),
            "url": link.group(1), "posted_day": posted,
        })
    return rows


def internal_sample(today: date) -> list:
    saved = github_sources.MAX_AGE_DAYS
    github_sources.MAX_AGE_DAYS = SAMPLE_DAYS
    rows = []
    try:
        for url, name in github_sources._SOURCES:
            try:
                resp = requests.get(url, timeout=20)
                resp.raise_for_status()
                rows += github_sources._parse_readme(resp.text, name)
            except Exception as exc:
                print(f"  internal source unreadable, skipped: {name}: {exc}")
    finally:
        github_sources.MAX_AGE_DAYS = saved
    for r in rows:
        # _make_job stamps posted_at = now - age; keep the day.
        r["posted_day"] = datetime.fromisoformat(r["posted_at"]).date()
    return rows


def external_sample(today: date) -> list:
    resp = requests.get(EXTERNAL[0], timeout=20)
    resp.raise_for_status()
    since = today - timedelta(days=SAMPLE_DAYS)
    return [r for r in parse_external(resp.text, today) if r["posted_day"] >= since]


def _dedupe(rows: list) -> list:
    seen, out = set(), []
    for r in rows:
        r["norm_key"] = job_norm_key(r)
        if r["norm_key"] in seen:
            continue
        seen.add(r["norm_key"])
        out.append(r)
    return out


def bucket(reason: str) -> str:
    reason = reason or ""
    if reason.startswith("Pre-filtered: no internship marker") or reason.startswith("Pre-filtered: seniority") \
            or reason.startswith("Pre-filtered: new grad"):
        return "title gate"
    if "co-op" in reason.lower() and reason.startswith("Pre-filtered"):
        return "co-op"
    if re.search(r"graduat", reason, re.I):
        return "graduation"
    if re.search(r"based in|non-us|outside the us|work authorization", reason, re.I):
        return "location"
    return "other"


def loudness(row: dict) -> str:
    if row["tier"] not in ("APPLY", "APPLY_CAVEAT"):
        return "none (rejected)"
    if not row.get("notified_at"):
        return "not pushed"
    if gold_star.is_starred(row):
        return "high (star)"
    if row["tier"] == "APPLY" and preferred_start(row):
        return "high (spring)"
    return "low"


_ROLE_NOISE = {
    "intern", "interns", "internship", "internships", "co", "op", "coop", "program", "the", "and",
    "of", "for", "a", "an", "in", "to", "spring", "summer", "fall", "autumn", "winter", "student",
    "undergraduate", "us", "usa", "remote", "hybrid", "onsite",
}


def role_words(title: str) -> set:
    words = re.findall(r"[a-z0-9]+", (title or "").lower())
    out = set()
    for w in words:
        if w in _ROLE_NOISE or re.fullmatch(r"(?:20)?2\d", w):
            continue
        # "engineering" and "engineer", "analytics" and "analyst" are one role.
        # First five letters: "engineer"/"engineering", "analyst"/"analytics",
        # "scientist"/"science" and "developer"/"development" become one word.
        out.add(w[:5])
    return out


def company_word(name: str) -> str:
    """The first word of 3+ letters in the normalised company name: "B. Braun
    Group" and "B. Braun Medical Inc. (US)" both give "braun"; "Panasonic
    Holdings" and "Panasonic North America" both give "panasonic". Trackers
    and LinkedIn spell the same employer differently, so exact names miss real
    matches. An abbreviation ("UTA" for Utah Transit Authority) still misses."""
    words = [w for w in re.findall(r"[a-z0-9]+", norm_company(name or "")) if len(w) >= 3]
    return words[0] if words else ""


def loose_matches(rows: list, since_days: int = 21) -> dict:
    """norm_key -> stored row, for rows the exact keys missed, matched on the
    company's main word and the same role words (terms, years, filler ignored).
    One query per 20 company words, bounded by found_at."""
    if not rows:
        return {}
    since = (datetime.now(timezone.utc) - timedelta(days=since_days)).isoformat()
    words = sorted({w for w in (company_word(r["company"]) for r in rows) if len(w) >= 3})
    cols = ("id, company, title, tier, reason, found_at, notified_at, norm_key, "
            "is_easy_apply, salary, suggested_resume")
    stored = []
    for i in range(0, len(words), 20):
        pattern = ",".join(f"company.ilike.*{w}*" for w in words[i:i + 20])
        stored += (get_client().table("jobs").select(cols).or_(pattern)
                   .gte("found_at", since).execute().data)
    out = {}
    for r in rows:
        want = role_words(r["title"])
        word = company_word(r["company"])
        if not want or not word:
            continue
        for s in stored:
            if company_word(s["company"]) != word:
                continue
            have = role_words(s["title"])
            # Equal role words, or one side contains the other when the shorter
            # side is specific (3+ words). "Software Engineer" alone must not
            # match "Embedded Software Engineering".
            shared = len(want & have)
            # Equal role words, or 3+ shared words covering three quarters of
            # the shorter title ("CSR Intern, Health and Wellness Data and
            # Analytics" vs the title with "Corporate Social Responsibility"
            # spelled out). "Software Engineer" alone never matches
            # "Embedded Software Engineering": only two words are shared.
            if want == have or (shared >= 3 and shared >= 0.75 * min(len(want), len(have))):
                if r["norm_key"] not in out or s["found_at"] < out[r["norm_key"]]["found_at"]:
                    out[r["norm_key"]] = s
    return out


def stored_by_key(keys: list) -> dict:
    client, out = get_client(), {}
    cols = ("id, company, title, tier, reason, found_at, notified_at, norm_key, "
            "is_easy_apply, salary, suggested_resume")
    for i in range(0, len(keys), 40):
        for r in client.table("jobs").select(cols).in_("norm_key", keys[i:i + 40]).execute().data:
            # Keep the earliest sighting of each key.
            if r["norm_key"] not in out or r["found_at"] < out[r["norm_key"]]["found_at"]:
                out[r["norm_key"]] = r
    return out


def measure(name: str, rows: list, today: date) -> dict:
    rows = _dedupe([r for r in rows if relevant(r)])
    truncated = max(0, len(rows) - CAP)
    rows = rows[:CAP]
    unknown = find_unknown_candidates(rows) if rows else set()
    # Rows listed today may still be on their way through the watcher.
    found = stored_by_key([r["norm_key"] for r in rows if r["id"] not in unknown])
    # The same role under a different title ("[2027] X Intern" vs "X Intern").
    found.update(loose_matches([r for r in rows if r["id"] in unknown]))
    # Rows listed today may still be on their way through the watcher.
    misses = [r for r in rows if r["norm_key"] not in found and r["posted_day"] < today]
    delays, buckets, loud = [], {}, {}
    for r in rows:
        s = found.get(r["norm_key"])
        if not s:
            continue
        delays.append((datetime.fromisoformat(s["found_at"]).date() - r["posted_day"]).days)
        if s["tier"] == "INELIGIBLE":
            b = bucket(s["reason"])
            buckets[b] = buckets.get(b, 0) + 1
        level = loudness(s)
        loud[level] = loud.get(level, 0) + 1
    return {
        "sample": len(rows), "truncated": truncated, "found": len(found), "missed": len(misses),
        "median_delay_days_estimate": statistics.median(delays) if delays else None,
        "rejected_by": buckets, "push_loudness": loud,
        "misses": [{"company": r["company"], "title": r["title"], "location": r["location"],
                    "url": r["url"], "posted": r["posted_day"].isoformat()} for r in misses[:20]],
    }


def board_latency() -> dict:
    """Minutes from publication to discovery, for boards that publish a real time."""
    since = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
    rows = (get_client().table("jobs").select("found_at, posted_at, target_key")
            .gte("found_at", since).like("id", "ats:%").not_.is_("posted_at", "null")
            .limit(1000).execute().data)
    mins = []
    for r in rows:
        if not str(r.get("target_key") or "").startswith(("ashby:", "smartrecruiters:")):
            continue
        d = (datetime.fromisoformat(r["found_at"]) - datetime.fromisoformat(r["posted_at"])).total_seconds() / 60
        if 0 <= d < 60 * 24 * 7:
            mins.append(d)
    return {"rows": len(mins), "median_minutes": round(statistics.median(mins), 1) if mins else None}


def _push(message: str) -> None:
    if not NTFY_TOPIC:
        return
    try:
        requests.post(f"https://ntfy.sh/{NTFY_TOPIC}", data=message.encode("utf-8"),
                      headers={"Title": "Coverage audit", "Priority": "low", "Tags": "mag"},
                      timeout=10).raise_for_status()
    except Exception as exc:
        print(f"  push failed: {exc}")


def alert_reasons(summary: dict, history: list) -> list:
    reasons = []
    ext = summary["external"]
    if ext.get("missed", 0) > MISS_ALERT:
        reasons.append(f"{ext['missed']} relevant roles on an unwatched tracker are not in the database")
    if summary["internal"].get("missed", 0) > MISS_ALERT:
        reasons.append(f"{summary['internal']['missed']} rows from watched trackers never reached the database")
    past = [h for h in history if h.get("day") != summary["day"]][-7:]
    if past:
        for b, n in summary["external"].get("rejected_by", {}).items():
            avg = sum(h.get("external", {}).get("rejected_by", {}).get(b, 0) for h in past) / len(past)
            if n >= 3 and n >= 2 * max(avg, 1):
                reasons.append(f"'{b}' rejections doubled ({n} vs ~{avg:.1f}/day)")
    return reasons


def run(dry_run: bool) -> dict:
    today = datetime.now(timezone.utc).date()
    summary = {"day": today.isoformat(), "at": datetime.now(timezone.utc).isoformat(timespec="minutes")}
    try:
        summary["internal"] = measure("internal", internal_sample(today), today)
    except Exception as exc:
        summary["internal"] = {"error": str(exc)[:200]}
    try:
        summary["external"] = measure("external", external_sample(today), today)
    except Exception as exc:
        summary["external"] = {"error": str(exc)[:200]}
    try:
        summary["board_latency"] = board_latency()
    except Exception as exc:
        summary["board_latency"] = {"error": str(exc)[:200]}

    print(json.dumps(summary, indent=2, default=str))
    if dry_run:
        return summary

    try:
        history = json.loads(get_state("coverage_audit_history") or "[]")
    except ValueError:
        history = []
    reasons = alert_reasons(summary, history)
    history = [h for h in history if h.get("day") != summary["day"]]
    history.append({"day": summary["day"],
                    "internal": {k: summary["internal"].get(k) for k in ("sample", "missed")},
                    "external": {k: summary["external"].get(k) for k in ("sample", "missed", "rejected_by")}})
    set_state("coverage_audit_last", json.dumps(summary, default=str))
    set_state("coverage_audit_history", json.dumps(history[-HISTORY_DAYS:], default=str))
    if reasons:
        _push("; ".join(reasons))
    return summary


if __name__ == "__main__":
    run(dry_run="--dry-run" in sys.argv[1:])
