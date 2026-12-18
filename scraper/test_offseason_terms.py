"""The off-season tracker's Terms column, end to end.

A tracker row's terms must survive the parser, reach the model's prompt, be
stored in jobs.terms, and shape the push, all without touching the
description: a terms line in the description would lift a too-short one over
the 200-character bar and make an empty one non-null.

Run: cd scraper && python test_offseason_terms.py
"""

import sys
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

import classifier
import db
import github_sources
import main
import notifier

_pass = _fail = 0


def check(name, cond, detail=""):
    global _pass, _fail
    if cond:
        _pass += 1
        print(f"  PASS  {name}")
    else:
        _fail += 1
        print(f"  FAIL  {name}{f' — {detail}' if detail else ''}")


README = """
<table>
<thead><tr><th>Company</th><th>Role</th><th>Location</th><th>Terms</th><th>Application</th><th>Age</th></tr></thead>
<tbody>
<tr><td><strong>Eulerity</strong></td><td>Web Development Intern</td><td>New York, NY</td>
    <td>Spring 2027<br>Summer 2027</td><td><a href="https://example.com/eulerity">Apply</a></td><td>2d</td></tr>
<tr><td>↳</td><td>Data Intern</td><td>New York, NY</td>
    <td>Fall 2026</td><td><a href="https://example.com/old">Apply</a></td><td>1d</td></tr>
<tr><td>Acme</td><td>Software Intern</td><td>Remote</td>
    <td>Winter 2026, Fall 2027</td><td><a href="https://example.com/acme">Apply</a></td><td>3d</td></tr>
</tbody>
</table>
<table>
<thead><tr><th>Company</th><th>Role</th><th>Location</th><th>Application</th><th>Age</th></tr></thead>
<tbody>
<tr><td>Plain</td><td>Software Intern</td><td>Austin, TX</td>
    <td><a href="https://example.com/plain">Apply</a></td><td>1d</td></tr>
</tbody>
</table>
"""

print("-- parser --")
rows = {r["company"]: r for r in github_sources._parse_html_tables(README, "SimplifyJobs/Summer2027-Off-Season")}
check("terms read from the Terms column, <br> joined", rows.get("Eulerity", {}).get("terms") == "Spring 2027, Summer 2027",
      str(rows.get("Eulerity")))
check("a row whose only term has passed is dropped", not any(r["title"] == "Data Intern" for r in rows.values()))
check("a past term next to a live one is kept", rows.get("Acme", {}).get("terms") == "Winter 2026, Fall 2027")
check("a table with no Terms column leaves terms unset", "terms" not in rows.get("Plain", {"terms": 1}))
check("the description is untouched", rows["Eulerity"]["description"] is None)
check("payload always carries terms", db._job_payload(rows["Plain"])["terms"] is None
      and db._job_payload(rows["Eulerity"])["terms"] == "Spring 2027, Summer 2027")

print("\n-- through process_job --")
prompts, stored, pushed = [], [], []


class _Block:
    type = "tool_use"

    def __init__(self, data):
        self.input = data


def _fake_create(**kw):
    prompts.append(kw["messages"][0]["content"])
    return types.SimpleNamespace(content=[_Block(
        {"tier": "APPLY", "reason": "React and TypeScript", "suggested_resume": "Frontend"})])


classifier._get_client = lambda: types.SimpleNamespace(messages=types.SimpleNamespace(create=_fake_create))
classifier.MODEL = "test-model"
classifier._system_prompt = lambda: []
main.get_job_row = lambda job_id: None
main._is_blocked_company = lambda c: False
main.insert_job = lambda job: stored.append(db._job_payload(job)) or True
main._claim_or_log = lambda job_id: True
notifier.NTFY_TOPIC = "test-topic"
notifier.requests = types.SimpleNamespace(post=lambda url, data=None, headers=None, timeout=None: (
    pushed.append(headers), types.SimpleNamespace(raise_for_status=lambda: None))[1])
main.push_job = notifier.push_job


def run(desc):
    prompts.clear(); stored.clear(); pushed.clear()
    main.fetch_external_posting = lambda url: (desc, None)
    job = dict(rows["Eulerity"])
    main.process_job(job)
    return job


short = "A" * 150
job = run(short)
check("the model saw the tracker's terms", prompts and "Terms (from tracker): Spring 2027, Summer 2027" in prompts[0],
      prompts[0][:200] if prompts else "no prompt")
check("stored with terms", stored and stored[0]["terms"] == "Spring 2027, Summer 2027")
check("description stored exactly as fetched", stored and stored[0]["description"] == short)
check("150 chars is still too short: title-only override applies (APPLY_CAVEAT)",
      stored and stored[0]["tier"] == "APPLY_CAVEAT", stored[0]["tier"] if stored else "")

job = run("Web development internship: build React apps for our web platform. " * 8)
check("a real description: clean APPLY", stored and stored[0]["tier"] == "APPLY")
check("the push is SPRING from the terms", pushed and pushed[0]["Title"].startswith("SPRING - ")
      and pushed[0]["Priority"] == "high", str(pushed[0]) if pushed else "no push")

job = run(None)
check("no fetched description: description stays None", stored and stored[0]["description"] is None)
check("and terms are still stored", stored and stored[0]["terms"] == "Spring 2027, Summer 2027")

print("\n-- a tracker row outside the US stays rejected --")
for loc in ["Toronto, ON, Canada", "London, UK", "Peterborough, UK", "Lincoln, UKHuntingdon, UK"]:
    j = {"id": "gh:t", "location": loc}
    out = classifier._never_skip_github_sourced(
        j, classifier._apply_non_us_override(j, {"tier": "INELIGIBLE", "reason": "outside the US"}))
    check(f"model rejected {loc!r}: stays INELIGIBLE", out["tier"] == "INELIGIBLE", out["tier"])
for loc in ["Boston, MA", "Remote in USA", "London, KY", "New York, NY / London, UK"]:
    j = {"id": "gh:t", "location": loc}
    out = classifier._never_skip_github_sourced(
        j, classifier._apply_non_us_override(j, {"tier": "INELIGIBLE", "reason": "judgment call"}))
    check(f"US place {loc!r}: still resurrected to APPLY_CAVEAT", out["tier"] == "APPLY_CAVEAT", out["tier"])

print(f"\n{_pass} passed, {_fail} failed")
sys.exit(1 if _fail else 0)
