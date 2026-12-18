#!/usr/bin/env python3
"""Recover missing job descriptions, a bounded number of times, from the home connection.

WHY: a job judged without its description is capped at APPLY_CAVEAT, so it can
never be starred or applied to automatically, and a wrong rejection made from a
title alone is never revisited. In the week to 2026-12-18, 231 of 817 actionable
rows had no description; 133 were Workday postings, which answer GitHub's
runners HTTP 429 (since 2026-11-16) and answer the owner's PC normally (22 of 24
recovered in a sample read from it). See the 2026-12-16 investigation.

WHAT, for each selected row:
  1. A row with the same requisition (target_key) that already holds a valid
     description lends it: the identical posting, proven by the employer's own
     identifier. Never by company or title similarity.
  2. Otherwise the posting is read through external_descriptions.fetch_posting_outcome
     (or LinkedIn's guest detail endpoint for a LinkedIn row), and the text is
     accepted only if description_quality.assess accepts it for this title.
  3. The outcome is written to jobs.description_status, with the attempt count
     and time. Temporary failures (429, 5xx, timeouts) are tried again after
     15 min, 1 h, 4 h and 12 h, then given up. Closed, blocked, unsupported,
     unparseable and invalid outcomes are final: no row is read twice for those.

WHERE THE TEXT GOES:
  ongoing      Rows found since recovery started (bot_state description_recovery_since).
               The description is stored and the row set to PENDING, so the scrape's
               retry_pending re-judges it with the existing rules. Its notification
               claim was taken when it was first pushed, so the ledger stops a
               second push; a row never pushed before (parked 'awaiting', or
               rejected and now worth applying to) is pushed once, normally.
  awaiting     Rows the runner parked because it could not read Workday
               (description_status 'awaiting'): same as ongoing, PENDING already.
  historical   Rows found before recovery started. The description is stored and
               the tier left alone (description_status 'recovered_hold');
               reclassify_recovered.py re-judges them separately, so historical
               results never enter the apply agent's path unseen.

Only rows still 'new' or 'saved' are touched: applied, dismissed, rejected and
archived rows keep everything they have. A valid stored description is never
replaced, and every write is conditional on the row still lacking one.

    python description_recovery.py --ongoing            # the PC's scheduled run (PM2)
    python description_recovery.py --historical [--write] [--limit N]
    python description_recovery.py --dry-run --ongoing  # read and report, write nothing
"""

import json
import logging
import os
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from dotenv import load_dotenv

load_dotenv(os.environ.get("JOB_BOT_RELAY_ENV") or Path(__file__).parent.parent / ".env")

import description_quality
import gold_star
from external_descriptions import fetch_posting_outcome
from term_pref import preferred_start

log = logging.getLogger("description_recovery")

ONGOING_DAYS = 7
HISTORICAL_DAYS = 45
PER_RUN = 40
# Workday rate-limits a connection that reads too many postings: on 2026-12-18
# a one-off pass of ~300 Workday reads at 1.5 s spacing over 20 minutes was
# followed by HTTP 429 to every read from the home connection, which the Workday
# relay shares. So every run reads at most WORKDAY_PER_RUN Workday postings,
# WORKDAY_PAUSE_S apart, and stops reading Workday for the rest of the run at
# the first 429. LinkedIn gets the same treatment. The historical backlog is
# worked through by these scheduled runs, never by a burst.
WORKDAY_PER_RUN = 10
LINKEDIN_PER_RUN = 6
PAUSE_S = 1.5
WORKDAY_PAUSE_S = 4.0
LINKEDIN_PAUSE_S = 5.0
# Rows per (status, tier) selection query; only rows still due come back.
SELECT_LIMIT = 60
BACKOFF_MIN = (15, 60, 240, 720)          # before attempts 2, 3, 4 and 5
MAX_ATTEMPTS = len(BACKOFF_MIN) + 1
SINCE_KEY = "description_recovery_since"
LAST_KEY = "description_recovery_last"
RECOVERED_REASON = "Awaiting classification — description recovered"
WORKABLE_STATUSES = ("new", "saved")
FINAL = ("closed:", "blocked:", "unsupported:", "parse_failed:", "invalid:", "gave_up:")

