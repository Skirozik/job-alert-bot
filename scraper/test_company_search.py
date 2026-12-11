"""LinkedIn searches scoped to one company (config.COMPANY_SEARCHES).

WHY THIS EXISTS: Tesla's careers site refuses every scripted read, and in December
2026 it began refusing the home relay too. For three days no new Tesla internship
reached the bot unless a keyword search happened to match its title, and one that a
LinkedIn post was advertising ("Internship, Engineering Automation Software Engineer,
Vehicle Engineering (Summer 2027)") was never seen at all. A search of Tesla's own
LinkedIn page asks for every internship it posts there, whatever the title.

Runs offline -- no network, no API key, no DB.
"""

import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).parent))

import config
import linkedin
import main

failures = []


def check(name, cond, detail=""):
    if cond:
        print(f"  PASS  {name}")
    else:
        print(f"  FAIL  {name}  {detail}")
        failures.append(name)


print("-- the config --")
tesla = [c for c in config.COMPANY_SEARCHES if c["company"] == "Tesla"]
check("Tesla is searched by its LinkedIn company id", len(tesla) == 1 and tesla[0]["company_id"] == "15564", str(tesla))
check("every entry has what the scan reads", all({"company", "company_id"} <= set(c) for c in config.COMPANY_SEARCHES))

print("\n-- the request --")
asked = []


class Resp:
    status_code, text = 200, "<html></html>"

    def raise_for_status(self):
        pass


saved_get = linkedin.requests.get
linkedin.requests.get = lambda url, params=None, headers=None, timeout=None: (asked.append(dict(params)), Resp())[1]
try:
    linkedin.fetch_listings("internship", "United States", 21600, start=10, company_id="15564")
    linkedin.fetch_listings("software engineer intern", "United States", 21600)
finally:
    linkedin.requests.get = saved_get
check("a company search adds f_C to the usual parameters",
      asked[0].get("f_C") == "15564" and asked[0].get("f_E") == "1" and asked[0].get("start") == "10", str(asked[0]))
check("a keyword search is unchanged: no f_C", "f_C" not in asked[1], str(asked[1]))

print("\n-- scan_linkedin(): keyword searches first, then each company, same paging and dedup --")


def listing(n, title="Internship, Software Engineer (Summer 2027)", company="Tesla"):
    return {"id": str(4_500_000_000 + n), "title": f"{title} {n}", "company": company,
            "location": "Palo Alto, CA", "url": f"https://www.linkedin.com/jobs/view/{n}"}


saved = {k: getattr(main, k) for k in (
    "fetch_listings", "find_known_candidates", "_process_linkedin_candidate", "SEARCH_TERMS", "LOCATIONS",
    "COMPANY_SEARCHES")}
saved_sleep = main.time.sleep
calls, processed = [], []


def fake_fetch(term, location, lookback, start=0, company_id=None):
    calls.append((term, location, start, company_id))
    if company_id == "15564" and start == 0:
        return [listing(1), listing(2)], None
    if company_id is None and start == 0:
        return [listing(2), listing(3, "Software Engineer Intern", "Acme")], None  # listing 2 shows up twice
    return [], None


main.fetch_listings = fake_fetch
main.find_known_candidates = lambda jobs: (set(), set())
main._process_linkedin_candidate = lambda job: (processed.append((job["id"], job["search_term"])), False)[1]
main.SEARCH_TERMS, main.LOCATIONS = ["software engineer intern"], ["United States"]
main.COMPANY_SEARCHES = [{"company": "Tesla", "company_id": "15564", "keywords": "internship", "location": "United States"}]
main.time.sleep = lambda s: None
try:
    total_raw, new_jobs, rate_limited, notified = main.scan_linkedin(max_pages_per_search=1)
    first_calls = list(calls)
    calls.clear(); processed_one = list(processed); processed.clear()
    main.COMPANY_SEARCHES = []
    main.scan_linkedin(max_pages_per_search=1)
    without = list(calls)
finally:
    for k, v in saved.items():
        setattr(main, k, v)
    main.time.sleep = saved_sleep

check("the keyword search runs first, the company search after it",
      [c[3] for c in first_calls] == [None, "15564"], str(first_calls))
check("the company search asks with its own keywords and location",
      first_calls[1][:2] == ("internship", "United States"), str(first_calls[1]))
ids = [p[0] for p in processed_one]
check("a posting both searches return is processed once", sorted(ids) == sorted(set(ids)) and len(ids) == 3, str(ids))
labels = dict(processed_one)
check("a row found by the company search says so", labels.get(listing(1)["id"]) == "company:Tesla", str(labels))
check("...and one the keyword search found first keeps the keyword", labels.get(listing(2)["id"]) == "software engineer intern",
      str(labels))
check("the totals count both", (total_raw, new_jobs) == (4, 3), str((total_raw, new_jobs)))
check("with no company searches configured, only the keyword searches run", [c[3] for c in without] == [None], str(without))

print(f"\n{'ALL PASS' if not failures else f'{len(failures)} FAILED'}")
sys.exit(1 if failures else 0)
