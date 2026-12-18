"""Fast-path direct-ATS watcher.

The main scan (main.py) and the GitHub-tracker fast path (github_watch.py)
both eventually catch a new posting, but LinkedIn syndication itself has a
real, vendor-documented lag (ATS vendors' own docs cite 6-48+ hours for the
free/default sync path). This module skips that lag entirely for a curated
list of ~50 companies (see ats_config.py) by polling each one's own ATS
job-board API directly — the same public JSON endpoint that company's own
careers page calls. The moment a posting is live on the company's board,
it's fetchable here, with no LinkedIn indexing delay in between.

Unlike github_watch.py, there's no cheap "did anything change" pre-check to
do first (a company's job list is already small, single-board JSON — not a
multi-hundred-row README) — every poll just re-fetches all ~50 boards and
diffs the returned job ids against the in-memory dedup index, same as the
GitHub-tracker step in main.py's own run() does.

Apple goes first on every pass: its internships page is one request, and a new
posting there is classified and pushed (apple_watch.alert) before the ~1.5-minute
board sweep starts rather than after it. Google's U.S. internships list goes
second, the same way (google_watch.check).

Uses an ATS-specific run lock (db.start_run/finish_run). LinkedIn and GitHub
have their own locks, so a long ATS sweep cannot cancel a punctual source pass.
"""

import json
import logging
import sys
from datetime import datetime, timezone
from pathlib import Path

from dotenv import load_dotenv
load_dotenv(Path(__file__).parent.parent / ".env")

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

import apple_watch
import google_watch
from ats_config import ATS_COMPANIES
import ats_sources
from ats_sources import fetch_all_listings, WORKDAY_UNSORTED_COMPANIES
import career_sitemaps
from db import (QuotaExceeded, StateUnavailable, find_unknown_candidates, job_norm_key,
                make_norm_key, start_run, finish_run, insert_job, insert_jobs, read_state, set_state)
from main import (process_job, _freshest_first, _is_senior_role, _is_new_grad_role,
                  _is_non_internship_title)
from notifier import push_note
from target_key import definitive_target_key

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
    datefmt="%H:%M:%S",
    stream=sys.stdout,
)
log = logging.getLogger(__name__)

# Once a UTC day, on the first pass at or after this hour, every Workday board is
# read in full instead of back to ats_sources.WORKDAY_RECENT_DAYS. 08:00 UTC is 3 to
# 4 AM Eastern, when a slow pass delays nothing anyone is waiting on. The full read
# is the backstop for anything the recent-only reads can miss (a posting given a
# back-dated start, a board that stops sorting by date), it is how a board added to
# ats_config.py gets its existing postings stored, and it re-checks which boards
# are sorted newest first.
FULL_SWEEP_HOUR_UTC = 8
_FULL_SWEEP_DAY_KEY = "ats_full_sweep_day"
_UNSORTED_KEY = "ats_workday_unsorted"


# Relays: sources GitHub's runners cannot read, read from the owner's home connection
# instead. Tesla's careers site refuses the runners outright (Akamai), and every Workday
# board has answered them HTTP 429 since 2026-11-16. tesla_relay.py and workday_relay.py
# run on a machine at home (it has to be one that stays there) and leave the postings
# the database has not seen in bot_state. Read every pass: each value is a few rows,
# and empty most of the time.
TESLA_RELAY_KEY = "tesla_relay"
WORKDAY_RELAY_KEY = "workday_relay"
RELAY_STALE_MINUTES = 30
TESLA_RELAY_STALE_MINUTES = RELAY_STALE_MINUTES
# A relay this long past its last good read is down, not napping. Tesla's was refused
# for three days from 2026-12-08 and the only trace was a warning in a log nobody reads.
RELAY_DOWN_HOURS = 12
RELAY_DOWN_REPEAT_DAYS = 7   # then a reminder this often for as long as it stays down


