#!/usr/bin/env python3
"""Reading Tesla's list through Chrome (tesla_browser.py), and the relay's use of
it. Offline: no Chrome, no network, no database. Chrome's side of the debugging
port is a scripted fake that answers the way Chrome 158 did on 2026-12-11.

    python test_tesla_browser.py
"""

import json
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import tesla_browser as b
import tesla_relay as t

_fails = 0
_ran = 0


def check(label, cond, why=""):
    global _fails, _ran
    _ran += 1
    print(f"  {'PASS' if cond else 'FAIL'}  {label}" + (f"   {why}" if not cond else ""))
    if not cond:
        _fails += 1


def raised(fn):
    try:
        fn()
    except Exception as exc:
        return exc
    return None


print("-- how Chrome is started --")
args = b.launch_args("C:/Program Files/Google/Chrome/Application/chrome.exe", Path("C:/relay/profile"), 51234)
check("the program first, Tesla's public internship search last",
      args[0].endswith("chrome.exe") and args[-1] == b.SEARCH_URL and "type=3" in args[-1], str(args))
check("a debugging port and a profile directory of its own",
      "--remote-debugging-port=51234" in args and any(a.startswith("--user-data-dir=") and "profile" in a for a in args),
      str(args))
check("an ordinary window: not headless, no automation or stealth switches",
      not any("headless" in a or "automation" in a or "disable-blink" in a or "user-agent" in a for a in args), str(args))
check("a free port is a real local port", 1024 < b.free_port() < 65536)

print("\n-- finding Tesla's tab --")
TAB = {"type": "page", "url": b.SEARCH_URL, "webSocketDebuggerUrl": "ws://127.0.0.1:51234/devtools/page/AB"}
tabs = [{"type": "service_worker", "url": "https://www.tesla.com/sw.js", "webSocketDebuggerUrl": "ws://x/sw"},
        {"type": "page", "url": "chrome://whats-new/", "webSocketDebuggerUrl": "ws://x/new"},
        {"type": "page", "url": "https://www.tesla.com.evil.example/", "webSocketDebuggerUrl": "ws://x/evil"},
        TAB]
check("takes the page on tesla.com, not a worker, another tab or a look-alike host",
      b.page_socket(tabs) == TAB["webSocketDebuggerUrl"], str(b.page_socket(tabs)))
check("none yet is None", b.page_socket(tabs[:3]) is None and b.page_socket([]) is None and b.page_socket(None) is None)

print("\n-- what counts as a refusal --")
check("Tesla's block page, by title", b.denial({"title": "Access Denied", "text": ""}) == "Access Denied")
check("...or by its first words", b.denial({"title": "", "text": "Access Denied\nYou don't have permission"}) is not None)
check("the careers page is not one", b.denial({"title": "Tesla Careers", "text": "Search jobs. Access to benefits"}) is None)
ok = json.dumps({"status": 200, "body": json.dumps({"listings": [1, 2]})})
check("a 200 with JSON is the read", b.read_answer(ok) == {"listings": [1, 2]})
for status in (403, 429, 503):
    exc = raised(lambda: b.read_answer(json.dumps({"status": status, "body": "no"})))
    check(f"HTTP {status} is a refusal, and says so", isinstance(exc, b.Refused) and str(status) in str(exc), repr(exc))
exc = raised(lambda: b.read_answer(json.dumps({"status": 200, "body": "<html><title>Just a moment</title>"})))
check("a 200 that is a page where the list should be is a refusal too", isinstance(exc, b.Refused), repr(exc))
exc = raised(lambda: b.read_answer(json.dumps({"status": 0, "body": "TypeError: Failed to fetch"})))
check("a fetch that never left is a plain error: the address was not judged",
      isinstance(exc, RuntimeError) and not isinstance(exc, b.Refused) and "Failed to fetch" in str(exc), repr(exc))
exc = raised(lambda: b.read_answer(None))
check("no answer at all is a plain error", isinstance(exc, RuntimeError) and not isinstance(exc, b.Refused), repr(exc))
check("the relay's Refused is this one (its backoff catches a Chrome refusal)", t.Refused is b.Refused)


