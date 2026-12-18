"""Fetch real job descriptions from external ATS platforms.

github_sources.py only scrapes company/title/location/apply_url from the
tracker README tables — no description — so GitHub-sourced jobs were being
classified almost blind (title/company/location only). This fills that gap
by hitting each ATS's public JSON API directly, keyed off the apply_url's
domain. Covers the four platforms that make up the bulk of tracked listings
(Greenhouse, Lever, Ashby, Workday); anything else falls back to a best-effort
generic HTML text scrape, which may or may not work depending on the site.
Eightfold sites are recognised inside that scrape and read from their own API.

Every fetcher is best-effort: on any failure, returns None rather than
raising, so a broken/unrecognized posting just falls back to the previous
title-only classification instead of blocking the run.
"""

import html
import json
import logging
import re
import threading
from collections import Counter
from typing import Optional
from urllib.parse import parse_qs, urlparse

import requests
from bs4 import BeautifulSoup

log = logging.getLogger(__name__)

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/120.0.0.0 Safari/537.36"
    ),
}
# Was 4000 — a live DB check found 54.5% of stored descriptions were hitting
# that cap exactly (median length == cap), silently truncating out whatever
# came after it. Requirements/eligibility sections typically sit near the
# END of a posting (after the company blurb, responsibilities, etc.), so
# this was a systemic way for a hard disqualifier to never reach the
# classifier at all — not just the school-specific-co-op case that
# surfaced it. The model is cheap enough that a 3x cap costs nothing meaningful.
MAX_LEN = 12000


# What the last fetch on this thread saw, for fetch_posting_outcome: every HTTP
# status in order, any exception, and whether a reader found the posting marked
# closed. Readers keep returning text or None; this is the side channel that
# says why a None happened, which nothing recorded before 2026-12-18.
_seen = threading.local()


def _reset_seen() -> None:
    _seen.statuses, _seen.error, _seen.closed = [], None, False


def _get(url, **kwargs):
    kwargs.setdefault("headers", HEADERS)
    kwargs.setdefault("timeout", 15)
    if not hasattr(_seen, "statuses"):
        _reset_seen()
    try:
        resp = requests.get(url, **kwargs)
    except Exception as exc:
        _seen.error = type(exc).__name__
        raise
    _seen.statuses.append(resp.status_code)
    return resp


def _mark_closed() -> None:
    if not hasattr(_seen, "statuses"):
        _reset_seen()
    _seen.closed = True


def fetch_external_description(apply_url: str) -> Optional[str]:
    return fetch_external_posting(apply_url)[0]


def fetch_external_posting(apply_url: str) -> tuple[Optional[str], Optional[str]]:
    """(description, employer_location). The location is set only where the employer's own API
    states a clean U.S. location, which then outranks the tracker's: speedyapply lists Microsoft's
    Redmond roles as "Washington, DC" and a "Virginia, MN". Every other path returns (description, None)."""
    if not apply_url:
        return None, None
    domain = urlparse(apply_url).netloc.lower()

    try:
        if "greenhouse.io" in domain:
            return _fetch_greenhouse(apply_url), None
        if "lever.co" in domain:
            return _fetch_lever(apply_url), None
        if "ashbyhq.com" in domain:
            return _fetch_ashby(apply_url), None
        if "myworkdayjobs.com" in domain or "myworkdaysite.com" in domain:
            return _fetch_workday(apply_url), None
        if domain == "apply.workable.com":
            return _fetch_workable(apply_url), None
        if domain.endswith(".bamboohr.com"):
            return _fetch_bamboohr(apply_url), None
        if "oraclecloud.com" in domain and "/hcmUI/CandidateExperience/" in apply_url:
            return _fetch_oracle_hcm(apply_url), None
        if domain.endswith("ultipro.com") and "opportunityid=" in apply_url.lower():
            return _fetch_ultipro(apply_url), None
        if domain == "jobs.apple.com":
            return _fetch_apple(apply_url), None
        if "icims.com" in domain:
            return _fetch_icims(apply_url), None
        if "smartrecruiters.com" in domain:
            return _fetch_smartrecruiters(apply_url), None
        return _fetch_generic(apply_url)
    except Exception as exc:
        log.info("External description fetch failed for %s: %s", apply_url, type(exc).__name__)
        return None, None


