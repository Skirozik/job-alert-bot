"""One-off: classify the rows already on SimplifyJobs' off-season list, without pushes.

The off-season list (github_sources.OFFSEASON_SOURCE) holds the open fall,
winter and spring internships. Enabling it as a watcher source would only pick
up rows posted in the last MAX_AGE_DAYS; the rows already on it are current
openings too, and the owner is looking for exactly these now. Storing them as
INELIGIBLE "seen" rows would hide them for good (dedup never reprocesses a
stored row), so each previously unseen row goes through the normal pipeline
(description fetch, classifier, overrides) and is stored with its real tier.

No pushes. Each row's notification claim is still taken, so the ledger records
it as handled and no later pass or sibling announces it. The result is one
printed report instead: APPLY and APPLY_CAVEAT rows, spring starts first.

Dry run by default: counts what is new, how many classifier calls it would
take, and how many rows sit at a gold-star company (those can become stars,
and the apply agent picks stars up by found_at whether or not a push went out).

    cd scraper && python backfill_offseason.py                     # dry run
    cd scraper && python backfill_offseason.py --write [--include-winter] [--hold-stars] [--exclude A,B] [--limit N]

--hold-stars leaves rows at a gold-star company out entirely, for the owner to
look at first. Run on Actions through backfill_offseason.yml, which has the
classifier's secrets and the candidate profile.
"""

import sys
import time
from pathlib import Path

from dotenv import load_dotenv
load_dotenv(Path(__file__).parent.parent / ".env")

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

import requests

import github_sources
import gold_star
import main
from db import claim_notification, find_unknown_candidates, get_client, job_norm_key
from term_pref import preferred_start

PAUSE_SECONDS = 2
_TERMS_WANTED = ("spring 2027", "summer 2027", "fall 2027")


def wanted(job: dict, include_winter: bool) -> bool:
    """Rows to backfill. No terms listed: kept (nothing says it is out of reach)."""
    terms = (job.get("terms") or "").lower()
    if not terms:
        return True
    if any(t in terms for t in _TERMS_WANTED):
        return True
    return include_winter and "winter 2027" in terms


def listings(include_winter: bool) -> list:
    url, name = github_sources.OFFSEASON_SOURCE
    resp = requests.get(url, timeout=30)
    resp.raise_for_status()
    saved = github_sources.MAX_AGE_DAYS
    github_sources.MAX_AGE_DAYS = 10 ** 6   # every open row, not only last week's
    try:
        rows = github_sources._parse_html_tables(resp.text, name)
    finally:
        github_sources.MAX_AGE_DAYS = saved
    return [r for r in rows if wanted(r, include_winter)]


def could_star(job: dict) -> bool:
    return gold_star.is_starred({**job, "tier": "APPLY", "salary": None, "suggested_resume": None})


def run(write: bool, include_winter: bool, limit: int, hold_stars: bool = False,
        exclude: tuple = ()) -> None:
    rows = listings(include_winter)
    if exclude:
        # e.g. a company whose careers site is down: its pages cannot be read,
        # so a run now would store it title-only. Left out, it stays unseen
        # for a later run.
        rows = [r for r in rows if not any(x.lower() in r["company"].lower() for x in exclude)]
        print(f"Left out (--exclude {', '.join(exclude)})")
    for r in rows:
        r["norm_key"] = job_norm_key(r)
    unknown_ids = find_unknown_candidates(rows)
    new = [r for r in rows if r["id"] in unknown_ids]
    seen = set()
    new = [r for r in new if not (r["norm_key"] in seen or seen.add(r["norm_key"]))]
    print(f"Off-season rows wanted: {len(rows)}; not yet in the database: {len(new)}"
          f" (winter-only rows {'included' if include_winter else 'left out'})")
    print(f"Classifier calls this would take: up to {len(new)} "
          "(co-op and blocked-employer gates may stop some first)")
    stars = [r for r in new if could_star(r)]
    print(f"At a gold-star company (become apply-agent candidates if rated APPLY): {len(stars)}")
    for r in stars:
        print(f"    {r['company']} | {r['title']} | {r.get('terms') or '-'}")
    if hold_stars:
        new = [r for r in new if not could_star(r)]
        print(f"Held back for the owner (--hold-stars): {len(stars)}; to classify: {len(new)}")
    if not write:
        print("\nDry run: nothing classified or written. Re-run with --write.")
        return

    # Store and classify normally, push nothing. The claim is still taken so the
    # ledger treats each row as handled.
    main.push_job = lambda job, *a, **k: None

    def _claim_quietly(job_id: str) -> bool:
        claim_notification(job_id)
        return False
    main._claim_or_log = _claim_quietly

    done = 0
    for job in new[:limit]:
        try:
            main.process_job(job)
        except Exception as exc:  # one bad row must not stop the backfill
            print(f"  error on {job['id']}: {exc}")
        done += 1
        time.sleep(PAUSE_SECONDS)

    ids = [j["id"] for j in new[:limit]]
    stored = []
    client = get_client()
    for i in range(0, len(ids), 40):
        stored += (client.table("jobs")
                   .select("id, company, title, tier, terms, url, apply_url, description, is_easy_apply, salary, suggested_resume")
                   .in_("id", ids[i:i + 40]).execute().data)
    good = [r for r in stored if r["tier"] in ("APPLY", "APPLY_CAVEAT")]
    good.sort(key=lambda r: (preferred_start(r) is None, r["tier"] != "APPLY", r["company"].lower()))
    print(f"\nClassified {done}; stored {len(stored)}; worth a look: {len(good)}\n")
    for r in good:
        start = preferred_start(r)
        mark = "GOLD " if gold_star.is_starred(r) else ""
        print(f"- {mark}{'[' + start + '] ' if start else ''}{r['tier']} | {r['company']} | {r['title']}"
              f" | {r.get('terms') or '-'}\n    {r.get('apply_url') or r.get('url')}")


if __name__ == "__main__":
    args = sys.argv[1:]
    limit = int(args[args.index("--limit") + 1]) if "--limit" in args else 10 ** 6
    exclude = tuple(x for x in (args[args.index("--exclude") + 1].split(",") if "--exclude" in args else []) if x)
    run(write="--write" in args, include_winter="--include-winter" in args, limit=limit,
        hold_stars="--hold-stars" in args, exclude=exclude)
