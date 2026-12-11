#!/usr/bin/env python3
"""Tesla's careers list, read through a real Chrome on the relay machine.

On 2026-12-11 Tesla began refusing the relay's own request (curl_cffi with
Safari's TLS fingerprint) from the home address too: HTTP 403 on the first try,
from a machine that had never asked before. A person who opens the careers page
in Chrome on that same machine still gets it. So when TESLA_RELAY_CHROME names
a Chrome, tesla_relay.py stops making its own request and reads through that
Chrome: this module opens the public U.S. internship search in an ordinary
window, waits for the page to finish, and has the page fetch the two JSON
addresses the page itself uses. That is one page load a run, plus one small
request per new posting.

What it leaves alone: no stealth flags, no changed fingerprint, nothing solved.
If Tesla shows this Chrome a denial or a challenge, that is a refusal like any
other and the relay's backoff applies.

The Chrome is driven over its debugging port, which listens on 127.0.0.1 only
and is picked free for each run. Chrome accepts that port only on a profile
directory of its own, so the relay has one (TESLA_RELAY_PROFILE): nothing in it
is signed in, and it is never the profile a person uses. Chrome is closed at the
end of every run.

    python tesla_browser.py "C:/Program Files/Google/Chrome/Application/chrome.exe" C:/some/profile
        # one read, prints how many postings the list held; writes nothing
"""

import json
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ORIGIN = "https://www.tesla.com"
SEARCH_URL = ORIGIN + "/careers/search/?type=3&site=US"  # the public internship search, U.S.
START_TIMEOUT_S = 30    # Chrome up, with Tesla's tab listed
LOAD_TIMEOUT_S = 60     # that tab finished loading
SETTLE_S = 6.0          # the page's own scripts, before the first fetch
ANSWER_TIMEOUT_S = 60   # one fetch (the list is about 1.6 MB)

_LOOK = ('JSON.stringify({ready: document.readyState, href: location.href, title: document.title, '
         'text: document.body ? document.body.innerText.slice(0, 300) : ""})')
_FETCH = ('fetch(%s, {headers: {Accept: "application/json"}, credentials: "same-origin"})'
          '.then(r => r.text().then(t => JSON.stringify({status: r.status, body: t})))'
          '.catch(e => JSON.stringify({status: 0, body: String(e)}))')


class Refused(RuntimeError):
    """Tesla answered, and the answer was no (HTTP 403 and the like). A network
    error is not this: the address was never judged, so it earns no backoff."""


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def launch_args(exe, profile, port: int, url: str = SEARCH_URL) -> list[str]:
    return [str(exe), f"--remote-debugging-port={port}", f"--user-data-dir={profile}",
            "--no-first-run", "--no-default-browser-check", "--window-size=1100,800", url]


def page_socket(targets) -> str | None:
    """The debugger address of the tab holding Tesla's page, out of Chrome's tab list."""
    for tab in targets or []:
        if (tab.get("type") == "page" and tab.get("webSocketDebuggerUrl")
                and str(tab.get("url") or "").startswith(ORIGIN + "/")):
            return tab["webSocketDebuggerUrl"]
    return None


def denial(look: dict) -> str | None:
    """Tesla's block page, if that is what loaded: its title, else None."""
    title = str(look.get("title") or "").strip()
    text = str(look.get("text") or "").strip()
    if "access denied" in title.lower() or text.lower().startswith("access denied"):
        return title or "Access Denied"
    return None


def read_answer(raw) -> dict:
    """What the page's fetch came back with: the JSON, or the error it amounts to."""
    try:
        answer = json.loads(raw)
        status, body = answer["status"], str(answer.get("body") or "")
    except (TypeError, ValueError, KeyError):
        raise RuntimeError(f"Chrome returned no answer ({str(raw)[:80]!r})") from None
    if status == 0:  # the fetch itself failed: no network, or the tab went away
        raise RuntimeError(f"Chrome could not reach Tesla ({body[:120]})")
    if status != 200:
        raise Refused(f"Tesla refused the read (Chrome: HTTP {status})")
    try:
        return json.loads(body)
    except ValueError:
        # A 200 that is a page, not the list: a challenge or a notice in its place.
        raise Refused(f"Tesla refused the read (Chrome: HTTP 200 with a page where the list should be: "
                      f"{' '.join(body[:80].split())!r})") from None


def _connect(url: str):
    from websockets.sync.client import connect  # here, so nothing else that imports this needs it

    try:
        return connect(url, max_size=None, open_timeout=15, proxy=None)
    except TypeError:  # websockets before 15 takes no proxy argument, and uses none
        return connect(url, max_size=None, open_timeout=15)


def _launch(args: list[str]):
    return subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def _kill_tree(proc) -> None:
    if sys.platform == "win32":
        subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
    else:
        proc.kill()