def _relay_rows(key: str, label: str, now: datetime, accept) -> tuple[list[dict], float | None]:
    """(the well-formed rows a relay left under key, minutes since the Mac read the
    source). The age is None when there is no relay payload at all."""
    raw = read_state(key)
    if not raw:
        return [], None
    payload = json.loads(raw)
    at = datetime.fromisoformat(payload["at"])
    age_min = (now - at).total_seconds() / 60
    rows = [j for j in payload.get("jobs") or []
            if isinstance(j, dict) and str(j.get("id", "")).startswith("ats:")
            and j.get("title") and j.get("url") and accept(j)]
    log.info("%s relay: %s listed, %s not yet stored, %d handed over, read %.0f min ago",
             label, payload.get("listed"), payload.get("unseen", "?"), len(rows), age_min)
    if age_min > RELAY_STALE_MINUTES:
        log.warning("%s relay is %.0f minutes old: the machine that reads %s is asleep, off, "
                    "or being refused", label, age_min, label)
    if age_min > RELAY_DOWN_HOURS * 60:
        _note_relay_down(key, label, age_min, now)
    return rows, age_min


def _note_relay_down(key: str, label: str, age_min: float, now: datetime) -> None:
    """One push when a relay goes down, then a reminder a week while it stays down.
    Never costs the pass."""
    try:
        alert_key, today = f"{key}_down_alert", now.date().isoformat()
        last = read_state(alert_key)
        try:
            if last and (now.date() - datetime.fromisoformat(last).date()).days < RELAY_DOWN_REPEAT_DAYS:
                return
        except ValueError:
            pass  # an unreadable stamp: send, and overwrite it
        if push_note(f"Job bot: the {label} relay is down",
                     f"Its last good read of {label} was {age_min / 60:.0f} hours ago, so new {label} "
                     "postings are not reaching the watcher. The machine that runs it is asleep, off, "
                     "away from home, or being refused."):
            set_state(alert_key, today)
    except Exception as exc:
        log.error("Could not send the %s relay-down note: %s", label, exc)


def _tesla_relay_rows(now: datetime) -> list[dict]:
    return _relay_rows(TESLA_RELAY_KEY, "Tesla", now, lambda j: j.get("company") == "Tesla")[0]


def _workday_relay_rows(now: datetime) -> tuple[list[dict], float | None]:
    """Rows for the companies whose board in ats_config.py is a Workday board, and
    how old the relay is: while it is fresh, the runner leaves those boards to it."""
    def is_workday(job: dict) -> bool:
        return (ATS_COMPANIES.get(job.get("company") or "") or {}).get("platform") == "workday"
    return _relay_rows(WORKDAY_RELAY_KEY, "Workday", now, is_workday)


def title_gate(title: str) -> str | None:
    """The INELIGIBLE reason a title alone earns, or None when it goes to the model.
    One function, so the watcher and the relays rule out exactly the same titles."""
    if _is_senior_role(title):
        return "Pre-filtered: seniority keyword in title"
    if _is_new_grad_role(title):
        return "Pre-filtered: new grad / full-time role, not an internship"
    if _is_non_internship_title(title):
        return "Pre-filtered: no internship marker in title"
    return None


def _full_sweep_due(now: datetime) -> bool:
    if now.hour < FULL_SWEEP_HOUR_UTC:
        return False
    try:
        return read_state(_FULL_SWEEP_DAY_KEY) != now.date().isoformat()
    except StateUnavailable as exc:
        # Not a reason for a six-minute pass: the next readable pass decides.
        log.warning("Full-sweep state unreadable (%s) — reading recent pages only this pass", exc)
        return False


def _stored_unsorted() -> set[str]:
    try:
        stored = json.loads(read_state(_UNSORTED_KEY) or "[]")
    except (StateUnavailable, ValueError) as exc:
        log.warning("Unsorted-board list unreadable (%s) — using the built-in list only", exc)
        return set()
    return {t for t in stored if isinstance(t, str)} if isinstance(stored, list) else set()


def _always_full_tokens() -> frozenset:
    """Workday boards the recent-only read cannot be trusted on: the built-in
    list plus whatever the last full sweep found not sorted newest first."""
    built_in = {cfg["token"] for name, cfg in ATS_COMPANIES.items()
                if cfg["platform"] == "workday" and name in WORKDAY_UNSORTED_COMPANIES}
    return frozenset(built_in | _stored_unsorted())


