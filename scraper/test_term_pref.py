"""Spring 2027 / January 2027 starts: the rule, the push, and what must not change.

The owner can take spring off (2026-12-17) and wants those postings first, but
chose "buzz only, no auto-apply": a spring start is pushed at the starred
priority and is NOT a gold star, so the apply agent (which selects on
gold_star.is_starred) is unaffected.

Run: cd scraper && python test_term_pref.py
"""

import sys
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

import gold_star
import notifier
import term_pref
from main import _is_non_internship_title

_pass = _fail = 0


def check(name, cond, detail=""):
    global _pass, _fail
    if cond:
        _pass += 1
        print(f"  PASS  {name}")
    else:
        _fail += 1
        print(f"  FAIL  {name}{f' — {detail}' if detail else ''}")


print("-- shared cases (web/lib/term_rules.json, also asserted by termPref.test.mjs) --")
for c in term_pref.cases():
    got = term_pref.preferred_start(c)
    check(c["name"], got == c["expected"], f"expected {c['expected']}, got {got}")

print("\n-- the push --")
sent = {}


def _fake_post(url, data=None, headers=None, timeout=None):
    sent.clear()
    sent.update(body=data.decode("utf-8"), headers=headers)
    return types.SimpleNamespace(raise_for_status=lambda: None)


notifier.requests = types.SimpleNamespace(post=_fake_post)
notifier.NTFY_TOPIC = "test-topic"

EULERITY = {
    "id": "4501540668", "company": "Eulerity", "title": "Web Development Engineer Intern",
    "location": "New York, NY", "tier": "APPLY", "reason": "React, TypeScript",
    "suggested_resume": "General", "salary": "$18-$20/hr", "is_easy_apply": False,
    "url": "https://example.com",
    "description": "Commitment: 30-40 hours per week. Able to start in Jan 2027 and commit to 40 hours/week.",
}
notifier.push_job(EULERITY)
check("a January start goes out at high priority", sent["headers"]["Priority"] == "high",
      sent["headers"]["Priority"])
check("title says SPRING, in ascii", sent["headers"]["Title"].startswith("SPRING - ")
      and all(ord(ch) < 128 for ch in sent["headers"]["Title"]), sent["headers"]["Title"])
check("body names the start", "January 2027" in sent["body"], sent["body"])
check("tagged seedling, not star", sent["headers"]["Tags"].startswith("seedling,")
      and "star" not in sent["headers"]["Tags"], sent["headers"]["Tags"])
check("not a gold star", not gold_star.is_starred(EULERITY))

notifier.push_job({**EULERITY, "tier": "APPLY_CAVEAT"})
check("a spring caveat stays quiet", sent["headers"]["Priority"] == "low", sent["headers"]["Priority"])

notifier.push_job({**EULERITY, "description": "A summer role.", "title": "Web Developer Intern"})
check("no spring start: unchanged, low", sent["headers"]["Priority"] == "low"
      and "SPRING" not in sent["headers"]["Title"])

STAR_AND_SPRING = {**EULERITY, "company": "Microsoft", "salary": "$60.00 per hour"}
notifier.push_job(STAR_AND_SPRING)
check("a starred spring job is shown as GOLD, once", sent["headers"]["Title"].startswith("GOLD - ")
      and "SPRING" not in sent["headers"]["Title"], sent["headers"]["Title"])

print("\n-- titles with a student term reach the classifier --")
for t in ["Fullstack Software Developer (Spring '27)", "Software Engineering Analyst (Spring 2027)",
          "Backend Software Engineer (Spring ’27)", "Software Engineer - 2027 Summer"]:
    check(f"passes: {t}", not _is_non_internship_title(t))
for t in ["Software Engineer II", "Data Analyst", "Staff Engineer 2027 Roadmap"]:
    check(f"still filtered: {t}", _is_non_internship_title(t))

print(f"\n{_pass} passed, {_fail} failed")
sys.exit(1 if _fail else 0)