class Chrome:
    """One Chrome window on Tesla's internship search, for the length of a run.

        with Chrome(exe, profile) as chrome:
            state = chrome.get("https://www.tesla.com/cua-api/apps/careers/state")
    """

    def __init__(self, exe, profile, sleep=time.sleep, clock=time.monotonic):
        self.exe, self.profile, self.sleep, self.clock = str(exe), Path(profile), sleep, clock
        self.port = self.proc = self.ws = None
        self._n = 0
        self._http = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # 127.0.0.1, never a proxy

    def __enter__(self):
        self.open()
        return self

    def __exit__(self, *exc):
        self.close()

    def open(self) -> None:
        self.profile.mkdir(parents=True, exist_ok=True)
        self.port = free_port()
        self.proc = _launch(launch_args(self.exe, self.profile, self.port))
        try:
            self.ws = _connect(self._wait_for_tab())
            self._wait_loaded()
            self.sleep(SETTLE_S)
        except BaseException:
            self.close()
            raise

    def _tabs(self):
        with self._http.open(f"http://127.0.0.1:{self.port}/json/list", timeout=3) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def _wait_for_tab(self) -> str:
        deadline = self.clock() + START_TIMEOUT_S
        while self.clock() < deadline:
            if self.proc.poll() is not None:
                # A second Chrome on a profile hands its tab to the first and exits.
                raise RuntimeError("Chrome exited at once (is another Chrome already open on the relay's profile?)")
            try:
                address = page_socket(self._tabs())
            except (OSError, ValueError):
                address = None  # the port is not up yet
            if address:
                return address
            self.sleep(0.5)
        raise RuntimeError("Chrome did not open Tesla's page in time")

    def _call(self, method: str, params: dict | None = None, timeout: float = ANSWER_TIMEOUT_S) -> dict:
        self._n += 1
        self.ws.send(json.dumps({"id": self._n, "method": method, "params": params or {}}))
        deadline = self.clock() + timeout
        while True:
            try:
                msg = json.loads(self.ws.recv(timeout=max(0.1, deadline - self.clock())))
            except TimeoutError:
                raise RuntimeError(f"Chrome did not answer {method} within {timeout:.0f} s") from None
            if msg.get("id") != self._n:
                continue  # an event, or the answer to an earlier call that timed out
            if msg.get("error"):
                raise RuntimeError(f"Chrome: {msg['error'].get('message')}")
            return msg.get("result") or {}

    def evaluate(self, expression: str, timeout: float = ANSWER_TIMEOUT_S):
        result = self._call("Runtime.evaluate", {"expression": expression, "awaitPromise": True,
                                                 "returnByValue": True}, timeout)
        if result.get("exceptionDetails"):
            raise RuntimeError(f"Chrome: the page script failed ({result['exceptionDetails'].get('text')})")
        return (result.get("result") or {}).get("value")

    def _wait_loaded(self) -> None:
        deadline = self.clock() + LOAD_TIMEOUT_S
        look = {}
        while self.clock() < deadline:
            try:
                look = json.loads(self.evaluate(_LOOK, timeout=10))
            except (RuntimeError, TypeError, ValueError):
                look = {}  # between documents: the old one is gone, the new one is not there yet
            if look.get("ready") == "complete" and str(look.get("href") or "").startswith(ORIGIN + "/"):
                blocked = denial(look)
                if blocked:
                    raise Refused(f"Tesla refused the read (Chrome was shown {blocked!r})")
                return
            self.sleep(1.0)
        raise RuntimeError(f"Tesla's page did not finish loading in Chrome (at {look.get('href') or 'no page'})")

    def get(self, url: str) -> dict:
        """One JSON GET on Tesla's own site, made by Tesla's page."""
        if not url.startswith(ORIGIN + "/"):
            raise ValueError(f"not an address on {ORIGIN}: {url}")
        return read_answer(self.evaluate(_FETCH % json.dumps(url[len(ORIGIN):])))

    def close(self) -> None:
        ws, self.ws = self.ws, None
        if ws is not None:
            try:
                ws.send(json.dumps({"id": self._n + 1, "method": "Browser.close"}))
            except Exception:
                pass
            try:
                ws.close()
            except Exception:
                pass
        proc, self.proc = self.proc, None
        if proc is None:
            return
        try:
            proc.wait(timeout=10 if ws is not None else 0.1)
        except subprocess.TimeoutExpired:
            _kill_tree(proc)  # it never got the close, or ignored it


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__.strip().rsplit("\n\n", 1)[-1])
    try:
        with Chrome(sys.argv[1], sys.argv[2]) as chrome:
            listings = chrome.get(ORIGIN + "/cua-api/apps/careers/state").get("listings") or []
    except RuntimeError as exc:
        sys.exit(f"{type(exc).__name__}: {exc}")
    print(f"Chrome read Tesla's list: {len(listings)} postings")