COLS = ("id, title, company, location, url, apply_url, tier, status, reason, found_at, target_key, "
        "terms, is_easy_apply, salary, suggested_resume, description_status, description_attempts, "
        "description_checked_at")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: datetime) -> str:
    return dt.isoformat(timespec="seconds")


def _when(value):
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def due(row: dict, now: datetime) -> bool:
    """Is this row's next attempt due? Final outcomes never are."""
    status = row.get("description_status") or ""
    if status.startswith(FINAL) or status in ("recovered", "recovered_hold", "reclassified", "held_star"):
        return False
    attempts = row.get("description_attempts") or 0
    if attempts == 0 or status == "awaiting" and attempts == 0:
        return True
    if attempts >= MAX_ATTEMPTS:
        return False
    checked = _when(row.get("description_checked_at"))
    return checked is None or now - checked >= timedelta(minutes=BACKOFF_MIN[min(attempts, len(BACKOFF_MIN)) - 1])


def priority(row: dict) -> tuple:
    """Smaller sorts first: parked rows waiting on this, then spring and January
    starts, then Summer 2027, then gold-star companies, then the newest."""
    title = row.get("title") or ""
    starred_company = gold_star.is_starred({**row, "tier": "APPLY", "salary": None, "suggested_resume": None,
                                            "is_easy_apply": False})
    found = _when(row.get("found_at")) or datetime(2000, 1, 1, tzinfo=timezone.utc)
    return (row.get("description_status") != "awaiting",
            preferred_start(row) is None,
            "summer 2027" not in title.lower() and "2027" not in title,
            not starred_company,
            -found.timestamp())


def is_linkedin(row: dict) -> bool:
    return str(row.get("id") or "").isdigit()


# ── Selection ─────────────────────────────────────────────────────────────

def _select(client, *, since: datetime, until: datetime | None, tiers: list, limit: int = SELECT_LIMIT,
            statuses=WORKABLE_STATUSES, extra=None) -> list:
    """Rows found in [since, until) with no description, in one of tiers, still
    open to the owner. One query per (status, tier), each an index range scan
    (jobs_dash_idx / jobs_new_tier_found_idx are keyed on status, tier,
    found_at). A single query over every tier at once walked the whole found_at
    range and hit the statement timeout on 2026-12-18. Descriptions are not read."""
    rows = []
    for status in statuses:
        for tier in tiers:
            q = (client.table("jobs").select(COLS).eq("status", status).eq("tier", tier)
                 .gte("found_at", _iso(since)).is_("description", "null")
                 # Only rows that can still be due: never tried, temporary, or parked.
                 .or_("description_status.is.null,description_status.like.temporary:*,"
                      "description_status.eq.awaiting"))
            if until is not None:
                q = q.lt("found_at", _iso(until))
            if extra:
                q = extra(q)
            rows += q.order("found_at", desc=True).limit(limit).execute().data or []
    return rows


# Title-only rejections worth a second look: degree level or seniority judged
# from a title. Location and field calls are left alone; a description rarely
# changes them (2026-12-16 investigation: about 20 of 656 were this kind).
_RECHECK_REJECTION = ("master", "phd", "ph.d", "graduate", "degree", "senior", "years of experience",
                      "experience required", "mba")


def rejection_worth_rechecking(row: dict) -> bool:
    reason = (row.get("reason") or "").lower()
    if reason.startswith(("pre-filtered", "overridden")):
        return False
    return any(word in reason for word in _RECHECK_REJECTION)


def select_ongoing(client, now: datetime, cutoff: datetime) -> list:
    rows = _select(client, since=max(cutoff, now - timedelta(days=ONGOING_DAYS)), until=None,
                   tiers=["APPLY", "APPLY_CAVEAT", "PENDING"])
    # A PENDING row is only this job's when the runner parked it for its description;
    # other PENDING rows are waiting on the classifier and keep whatever they have.
    rows = [r for r in rows if r["tier"] != "PENDING" or r.get("description_status") == "awaiting"]
    return sorted((r for r in rows if due(r, now)), key=priority)


REJECTION_DAYS = 21


def _rejection_filter(q):
    """Server-side, so the scan returns only the few rejections worth a look."""
    words = ",".join(f"reason.ilike.*{w}*" for w in ("master", "phd", "degree", "senior", "experience",
                                                       "mba", "graduate"))
    return q.not_.ilike("reason", "Pre-filtered*").not_.ilike("reason", "Overridden*").or_(words)