def _html_to_text(raw_html: str) -> str:
    return BeautifulSoup(raw_html, "lxml").get_text(separator=" ", strip=True)[:MAX_LEN]


def _fetch_greenhouse(apply_url: str) -> Optional[str]:
    # https://job-boards.greenhouse.io/{board}/jobs/{job_id}
    m = re.search(r"greenhouse\.io/([^/]+)/jobs/(\d+)", apply_url)
    if not m:
        return None
    board, job_id = m.group(1), m.group(2)
    resp = _get(
        f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs/{job_id}",
        headers=HEADERS, timeout=15,
    )
    if not resp.ok:
        return None
    content = resp.json().get("content", "")
    if not content:
        return None
    # Greenhouse's API delivers this field HTML-entity-escaped (literal
    # "&lt;p&gt;" instead of "<p>") — unescape before stripping tags.
    return _html_to_text(html.unescape(content)) or None


def _fetch_lever(apply_url: str) -> Optional[str]:
    # https://jobs.lever.co/{company}/{posting_id}[/apply]
    m = re.search(r"lever\.co/([^/]+)/([0-9a-fA-F-]{36})", apply_url)
    if not m:
        return None
    company, posting_id = m.group(1), m.group(2)
    resp = _get(
        f"https://api.lever.co/v0/postings/{company}/{posting_id}",
        headers=HEADERS, timeout=15,
    )
    if not resp.ok:
        return None
    data = resp.json()
    text = data.get("descriptionPlain", "")
    if not text:
        return None
    return text[:MAX_LEN]


def _fetch_ashby(apply_url: str) -> Optional[str]:
    # https://jobs.ashbyhq.com/{org}/{posting_id}[/application]
    m = re.search(r"ashbyhq\.com/([^/]+)/([0-9a-fA-F-]{36})", apply_url)
    if not m:
        return None
    org, posting_id = m.group(1), m.group(2)
    resp = _get(
        f"https://api.ashbyhq.com/posting-api/job-board/{org}",
        headers=HEADERS, timeout=15,
    )
    if not resp.ok:
        return None
    jobs = resp.json().get("jobs", [])
    job = next((j for j in jobs if j.get("id") == posting_id), None)
    if not job:
        return None
    text = job.get("descriptionPlain", "")
    return text[:MAX_LEN] if text else None


# What a Workday board list says for a posting open at more than one site: "2 Locations".
# It names no place, so the classifier's non-US rule had nothing to read: on 2026-12-11 an
# Nvidia internship open only in Ho Chi Minh City and Hanoi was classified APPLY.
_OPAQUE_LOCATION = re.compile(r"^\s*\d+\s+locations?\s*$", re.I)


def opaque_location(location) -> bool:
    """True for a location that is only a count of places ("2 Locations")."""
    return bool(_OPAQUE_LOCATION.match(location or ""))


def _fetch_workday(apply_url: str) -> Optional[str]:
    return fetch_workday_posting(apply_url)[0]


def fetch_board_posting(apply_url: str) -> tuple[Optional[str], Optional[str]]:
    """(description, the posting's own list of places) for a board row whose list gave no
    description. The places come back only from Workday, whose list hides them behind a
    count; the caller uses them only when its own location is such a count."""
    if "myworkdayjobs.com" in urlparse(apply_url or "").netloc.lower():
        try:
            return fetch_workday_posting(apply_url)
        except Exception as exc:
            log.info("Workday posting fetch failed for %s: %s", apply_url, type(exc).__name__)
            return None, None
    return fetch_external_posting(apply_url)[0], None


