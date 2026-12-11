"""Give board postings that were classified on their title a real read.

WHAT HAPPENED. Until 2026-12-11 a board posting whose list carries no description
(SmartRecruiters, Workday when the runner reads it, Eightfold) was classified on
its title alone, and the title-only override capped it at APPLY_CAVEAT. See
test_board_descriptions.py. process_job now reads the posting first, but the rows
stored before that fix are still sitting at APPLY_CAVEAT with no description.

WHAT THIS DOES. For each such row still open (status 'new'): read the posting
through external_descriptions, and if that returns a real description, store it
and flip the row to tier='PENDING'. main.py's retry_pending drain then classifies
it with the current classifier on the next scheduled run (every 20 minutes). A
row whose read fails is left exactly as it is. SmartRecruiters rows also get the
public page as their link in place of the API link (raw JSON).

No push is repeated: these rows were already pushed as caveats, and the
notification ledger declines a second claim.

Dry run by default -- reads the postings, prints what it would do, writes nothing.
    cd scraper && python backfill_board_descriptions.py                # dry run, last 10 days
    cd scraper && python backfill_board_descriptions.py --days 14
    cd scraper && python backfill_board_descriptions.py --execute      # store + requeue
"""

import logging
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlparse

from dotenv import load_dotenv
load_dotenv(Path(__file__).parent.parent / ".env")

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

from ats_sources import smartrecruiters_page_url
from db import get_client
from external_descriptions import _SR_API_PATH, fetch_board_posting, opaque_location

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
                    datefmt="%H:%M:%S", stream=sys.stdout)
log = logging.getLogger(__name__)

MIN_REAL_DESCRIPTION = 200   # classifier._MIN_REAL_DESCRIPTION: shorter than this is an empty shell
PAUSE_S = 1.0                # between posting reads
# Workday rate-limits by address across all its tenants, and the relay reads its boards from
# the same connection: a burst of posting reads here earns everyone a run of HTTP 429.
WORKDAY_PAUSE_S = 8.0
WORKDAY_RETRY_S = 20.0


def read_posting(link: str) -> tuple[str | None, str | None]:
    """(description, the posting's own places) for one posting, paced for the site it is on.
    A Workday miss is tried once more."""
    workday = "myworkdayjobs.com" in urlparse(link or "").netloc.lower()
    desc, places = fetch_board_posting(link)
    if workday and not desc:
        time.sleep(WORKDAY_RETRY_S)
        desc, places = fetch_board_posting(link)
    time.sleep(WORKDAY_PAUSE_S if workday else PAUSE_S)
    return desc, places


def public_link(url: str) -> str | None:
    """The page a person can open, for a row that stored SmartRecruiters' API link."""
    parsed = urlparse(url or "")
    if parsed.netloc.lower() != "api.smartrecruiters.com":
        return None
    m = _SR_API_PATH.search(parsed.path)
    return smartrecruiters_page_url(m.group(1), m.group(2)) if m else None


def main() -> int:
    args = sys.argv[1:]
    execute = "--execute" in args
    days = int(args[args.index("--days") + 1]) if "--days" in args else 10
    since = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
    client = get_client()

    rows = (client.table("jobs")
            .select("id,company,title,location,url,apply_url,found_at")
            .eq("search_term", "ats-watch").eq("tier", "APPLY_CAVEAT").eq("status", "new")
            .is_("description", "null").gte("found_at", since)
            .order("found_at").execute().data) or []
    print(f"\n{len(rows)} open board row(s) from the last {days} days were classified with no description\n" + "=" * 92)

    requeued = unread = 0
    for r in rows:
        link = r.get("apply_url") or r.get("url") or ""
        desc, places = read_posting(link)
        label = f"{r.get('found_at', '')[:16]}  {(r.get('company') or '?')[:22]:<22} {(r.get('title') or '')[:48]}"
        if not desc or len(desc) < MIN_REAL_DESCRIPTION:
            unread += 1
            print(f"  no read   {label}")
            continue
        change = {"description": desc, "tier": "PENDING"}
        if places and opaque_location(r.get("location")):
            change["location"] = places   # "2 Locations" hides a foreign-only posting from the non-US rule
        page = public_link(r.get("url") or "")
        if page:
            change["url"] = change["apply_url"] = page
        print(f"  {'REQUEUE ' if execute else 'would   '}  {label}  ({len(desc)} chars{', link fixed' if page else ''})")
        if execute:
            # One row at a time by primary key, guarded on the state it was read in, so a
            # row the user or the pipeline touched in the meantime is left alone.
            client.table("jobs").update(change).eq("id", r["id"]) \
                  .eq("tier", "APPLY_CAVEAT").eq("status", "new").execute()
        requeued += 1

    print()
    print(f"{'Requeued' if execute else 'Would requeue'} {requeued} row(s); {unread} could not be read and stay as they are.")
    if not execute:
        print("Dry run: nothing was written. Re-run with --execute to store the descriptions and requeue.")
    else:
        print("The next scheduled scrape run's retry_pending pass classifies them with the full description.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