def select_historical(client, now: datetime, cutoff: datetime) -> list:
    since = now - timedelta(days=HISTORICAL_DAYS)
    rows = _select(client, since=since, until=cutoff, tiers=["APPLY", "APPLY_CAVEAT"])
    rejected = _select(client, since=max(now - timedelta(days=REJECTION_DAYS), since), until=cutoff,
                       tiers=["INELIGIBLE"], statuses=("new",), extra=_rejection_filter)
    rows += [r for r in rejected if rejection_worth_rechecking(r)]
    return sorted((r for r in rows if due(r, now)), key=priority)


# ── Twins: the same requisition already holding a description ────────────

def twin_descriptions(client, rows: list) -> dict:
    """target_key -> a valid description stored on another row of that target.
    target_key is the employer's own identifier (target_key.py), so a match is
    the same posting; nothing here matches on company or title."""
    keys = sorted({r["target_key"] for r in rows if r.get("target_key")})
    found: dict = {}
    for i in range(0, len(keys), 50):
        for r in (client.table("jobs").select("target_key, title, description")
                  .in_("target_key", keys[i:i + 50]).not_.is_("description", "null").execute().data or []):
            ok, _ = description_quality.assess(r.get("description"), r.get("title") or "")
            if ok and r["target_key"] not in found:
                found[r["target_key"]] = r["description"]
    return found


# ── Reading one row ───────────────────────────────────────────────────────

def read_linkedin(row: dict):
    from linkedin import fetch_description
    text = fetch_description(row["id"])[0]
    if not text:
        return None, "temporary:linkedin_no_answer"
    ok, why = description_quality.assess(text, row.get("title") or "")
    return (text, "ok") if ok else (None, why if ":" in why else f"{why}:linkedin")


def read_row(row: dict, twins: dict):
    """(text or None, outcome, source)."""
    twin = twins.get(row.get("target_key") or "")
    if twin:
        return twin, "ok", "twin"
    if is_linkedin(row):
        text, outcome = read_linkedin(row)
        return text, outcome, "linkedin"
    link = row.get("apply_url") or row.get("url") or ""
    text, _places, outcome = fetch_posting_outcome(link, row.get("title") or "")
    return text, outcome, "fetch"


# ── Writing one outcome ───────────────────────────────────────────────────

def plan_write(row: dict, text, outcome: str, mode: str, now: datetime) -> dict:
    """The column values to write for this row and outcome. Pure, so it is tested
    directly: the status, tier and history rules all live here."""
    attempts = (row.get("description_attempts") or 0) + 1
    base = {"description_attempts": attempts, "description_checked_at": _iso(now)}
    awaiting = row.get("tier") == "PENDING" and row.get("description_status") == "awaiting"
    if outcome == "ok" and text:
        if mode == "historical":
            return {**base, "description": text, "description_status": "recovered_hold"}
        update = {**base, "description": text, "description_status": "recovered", "reason": RECOVERED_REASON}
        if not awaiting:
            update["tier"] = "PENDING"
        return update
    if outcome.startswith("temporary:") and attempts >= MAX_ATTEMPTS:
        outcome = "gave_up:" + outcome.split(":", 1)[1]
    update = {**base, "description_status": outcome}
    if awaiting and not outcome.startswith("temporary:"):
        # Nothing more will come: let retry_pending judge it from its title now.
        update["reason"] = f"Awaiting classification — no description ({outcome})"
    return update


def write(client, row: dict, update: dict) -> bool:
    """Conditional on the row being as it was read: same tier and status, still no
    description. A row the owner acted on meanwhile is left alone."""
    q = (client.table("jobs").update(update).eq("id", row["id"]).eq("tier", row["tier"])
         .eq("status", row["status"]).is_("description", "null"))
    return bool(q.execute().data)


# ── A run ─────────────────────────────────────────────────────────────────

def recovery_since(client, now: datetime, dry_run: bool) -> datetime:
    from db import read_state, set_state
    raw = read_state(SINCE_KEY)
    if raw and _when(raw):
        return _when(raw)
    if not dry_run:
        set_state(SINCE_KEY, _iso(now))
        log.info("Recovery starts now (%s): rows found before it are historical.", _iso(now))
    return now