def fetch_workday_posting(apply_url: str) -> tuple[Optional[str], Optional[str]]:
    """(description, every place the posting lists, joined with "; ")."""
    # https://{tenant}.{wdN}.myworkdayjobs.com/[{locale}/]{site}/job/{...}
    # https://{wdN}.myworkdaysite.com/[{locale}/]recruiting/{tenant}/{site}/job/{...}
    parsed = urlparse(apply_url)
    tenant = parsed.netloc.split(".")[0]
    path = parsed.path.strip("/")
    if "/job/" not in path:
        return None, None
    pre_job, job_path = path.split("/job/", 1)
    if parsed.netloc.lower().endswith("myworkdaysite.com"):
        parts = pre_job.split("/")
        if "recruiting" not in parts or len(parts) < parts.index("recruiting") + 3:
            return None, None
        i = parts.index("recruiting")
        tenant, pre_job = parts[i + 1], "/".join(parts[i + 2:])
    candidates = [pre_job]
    segments = pre_job.split("/")
    if len(segments) > 1 and re.match(r"^[a-zA-Z]{2}(-[a-zA-Z]{2})?$", segments[0]):
        candidates.append("/".join(segments[1:]))  # drop a leading locale segment

    for site in candidates:
        cxs_url = f"https://{parsed.netloc}/wday/cxs/{tenant}/{site}/job/{job_path}"
        resp = _get(cxs_url, headers=HEADERS, timeout=15)
        if not resp.ok:
            continue
        info = resp.json().get("jobPostingInfo", {})
        desc_html = info.get("jobDescription", "")
        if desc_html:
            places = [info.get("location"), *(info.get("additionalLocations") or [])]
            places = list(dict.fromkeys(p.strip() for p in places if isinstance(p, str) and p.strip()))
            return _html_to_text(desc_html) or None, "; ".join(places) or None
    return None, None


_SR_API_PATH = re.compile(r"/v1/companies/([^/]+)/postings/(\d+)")
_SR_PAGE_PATH = re.compile(r"^/([^/]+)/(\d{6,})(?:[-/]|$)")
# The ad's own order puts the company blurb first; the sections that decide a
# fit come first here so MAX_LEN can only ever cut the blurb.
_SR_SECTIONS = ("jobDescription", "qualifications", "additionalInformation", "companyDescription")


def _fetch_smartrecruiters(apply_url: str) -> Optional[str]:
    # Either link form names the posting:
    #   https://api.smartrecruiters.com/v1/companies/{company}/postings/{id}   (the board list's own "ref")
    #   https://jobs.smartrecruiters.com/{Company}/{id}[-slug]                  (the public page)
    # The posting API returns the ad as four sections of HTML. Until 2026-12-11
    # nothing read it, so every SmartRecruiters posting (LinkedIn, ServiceNow,
    # Western Digital, Bosch...) was classified on its title and capped at
    # APPLY_CAVEAT: LinkedIn's Detection & Response internship never got a star.
    parsed = urlparse(apply_url)
    m = _SR_API_PATH.search(parsed.path) if parsed.netloc.lower().startswith("api.") \
        else _SR_PAGE_PATH.match(parsed.path)
    if not m:
        return None
    resp = _get(f"https://api.smartrecruiters.com/v1/companies/{m.group(1)}/postings/{m.group(2)}",
                        headers=HEADERS, timeout=15)
    if not resp.ok:
        return None
    sections = (resp.json().get("jobAd") or {}).get("sections") or {}
    parts = []
    for key in _SR_SECTIONS:
        sec = sections.get(key) or {}
        text = _html_to_text(sec.get("text") or "")
        if text:
            parts.append(f"{sec.get('title') or key}: {text}")
    return "\n\n".join(parts)[:MAX_LEN] or None


