"""Re-judge historical rows whose description recovery found (description_status 'recovered_hold').

description_recovery.py --historical stores a recovered description on a row
found before recovery started and leaves its tier alone. This re-judges those
rows with the current classifier and its overrides, kept apart from normal
incoming processing:

  - no pushes: these postings are days or weeks old;
  - a row the apply agent could pick up (found inside its window, still 'new')
    that would newly become a gold star is NOT written: it is marked
    'held_star' and listed for the owner, and written only with --release;
  - a classifier failure writes nothing, and the row stays 'recovered_hold' for
    the next run (never the failure placeholder as a verdict);
  - applied, dismissed, rejected and archived rows are never selected.

Modes:
    python reclassify_recovered.py                     # list what is waiting (no model calls)
    python reclassify_recovered.py --preview [--limit N]   # classify, report, write nothing
    python reclassify_recovered.py --write [--limit N]     # classify and write, holding new stars
    python reclassify_recovered.py --release ID[,ID...]    # write held rows the owner approved

Run on Actions (reclassify_recovered.yml), where the classifier's key and the
candidate profile are.
"""

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from dotenv import load_dotenv
load_dotenv(Path(__file__).parent.parent / ".env")

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

import gold_star
from classifier import classify
from db import get_client, read_state, update_job_classification

# The apply agent's candidate window (agent config candidateWindowDays, 3 on
# 2026-12-18) starts at the later of its switch-on cutoff and this many days ago.
AGENT_WINDOW_DAYS = 3
COLS = ("id, title, company, location, description, terms, tier, status, reason, found_at, salary, "
        "is_easy_apply, suggested_resume, description_status")


def agent_window_start(now: datetime) -> datetime:
    floor = now - timedelta(days=AGENT_WINDOW_DAYS)
    try:
        raw = read_state("apply_agent_cutoff")
        cut = datetime.fromisoformat(str(raw).replace("Z", "+00:00")) if raw else None
    except Exception:
        cut = None
    return max(floor, cut) if cut else floor


def waiting(client, statuses=("recovered_hold",), ids=None, limit=200) -> list:
    q = (client.table("jobs").select(COLS).in_("description_status", list(statuses))
         .in_("status", ["new", "saved"]))
    if ids:
        q = q.in_("id", ids)
    return q.order("found_at", desc=True).limit(limit).execute().data or []


def judge(row: dict) -> dict | None:
    job = {k: row.get(k) for k in ("id", "title", "company", "location", "description", "terms")}
    result = classify(job)
    return None if result.get("failed") else result


def decide(row: dict, result: dict, window_start: datetime, releasing: bool) -> str:
    """'write', or 'hold' for a row the agent could newly apply to."""
    before = gold_star.is_starred(row)
    # The new verdict's own reason: the trading-firm star reads it (gold_star.py).
    after = gold_star.is_starred({**row, "tier": result.get("tier"), "reason": result.get("reason", ""),
                                  "suggested_resume": result.get("suggested_resume") or row.get("suggested_resume"),
                                  "salary": row.get("salary") or result.get("salary")})
    found = datetime.fromisoformat(str(row["found_at"]).replace("Z", "+00:00"))
    in_window = found > window_start and row.get("status") == "new"
    if after and not before and in_window and not releasing:
        return "hold"
    return "write"


def write(client, row: dict, result: dict, status: str) -> bool:
    if status == "reclassified":
        ok = update_job_classification(row["id"], result["tier"], result.get("reason", ""),
                                       result.get("suggested_resume", "General"),
                                       salary=result.get("salary") if not row.get("salary") else None)
        if not ok:
            return False
    client.table("jobs").update({"description_status": status}).eq("id", row["id"]).execute()
    return True


def run(mode: str, limit: int, release_ids=None) -> None:
    client = get_client()
    now = datetime.now(timezone.utc)
    statuses = ("held_star",) if mode == "release" else ("recovered_hold",)
    rows = waiting(client, statuses, ids=release_ids, limit=limit)
    print(f"{len(rows)} row(s) {'held for approval' if mode == 'release' else 'recovered and waiting'}"
          f" ({mode}).\n")
    if mode == "list":
        for r in rows:
            print(f"- {r['tier']:12} {r['company']} | {r['title']} | found {str(r['found_at'])[:10]}")
        return
    window_start = agent_window_start(now)
    tally = {"unchanged": 0, "changed": 0, "to_apply": 0, "new_star": 0, "held": 0, "failed": 0}
    for r in rows:
        result = judge(r)
        if result is None:
            tally["failed"] += 1
            print(f"- FAILED (left waiting)  {r['company']} | {r['title']}")
            continue
        new_tier = result["tier"]
        star_before = gold_star.is_starred(r)
        star_after = gold_star.is_starred({**r, "tier": new_tier, "reason": result.get("reason", ""),
                                           "suggested_resume": result.get("suggested_resume") or r.get("suggested_resume")})
        tally["changed" if new_tier != r["tier"] else "unchanged"] += 1
        tally["to_apply"] += int(new_tier == "APPLY" and r["tier"] != "APPLY")
        tally["new_star"] += int(star_after and not star_before)
        action = decide(r, result, window_start, mode == "release")
        mark = " GOLD" if star_after and not star_before else ""
        print(f"- {r['tier']:12} -> {new_tier:12}{mark}  {r['company']} | {r['title']} | found {str(r['found_at'])[:10]}"
              f"{'  [HELD: the agent could apply to it]' if action == 'hold' else ''}")
        if mode in ("write", "release"):
            if action == "hold":
                tally["held"] += 1
                write(client, r, result, "held_star")
            else:
                write(client, r, result, "reclassified")
    print("\n" + json.dumps(tally))
    if mode == "preview":
        print("Preview: nothing written.")


if __name__ == "__main__":
    args = sys.argv[1:]
    limit = int(args[args.index("--limit") + 1]) if "--limit" in args else 200
    if "--release" in args:
        ids = [x for x in args[args.index("--release") + 1].split(",") if x]
        run("release", limit, ids)
    else:
        run("write" if "--write" in args else "preview" if "--preview" in args else "list", limit)
