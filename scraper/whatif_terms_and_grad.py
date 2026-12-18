"""Read-only: what the 2026-12-17 changes would have done over the last 30 days.

Runs the CURRENT rules and the REVISED rules over the same stored rows and
prints one comparison table. Writes nothing, calls no model, sends no push.

Revised rules compared:
  - classifier._apply_grad_window_override (graduation dates checked in code)
  - main._is_pure_coop_title (spring/summer/no-term co-ops let through)
  - main._is_non_internship_title (titles with a student term let through)
  - notifier: a Spring/January start on a clean APPLY is pushed at star priority
  - gold_star.is_starred is unchanged, and this proves it row by row

Light on the live database: narrow id queries ordered by found_at, then full
rows in small batches.

    cd scraper && python whatif_terms_and_grad.py
"""

import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from dotenv import load_dotenv
load_dotenv(Path(__file__).parent.parent / ".env")

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

import gold_star
import grad_window
import main
from classifier import _apply_grad_window_override
from db import get_client
from term_pref import preferred_start

DAYS = 30
ID_PAGE = 500
ROW_BATCH = 40

# The co-op rule as it was before 2026-12-17 (main.py at 8cd4957).
_OLD_SUMMER = re.compile(r"\bsummer\b")
_OLD_OTHER_TERM = re.compile(
    r"\b(?:spring|fall|autumn|winter|jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?"
    r"|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\b")


def old_pure_coop(title: str) -> bool:
    t = title.lower()
    if not main._COOP_TITLE_RE.search(t) or main._INTERN_WORD_RE.search(t):
        return False
    return not (_OLD_SUMMER.search(t) and not _OLD_OTHER_TERM.search(t))


def old_non_internship(title: str) -> bool:
    return not (main._INTERN_TITLE_RE.search(title.lower()) or main._is_student_worker_title(title))


def ids_where(client, since, build, keep=lambda r: True, cols="id"):
    out, start = [], 0
    while True:
        q = build(client.table("jobs").select(cols).gte("found_at", since))
        page = q.order("found_at", desc=True).range(start, start + ID_PAGE - 1).execute().data
        out += [r for r in page if keep(r)]
        if len(page) < ID_PAGE:
            return out
        start += ID_PAGE


def rows_by_id(client, ids, cols):
    rows = []
    for i in range(0, len(ids), ROW_BATCH):
        rows += client.table("jobs").select(cols).in_("id", ids[i:i + ROW_BATCH]).execute().data
    return rows


def run():
    client = get_client()
    since = (datetime.now(timezone.utc) - timedelta(days=DAYS)).isoformat()
    full = ("id, company, title, tier, reason, salary, is_easy_apply, suggested_resume, "
            "description, notified_at, status")

    # 1. Pushed APPLY rows: who goes out at the starred priority, now and after.
    apply_ids = [r["id"] for r in ids_where(
        client, since, lambda q: q.eq("tier", "APPLY").not_.is_("notified_at", "null"))]
    apply_rows = rows_by_id(client, apply_ids, full)
    high_now = [r for r in apply_rows if gold_star.is_starred(r)]
    spring_all = [r for r in apply_rows if preferred_start(r)]
    spring_new_high = [r for r in spring_all if not gold_star.is_starred(r)]

    # 2. Graduation-date rejections.
    grad_ids = [r["id"] for r in ids_where(
        client, since, lambda q: q.eq("tier", "INELIGIBLE").ilike("reason", "%graduat%"),
        keep=lambda r: grad_window.reason_window(r["reason"] or "") is not None, cols="id, reason")]
    grad_rows = rows_by_id(client, grad_ids, full)
    flips, reviews, star_changes = [], [], []
    for r in grad_rows:
        before = {"tier": r["tier"], "reason": r["reason"] or ""}
        after = _apply_grad_window_override(r, dict(before))
        if after["tier"] == before["tier"]:
            continue
        (flips if after["reason"].startswith("Overridden") else reviews).append(r)
        if gold_star.is_starred({**r, **before}) != gold_star.is_starred({**r, **after}):
            star_changes.append(r)

    # 3. Co-ops the old rule filtered and the new one lets through.
    coop_rows = ids_where(client, since,
                          lambda q: q.eq("reason", "Pre-filtered: co-op with no internship option"),
                          cols="id, company, title, is_easy_apply")
    coop_new = [r for r in coop_rows if old_pure_coop(r["title"]) and not main._is_pure_coop_title(r["title"])]

    # 4. Titles with a student term the old intern-title gate filtered.
    term_rows = ids_where(client, since,
                          lambda q: q.eq("reason", "Pre-filtered: no internship marker in title")
                          .filter("title", "imatch", "(spring|summer|fall|autumn|winter)"),
                          cols="id, company, title, is_easy_apply")
    term_new = [r for r in term_rows
                if old_non_internship(r["title"]) and not main._is_non_internship_title(r["title"])]

    # Newly classified rows at a starred company could become gold stars, and
    # so apply-agent candidates, if the classifier rates them a clean APPLY.
    def could_star(r):
        return gold_star.is_starred({**r, "tier": "APPLY", "salary": None, "suggested_resume": None})
    admitted = coop_new + term_new
    could = [r for r in admitted if could_star(r)]

    def line(metric, now, after):
        print(f"| {metric} | {now} | {after} |")

    print(f"\nLast {DAYS} days (to {datetime.now(timezone.utc):%Y-%m-%d %H:%M} UTC)\n")
    print("| Metric | Current | Revised |")
    print("|---|---|---|")
    line("Spring/January-start APPLY jobs pushed at high priority",
         len(spring_all) - len(spring_new_high), len(spring_all))
    line("Wrong graduation rejections recovered (APPLY_CAVEAT, 'Overridden')", 0, len(flips))
    line("Graduation rejections sent to review (APPLY_CAVEAT, 'Review')", 0, len(reviews))
    line("Co-ops let through to the classifier", 0, len(coop_new))
    line("Student-term titles let through to the classifier", 0, len(term_new))
    line("Additional classifier calls (co-ops + term titles)", 0, len(admitted))
    line("High-priority pushes (stars + spring starts)", len(high_now), len(high_now) + len(spring_new_high))
    line("Gold stars changed by the graduation fix (must be 0)", 0, len(star_changes))
    line("Newly admitted rows at a starred company (could reach the apply agent if rated APPLY)",
         0, len(could))

    def show(title, rows, fmt):
        print(f"\n{title} ({len(rows)})")
        for r in rows[:40]:
            print("  - " + fmt(r))
        if len(rows) > 40:
            print(f"  ... and {len(rows) - 40} more")

    show("Spring/January starts newly pushed at high priority", spring_new_high,
         lambda r: f"{r['company']} | {r['title']} [{preferred_start(r)}, {r['status']}]")
    show("Graduation rejections recovered", flips, lambda r: f"{r['company']} | {r['title']}")
    show("Graduation rejections to review", reviews, lambda r: f"{r['company']} | {r['title']}")
    show("Co-ops let through", coop_new, lambda r: f"{r['company']} | {r['title']}")
    show("Student-term titles let through", term_new, lambda r: f"{r['company']} | {r['title']}")
    show("Admitted rows at a starred company", could, lambda r: f"{r['company']} | {r['title']}")


if __name__ == "__main__":
    run()