def _fetch_icims(apply_url: str) -> Optional[str]:
    # The main career-site page is a heavy JS shell with no description in
    # the static HTML, but iCIMS also serves a lightweight server-rendered
    # iframe view (used to embed postings elsewhere) via ?in_iframe=1.
    sep = "&" if "?" in apply_url else "?"
    resp = _get(f"{apply_url}{sep}in_iframe=1", headers=HEADERS, timeout=15)
    if not resp.ok:
        return None
    soup = BeautifulSoup(resp.text, "lxml")
    content = soup.select_one("div.iCIMS_JobContent")
    if not content:
        return None
    text = content.get_text(separator=" ", strip=True)
    return text[:MAX_LEN] if len(text) > 200 else None


def _fetch_workable(apply_url: str) -> Optional[str]:
    # https://apply.workable.com/{account}/j/{shortcode}[/apply]. The page is a
    # script shell; the posting API it calls answers with the ad's three parts.
    m = re.search(r"apply\.workable\.com/([^/]+)/j/([0-9A-Za-z]+)", apply_url)
    if not m:
        return None
    resp = _get(f"https://apply.workable.com/api/v2/accounts/{m.group(1)}/jobs/{m.group(2)}")
    if not resp.ok:
        return None
    data = resp.json() or {}
    if str(data.get("state") or "").lower() not in ("", "published"):
        _mark_closed()
        return None
    parts = [_html_to_text(data.get(k) or "") for k in ("description", "requirements", "benefits")]
    return "\n\n".join(p for p in parts if p)[:MAX_LEN] or None


def _fetch_bamboohr(apply_url: str) -> Optional[str]:
    # https://{company}.bamboohr.com/careers/{id}. The page is a script shell;
    # /careers/{id}/detail is the JSON it loads.
    parsed = urlparse(apply_url)
    m = re.search(r"/careers/(\d+)", parsed.path)
    if not m:
        return None
    resp = _get(f"https://{parsed.netloc}/careers/{m.group(1)}/detail", headers={**HEADERS, "Accept": "application/json"})
    if not resp.ok:
        return None
    opening = ((resp.json() or {}).get("result") or {}).get("jobOpening") or {}
    if str(opening.get("jobOpeningStatus") or "Open").lower() != "open":
        _mark_closed()
        return None
    return _html_to_text(opening.get("description") or "") or None


def _fetch_oracle_hcm(apply_url: str) -> Optional[str]:
    # https://{host}/hcmUI/CandidateExperience/{lang}/sites/{site}/job/{id}. The
    # candidate site renders in the browser from Oracle's public recruiting REST
    # resource, which this asks directly.
    parsed = urlparse(apply_url)
    m = re.search(r"/sites/([^/]+)/job/(\d+)", parsed.path)
    if not m:
        return None
    site, job_id = m.group(1), m.group(2)
    resp = _get(f"https://{parsed.netloc}/hcmRestApi/resources/latest/recruitingCEJobRequisitionDetails",
                params={"expand": "all", "onlyData": "true",
                        "finder": f'ById;Id="{job_id}",siteNumber={site}'})
    if not resp.ok:
        return None
    items = (resp.json() or {}).get("items") or []
    if not items:
        _mark_closed()   # the resource answers, but the requisition is no longer posted
        return None
    item = items[0]
    # The role first, the employer's boilerplate last, so MAX_LEN can only cut boilerplate.
    keys = ("ExternalDescriptionStr", "ExternalResponsibilitiesStr", "ExternalQualificationsStr",
            "OrganizationDescriptionStr", "CorporateDescriptionStr")
    parts = [_html_to_text(item.get(k) or "") for k in keys]
    return "\n\n".join(p for p in parts if p)[:MAX_LEN] or None


_ULTIPRO_DETAIL = re.compile(r"CandidateOpportunityDetail\((\{.*?\})\);", re.S)


