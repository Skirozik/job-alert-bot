"""A board posting whose list carries no description gets one read before it is classified.

WHY THIS EXISTS: on 2026-12-08 LinkedIn posted "Information Security Engineering
Intern (Detection & Response), Summer 2027" on its SmartRecruiters board. The
watcher found it six minutes later and classified it on the title alone, because
SmartRecruiters' list has no description and nothing read the posting. The
title-only override then capped it at APPLY_CAVEAT, so it could not be starred.
In the ten days to 2026-12-11 that happened to 39 board postings: 11 on
SmartRecruiters, 25 on Workday (read by the runner while the relay was asleep)
and 3 on Microsoft's Eightfold site. The same rows also linked to SmartRecruiters'
API, which is raw JSON, instead of the page a person can open.

The posting below copies the live API's shape (2026-12-11).

Runs offline -- no network, no API key, no DB.
"""

import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).parent))

import ats_sources
import external_descriptions as ed
import main
from target_key import definitive_target_key

failures = []


def check(name, cond, detail=""):
    if cond:
        print(f"  PASS  {name}")
    else:
        print(f"  FAIL  {name}  {detail}")
        failures.append(name)


class Resp:
    def __init__(self, status, data=None):
        self.status_code, self.ok, self._data = status, 200 <= status < 300, data

    def json(self):
        return self._data


class Net:
    """requests.get stand-in: routes by URL prefix, records every call."""

    def __init__(self, routes):
        self.routes, self.calls = routes, []

    def __call__(self, url, params=None, headers=None, timeout=None):
        self.calls.append(url)
        for prefix, resp in self.routes:
            if url.startswith(prefix):
                return resp
        return Resp(404)


API = "https://api.smartrecruiters.com/v1/companies"
REF = f"{API}/linkedin3/postings/744000166069249"
PAGE = "https://jobs.smartrecruiters.com/LinkedIn3/744000166069249"
POSTING = {
    "id": "744000166069249",
    "name": "Information Security Engineering Intern (Detection & Response), Summer 2027",
    "postingUrl": PAGE + "-information-security-engineering-intern-detection-response-summer-2027",
    "jobAd": {"sections": {
        "companyDescription": {"title": "Company Description", "text": "<p>LinkedIn is the world's largest professional network.</p>"},
        "jobDescription": {"title": "Job Description", "text": "<p>Our internships are <b>12 weeks</b>. You will hunt threats.</p>"},
        "qualifications": {"title": "Qualifications", "text": "<ul><li>Python, Go, Bash or Java</li><li>Security fundamentals</li></ul>"},
        "additionalInformation": {"title": "Additional Information", "text": "<p>$45.00/hour to $60.00/hour</p>"},
    }},
}
LISTING = {"content": [
    {"id": "744000166069249", "name": POSTING["name"], "ref": REF, "releasedDate": "2026-12-08T21:25:38.982Z",
     "company": {"identifier": "LinkedIn3", "name": "LinkedIn"},
     "location": {"city": "Sunnyvale", "region": "CA", "country": "us"}},
    {"id": None, "name": "A posting with no id", "ref": f"{API}/linkedin3/postings/x", "releasedDate": None,
     "company": {}, "location": {}},
]}


def fetch(routes, url):
    net = Net(routes)
    saved = ed.requests.get
    ed.requests.get = net
    try:
        return ed.fetch_external_posting(url), net
    finally:
        ed.requests.get = saved


print("-- the posting API, from either link --")
for label, url in (("the board list's API link", REF), ("the public page", PAGE),
                   ("the public page with its title slug", POSTING["postingUrl"]),
                   ("the apply link (?oga=true)", POSTING["postingUrl"] + "?oga=true")):
    (desc, loc), net = fetch([(API, Resp(200, POSTING))], url)
    check(f"{label} reads the posting", bool(desc) and "hunt threats" in desc, str(desc)[:80])
    check("...asking the posting API once, by company and id",
          [c.lower() for c in net.calls] == [REF.lower()], str(net.calls))
