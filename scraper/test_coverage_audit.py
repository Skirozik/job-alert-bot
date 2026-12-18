"""The coverage audit's parsing and judgment, offline.

Run: cd scraper && python test_coverage_audit.py
"""

import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

import coverage_audit as C

_pass = _fail = 0


def check(name, cond, detail=""):
    global _pass, _fail
    if cond:
        _pass += 1
        print(f"  PASS  {name}")
    else:
        _fail += 1
        print(f"  FAIL  {name}{f' — {detail}' if detail else ''}")


TODAY = date(2026, 12, 18)
MD = """
| Company | Role | Location | Application/Link | Date Posted |
| ------- | ---- | -------- | ---------------- | ----------- |
| **Roblox** | Analytics Data Product Intern | San Mateo, CA | <a href="https://go.example/1"><img alt="Apply"></a> | Dec 17 |
| ↳ | Data Science Intern | San Mateo, CA | <a href="https://go.example/2"><img alt="Apply"></a> | Dec 16 |
| Closed Co | Software Intern | Austin, TX | 🔒 | Dec 17 |
| Old Co | Software Intern | Austin, TX | <a href="https://go.example/3"><img alt="Apply"></a> | Nov 30 |
"""

print("-- external tracker parsing --")
rows = C.parse_external(MD, TODAY)
check("rows with a link are read", len(rows) == 3, str([r["title"] for r in rows]))
check("bold company name is cleaned", rows[0]["company"] == "Roblox")
check("↳ inherits the company", rows[1]["company"] == "Roblox")
check("'Dec 17' is this December", rows[0]["posted_day"] == date(2026, 12, 17))
check("ids key rows as internships (gh: prefix)", rows[0]["id"].startswith("gh:x"))
check("a January date in December is not next year", C._posted_day("Jan 3", TODAY) == date(2026, 1, 3))
check("a December date in January is last year", C._posted_day("Dec 30", date(2027, 1, 2)) == date(2026, 12, 30))

print("\n-- relevance --")
check("US software internship is relevant", C.relevant({"title": "Software Engineer Intern", "location": "Austin, TX"}))
check("London-only is not", not C.relevant({"title": "Software Engineer Intern", "location": "London, UK"}))
check("non-software title is not", not C.relevant({"title": "Marketing Intern", "location": "Austin, TX"}))

print("\n-- loose title matching --")
same = [("Data Platform Engineer Intern", "Intern - Data Platform Engineering"),
        ("Analytics Data Product Intern", "[2027] Analytics Data Product Intern"),
        ("Developer Productivity Intern", "Developer Productivity Intern [Summer 2027]")]
for a, b in same:
    check(f"same role: {a!r} ~ {b!r}", C.role_words(a) == C.role_words(b),
          f"{C.role_words(a)} vs {C.role_words(b)}")
check("generic role words differ from a specific one",
      C.role_words("Software Engineer Intern") != C.role_words("Embedded Software Engineering Intern"))

same_co = [("B. Braun Group", "B. Braun Medical Inc. (US)"), ("Panasonic Holdings", "Panasonic North America"),
           ("The Church of Jesus Christ of Latter-day Saints", "The Church of Jesus Christ of Latter-day Saints")]
for a, b in same_co:
    check(f"same employer: {a!r} ~ {b!r}", C.company_word(a) == C.company_word(b),
          f"{C.company_word(a)} vs {C.company_word(b)}")
check("different employers stay different", C.company_word("Clario") != C.company_word("Clarios"))
check("'Data Scientist' ~ 'Data Science'", C.role_words("Data Scientist Intern") == C.role_words("Data Science Intern"))
check("Pump SWE titles match as specific roles",
      C.role_words("Software Engineering Intern, Active Devices Pump")
      <= C.role_words("BBraun PA Active Devices Pump Software Engineering Intern"))

print("\n-- rejection buckets --")
check("title gate", C.bucket("Pre-filtered: no internship marker in title") == "title gate")
check("co-op", C.bucket("Pre-filtered: co-op with no internship option") == "co-op")
check("graduation", C.bucket("Requires graduation May 2028 or later") == "graduation")
check("location", C.bucket("Overridden: this role is based in Canada with no US option") == "location")

print("\n-- alerts --")
base = {"day": "2026-12-18", "internal": {"missed": 0}, "external": {"missed": 2, "rejected_by": {"graduation": 1}}}
check("quiet day: no alert", C.alert_reasons(base, []) == [])
check("many external misses alert",
      C.alert_reasons({**base, "external": {"missed": 9, "rejected_by": {}}}, []) != [])
hist = [{"day": f"2026-12-1{i}", "external": {"rejected_by": {"graduation": 1}}} for i in range(1, 8)]
check("a bucket that doubles alerts",
      any("graduation" in r for r in C.alert_reasons({**base, "external": {"missed": 0, "rejected_by": {"graduation": 4}}}, hist)))

print(f"\n{_pass} passed, {_fail} failed")
sys.exit(1 if _fail else 0)