def _fetch_ultipro(apply_url: str) -> Optional[str]:
    # recruiting*.ultipro.com/{tenant}/JobBoard/{board}/OpportunityDetail?opportunityId={id}.
    # The page renders in the browser, but the posting it renders is in the page
    # as JSON: new US.Opportunity.CandidateOpportunityDetail({...}).
    resp = _get(apply_url)
    if not resp.ok:
        return None
    m = _ULTIPRO_DETAIL.search(resp.text)
    if not m:
        return None
    data = json.loads(m.group(1))
    if data.get("OpportunityIsClosed"):
        _mark_closed()
        return None
    return _html_to_text(data.get("Description") or "") or None


def _fetch_apple(apply_url: str) -> Optional[str]:
    # jobs.apple.com/{locale}/details/{id}: the same reader the Apple watcher uses.
    import career_sitemaps as cs   # imports the database client; loaded only when an Apple link needs it
    status, page = cs._apple_get(apply_url)
    if status is not None:
        _seen.statuses = getattr(_seen, "statuses", []) + [status]
    return cs.parse_apple_detail(page) if status == 200 and page else None


# Containers career sites actually wrap a posting in, most specific first. The
# generic path used to skip this and take the whole body, which is how cookie
# banners and department menus ended up as "descriptions": decompose() only
# removes <nav>/<header>/<footer>, and these sites use plain <div>s. Measured on
# 124 live rows, 6 were affected and the real job text did not start until char
# 1,725-5,096 — on a 12,000-char budget whose tail is where eligibility rules
# live, that is up to half the window spent on boilerplate.
_JOB_CONTENT_SELECTORS = (
    '[data-automation-id*="jobPostingDescription"]',
    '[class*="job-description"]',
    '[class*="jobDescription"]',
    '[id*="job-description"]',
    '[id*="jobDescription"]',
    '[class*="job-details"]',
    '[class*="jobDetail"]',
    '[class*="posting-description"]',
    "article",
    '[role="main"]',
    "main",
)


# Site furniture, matched on a node's id/class. Subtractive cleanup, because
# the selector list above cannot reach every site: SAP SuccessFactors boards
# (Grainger, WEC Energy) render the posting body in bare <div>s with no id or
# class at all, so there is no container to select.
_CHROME_IDENT = re.compile(
    r"cookie|consent|gdpr|privacy|nav|menu|dropdown|breadcrumb|footer"
    r"|search-?(?:bar|box|form|widget)|job-?alert|alert-?(?:box|signup)"
    r"|social|share|skip-?link|banner|masthead|sidebar|toolbar",
    re.I,
)


def _strip_chrome(soup: BeautifulSoup) -> None:
    """Drop nodes whose id/class marks them as site furniture, in place."""
    # Collect before decomposing: mutating during find_all's iteration leaves
    # later tags detached, and tag.get() on a decomposed node raises.
    doomed = []
    for tag in soup.find_all(["div", "section", "aside", "ul", "form", "span"]):
        ident = f"{tag.get('id') or ''} {' '.join(tag.get('class') or [])}"
        if ident.strip() and _CHROME_IDENT.search(ident):
            doomed.append(tag)
    for tag in doomed:
        if not tag.decomposed:
            tag.decompose()


def _extract_job_content(soup: BeautifulSoup) -> Optional[str]:
    """Return just the posting's own content, or None if no container matched.

    Deliberately extraction, not rejection. A reject-the-page heuristic was
    tried against the 6 real chrome dumps and caught only 2 of them while
    wrongly rejecting 5 good descriptions — these pages DO contain genuine job
    vocabulary, just several kilobytes down. Finding the container works;
    scoring the text does not.
    """
    for selector in _JOB_CONTENT_SELECTORS:
        for node in soup.select(selector):
            text = node.get_text(separator=" ", strip=True)
            if len(text) > 200:
                return text[:MAX_LEN]
    return None


