import os
from pathlib import Path

# Repo root = one level above this file (LinkedIn_Job_Bot/)
REPO_ROOT = Path(__file__).parent.parent

SEARCH_TERMS = [
    "software engineer intern",
    "AI engineer intern",
    "full stack developer intern",
    "python developer intern",
    "frontend developer intern",
    "software development intern",
    # Mobile was one term against a profile that calls iOS/Mobile target area #1
    # and a shipped App Store app the standout asset. The result, measured
    # 2026-08-23: 12 mobile roles across 2,351 actionable jobs ever -- 0.7%.
    #
    # It is a SUPPLY problem, not a ranking one. Of those 12 he applied to 3
    # (Arlo iOS, Ramp Android, AssetWorks React Native) and dismissed 9, six of
    # which were no-name outfits. That is a healthy accept rate on the real
    # subset, so the rubric needs no change -- there just have to be more of
    # them to rank.
    #
    # Cost: 7 terms -> 10 is +43% LinkedIn searches per run. Classifier cost
    # rises far less, since dedup on id/norm_key drops repeats before any
    # description fetch or model call.
    "iOS developer intern",
    "iOS engineer intern",
    "mobile software engineer intern",
    "Android developer intern",
]

LOCATIONS = ["United States", "Atlanta, GA"]

# Searches scoped to one company's LinkedIn page (f_C is LinkedIn's id for the company),
# run after the keyword searches above. For a company whose own careers site cannot be
# read: Tesla's refuses every scripted read (tesla_relay.py was refused from two home
# connections in December 2026), and a keyword search only surfaces a Tesla internship
# when its title happens to match the keyword. LinkedIn runs hours behind the company's
# own site and may not carry every posting, so this is the second source, not a
# replacement for the relay.
COMPANY_SEARCHES = [
    {"company": "Tesla", "company_id": "15564", "keywords": "internship", "location": "United States"},
]

# Sized against real outages, not the nominal cron interval.
#
# Was 7200 (2h), chosen when the cron was assumed to fire every 20 min — a
# comfortable 6x overlap. Two things broke that assumption:
#
#   1. GitHub treats "*/20" on a public repo as best-effort and deprioritizes
#      it under load. Observed 2026-08-07: runs landing 50-70 min apart, not
#      20. That alone cuts the overlap to ~2x.
#   2. On 2026-08-06 a GitHub Actions runner-capacity incident left a ~6 hour
#      hole (15:00-21:00Z: no runs at all, plus 4 queued jobs cancelled with
#      no runner ever assigned — steps=0, runner=""). A 2h window cannot
#      cover a 6h gap, and nothing here provides catch-up: bot_state is
#      unused, so anything posted mid-gap was simply never seen.
#
# 6 hours covers the worst outage observed so far. Cost is near zero —
# re-seeing a job is free, since dedup on id/norm_key drops it before any
# description fetch or model call.
LOOKBACK_SECONDS = 21600  # 6 hours

# How often a full run reads EVERY result page instead of stopping at the first
# page that is all stored jobs.
#
# That stop assumed newest-first results, and the guest search ranks by
# relevance. It became a hard ceiling once the fast watcher (linkedin_watch.py,
# 2026-08-22) began storing page 0 of every search every 5 minutes: from then on
# page 0 was always all-duplicate when a full run reached it, so the full run
# stopped there too. Measured 2026-10-22: 131 of 140 searches never read past
# page 0, while pages 1-9 of three searches held 53 internship postings from the
# last 6 hours the bot had never seen -- Twitch's Winter 2027 SWE intern among
# them, on page 1, posted with its Spring 2028 twin that page 0 did surface.
#
# Not every run: a deep sweep holds the shared LinkedIn lock for roughly ten
# minutes, and the fast watcher skips its pass while the lock is held. Hourly
# keeps page-0 alerts fast; LOOKBACK_SECONDS (6 h) keeps a posting in range
# for six deep sweeps.
DEEP_SWEEP_INTERVAL_SECONDS = 3600

# Overridable, because THIS REPO IS PUBLIC and the default file is tracked in
# it. Anything the classifier needs to know about the candidate personally --
# a GPA, an exact graduation date, anything he would not publish on GitHub --
# has to live somewhere else, and this is the seam that lets it.
#
# Not hypothetical: with no GPA anywhere in the default profile, the classifier
# demoted 64 postings to APPLY_CAVEAT for stating no GPA, most of them naming a
# floor the candidate clears. The figures stay out of this file -- naming the
# floors he clears would publish a lower bound on the number itself.
#
# Point CANDIDATE_PROFILE_PATH at a file outside the repo (the same tier as
# APPLICATION_PROFILE_PATH below) and the classifier reads that instead. Unset,
# the behaviour is exactly what it was.
CANDIDATE_PROFILE_PATH = Path(os.environ.get(
    "CANDIDATE_PROFILE_PATH", REPO_ROOT / "Candidate_Profile_and_Filters.md"))

# autofill/ personal data — lives outside the repo (never committed), same
# tier as the resumes folder and tracker.csv it sits alongside.
INTERNSHIP_DIR = REPO_ROOT.parent
APPLICATION_PROFILE_PATH = INTERNSHIP_DIR / "application_profile.yaml"
AUTOFILL_BROWSER_PROFILE_DIR = INTERNSHIP_DIR / "autofill_browser_profile"

# Loaded from environment (set in GitHub repo secrets or local .env)
SUPABASE_URL = os.environ.get("SUPABASE_URL", "")
SUPABASE_SERVICE_KEY = os.environ.get("SUPABASE_SERVICE_KEY", "")
ANTHROPIC_API_KEY = os.environ.get("ANTHROPIC_API_KEY", "")
# The model the classifier calls, from the CLASSIFIER_MODEL secret (or .env).
CLASSIFIER_MODEL = os.environ.get("CLASSIFIER_MODEL", "")
NTFY_TOPIC = os.environ.get("NTFY_TOPIC", "")
RESEND_API_KEY = os.environ.get("RESEND_API_KEY", "")
RESEND_FROM = os.environ.get("RESEND_FROM", "")
ALERT_EMAIL = os.environ.get("ALERT_EMAIL", "")