def _record_full_sweep(now: datetime, sort_report: dict) -> None:
    """Mark today's full sweep done and save which boards are not newest-first.
    A board whose read could not tell (None, e.g. it failed part-way) keeps its
    previous verdict rather than silently losing it."""
    set_state(_FULL_SWEEP_DAY_KEY, now.date().isoformat())
    _record_unsorted(sort_report)


def _record_unsorted(sort_report: dict) -> None:
    """Save which Workday boards a full read found not sorted newest first. Also
    called by workday_relay.py after its own full reads."""
    previous = _stored_unsorted()
    unsorted = sorted(t for t in set(sort_report) | previous
                      if sort_report.get(t) is False or (sort_report.get(t) is None and t in previous))
    set_state(_UNSORTED_KEY, json.dumps(unsorted))
    if unsorted:
        log.info("Workday boards not sorted newest first, read in full every pass: %s", ", ".join(unsorted))


def _sweep(listings: list[dict], seen_ids: set[str], seen_norm_keys: set[str],
           seen_target_keys: set[str] | None = None) -> tuple[int, int]:
    """Dedup, pre-filter, classify and push one batch of listings. Returns (new, notified).
    seen_ids/seen_norm_keys/seen_target_keys carry across the batches of one pass, so a
    posting listed by two sources in the same pass (the Apple students page and Apple's
    sitemap, a tracker and the company's board) is handled once."""
    if not listings:
        return 0, 0
    if seen_target_keys is None:
        seen_target_keys = set()

    # norm_key has to exist before the dedup call, because the answer is
    # computed server-side from both keys.
    for job in listings:
        job["norm_key"] = job_norm_key(job)

    # One bounded question instead of downloading the answer. The previous
    # load_dedup_index() pulled the entire jobs(id, norm_key) table -- 73
    # paginated requests, ~73,000 rows, ~5 MB -- on EVERY pass. At this
    # watcher's 5-minute cadence that was ~1.4 GB/day against a 5 GB quota,
    # i.e. roughly 8x the whole monthly allowance from this one line, and
    # it is what put the project over. Sending the candidates up is ingress
    # and is not billed; only the genuinely-new ids come back.
    unknown = find_unknown_candidates(listings)

    # Local sets for WITHIN-THIS-SWEEP duplicates only. This is a different
    # question from "is it stored", and the old code conflated the two by
    # mutating the downloaded index: a full board dump can list the same
    # norm_key twice (two postings of one role) with neither stored yet, and
    # without this both would be processed.
    prefiltered: list[dict] = []
    to_classify: list[dict] = []
    for job in listings:
        if job["id"] not in unknown:
            continue
        nk = job["norm_key"]
        # The provable identity too (see db._known_by_target): a tracker row and the
        # board's own row for one posting can arrive in the same pass under two titles.
        tk = definitive_target_key(job)
        if job["id"] in seen_ids or nk in seen_norm_keys or (tk and tk in seen_target_keys):
            continue
        seen_ids.add(job["id"])
        seen_norm_keys.add(nk)
        if tk:
            seen_target_keys.add(tk)

        # Same pre-filter as the main LinkedIn scan — a full company
        # board dump includes every level/role, not just internships.
        reason = title_gate(job["title"])
        if reason is None:
            to_classify.append(job)
            continue
        job["tier"] = "INELIGIBLE"
        job["reason"] = reason
        job["suggested_resume"] = "General"
        prefiltered.append(job)

    # Stored in batches, and before any classifying, so a pass that dies on a slow
    # model call has still recorded the cheap rows. A newly added board's first
    # full read is ~99% pre-filtered rows: 20,000 of them for the 61 boards added
    # on 2026-11-14, which one insert per row turned into a pass of its own.
    insert_jobs(prefiltered)

    # Newest postings first: they are the ones where minutes matter, and a full
    # sweep can hand this loop a hundred older internships at once.
    new_jobs = notified = 0
    for job in _freshest_first(to_classify):
        new_jobs += 1
        if process_job(job):
            notified += 1
    return new_jobs, notified


