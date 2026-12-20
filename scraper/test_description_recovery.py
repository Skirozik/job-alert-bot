"""Description recovery: what it writes, what it never touches, and when it stops.

Covers the recovery job (description_recovery.py), the quality check
(description_quality.py), the outcome readers (external_descriptions), the
runner parking Workday postings it cannot read (main.process_job), and the
PENDING retry that re-judges a recovered row (main.retry_pending).

Runs offline: the database client and every HTTP call are fakes.
Run: cd scraper && python test_description_recovery.py
"""

import os
import sys
import types
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

import classifier
import description_quality as Q
import description_recovery as R
import external_descriptions as E
import gold_star
import main

_pass = _fail = 0


def check(name, cond, detail=""):
    global _pass, _fail
    if cond:
        _pass += 1
        print(f"  PASS  {name}")
    else:
        _fail += 1
        print(f"  FAIL  {name}{f' — {detail}' if detail else ''}")


NOW = datetime(2026, 12, 18, 12, 0, tzinfo=timezone.utc)
POSTING = ("Software Engineering Intern, Summer 2027. You will build backend services in Python and Go, "
           "write tests and ship features to production with your team. Requirements: pursuing a BS in "
           "Computer Science, graduating 2027 or 2028. ") * 3

print("-- the floor is the classifier's own --")
check("description_quality.MIN_REAL_DESCRIPTION == classifier._MIN_REAL_DESCRIPTION",
      Q.MIN_REAL_DESCRIPTION == classifier._MIN_REAL_DESCRIPTION)

print("\n-- incorrect HTTP 200 content is not a description --")
cases = [
    ("a real posting", POSTING, "Software Engineering Intern", True, "ok"),
    ("a closed posting", "Sorry, this job is no longer available. " + "Search other jobs. " * 20,
     "Software Engineering Intern", False, "closed"),
    ("a login wall", "Please sign in to continue. " + "Email Password Forgot password " * 15,
     "Software Engineering Intern", False, "blocked"),
    ("a CAPTCHA page", "Verify you are human by completing the action below. " * 8,
     "Software Engineering Intern", False, "blocked"),
    ("an access-denied page", "Access Denied. You don't have permission to access this server. " * 5,
     "Software Engineering Intern", False, "blocked"),
    ("a JavaScript shell", "Please enable JavaScript to view this site. " * 8,
     "Software Engineering Intern", False, "invalid:javascript_shell"),
    ("too short", "Software Engineering Intern at Acme.", "Software Engineering Intern", False, "invalid:too_short"),
    ("a careers landing page", ("Careers at Acme. Search jobs. Join our talent community. Our culture, our values "
                                "and our benefits. ") * 6, "Hardware Validation Intern", False, "invalid:landing_page"),
    ("another job's posting", ("Marketing Coordinator. Plan campaigns, manage social media calendars and brand "
                               "events across regions. ") * 4, "Firmware Validation Intern", False,
     "invalid:other_role"),
    ("a company biography", ("Acme was founded in 1952 and serves customers in forty countries with a "
                             "commitment to quality. ") * 4, "Embedded Firmware Intern", False, "invalid:other_role"),
    ("a short title is not judged on role words", POSTING.replace("Software Engineering", "General"),
     "SWE Intern", True, "ok"),
]
for name, text, title, want_ok, want_reason in cases:
    ok, why = Q.assess(text, title)
    check(f"{name}: {want_reason}", ok == want_ok and why == want_reason, f"got {ok}, {why}")


class Resp:
    def __init__(self, status, text="", data=None):
        self.status_code, self.text, self._data = status, text, data
        self.ok = 200 <= status < 300
        self.content = text.encode()

    def json(self):
        return self._data


def with_get(responses, fn):
    """Run fn with requests.get answering from responses (a list, consumed in order)."""
    saved = E.requests.get
    queue = list(responses)

    def fake(url, **kw):
        item = queue.pop(0)
        if isinstance(item, Exception):
            raise item
        return item
    E.requests.get = fake
    try:
        return fn()
    finally:
        E.requests.get = saved