class Clock:
    def __init__(self):
        self.t, self.slept = 0.0, []

    def now(self):
        return self.t

    def sleep(self, seconds):
        self.slept.append(seconds)
        self.t += seconds


class Proc:
    pid = 4242

    def __init__(self, gone=None, closes=True):
        self.returncode, self.closes, self.waits = gone, closes, []

    def poll(self):
        return self.returncode

    def wait(self, timeout=None):
        self.waits.append(timeout)
        if not self.closes:
            raise subprocess.TimeoutExpired("chrome", timeout)
        self.returncode = 0
        return 0


class Socket:
    """Chrome's end of the debugging socket: each call gets the next scripted answer.
    A str is the value the page script returned; an Exception is a protocol error."""

    def __init__(self, answers, noise=()):
        self.answers, self.noise = list(answers), list(noise)
        self.sent, self.inbox, self.closed = [], [], False

    def send(self, text):
        msg = json.loads(text)
        self.sent.append(msg)
        if msg["method"] == "Browser.close" or not self.answers:
            return
        answer = self.answers.pop(0)
        self.inbox.extend(self.noise)
        if isinstance(answer, Exception):
            self.inbox.append(json.dumps({"id": msg["id"], "error": {"message": str(answer)}}))
        else:
            self.inbox.append(json.dumps({"id": msg["id"], "result": {"result": {"type": "string", "value": answer}}}))

    def recv(self, timeout=None):
        if not self.inbox:
            raise TimeoutError
        return self.inbox.pop(0)

    def close(self):
        self.closed = True


def look(ready="complete", href=b.SEARCH_URL, title="Tesla Careers", text="Search jobs"):
    return json.dumps({"ready": ready, "href": href, "title": title, "text": text})


def chrome_with(tab_lists, sock, proc):
    """A Chrome whose program, tab list and socket are the fakes above."""
    clock = Clock()
    chrome = b.Chrome("chrome.exe", Path(tempfile.mkdtemp()) / "profile", sleep=clock.sleep, clock=clock.now)
    lists = list(tab_lists)

    def tabs():
        nxt = lists.pop(0) if len(lists) > 1 else lists[0]
        if isinstance(nxt, Exception):
            raise nxt
        return nxt

    chrome._tabs = tabs
    launched, killed = [], []
    b._launch = lambda a: (launched.append(a), proc)[1]
    b._connect = lambda url: (launched.append(url), sock)[1]
    b._kill_tree = lambda p: killed.append(p.pid)
    return chrome, clock, launched, killed


_saved = (b._launch, b._connect, b._kill_tree)

print("\n-- one run: open, read, close --")
sock = Socket([RuntimeError("Cannot find context with specified id"), look(ready="loading"),
               look(href="about:blank"), look(),
               json.dumps({"status": 200, "body": json.dumps({"listings": [{"id": "1"}]})})],
              noise=[json.dumps({"method": "Inspector.targetReloadedAfterCrash"}), json.dumps({"id": 0, "result": {}})])
proc = Proc()
chrome, clock, launched, killed = chrome_with([ConnectionRefusedError("port not up"), [], [TAB]], sock, proc)
chrome.open()
check("starts Chrome on its own profile and waits for the port, then for Tesla's tab",
      launched[0][0] == "chrome.exe" and launched[1] == TAB["webSocketDebuggerUrl"] and chrome.profile.is_dir(),
      str(launched))
check("waits out a navigation in flight, a loading page and a blank one before it reads",
      [m["method"] for m in sock.sent] == ["Runtime.evaluate"] * 4, str([m["method"] for m in sock.sent]))
check("...then lets the page's own scripts finish", clock.slept[-1] == b.SETTLE_S, str(clock.slept))
state = chrome.get("https://www.tesla.com/cua-api/apps/careers/state")
sent = sock.sent[-1]["params"]
check("the list comes back as JSON, past events and stale answers on the socket",
      state == {"listings": [{"id": "1"}]}, str(state))
