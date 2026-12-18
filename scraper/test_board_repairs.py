"""The four employer boards repaired or retired on 2026-12-18, and broken-versus-empty boards.

xAI, Cursor, Cribl and DriveWealth answered 404 on every sampled pass while the
watcher reported success. Cribl and DriveWealth moved to Ashby; xAI and Cursor
have no confirmable direct source and are retired (see ats_config.py).

Runs offline: every HTTP answer is a stub.
Run: cd scraper && python test_board_repairs.py
"""

import json
import sys
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

import ats_sources
import ats_watch
from ats_config import ATS_COMPANIES
from target_key import definitive_target_key

_pass = _fail = 0


def check(name, cond, detail=""):
    global _pass, _fail
    if cond:
        _pass += 1
        print(f"  PASS  {name}")
    else:
        _fail += 1
        print(f"  FAIL  {name}{f' — {detail}' if detail else ''}")


print("-- configuration --")
check("Cribl reads its Ashby board 'cribl'", ATS_COMPANIES.get("Cribl") == {"platform": "ashby", "token": "cribl"},
      str(ATS_COMPANIES.get("Cribl")))
check("DriveWealth reads its Ashby board 'drivewealth'",
      ATS_COMPANIES.get("DriveWealth") == {"platform": "ashby", "token": "drivewealth"},
      str(ATS_COMPANIES.get("DriveWealth")))
check("xAI is retired (no confirmable board)", "xAI" not in ATS_COMPANIES)
check("Cursor is retired (no openings, no board)", not any("Cursor" in k for k in ATS_COMPANIES))
check("no other entry still points at the dead Greenhouse tokens",
      not any(c["platform"] == "greenhouse" and c["token"] in ("xai", "cribl", "drivewealth")
              for c in ATS_COMPANIES.values()))


class Resp:
    def __init__(self, status, data=None):
        self.status_code, self._data, self.ok = status, data, 200 <= status < 300

    def json(self):
        return self._data


def read(company, token, answer):
    saved = ats_sources.requests.get
    ats_sources.requests.get = lambda url, **kw: answer() if callable(answer) else answer
    ats_sources.BOARD_FAILURES.clear()
    try:
        return ats_sources.fetch_ashby_listings(company, token)
    finally:
        ats_sources.requests.get = saved


CRIBL = {"jobs": [
    {"id": "ab68a430-f849-4d43-bbdb-c0a1ac2f96e8", "title": "Software Engineering Intern (Summer 2027)",
     "location": "US - California", "jobUrl": "https://jobs.ashbyhq.com/cribl/ab68a430-f849-4d43-bbdb-c0a1ac2f96e8",
     "descriptionPlain": "Cribl makes open observability. As an intern you will build data pipelines. " * 4,
     "publishedAt": "2026-12-17T18:00:00.000+00:00"},
    {"id": "0a19d4f8-ef06-4d9b-a810-7df8133a52ce", "title": "Sales Engineer, San Francisco (Strategic)",
     "location": "US - California", "jobUrl": "https://jobs.ashbyhq.com/cribl/0a19d4f8-ef06-4d9b-a810-7df8133a52ce",
     "descriptionPlain": "Cribl sales engineering. " * 10, "publishedAt": "2026-12-10T18:00:00.000+00:00"},
]}

print("\n-- a repaired board: the right employer, links that open, descriptions, identity --")
rows = read("Cribl", "cribl", Resp(200, CRIBL))
check("both postings read", len(rows) == 2, str(len(rows)))
check("every row belongs to Cribl", all(r["company"] == "Cribl" for r in rows))
check("links are Cribl's own Ashby postings",
      all(r["url"].startswith("https://jobs.ashbyhq.com/cribl/") for r in rows), str([r["url"] for r in rows]))
check("descriptions come with the list", all((r.get("description") or "").startswith("Cribl") for r in rows))
check("locations are kept", all(r["location"] == "US - California" for r in rows))
check("the requisition identity is the Ashby posting id",
      definitive_target_key(rows[0]) == "ashby:cribl:ab68a430-f849-4d43-bbdb-c0a1ac2f96e8",
      str(definitive_target_key(rows[0])))
check("the intern title reaches the classifier", ats_watch.title_gate(rows[0]["title"]) is None)
check("the sales title is stored on its title alone", ats_watch.title_gate(rows[1]["title"]) is not None)
check("a healthy read records no failure", ats_sources.BOARD_FAILURES == {})

print("\n-- a valid board with zero openings is not a broken board --")
rows = read("DriveWealth", "drivewealth", Resp(200, {"jobs": []}))
check("zero openings: no rows", rows == [])
check("zero openings: no failure recorded", ats_sources.BOARD_FAILURES == {}, str(ats_sources.BOARD_FAILURES))

print("\n-- an unavailable or broken board is recorded --")
rows = read("Gone", "gone", Resp(404))
check("404: no rows", rows == [])
check("404: recorded with its cause", ats_sources.BOARD_FAILURES == {"Gone": "HTTP 404"}, str(ats_sources.BOARD_FAILURES))


def boom():
    raise ConnectionError("down")


rows = read("Down", "down", boom)
check("an exception: recorded with its type", ats_sources.BOARD_FAILURES == {"Down": "ConnectionError"},
      str(ats_sources.BOARD_FAILURES))

print("\n-- the sweep starts each pass clean --")
ats_sources.BOARD_FAILURES["Stale"] = "HTTP 404"
saved = ats_sources.fetch_company_listings
ats_sources.fetch_company_listings = lambda company, platform, token, **kw: []
try:
    ats_sources.fetch_all_listings({"Cribl": {"platform": "ashby", "token": "cribl"}})
finally:
    ats_sources.fetch_company_listings = saved
check("a failure from an earlier pass is cleared", ats_sources.BOARD_FAILURES == {}, str(ats_sources.BOARD_FAILURES))

print("\n-- the watcher reports failing boards, and stores the set only when it changes --")
state, writes = {}, []
ats_watch.read_state = lambda k: state.get(k)
ats_watch.set_state = lambda k, v: (writes.append(k), state.__setitem__(k, v))
ats_watch.report_board_failures({"Gone": "HTTP 404"}, 209)
check("a new failure is stored", writes == ["ats_board_failures"]
      and json.loads(state["ats_board_failures"])["boards"] == {"Gone": "HTTP 404"})
ats_watch.report_board_failures({"Gone": "HTTP 404"}, 209)
check("the same failure on the next pass writes nothing", writes == ["ats_board_failures"])
ats_watch.report_board_failures({}, 209)
check("recovery clears it", len(writes) == 2 and json.loads(state["ats_board_failures"])["boards"] == {})

print(f"\n{_pass} passed, {_fail} failed")
sys.exit(1 if _fail else 0)