WD = "https://acme.wd5.myworkdayjobs.com/External/job/Austin-TX/Software-Engineering-Intern_R1"
print("\n-- outcomes are named --")
got = with_get([Resp(200, data={"jobPostingInfo": {"jobDescription": f"<p>{POSTING}</p>", "location": "Austin, TX"}})],
               lambda: E.fetch_posting_outcome(WD, "Software Engineering Intern"))
check("a Workday posting read: ok, with its places", got[2] == "ok" and got[0] and got[1] == "Austin, TX", str(got)[:120])
got = with_get([Resp(429), Resp(429)], lambda: E.fetch_posting_outcome(WD, "x"))
check("429: temporary", got[2] == "temporary:http_429", got[2])
got = with_get([Resp(404), Resp(404)], lambda: E.fetch_posting_outcome(WD, "x"))
check("404: closed", got[2] == "closed:http_404", got[2])
got = with_get([Resp(403), Resp(403)], lambda: E.fetch_posting_outcome(WD, "x"))
check("Workday 403: closed (Workday's answer for a posting it no longer publishes), not retried",
      got[2] == "closed:workday_403", got[2])
GH = "https://boards.greenhouse.io/acme/jobs/123"
got = with_get([Resp(403)], lambda: E.fetch_posting_outcome(GH, "x"))
check("another site's 403: blocked (an access restriction), not retried", got[2] == "blocked:http_403", got[2])
import requests as _rq
got = with_get([_rq.exceptions.ConnectTimeout()], lambda: E.fetch_posting_outcome(WD, "x"))
check("a timeout: temporary", got[2] == "temporary:ConnectTimeout", got[2])
got = with_get([Resp(200, data={"jobPostingInfo": {"jobDescription": "<p>Please sign in to continue.</p>" * 3}})],
               lambda: E.fetch_posting_outcome(WD, "Software Engineering Intern"))
check("a 200 that is a login page: blocked, no text", got[0] is None and got[2].startswith("blocked"), str(got))
got = E.fetch_posting_outcome("https://acme.avature.net/careers/JobDetail/1", "x")
check("an unsupported site is recorded without a request", got[2] == "unsupported:acme.avature.net", got[2])
UP = "https://recruiting.ultipro.com/acm1/JobBoard/b/OpportunityDetail?opportunityId=1"
page = 'x new US.Opportunity.CandidateOpportunityDetail({"Description":"<p>hi</p>","OpportunityIsClosed":true}); y'
got = with_get([Resp(200, page)], lambda: E.fetch_posting_outcome(UP, "x"))
check("UltiPro marks it closed: closed", got[2] == "closed:marked_closed", got[2])

print("\n-- what a recovery writes --")
row = {"id": "gh:1", "tier": "APPLY_CAVEAT", "status": "new", "title": "Software Engineering Intern",
       "found_at": "2026-12-18T09:00:00+00:00", "description_attempts": None}
u = R.plan_write(row, POSTING, "ok", "ongoing", NOW)
check("ongoing: description stored, tier PENDING for retry_pending, status 'recovered'",
      u["description"] == POSTING and u["tier"] == "PENDING" and u["description_status"] == "recovered"
      and u["reason"] == R.RECOVERED_REASON and u["description_attempts"] == 1, str(u)[:160])
check("ongoing: status (new/saved/applied...) is never part of the write", "status" not in u)
u = R.plan_write(row, POSTING, "ok", "historical", NOW)
check("historical: description stored, tier left alone, status 'recovered_hold'",
      u["description"] == POSTING and "tier" not in u and "reason" not in u
      and u["description_status"] == "recovered_hold", str(u)[:160])
parked = dict(row, tier="PENDING", description_status="awaiting")
u = R.plan_write(parked, POSTING, "ok", "ongoing", NOW)
check("a parked row: description stored, stays PENDING, now classifiable",
      "tier" not in u and u["description_status"] == "recovered" and u["reason"] == R.RECOVERED_REASON)
u = R.plan_write(parked, None, "closed:http_404", "ongoing", NOW)
check("a parked row that cannot be read: released to title-only classification now",
      u["description_status"] == "closed:http_404" and u["reason"].startswith("Awaiting classification — no description"))
