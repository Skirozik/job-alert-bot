"""Replace "2 Locations" with the places a Workday posting actually lists.

WHAT HAPPENED. A Workday board list gives a posting open at more than one site the
location "2 Locations". That names no place, so the classifier's non-US rule had
nothing to read, and on 2026-12-11 an Nvidia internship open only in Ho Chi Minh
City and Hanoi was classified APPLY and starred. New rows now get their places from
the posting itself (external_descriptions.fetch_workday_posting); this fixes the
open rows stored before that.

WHAT THIS DOES. For each open actionable row whose location is only a count: read
the posting, store its places as the location, and run the same deterministic
non-US rule the classifier runs. A row that rule blocks becomes INELIGIBLE with the
rule's reason. Nothing else about a row changes, and a row whose posting cannot be
read is left as it is.

Dry run by default -- reads the postings, prints what it would do, writes nothing.
    cd scraper && python backfill_opaque_locations.py                # dry run, last 30 days
    cd scraper && python backfill_opaque_locations.py --days 60
    cd scraper && python backfill_opaque_locations.py --execute
"""

import logging
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from dotenv import load_dotenv
load_dotenv(Path(__file__).parent.parent / ".env")

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

from classifier import _apply_non_us_override
from db import get_client
from external_descriptions import fetch_workday_posting, opaque_location

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
                    datefmt="%H:%M:%S", stream=sys.stdout)
log = logging.getLogger(__name__)

# Workday rate-limits by address across all its tenants (see backfill_board_descriptions.py).
PAUSE_S = 8.0
RETRY_S = 20.0


def read_places(url: str) -> str | None:
    """The posting's places, tried once more after a pause if the first read is refused."""
    for attempt in (0, 1):
        try:
            _, places = fetch_workday_posting(url)
        except Exception as exc:
            log.debug("read failed for %s: %s", url, exc)
            places = None
        if places:
            return places
        if attempt == 0:
            time.sleep(RETRY_S)
    return None


def main() -> int:
    args = sys.argv[1:]
    execute = "--execute" in args
    days = int(args[args.index("--days") + 1]) if "--days" in args else 30
    since = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
    client = get_client()

    rows = (client.table("jobs")
            .select("id,company,title,location,url,tier,reason,found_at")
            .in_("tier", ["APPLY", "APPLY_CAVEAT"]).eq("status", "new")
            .like("location", "%ocation%").like("url", "%myworkdayjobs.com%").gte("found_at", since)
            .order("found_at").execute().data) or []
    rows = [r for r in rows if opaque_location(r.get("location"))]
    print(f"\n{len(rows)} open Workday row(s) from the last {days} days have a count for a location\n" + "=" * 100)

    fixed = blocked = unread = 0
    for r in rows:
        places = read_places(r["url"])
        time.sleep(PAUSE_S)
        label = f"{(r.get('company') or '?')[:18]:<18} {(r.get('title') or '')[:46]:<46}"
        if not places:
            unread += 1
            print(f"  no read    {label}")
            continue
        change = {"location": places}
        verdict = _apply_non_us_override({"id": r["id"], "location": places},
                                         {"tier": r["tier"], "reason": r.get("reason") or ""})
        if verdict["tier"] == "INELIGIBLE":
            change.update(tier="INELIGIBLE", reason=verdict["reason"])
            blocked += 1
        fixed += 1
        print(f"  {'FIX      ' if execute else 'would fix'}  {label} {r['location']} -> {places[:60]}"
              f"{'   => INELIGIBLE (outside the U.S.)' if 'tier' in change else ''}")
        if execute:
            client.table("jobs").update(change).eq("id", r["id"]).eq("status", "new") \
                  .eq("location", r["location"]).execute()

    print()
    print(f"{'Fixed' if execute else 'Would fix'} {fixed} row(s), {blocked} of them outside the U.S.; "
          f"{unread} could not be read and stay as they are.")
    if not execute:
        print("Dry run: nothing was written. Re-run with --execute.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