# Eightfold career sites (Microsoft, Qualcomm, Boston Scientific, Eaton, John Deere, Netflix) render the
# posting in the browser. The static page holds only the site's theme settings, and _fetch_generic stored
# that JSON as the description: all 46 open rows from these sites on 2026-10-17. Each site serves the
# posting from its own JSON API, and each page names the API's `domain` parameter in its own HTML.
# Live pages carry it HTML-escaped in a hidden element: {&#34;themeOptions&#34;: ...
_EIGHTFOLD_PAGE = re.compile(r'themeOptions(?:"|&#34;|&quot;)\s*:')
_EIGHTFOLD_PID = re.compile(r"/careers/job/(\d{6,})|[?&]pid=(\d{6,})")
_EIGHTFOLD_DOMAIN = re.compile(r"domain=([a-z0-9.-]+\.[a-z]{2,})", re.I)


def _eightfold_us_location(standardized) -> Optional[str]:
    """"Redmond, WA, US" entries -> "Redmond, WA; Mountain View, CA". None unless every entry is in the
    U.S.: "Markham, ON, CA" would read as California, so a non-U.S. list keeps the tracker's text."""
    places = []
    for entry in standardized or []:
        parts = [p.strip() for p in str(entry).split(",")]
        if len(parts) != 3 or parts[2] != "US" or not parts[0] or not parts[1]:
            return None
        places.append(f"{parts[0]}, {parts[1]}")
    return "; ".join(dict.fromkeys(places)) or None


_US_STATES = {
    "Alabama": "AL", "Alaska": "AK", "Arizona": "AZ", "Arkansas": "AR", "California": "CA", "Colorado": "CO",
    "Connecticut": "CT", "Delaware": "DE", "District of Columbia": "DC", "Florida": "FL", "Georgia": "GA",
    "Hawaii": "HI", "Idaho": "ID", "Illinois": "IL", "Indiana": "IN", "Iowa": "IA", "Kansas": "KS",
    "Kentucky": "KY", "Louisiana": "LA", "Maine": "ME", "Maryland": "MD", "Massachusetts": "MA",
    "Michigan": "MI", "Minnesota": "MN", "Mississippi": "MS", "Missouri": "MO", "Montana": "MT",
    "Nebraska": "NE", "Nevada": "NV", "New Hampshire": "NH", "New Jersey": "NJ", "New Mexico": "NM",
    "New York": "NY", "North Carolina": "NC", "North Dakota": "ND", "Ohio": "OH", "Oklahoma": "OK",
    "Oregon": "OR", "Pennsylvania": "PA", "Rhode Island": "RI", "South Carolina": "SC", "South Dakota": "SD",
    "Tennessee": "TN", "Texas": "TX", "Utah": "UT", "Vermont": "VT", "Virginia": "VA", "Washington": "WA",
    "West Virginia": "WV", "Wisconsin": "WI", "Wyoming": "WY", "Puerto Rico": "PR",
}
_US_COUNTRY = {"United States", "United States of America", "USA", "US"}


def _eightfold_v2_us_location(locations) -> Optional[str]:
    """The older endpoint's raw entries, when they are country-state-city in either order: Microsoft's
    "United States, Washington, Redmond" (alongside "Redmond, WA, USA"), Netflix's
    "Los Gatos,California,United States of America".
    The state is always the middle part, so a city named like a state (Virginia, MN) stays a city.
    None unless every entry parses as U.S.; Boston Scientific's "Arden Hills US-MN, ..." does not."""
    places = []
    for entry in locations or []:
        parts = [p.strip() for p in str(entry).split(",")]
        if len(parts) == 3 and parts[1] in _US_STATES.values():      # Microsoft also sends "Redmond, WA, USA"
            parts[1] = next(name for name, code in _US_STATES.items() if code == parts[1])
        if len(parts) != 3 or parts[1] not in _US_STATES:
            return None
        if parts[0] in _US_COUNTRY and parts[2] and parts[2] not in _US_COUNTRY:
            city = parts[2]
        elif parts[2] in _US_COUNTRY and parts[0] and parts[0] not in _US_COUNTRY:
            city = parts[0]
        else:
            return None
        places.append(f"{city}, {_US_STATES[parts[1]]}")
    return "; ".join(dict.fromkeys(places)) or None