u = R.plan_write(row, None, "temporary:http_429", "ongoing", NOW)
check("temporary: recorded, no description, tier untouched", u == {"description_attempts": 1,
      "description_checked_at": NOW.isoformat(timespec="seconds"), "description_status": "temporary:http_429"}, str(u))
u = R.plan_write(dict(row, description_attempts=R.MAX_ATTEMPTS - 1), None, "temporary:http_429", "ongoing", NOW)
check("temporary on the last attempt: gave_up", u["description_status"] == "gave_up:http_429", u["description_status"])

print("\n-- when a row is tried again --")
check("never tried: due", R.due({"description_attempts": None}, NOW))
t1 = dict(description_attempts=1, description_status="temporary:http_429",
          description_checked_at=(NOW - timedelta(minutes=10)).isoformat())
check("temporary, 10 min ago: not yet (15 min backoff)", not R.due(t1, NOW))
check("temporary, 20 min ago: due", R.due(dict(t1, description_checked_at=(NOW - timedelta(minutes=20)).isoformat()), NOW))
check("temporary twice, 30 min ago: not yet (1 h backoff)",
      not R.due(dict(t1, description_attempts=2, description_checked_at=(NOW - timedelta(minutes=30)).isoformat()), NOW))
for final in ("closed:http_404", "blocked:http_403", "unsupported:x", "parse_failed:x", "invalid:other_role",
              "gave_up:http_429", "recovered", "recovered_hold", "reclassified", "held_star"):
    check(f"{final}: never again", not R.due(dict(t1, description_status=final,
                                                   description_checked_at="2026-01-01T00:00:00+00:00"), NOW))


class FakeQuery:
    def __init__(self, db, table):
        self.db, self.table, self.filters, self.op, self.payload, self.cols = db, table, [], "select", None, None

    def select(self, cols):
        self.cols = cols
        return self

    def update(self, payload):
        self.op, self.payload = "update", payload
        return self

    @property
    def not_(self):
        self.filters.append(("not_", ()))
        return self

    def __getattr__(self, name):
        def add(*args, **kw):
            self.filters.append((name, args))
            return self
        return add

    def _match(self, r):
        negate = False
        for name, args in self.filters:
            if name == "not_":
                negate = True
                continue
            if name == "is_" and args[1] == "null":
                hit = r.get(args[0]) is None
                if hit == negate:
                    return False
            elif name == "eq" and r.get(args[0]) != args[1]:
                return False
            elif name == "in_" and r.get(args[0]) not in args[1]:
                return False
            elif name == "gte" and str(r.get(args[0]) or "") < args[1]:
                return False
            elif name == "lt" and str(r.get(args[0]) or "") >= args[1]:
                return False
            elif name == "ilike" and negate and str(r.get(args[0]) or "").lower().startswith(args[1].rstrip("*").lower()):
                return False
            negate = False
        return True

    def execute(self):
        rows = [r for r in self.db.rows if self._match(r)]
        if self.op == "update":
            for r in rows:
                r.update(self.payload)
            self.db.writes.append((self.filters, self.payload))
            return types.SimpleNamespace(data=rows)
        return types.SimpleNamespace(data=[dict(r) for r in rows])


class FakeClient:
    def __init__(self, rows):
        self.rows, self.writes = rows, []

    def table(self, name):
        return FakeQuery(self, name)


def base(**kw):
    r = {"id": "gh:a", "title": "Software Engineering Intern", "company": "Acme", "tier": "APPLY_CAVEAT",
         "status": "new", "found_at": "2026-12-18T10:00:00+00:00", "description": None, "target_key": None,
         "apply_url": WD, "url": WD, "description_status": None, "description_attempts": None,
         "description_checked_at": None, "reason": "Classified on title only — no description available"}
    r.update(kw)
    return r


print("\n-- a run against a database --")
R.recovery_since = lambda client, now, dry: datetime(2026, 12, 18, 0, 0, tzinfo=timezone.utc)
R.time.sleep = lambda s: None
import db as _db
_db.get_state = lambda k: None
_db.set_state = lambda k, v: None
fetched = []