(desc, loc), _ = fetch([(API, Resp(200, POSTING))], REF)
check("text, not HTML", "<" not in desc, desc[:120])
check("each section keeps its title", "Qualifications: Python, Go, Bash or Java" in desc, desc)
check("the pay line is in it (the classifier reads salary from the text)", "$45.00/hour to $60.00/hour" in desc)
check("the sections that decide a fit come before the company blurb",
      desc.index("Job Description") < desc.index("Qualifications") < desc.index("Company Description"), desc[:60])
check("no employer location (the board's own stands)", loc is None)

print("\n-- failures give nothing, and never raise --")
(desc, loc), _ = fetch([(API, Resp(404))], REF)
check("a posting the API no longer has", (desc, loc) == (None, None))
(desc, loc), _ = fetch([(API, Resp(200, {"jobAd": {"sections": {}}}))], REF)
check("an ad with no sections", (desc, loc) == (None, None))
(desc, loc), net = fetch([(API, Resp(200, POSTING))], "https://jobs.smartrecruiters.com/LinkedIn3")
check("a company page with no posting id makes no request", desc is None and net.calls == [], str(net.calls))

print("\n-- the board list: a link a person can open, the same id as before --")
saved = ats_sources.requests.get
ats_sources.requests.get = Net([(f"{API}/linkedin3/postings", Resp(200, LISTING))])
try:
    rows = ats_sources.fetch_smartrecruiters_listings("LinkedIn", "linkedin3")
finally:
    ats_sources.requests.get = saved
row = rows[0]
old = ats_sources._make_job("LinkedIn", POSTING["name"], "Sunnyvale, CA, us", REF, None, None)
check("the id is still the one made from the API link, so stored rows keep deduplicating",
      row["id"] == old["id"], f"{row['id']} vs {old['id']}")
check("url is the public page, in the company's own spelling", row["url"] == PAGE, row["url"])
check("apply_url is the same page", row["apply_url"] == PAGE, row["apply_url"])
check("the provable key is unchanged: smartrecruiters:<id>",
      definitive_target_key(row) == definitive_target_key(old) == "smartrecruiters:744000166069249",
      f"{definitive_target_key(row)} vs {definitive_target_key(old)}")
check("still no description in the list", row["description"] is None)
check("a posting with no id keeps the link the list gave", rows[1]["url"] == f"{API}/linkedin3/postings/x", rows[1]["url"])
check("page url needs a numeric id", ats_sources.smartrecruiters_page_url("LinkedIn3", "abc") is None
      and ats_sources.smartrecruiters_page_url("", "1") is None)

print("\n-- process_job: a board row with no description is read before it is classified --")
seen, asked = {}, []
saved = {k: getattr(main, k) for k in ("get_job_row", "fetch_board_posting", "classify", "insert_job")}
main.get_job_row = lambda job_id: None
main.classify = lambda job: (seen.update(job), {"tier": "INELIGIBLE", "reason": "test", "suggested_resume": "General"})[1]
main.insert_job = lambda job: True


def fake_fetch(url):
    asked.append(url)
    # A real posting names its own role; text that names none is dropped as
    # another job's page (description_quality.assess).
    return ("Job Description: Detection and Response internship. You will hunt threats. " * 10,
            "Mountain View, CA")