def _fetch_eightfold(apply_url: str, page_html: str) -> tuple[Optional[str], Optional[str]]:
    m = _EIGHTFOLD_PID.search(apply_url)
    if not m:
        return None, None
    pid = m.group(1) or m.group(2)
    host = urlparse(apply_url).netloc
    named = Counter(d.lower() for d in _EIGHTFOLD_DOMAIN.findall(page_html))
    params = {"position_id": pid, "hl": "en"}
    if named:
        params["domain"] = named.most_common(1)[0][0]
    resp = _get(f"https://{host}/api/pcsx/position_details", params=params, headers=HEADERS, timeout=15)
    if resp.ok:
        data = (resp.json() or {}).get("data") or {}
        desc = _html_to_text(data.get("jobDescription") or "")
        if len(desc) > 200:
            return desc, _eightfold_us_location(data.get("standardizedLocations"))
    # The older endpoint answers where position_details 404s (Boston Scientific, Eaton, John Deere, and
    # some Microsoft postings). Its location strings are raw, so only the shapes above are trusted.
    resp = _get(f"https://{host}/api/apply/v2/jobs/{pid}",
                        params={"domain": params["domain"]} if "domain" in params else None,
                        headers=HEADERS, timeout=15)
    if resp.ok:
        data = resp.json() or {}
        desc = _html_to_text(data.get("job_description") or "")
        if len(desc) > 200:
            return desc, _eightfold_v2_us_location(data.get("locations"))
    return None, None


def _fetch_generic(apply_url: str) -> tuple[Optional[str], Optional[str]]:
    """Best-effort fallback for ATS platforms without a known public API."""
    resp = _get(apply_url, headers=HEADERS, timeout=15)
    if not resp.ok:
        return None, None
    if _EIGHTFOLD_PAGE.search(resp.text):
        desc, location = _fetch_eightfold(apply_url, resp.text)
        if not desc:
            # Never the theme JSON: no description is classified as title-only and flagged as such.
            log.info("Eightfold page, but its API returned no description: %s", apply_url)
        return desc, location
    soup = BeautifulSoup(resp.text, "lxml")
    for tag in soup(["script", "style", "nav", "header", "footer"]):
        tag.decompose()
    _strip_chrome(soup)

    scoped = _extract_job_content(soup)
    if scoped:
        return scoped, None

    # No recognizable container — fall back to the whole page, which is what
    # this function always did. Sites that work today keep working; the log
    # line is so the gap is visible in Actions output instead of silent.
    #
    # HONEST LIMIT: _strip_chrome measurably shrinks these pages (Grainger
    # 10,467 -> ~6,500, WEC 8,602 -> ~7,000, both verified live) but does NOT
    # fully clean the head on SuccessFactors — a job-alert widget without a
    # matching id/class still leads. That is a budget improvement, not a
    # guarantee the first line is job text. It is worth having because the
    # 12,000-char cap truncates from the END, where eligibility rules live.
    log.info("No job-content container matched, using whole-page text: %s", apply_url)
    text = soup.get_text(separator=" ", strip=True)
    # A too-short result usually means the real content is client-rendered
    # (SPA) and we only got an empty shell — not worth passing to the
    # classifier as if it were a real description.
    return (text[:MAX_LEN] if len(text) > 200 else None), None


# Sites whose postings exist only as a browser-built page with no public data
# for it: Avature, Dayforce, ADP Workforce Now, UKG Ready (saashr), Meta. A
# read returns a shell, so it is not attempted. Recorded as unsupported.
_UNSUPPORTED_HOSTS = ("avature.net", "dayforcehcm.com", "workforcenow.adp.com", "saashr.com",
                      "metacareers.com", "linkedin.com")