def fake_outcome(link, title=""):
    fetched.append(link)
    if "closed" in link:
        return None, None, "closed:http_404"
    return POSTING, None, "ok"


R.fetch_posting_outcome = fake_outcome
rows = [
    base(),                                                                    # recoverable
    base(id="gh:applied", status="applied"),                                   # the owner applied: untouched
    base(id="gh:dismissed", status="dismissed"),
    base(id="gh:has", description="An existing valid description. " * 20),   # never overwritten
    base(id="gh:closed", apply_url=WD + "closed", url=WD + "closed"),
    base(id="gh:twin", target_key="workday:acme:R9", apply_url="https://elsewhere.example/x"),
    base(id="ats:twin-source", target_key="workday:acme:R9", tier="APPLY", description=POSTING),
    base(id="gh:lookalike", target_key="workday:acme:R10", apply_url=WD + "closed", url=WD + "closed"),
    base(id="ats:lookalike-source", target_key="workday:acme:R11", tier="APPLY", description=POSTING),
    base(id="gh:old", found_at="2026-12-10T10:00:00+00:00"),                    # before recovery started
]
client = FakeClient(rows)
summary = R.run("ongoing", client=client, now=NOW)
by = {r["id"]: r for r in client.rows}
check("a missing description is recovered and queued for reclassification",
      by["gh:a"]["description"] == POSTING and by["gh:a"]["tier"] == "PENDING"
      and by["gh:a"]["description_status"] == "recovered")
check("applied and dismissed rows are not touched",
      by["gh:applied"]["description"] is None and by["gh:applied"]["description_status"] is None
      and by["gh:dismissed"]["description_status"] is None)
check("an existing description is untouched", by["gh:has"]["description"].startswith("An existing valid"))
check("a closed posting is recorded as closed", by["gh:closed"]["description_status"] == "closed:http_404")
check("the identical requisition (same target_key) lends its description, with no fetch",
      by["gh:twin"]["description"] == POSTING and "https://elsewhere.example/x" not in fetched)
check("a look-alike (same company and title, other requisition) lends nothing",
      by["gh:lookalike"]["description"] is None and by["gh:lookalike"]["description_status"] == "closed:http_404")
check("a row found before recovery started is stored and held, its tier untouched",
      by["gh:old"]["description"] == POSTING and by["gh:old"]["description_status"] == "recovered_hold"
      and by["gh:old"]["tier"] == "APPLY_CAVEAT")
check("every write is conditional on the row still having no description, tier and status unchanged",
      all(("is_", ("description", "null")) in f and any(n == "eq" and a[0] == "status" for n, a in f)
          for f, _ in client.writes))

fetched.clear()
writes_before = len(client.writes)
R.run("ongoing", client=client, now=NOW + timedelta(minutes=10))
check("a second run reads nothing already settled (idempotent)", fetched == [] and len(client.writes) == writes_before,
      f"{fetched} {len(client.writes) - writes_before}")

hist = FakeClient([base(id="gh:old", found_at="2026-12-10T10:00:00+00:00"),
                   base(id="gh:rej", tier="INELIGIBLE", found_at="2026-12-10T10:00:00+00:00",
                        reason="Requires a Master's degree; candidate is BS"),
                   base(id="gh:rej-loc", tier="INELIGIBLE", found_at="2026-12-10T10:00:00+00:00",
                        reason="Non-US location (London, UK)")])
R.run("historical", client=hist, now=NOW)
hb = {r["id"]: r for r in hist.rows}
check("historical: stored and held, tier unchanged", hb["gh:old"]["description_status"] == "recovered_hold"
      and hb["gh:old"]["tier"] == "APPLY_CAVEAT")
check("historical: a degree-level title-only rejection is re-read", hb["gh:rej"]["description_status"] == "recovered_hold")
check("historical: a location rejection is not re-read", hb["gh:rej-loc"]["description_status"] is None)
before = len(hist.writes)
R.run("historical", client=hist, dry_run=True, now=NOW)
check("a dry run writes nothing", len(hist.writes) == before)