check("the page fetches it same-origin, by path, and the answer is awaited",
      'fetch("/cua-api/apps/careers/state"' in sent["expression"] and sent["awaitPromise"] and sent["returnByValue"],
      str(sent))
before = len(sock.sent)
exc = raised(lambda: chrome.get("https://example.com/cua-api/apps/careers/state"))
check("an address off Tesla's site is never fetched", isinstance(exc, ValueError) and len(sock.sent) == before, repr(exc))
exc = raised(lambda: chrome.get("https://www.tesla.com/cua-api/careers/job/1"))
check("no answer within the wait is an error naming the call, not a hang",
      isinstance(exc, RuntimeError) and "Runtime.evaluate" in str(exc), repr(exc))
chrome.close()
check("closing asks Chrome to quit and waits for it; no kill needed",
      sock.sent[-1]["method"] == "Browser.close" and sock.closed and proc.waits == [10] and killed == [],
      f"{sock.sent[-1]} {proc.waits} {killed}")
chrome.close()
check("closing twice is harmless", proc.waits == [10])

print("\n-- when it does not go well --")
sock, proc = Socket([look(title="Access Denied", text="Access Denied\nYou don't have permission to access")]), Proc()
chrome, clock, launched, killed = chrome_with([[TAB]], sock, proc)
exc = raised(chrome.open)
check("Tesla's block page in Chrome is a refusal", isinstance(exc, b.Refused) and "Access Denied" in str(exc), repr(exc))
check("...and Chrome is still closed", sock.sent[-1]["method"] == "Browser.close" and proc.waits == [10], str(proc.waits))

chrome, clock, launched, killed = chrome_with([[]], Socket([]), Proc(gone=0))
exc = raised(chrome.open)
check("a Chrome that exits at once is an error that names the likely cause (the profile is in use)",
      isinstance(exc, RuntimeError) and not isinstance(exc, b.Refused) and "profile" in str(exc), repr(exc))

proc = Proc(closes=False)
chrome, clock, launched, killed = chrome_with([[]], Socket([]), proc)
exc = raised(chrome.open)
check("a tab that never appears gives up after the start wait",
      isinstance(exc, RuntimeError) and b.START_TIMEOUT_S <= clock.t < b.START_TIMEOUT_S + 2, f"{exc!r} at {clock.t}")
check("...and a Chrome that was never reached is killed, not left open", killed == [4242], str(killed))

sock, proc = Socket([look(href="chrome-error://chromewebdata/")]), Proc()
chrome, clock, launched, killed = chrome_with([[TAB]], sock, proc)
sock.answers = [look(href="chrome-error://chromewebdata/")] * 200
exc = raised(chrome.open)
check("a page that never loads (no network) is a plain error, with where Chrome ended up",
      isinstance(exc, RuntimeError) and not isinstance(exc, b.Refused) and "chrome-error" in str(exc), repr(exc))

sock, proc = Socket([look()]), Proc(closes=False)
chrome, clock, launched, killed = chrome_with([[TAB]], sock, proc)
chrome.open()
chrome.close()
check("a Chrome that ignores the close is killed with its children", killed == [4242], str(killed))
b._launch, b._connect, b._kill_tree = _saved

print("\n-- the relay reads through it when TESLA_RELAY_CHROME is set --")
STATE = {
    "geo": [{"id": "5", "sites": [{"id": "US", "states": [
        {"id": "CA", "cities": {"Palo Alto": ["401022"]}}, {"id": "TX", "cities": {"Austin": ["412257"]}}]}]}],
    "listings": [
        {"id": "281473", "t": "Internship, Software Engineer, Information Security (Summer 2027)", "l": "401022", "y": 3},
        {"id": "290111", "t": "Internship, Controls Engineer, Cell Manufacturing (Summer 2027)", "l": "412257", "y": 3},
    ],
}
DETAIL = {"jobDescription": "<p>Build tools.</p>", "location": "AUSTIN, Texas", "state": "TX"}