main.fetch_board_posting = fake_fetch
try:
    job = dict(row, id="ats:test1")
    main.process_job(job)
    check("the posting is read, by the public link", asked == [PAGE], str(asked))
    check("the classifier sees the description", "hunt threats" in (seen.get("description") or ""), str(seen.get("description"))[:60])
    check("the board's own location stands (the employer-location swap is for tracker rows)",
          seen.get("location") == row["location"], str(seen.get("location")))

    asked.clear(); seen.clear()
    main.process_job(dict(row, id="ats:test2", description="Already here. " * 30))
    check("a row that came with a description is not read again", asked == [], str(asked))

    asked.clear(); seen.clear()
    wd = "https://nvidia.wd5.myworkdayjobs.com/NVIDIAExternalCareerSite/job/US-CA-Santa-Clara/Intern_JR1"
    main.process_job(dict(row, id="ats:test3", url=wd, apply_url=wd))
    check("a Workday row with none is read too", asked == [wd], str(asked))

    asked.clear(); seen.clear()
    tesla = "https://www.tesla.com/careers/search/job/291577"
    main.process_job(dict(row, id="ats:test4", url=tesla, apply_url=tesla, company="Tesla"))
    check("Tesla is not asked from the runner (it refuses every read)", asked == [], str(asked))
    check("...and is still classified, on what it has", seen.get("id") == "ats:test4" and not seen.get("description"))

    asked.clear(); seen.clear()
    main.fetch_board_posting = lambda url: (asked.append(url), (None, None))[1]
    main.process_job(dict(row, id="ats:test5"))
    check("a read that fails still classifies on the title", seen.get("id") == "ats:test5" and not seen.get("description"))

    print("\n-- '2 Locations' is replaced by the posting's own places (the Nvidia Vietnam posting, 2026-12-11) --")
    seen.clear()
    main.fetch_board_posting = lambda url: ("Build agents. " * 30, "Vietnam, Ho Chi Minh City; Vietnam, Hanoi")
    main.process_job(dict(row, id="ats:test6", url=wd, apply_url=wd, company="Nvidia", location="2 Locations"))
    check("the classifier sees where the job is", seen.get("location") == "Vietnam, Ho Chi Minh City; Vietnam, Hanoi",
          str(seen.get("location")))
    seen.clear()
    main.process_job(dict(row, id="ats:test7", url=wd, apply_url=wd, company="Nvidia", location="US, CA, Santa Clara"))
    check("a location that already names a place is left alone", seen.get("location") == "US, CA, Santa Clara",
          str(seen.get("location")))
finally:
    for k, v in saved.items():
        setattr(main, k, v)

print("\n-- Workday: the posting's places come back with its description --")
WD = "https://nvidia.wd5.myworkdayjobs.com/NVIDIAExternalCareerSite/job/Vietnam-Ho-Chi-Minh-City/Intern_JR2031453"
CXS = "https://nvidia.wd5.myworkdayjobs.com/wday/cxs/nvidia/NVIDIAExternalCareerSite/job/"
INFO = {"jobPostingInfo": {"jobDescription": "<p>" + "Build the AI agent platform. " * 12 + "</p>",
                           "location": "Vietnam, Ho Chi Minh City", "additionalLocations": ["Vietnam, Hanoi", "Vietnam, Hanoi"]}}
net = Net([(CXS, Resp(200, INFO))])
saved_get = ed.requests.get
ed.requests.get = net
try:
    desc, places = ed.fetch_workday_posting(WD)
    only_desc = ed._fetch_workday(WD)
    board = ed.fetch_board_posting(WD)
    tracker = ed.fetch_external_posting(WD)
    ed.requests.get = Net([(CXS, Resp(429))])
    refused = ed.fetch_board_posting(WD)
finally:
    ed.requests.get = saved_get
check("every place the posting lists, once each, joined with '; '", places == "Vietnam, Ho Chi Minh City; Vietnam, Hanoi", str(places))
check("the description is still text", bool(desc) and desc.startswith("Build the AI agent platform"), str(desc)[:40])
check("_fetch_workday still returns the description alone (the relay tests and backfills call it)", only_desc == desc)
check("a board row gets both", board == (desc, places), str(board)[:80])
check("a tracker row's location is not touched by this (its rule is 'a clean U.S. location only')", tracker == (desc, None))
check("a refused read gives nothing", refused == (None, None), str(refused))
for text, want in (("2 Locations", True), ("14 locations", True), ("1 Location", True), ("US, CA, Santa Clara", False),
                   ("", False), (None, False), ("2 Locations in Texas", False)):
    check(f"opaque_location({text!r}) is {want}", ed.opaque_location(text) is want)

print(f"\n{'ALL PASS' if not failures else f'{len(failures)} FAILED'}")
sys.exit(1 if failures else 0)