print("\n-- Workday is read gently: a cap per run, and a stop at the first 429 --")
fetched.clear()
wd_rows = [base(id=f"gh:wd{i}", apply_url=f"{WD}{i}", url=f"{WD}{i}") for i in range(R.WORKDAY_PER_RUN + 3)]
capped = FakeClient([dict(r) for r in wd_rows])
R.run("ongoing", client=capped, now=NOW)
check(f"at most {R.WORKDAY_PER_RUN} Workday reads in a run", len(fetched) == R.WORKDAY_PER_RUN, str(len(fetched)))
check("the rest are left due, with nothing written",
      sum(1 for r in capped.rows if r["description_status"] is None) == 3)
fetched.clear()


def throttled(link, title=""):
    fetched.append(link)
    return None, None, "temporary:http_429"


R.fetch_posting_outcome = throttled
tripped = FakeClient([dict(r) for r in wd_rows])
R.run("ongoing", client=tripped, now=NOW)
check("the first 429 stops Workday reads for the run", len(fetched) == 1, str(len(fetched)))
check("only that row is recorded (temporary, retried later)",
      [r["description_status"] for r in tripped.rows].count("temporary:http_429") == 1)
R.fetch_posting_outcome = fake_outcome

print("\n-- the runner parks a Workday posting it cannot read --")
saved = {k: getattr(main, k) for k in ("get_job_row", "fetch_external_posting", "classify", "insert_job", "push_job",
                                       "_is_blocked_company")}
stored, classified, pushed = [], [], []
main.get_job_row = lambda job_id: None
main._is_blocked_company = lambda c: False
main.insert_job = lambda job: stored.append(dict(job)) or True
main.classify = lambda job: classified.append(job["id"]) or {"tier": "APPLY_CAVEAT", "reason": "t",
                                                              "suggested_resume": "General"}
main.push_job = lambda job: pushed.append(job["id"])
main._claim_or_log = lambda job_id: True


def refused(link):
    E._seen.statuses = [429]
    return None, None


main.fetch_external_posting = refused
job = {"id": "gh:wd1", "title": "Software Engineering Intern", "company": "Acme", "location": "Austin, TX",
       "apply_url": WD, "url": WD}
os.environ["GITHUB_ACTIONS"] = "true"
main.process_job(dict(job))
check("on GitHub's runner: parked PENDING 'awaiting', not classified, not pushed",
      stored and stored[-1]["tier"] == "PENDING" and stored[-1]["description_status"] == "awaiting"
      and classified == [] and pushed == [])
stored.clear()
os.environ["GITHUB_ACTIONS"] = ""
main.process_job(dict(job, id="gh:wd2"))
check("anywhere else: judged on its title as before, failure recorded",
      classified == ["gh:wd2"] and stored[-1]["description_status"] == "temporary:http_429")
main.get_job_row = lambda job_id: {"tier": "PENDING", "description_status": "awaiting"}
classified.clear()
os.environ["GITHUB_ACTIONS"] = "true"
main.process_job(dict(job, id="gh:wd1"))
check("a parked row found again is left to recovery", classified == [])
os.environ["GITHUB_ACTIONS"] = ""
for k, v in saved.items():
    setattr(main, k, v)

print("\n-- retry_pending: a parked row waits for its description, up to a limit --")
captured = {}


class PendingQuery(FakeQuery):
    def execute(self):
        captured["filters"] = self.filters
        return types.SimpleNamespace(data=[])


_db.get_client = lambda: types.SimpleNamespace(table=lambda name: PendingQuery(None, name))
_db.fetch_pending_jobs(5)
ors = [a[0] for n, a in captured.get("filters", []) if n == "or_"]
check("fetch_pending_jobs leaves young 'awaiting' rows out",
      ors and "description_status.neq.awaiting" in ors[0] and "found_at.lt." in ors[0], str(ors))

print("\n-- retry_pending: a recovered row is re-judged; no duplicate push; failures stay retryable --")
saved = {k: getattr(main, k) for k in ("fetch_pending_jobs", "classify", "update_job_classification", "push_job",
                                       "_claim_or_log", "count_pending_jobs", "get_state")}
updates, pushed = [], []
recovered_row = base(id="gh:r", tier="PENDING", reason=R.RECOVERED_REASON, description=POSTING,
                     description_status="recovered", status="new")
