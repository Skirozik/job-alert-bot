"""One-off: re-check stored graduation-date rejections against the posting's own text.

classifier._apply_grad_window_override now runs on every new classification.
This applies the same rule to rows rejected before it existed: INELIGIBLE rows
from the last 90 days whose reason mentions graduation.

Dry run by default: prints what would change and writes nothing. With --write
it updates tier and reason only. It never touches status, found_at or the
description, and it sends no pushes (rows from weeks ago are not news; the
user gets the printed list instead).

One bounded query, a few dozen rows. No model calls.

    cd scraper && python recheck_grad_rejections.py           # dry run
    cd scraper && python recheck_grad_rejections.py --write
"""

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from dotenv import load_dotenv
load_dotenv(Path(__file__).parent.parent / ".env")

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

import grad_window
from classifier import _apply_grad_window_override
from db import get_client

DAYS = 90


ID_PAGE = 500
ROW_BATCH = 40


def candidates(client) -> list:
    """About 1,000 rows over 90 days. Two light steps, so no single statement
    runs long against the live database: ids first (narrow rows, ordered by the
    indexed found_at), then the full rows in small batches by id. One query that
    carried descriptions, ordered and paged, hit the statement timeout."""
    since = (datetime.now(timezone.utc) - timedelta(days=DAYS)).isoformat()
    ids, start = [], 0
    while True:
        page = (
            client.table("jobs")
            .select("id, reason")
            .eq("tier", "INELIGIBLE")
            .gte("found_at", since)
            .ilike("reason", "%graduat%")
            .order("found_at", desc=True)
            .range(start, start + ID_PAGE - 1)
            .execute()
            .data
        )
        ids += [r["id"] for r in page if grad_reason_cites_window(r["reason"])]
        if len(page) < ID_PAGE:
            break
        start += ID_PAGE
    rows = []
    for i in range(0, len(ids), ROW_BATCH):
        rows += (
            client.table("jobs")
            .select("id, company, title, status, tier, reason, description, url, apply_url")
            .in_("id", ids[i:i + ROW_BATCH])
            .execute()
            .data
        )
    return rows


def grad_reason_cites_window(reason: str) -> bool:
    """Only rows the override could act on need their descriptions read."""
    return grad_window.reason_window(reason or "") is not None


def recheck(rows: list) -> list:
    """(row, new_result) for every row the rule would change."""
    changes = []
    for row in rows:
        before = {"tier": row["tier"], "reason": row["reason"] or ""}
        after = _apply_grad_window_override(row, dict(before))
        if after["tier"] != before["tier"]:
            changes.append((row, after))
    return changes


def run(write: bool) -> None:
    client = get_client()
    rows = candidates(client)
    changes = recheck(rows)
    print(f"Graduation-date rejections in the last {DAYS} days: {len(rows)}; would change: {len(changes)}\n")
    for row, after in changes:
        link = row.get("apply_url") or row.get("url") or ""
        print(f"- {row['company']} | {row['title']} [{row['status']}]")
        print(f"    was: {row['reason']}")
        print(f"    now: {after['tier']} | {after['reason']}")
        print(f"    {link}")
        if write:
            client.table("jobs").update(
                {"tier": after["tier"], "reason": after["reason"]}
            ).eq("id", row["id"]).eq("tier", "INELIGIBLE").execute()
    print("\nWritten." if write else "\nDry run: nothing written. Re-run with --write to apply.")


if __name__ == "__main__":
    run(write="--write" in sys.argv[1:])