def _host(url: str) -> str:
    return urlparse(url or "").netloc.lower()


def fetch_posting_outcome(apply_url: str, title: str = "") -> tuple:
    """(description or None, places or None, status) for one posting link.

    status is "ok" or the reason there is no description, named as in
    jobs.description_status: temporary:<why>, closed:<why>, blocked:<why>,
    unsupported:<host>, parse_failed:<host>, invalid:<why>. Text is returned only
    when description_quality.assess accepts it for this title.
    """
    import description_quality
    host = _host(apply_url)
    if not host:
        return None, None, "unsupported:no_link"
    if any(host == h or host.endswith("." + h) for h in _UNSUPPORTED_HOSTS):
        return None, None, f"unsupported:{host}"
    _reset_seen()
    places = None
    try:
        if "myworkdayjobs.com" in host or "myworkdaysite.com" in host:
            text, places = fetch_workday_posting(apply_url)
        else:
            text, places = fetch_external_posting(apply_url)
    except Exception as exc:
        _seen.error = _seen.error or type(exc).__name__
        text = None
    statuses, error, closed = list(getattr(_seen, "statuses", [])), _seen.error, _seen.closed
    if text:
        ok, why = description_quality.assess(text, title)
        if ok:
            return text, places, "ok"
        return None, None, why if ":" in why else f"{why}:{host}"
    if closed:
        return None, None, "closed:marked_closed"
    if error:
        return None, None, f"temporary:{error}"
    last = statuses[-1] if statuses else None
    if last in (404, 410):
        return None, None, f"closed:http_{last}"
    if last == 403 and ("myworkdayjobs.com" in host or "myworkdaysite.com" in host):
        # Workday's posting API answers 403 for a posting it no longer publishes,
        # while the board's other postings read normally (verified 2026-12-18).
        return None, None, "closed:workday_403"
    if last in (401, 403):
        return None, None, f"blocked:http_{last}"
    if last == 429 or (isinstance(last, int) and last >= 500):
        return None, None, f"temporary:http_{last}"
    if isinstance(last, int) and 400 <= last < 500:
        return None, None, f"closed:http_{last}"
    return None, None, f"parse_failed:{host}"


def begin_fetch() -> None:
    """Start recording for the next fetch on this thread (see outcome_after)."""
    _reset_seen()


def outcome_after(link: str, text, title: str = "") -> tuple:
    """(text to keep or None, description_status or None) for a fetch that began
    with begin_fetch(). Used where the scraper calls the readers directly.

    Junk is dropped: a closed, login, access-denied or CAPTCHA page, a JavaScript
    shell, a landing page or another job's text. Text that is merely short is
    kept, as before, for the classifier's own title-only rule to judge. The
    status names why there is no description, or is None when there is one.
    """
    import description_quality
    host = _host(link)
    if text:
        ok, why = description_quality.assess(text, title)
        if ok or why == "invalid:too_short":
            return text, None
        return None, why if ":" in why else f"{why}:{host}"
    statuses, error, closed = list(getattr(_seen, "statuses", [])), getattr(_seen, "error", None), \
        getattr(_seen, "closed", False)
    if closed:
        return None, "closed:marked_closed"
    if error:
        return None, f"temporary:{error}"
    last = statuses[-1] if statuses else None
    if last in (404, 410):
        return None, f"closed:http_{last}"
    if last == 403 and ("myworkdayjobs.com" in host or "myworkdaysite.com" in host):
        return None, "closed:workday_403"
    if last in (401, 403):
        return None, f"blocked:http_{last}"
    if last == 429 or (isinstance(last, int) and last >= 500):
        return None, f"temporary:http_{last}"
    if any(host == h or host.endswith("." + h) for h in _UNSUPPORTED_HOSTS):
        return None, f"unsupported:{host}"
    return None, f"parse_failed:{host}" if host else "unsupported:no_link"