class FakeChrome:
    made = []
    refuse = None

    def __init__(self, exe, profile):
        self.exe, self.profile, self.urls, self.closed = exe, profile, [], False
        FakeChrome.made.append(self)

    def __enter__(self):
        if FakeChrome.refuse:
            raise FakeChrome.refuse
        return self

    def __exit__(self, *exc):
        self.closed = True

    def get(self, url):
        self.urls.append(url)
        if url.endswith("/290111") and FakeChrome.refuse is False:
            raise b.Refused("Tesla refused the read (Chrome: HTTP 403)")
        return STATE if url == t.STATE_URL else DETAIL


_relay = (t.CHROME, t.PROFILE, t.find_unknown_candidates, t.DETAIL_PAUSE_S, t.set_state, b.Chrome,
          t.load_block, t.save_block)
written = {}
t.find_unknown_candidates = lambda js: {j["id"] for j in js}
t.DETAIL_PAUSE_S = 0
t.set_state = lambda key, value: written.__setitem__(key, value)
b.Chrome = FakeChrome

t.CHROME = None
with t.reading():
    check("unset, a run opens no Chrome (the relay makes its own request)",
          FakeChrome.made == [] and t._chrome is None, str(FakeChrome.made))

t.CHROME, t.PROFILE = "C:/Chrome/chrome.exe", Path("C:/relay/profile")
payload = t.run()
one = FakeChrome.made[0] if FakeChrome.made else None
check("set, a run opens one Chrome, the configured program on the relay's profile",
      len(FakeChrome.made) == 1 and one.exe == "C:/Chrome/chrome.exe" and one.profile == Path("C:/relay/profile"),
      str(FakeChrome.made))
check("the list and every description come through that one window",
      one.urls == [t.STATE_URL, t.DETAIL_URL.format(id="281473"), t.DETAIL_URL.format(id="290111")], str(one.urls))
check("the postings are relayed as before, with descriptions",
      payload["listed"] == 2 and [j["description"] for j in payload["jobs"]] == ["Build tools."] * 2
      and json.loads(written[t.RELAY_KEY])["unseen"] == 2, str(payload)[:300])
check("Chrome is closed when the run ends, and the relay lets go of it", one.closed and t._chrome is None)

FakeChrome.made.clear()
FakeChrome.refuse = False  # the list answers, one description is refused
payload = t.run(dry_run=True)
check("a refused description still relays that posting on its title",
      [bool(j["description"]) for j in payload["jobs"]] == [True, False] and FakeChrome.made[0].closed, str(payload)[:300])

state_file = Path(tempfile.mkdtemp()) / "tesla_block.json"
t.load_block = lambda path=None: _relay[6](state_file)
t.save_block = lambda block, path=None: _relay[7](block, state_file)
FakeChrome.made.clear()
FakeChrome.refuse = b.Refused("Tesla refused the read (Chrome was shown 'Access Denied')")
now = datetime(2026, 12, 12, 1, 17, tzinfo=timezone.utc)
check("a refusal in Chrome fails the run", t.main([], now) == 1)
check("...backs the relay off like any refusal, and leaves no Chrome held",
      t.load_block().get("refusals") == 1 and t._chrome is None, str(t.load_block()))
FakeChrome.made.clear()
check("...so the next scheduled run does not open Chrome at all",
      t.main([], now.replace(minute=40)) == 0 and FakeChrome.made == [], str(FakeChrome.made))
FakeChrome.refuse = None
check("--force asks anyway, and a good read clears the block",
      t.main(["--force", "--dry-run"], now.replace(minute=41)) == 0 and t.load_block() == {}, str(t.load_block()))
(t.CHROME, t.PROFILE, t.find_unknown_candidates, t.DETAIL_PAUSE_S, t.set_state, b.Chrome,
 t.load_block, t.save_block) = _relay

print(f"\n{_ran - _fails}/{_ran} passed")
sys.exit(1 if _fails else 0)