_FAILURES_KEY = "ats_board_failures"


def report_board_failures(failures: dict, read: int) -> None:
    """Say which boards failed this pass, apart from the ones that are just empty.

    One WARNING line per pass when any failed, and the failing set in bot_state
    (ats_board_failures) only when it changes, so a board that breaks is visible
    in the database without a write on every five-minute pass.
    """
    if failures:
        log.warning("%d of %d board(s) failed this pass (not empty: refused, missing or erroring): %s",
                    len(failures), read, "; ".join(f"{c} ({w})" for c, w in sorted(failures.items())))
    try:
        stored = json.loads(read_state(_FAILURES_KEY) or "{}").get("boards") or {}
    except (StateUnavailable, ValueError, AttributeError):
        return
    if stored != failures:
        set_state(_FAILURES_KEY, json.dumps({"at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                                             "boards": failures}))


def run():
    run_id = start_run("ats")
    if run_id is None:
        log.warning("Another ATS pass appears to be in progress — skipping this one.")
        return

    new_jobs = 0
    notified = 0
    total_raw = 0
    seen_ids: set[str] = set()
    seen_norm_keys: set[str] = set()
    seen_target_keys: set[str] = set()
    try:
        # Apple's student postings first, every pass: page 1 of its U.S.
        # internships page is one request, and a new posting is pushed before
        # the board sweep below rather than ~1.5 minutes after it. None of this
        # may cost the board sweep; a spent quota still stops the run.
        # Three separate guards: a failure classifying a new posting must not
        # hold back its 🍎 push, which then goes out without a verdict.
        apple = None
        try:
            seen = apple_watch.seen_reqs()
            apple = career_sitemaps.collect_apple_students(full=seen is None, seen_reqs=seen)
            apple_watch.record_students_read(apple.health)
        except QuotaExceeded:
            raise
        except Exception as exc:
            log.error("Apple students page skipped this pass: %s", exc)
            # A reader that crashes is a reader that cannot read: it counts toward the alarm.
            try:
                apple_watch.record_students_read(career_sitemaps.AppleRead(
                    outcome="unreadable", problem=f"reader error ({type(exc).__name__})"))
            except QuotaExceeded:
                raise
            except Exception as exc2:
                log.error("Apple page health not recorded: %s", exc2)
        if apple and apple.rows:
            try:
                n, k = _sweep(apple.rows, seen_ids, seen_norm_keys, seen_target_keys)
                new_jobs, notified, total_raw = new_jobs + n, notified + k, total_raw + len(apple.rows)
            except QuotaExceeded:
                raise
            except Exception as exc:
                log.error("Apple students: processing the new postings failed (%s); pushing them anyway", exc)
        if apple and apple.read:
            try:
                apple_watch.alert(apple.read.postings, apple.rows, on_students_page=True,
                                  complete=apple.read.complete)
            except QuotaExceeded:
                raise
            except Exception as exc:
                log.error("Apple alerts skipped this pass: %s", exc)

        # Google's U.S. internships list next, also one request, before the board
        # sweep for the same reason. google_watch.check keeps its own three guards.
        try:
            n, k, raw = google_watch.check(lambda rows: _sweep(rows, seen_ids, seen_norm_keys, seen_target_keys))
            new_jobs, notified, total_raw = new_jobs + n, notified + k, total_raw + raw
        except QuotaExceeded:
            raise
        except Exception as exc:
            log.error("Google check skipped this pass: %s", exc)

        # Tesla, as relayed from the Mac. Same guards: it never costs the board sweep.
        try:
            rows = _tesla_relay_rows(datetime.now(timezone.utc))
            if rows:
                n, k = _sweep(rows, seen_ids, seen_norm_keys, seen_target_keys)
                new_jobs, notified, total_raw = new_jobs + n, notified + k, total_raw + len(rows)
        except QuotaExceeded:
            raise
        except Exception as exc:
            log.error("Tesla relay skipped this pass: %s", exc)

        # The Workday boards, as relayed from the Mac. While the relay is fresh the
        # runner leaves those boards to it (every one has answered the runners HTTP
        # 429 since 2026-11-16, and a read that is refused still costs a request per
        # board); once it goes quiet the runner tries them itself again.
        workday_relayed = False
        try:
            rows, age_min = _workday_relay_rows(datetime.now(timezone.utc))
            workday_relayed = age_min is not None and age_min <= RELAY_STALE_MINUTES
            if rows:
                n, k = _sweep(rows, seen_ids, seen_norm_keys, seen_target_keys)
                new_jobs, notified, total_raw = new_jobs + n, notified + k, total_raw + len(rows)
        except QuotaExceeded:
            raise
        except Exception as exc:
            log.error("Workday relay skipped this pass: %s", exc)

        boards = ATS_COMPANIES
        if workday_relayed:
            boards = {name: cfg for name, cfg in ATS_COMPANIES.items() if cfg["platform"] != "workday"}
            log.info("Workday boards: left to the Mac relay this pass (%d of %d boards)",
                     len(ATS_COMPANIES) - len(boards), len(ATS_COMPANIES))

        now = datetime.now(timezone.utc)
        full = _full_sweep_due(now)
        sort_report: dict = {}
        listings = fetch_all_listings(
            boards, full=full,
            always_full=frozenset() if full else _always_full_tokens(),
            sort_report=sort_report if full else None,
        )
        report_board_failures(dict(ats_sources.BOARD_FAILURES), len(boards))
        # Recorded once the boards are read, not after classifying: a crash in the
        # sweep below should not turn every following pass into another full read.
        # Anything it failed to store is read again by tomorrow's full sweep.
        if full:
            _record_full_sweep(now, sort_report)
        log.info("Board read: %s", "FULL (daily)" if full else "recent pages")
        # Employers that only post on their own careers sites (Meta, Apple,
        # D. E. Shaw), read from their crawler sitemaps about once an hour.
        # A sitemap problem must never cost the board sweep; a spent quota
        # still stops the run.
        sitemap_rows: list[dict] = []
        apple_sitemap: dict = {}
        try:
            sitemap_rows = career_sitemaps.collect_listings(apple_sitemap=apple_sitemap)
        except QuotaExceeded:
            raise
        except Exception as exc:
            log.error("Career sitemaps skipped this pass: %s", exc)
        listings += sitemap_rows
        total_raw += len(listings)

        # A crash here still fails the run, as before -- but after the Apple
        # checks below, which must not wait for whatever broke the boards.
        sweep_error = None
        try:
            n, k = _sweep(listings, seen_ids, seen_norm_keys, seen_target_keys)
            new_jobs, notified = new_jobs + n, notified + k
        except QuotaExceeded:
            raise
        except Exception as exc:
            sweep_error = exc

        # Apple internship titles in the sitemap, which can carry ones the
        # internships page does not (every one, stored or not: alert() diffs
        # them against its own ledger), then the hourly proof that the Apple
        # reader still sees Apple's new postings. Internship titles only: the
        # sitemap adds 15-40 full-time Apple roles a day, and every requisition
        # handed to alert() is kept in its ledger, which is read on every pass.
        try:
            if "internships" in apple_sitemap:
                apple_watch.alert(apple_sitemap["internships"], sitemap_rows, on_students_page=False)
            apple_watch.shadow_check()
        except QuotaExceeded:
            raise
        except Exception as exc:
            log.error("Apple checks skipped this pass: %s", exc)
        # The hourly proof that the Google reader still sees Google's new jobs.
        try:
            google_watch.shadow_check()
        except QuotaExceeded:
            raise
        except Exception as exc:
            log.error("Google shadow watch skipped this pass: %s", exc)
        if sweep_error:
            raise sweep_error

        log.info("=== ATS watch complete: %d companies, %d raw listings, %d new, %d notified ===",
                 len(ATS_COMPANIES), total_raw, new_jobs, notified)

    finally:
        finish_run(run_id, total_raw=total_raw, new_jobs=new_jobs, rate_limited=0, notified=notified)


if __name__ == "__main__":
    run()