def _is_workday(row: dict) -> bool:
    link = (row.get("apply_url") or row.get("url") or "").lower()
    return "myworkdayjobs.com" in link or "myworkdaysite.com" in link


def run(mode: str, dry_run: bool = False, limit: int = PER_RUN, client=None, now=None) -> dict:
    """mode 'ongoing' (the schedule): rows found since recovery started, then the
    historical backlog with whatever room is left. mode 'historical': only the
    backlog. Both obey the same Workday and LinkedIn limits."""
    from db import get_client, get_state, set_state
    client = client or get_client()
    now = now or _now()
    cutoff = recovery_since(client, now, dry_run or mode == "historical")
    rows = select_ongoing(client, now, cutoff) if mode == "ongoing" else []
    if len(rows) < limit:
        rows += select_historical(client, now, cutoff)
    batch = rows[:limit]
    twins = twin_descriptions(client, batch)
    log.info("%s: %d row(s) due, up to %d this run (Workday <= %d, LinkedIn <= %d), %d with a stored twin%s",
             mode, len(rows), len(batch), WORKDAY_PER_RUN, LINKEDIN_PER_RUN, len(twins),
             " (dry run)" if dry_run else "")

    counts: dict = {}
    recovered = []
    read = {"workday": 0, "linkedin": 0}
    tripped = set()
    for row in batch:
        family = "workday" if _is_workday(row) else "linkedin" if is_linkedin(row) else None
        has_twin = bool(twins.get(row.get("target_key") or ""))
        if family and not has_twin:
            cap = WORKDAY_PER_RUN if family == "workday" else LINKEDIN_PER_RUN
            if family in tripped or read[family] >= cap:
                continue     # left due for a later run; nothing written
            read[family] += 1
        try:
            text, outcome, source = read_row(row, twins)
        except Exception as exc:     # one bad row must not stop the run
            text, outcome, source = None, f"temporary:{type(exc).__name__}", "error"
        if family and outcome in ("temporary:http_429", "temporary:linkedin_no_answer"):
            tripped.add(family)
            log.info("  %s is rate-limiting: no more %s reads this run", family, family)
        kind = outcome.split(":", 1)[0]
        counts[kind] = counts.get(kind, 0) + 1
        row_mode = "ongoing" if (_when(row.get("found_at")) or now) >= cutoff else "historical"
        log.info("  %-14s %-8s %-10s %s | %s | %s", outcome[:40], source, row_mode, row["id"], row.get("company"),
                 row.get("title"))
        if outcome == "ok":
            recovered.append(row)
        if not dry_run:
            update = plan_write(row, text, outcome, row_mode, now)
            if not write(client, row, update):
                log.info("    not written: the row changed since it was read")
        if source != "twin":
            time.sleep(WORKDAY_PAUSE_S if family == "workday" else LINKEDIN_PAUSE_S if family == "linkedin"
                       else PAUSE_S)

    summary = {"at": _iso(now), "mode": mode, "due": len(rows), "tried": len(batch), "outcomes": counts,
               "dry_run": dry_run}
    log.info("%s done: %s", mode, json.dumps(counts))
    if not dry_run and mode == "ongoing":
        try:
            history = json.loads(get_state(LAST_KEY) or "{}")
        except ValueError:
            history = {}
        day = now.date().isoformat()
        days = history.get("days") or {}
        today = days.get(day) or {}
        for k, n in counts.items():
            today[k] = today.get(k, 0) + n
        days[day] = today
        history = {"last": summary, "days": {d: days[d] for d in sorted(days)[-7:]}}
        set_state(LAST_KEY, json.dumps(history))
    summary["recovered"] = [{"id": r["id"], "company": r.get("company"), "title": r.get("title")} for r in recovered]
    return summary


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    args = sys.argv[1:]
    mode = "historical" if "--historical" in args else "ongoing"
    dry = "--dry-run" in args or (mode == "historical" and "--write" not in args)
    n = int(args[args.index("--limit") + 1]) if "--limit" in args else (PER_RUN if mode == "ongoing" else 10 ** 6)
    try:
        run(mode, dry_run=dry, limit=n)
    except Exception as exc:
        log.error("%s: %s", type(exc).__name__, exc)
        sys.exit(1)