main.fetch_pending_jobs = lambda n: [dict(recovered_row)]
main.update_job_classification = lambda *a, **k: updates.append(a) or True
main.push_job = lambda job: pushed.append(job["id"])
main.count_pending_jobs = lambda: 0
main.get_state = lambda k: None
seen_desc = []
main.classify = lambda job: (seen_desc.append(job.get("description")),
                             {"tier": "APPLY", "reason": "ok", "suggested_resume": "General"})[1]
main._claim_or_log = lambda job_id: False       # the ledger: it was pushed when first found
main.retry_pending()
check("the classifier sees the recovered description", seen_desc == [POSTING])
check("the row is re-judged with the normal rules", updates and updates[0][1] == "APPLY")
check("no second push for a row already notified", pushed == [])
updates.clear()
main.classify = lambda job: {"failed": True, "failed_kind": "transient", "tier": "APPLY_CAVEAT",
                             "reason": "Awaiting classification — classifier API unavailable"}
main.retry_pending()
check("a classifier failure leaves it PENDING (no placeholder verdict written)", updates == [])
main.classify = lambda job: {"tier": "APPLY", "reason": "ok", "suggested_resume": "General"}
main.fetch_pending_jobs = lambda n: [dict(recovered_row, status="applied")]
main._claim_or_log = lambda job_id: True
main.retry_pending()
check("an applied row is re-judged but never pushed", pushed == [])
for k, v in saved.items():
    setattr(main, k, v)

print("\n-- gold stars still come only from the existing rule --")
apply_row = {"company": "Microsoft", "title": "Software Engineering Intern", "tier": "APPLY", "is_easy_apply": False}
check("an APPLY row at a starred company is starred", gold_star.is_starred(apply_row))
check("the same row at APPLY_CAVEAT is not", not gold_star.is_starred(dict(apply_row, tier="APPLY_CAVEAT")))
check("recovery never writes tier APPLY itself (only PENDING)",
      all(u.get("tier") in (None, "PENDING") for u in [R.plan_write(base(), POSTING, "ok", m, NOW)
                                                        for m in ("ongoing", "historical")]))

print("\n-- historical reclassification: new stars inside the agent's window are held --")
import reclassify_recovered as RR
window = NOW - timedelta(days=3)
star_row = {"id": "gh:s", "company": "Microsoft", "title": "Software Engineering Intern", "tier": "APPLY_CAVEAT",
            "status": "new", "is_easy_apply": False, "salary": None, "suggested_resume": "General",
            "found_at": (NOW - timedelta(days=1)).isoformat()}
to_apply = {"tier": "APPLY", "reason": "ok", "suggested_resume": "General"}
check("a new gold star found yesterday is held for the owner", RR.decide(star_row, to_apply, window, False) == "hold")
check("...and written once the owner releases it", RR.decide(star_row, to_apply, window, True) == "write")
check("a new gold star found before the window is written (the agent cannot pick it up)",
      RR.decide(dict(star_row, found_at=(NOW - timedelta(days=10)).isoformat()), to_apply, window, False) == "write")
trading_row = dict(star_row, company="Akuna Capital", title="Software Engineer Intern - C++, Summer 2027",
                   tier="INELIGIBLE", reason="Graduation window misread")
check("a trading-firm caveat that the new reason stars is held (the new reason decides)",
      RR.decide(trading_row, {"tier": "APPLY_CAVEAT", "reason": "Strong C++ systems work, but no game projects",
                              "suggested_resume": "General"}, window, False) == "hold")
check("a saved row is written (the agent takes only 'new' rows)",
      RR.decide(dict(star_row, status="saved"), to_apply, window, False) == "write")
check("an APPLY that is not a star is written", RR.decide(dict(star_row, company="Obscure Widgets"),
                                                         to_apply, window, False) == "write")
RR.classify = lambda job: {"failed": True, "failed_kind": "transient", "tier": "APPLY_CAVEAT", "reason": "x"}
check("a classifier failure gives no verdict (nothing is written)", RR.judge(star_row) is None)

print(f"\n{_pass} passed, {_fail} failed")
sys.exit(1 if _fail else 0)
