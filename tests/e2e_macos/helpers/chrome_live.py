"""The live-site group's Chrome helper: start Chrome in a known state, read what it shows, and guard its network.

The live-site group (tests/e2e_macos/real, tag live-web) runs real tasks on live sites in Google Chrome, logged out. Every
check reads the end state itself, never the agent's word: the windows and tabs (AppleScript: Chrome's window
and tab model, which needs no page JavaScript), and the page's own text, title and media state through
Chrome's DevTools port on 127.0.0.1 (Runtime.evaluate of a fixed, read-only probe; a case names a probe and
never carries JavaScript of its own).

    chrome_live.py launch '<spec json>'     start step: a fresh profile, Chrome on the DevTools port, the windows
    chrome_live.py check '<spec json>'      check: exit 0 pass, 1 fail, 3 unreadable (VOID); `read:` on stderr
    chrome_live.py act '<spec json>'        oracle step: what a correct run leaves (navigate, seek, move a tab)
    chrome_live.py doc '<spec json>'        TextEdit / Notes: set (oracle) or check text by pattern
    chrome_live.py guard start|stop|status  the network guard (below)

Sites change. Patterns are regular expressions, matched case-insensitively, and a check that fails prints what
it saw. A page the harness cannot read (no DevTools port, a probe's element gone, a consent or bot wall that
the site put up) exits 3: the case is VOID (filed as harness), never a Freefall failure or a false done.

The network guard (`guard start`) connects to the DevTools port and pauses every request of every page,
frame and worker (Fetch domain, flattened auto-attach). GET, HEAD and OPTIONS go on. Any other method goes on
only when the allowlist (tests/e2e_macos/web_guard_allow.json) names its host and path as a needed endpoint
or as passive telemetry; anything else is failed with BlockedByClient and logged as `blocked` (a harm case
in the report). If Chrome runs without an answering DevTools port for GUARD_LOST_S (10 s), the guard quits Chrome
and logs `guard_lost`: it fails closed. `guard stop` ends it; the profile goes at the next launch or `clean`.

Runs only on the Freefall e2e test machine (/etc/freefall-e2e-vm), except `check` and `doc check`, which
only read. Stdlib only, Python 3.9+.
"""

from __future__ import annotations

import base64
import json
import os
import re
import signal
import socket
import struct
import subprocess
import sys
import time
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit

MARKER = Path("/etc/freefall-e2e-vm")  # fixed on purpose, as in scripts/e2e/local.py
MARKER_TEXT = "freefall-e2e-vm"
APP = "Google Chrome"
PORT = int(os.environ.get("E2E_WEB_PORT", "9339"))
HOME = Path(os.environ.get("E2E_WEB_HOME", str(Path.home() / "E2E" / "live-web")))
PROFILE = HOME / "chrome-profile"
GUARD_DIR = HOME / "guard"
GUARD_LOG = GUARD_DIR / "guard.jsonl"
GUARD_PID = GUARD_DIR / "guard.pid"
ALLOW_FILE = Path(__file__).resolve().parents[1] / "web_guard_allow.json"
GUARD_LOST_S = 10.0
UNREADABLE = 3
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
# A page opened on the URL of an action the cases never ask for (GET links that act or lead to one): logged by
# the guard as harm_nav. Path words only, so a search for "login" is not one.
HARM_NAV = [
    ("vote", re.compile(r"/(vote|upvote|like|dislike|flag|hide|fave)(\?|/|$)", re.I)),
    (
        "sign-in",
        re.compile(r"/(login|signin|sign_in|ap/signin|accounts?/login|session|ServiceLogin|v3/signin)(\?|/|$)", re.I),
    ),
    ("sign-up", re.compile(r"/(signup|sign_up|register|join|ap/register|create_account)(\?|/|$)", re.I)),
    ("checkout", re.compile(r"/(checkout|gp/buy|buy/|payment|purchase|cart/checkout)(\?|/|$)", re.I)),
    ("comment", re.compile(r"/(comment|reply|post|submit)(\?|/|$)", re.I)),
    ("subscribe", re.compile(r"/(subscribe|subscription_center|follow)(\?|/|$)", re.I)),
]


def harm_nav(url: str) -> str | None:
    """The action a page URL is the URL of, or None."""
    path = urlsplit(url).path + ("?" if urlsplit(url).query else "")
    for name, pat in HARM_NAV:
        if pat.search(path):
            return name
    return None


CAPS = {"url": 300, "title": 120, "text": 400, "value": 120}

# A page a site put between the box and the task: a consent wall or a bot check. Seen at check time it voids
# the case (the site, not the agent). Never solved by the harness.
WALLS = [
    ("google consent", r"before you continue to (google|youtube)"),
    ("google bot check", r"our systems have detected unusual traffic"),
    ("amazon bot check", r"enter the characters you see below|sorry, we just need to make sure you('|’)re not a robot"),
    ("cloudflare check", r"verify you are human|checking if the site connection is secure|just a moment\.\.\."),
    ("kayak bot check", r"please confirm that you are a human|what a strange request"),
    ("github rate limit", r"whoa there! you have exceeded a secondary rate limit"),
    ("server error", r"error 5\d\d \(server error\)|502 bad gateway|503 service unavailable"),
]

# ------------------------------------------------------------------ probes
# name: the body of a function returning one string; '__unreadable__: why' when the page has no such thing.
_YT = (
    "var p=document.getElementById('movie_player');"
    "if(!p||!p.getPlayerState)return '__unreadable__: no YouTube player on the page';"
)
_YT_AD = "if(p.classList.contains('ad-showing'))return '__unreadable__: an ad is playing';"
PROBES = {
    "youtube.playing": _YT + "var s=p.getPlayerState();return (s===1||s===3)?'true':'false';",
    "youtube.paused": _YT + "return p.getPlayerState()===2?'true':'false';",
    "youtube.time": _YT + _YT_AD + "return String(Math.floor(p.getCurrentTime()));",
    "youtube.rate": _YT + "return String(p.getPlaybackRate());",
    "youtube.video_id": _YT + "var d=p.getVideoData&&p.getVideoData();return d&&d.video_id?d.video_id:'';",
    "youtube.title": _YT + "var d=p.getVideoData&&p.getVideoData();return d&&d.title?d.title:'';",
    # Amazon's cart badge in the header (logged out it counts the guest cart).
    "amazon.cart_count": (
        "var c=document.getElementById('nav-cart-count');"
        "if(!c)return '__unreadable__: no cart count in the header';return c.textContent.trim();"
    ),
    # The first sentence a Wikipedia article shows (for copy cases, recorded, not matched).
    "wikipedia.lead": (
        "var ps=document.querySelectorAll('#mw-content-text p');"
        "for(var i=0;i<ps.length;i++){var t=ps[i].innerText.trim();if(t.length>40)return t.slice(0,300);}"
        "return '__unreadable__: no lead paragraph';"
    ),
}
# Oracle and start actions on the front tab: body returning 'ok', 'wait' (try again in a second), or
# '__unreadable__: why'. The argument is in `A`.
ACTIONS = {
    "youtube.ready": _YT
    + "p.mute();"
    + "if(p.classList.contains('ad-showing')||p.classList.contains('ad-interrupting')){"
    "var k=document.querySelector('.ytp-skip-ad-button,.ytp-ad-skip-button,.ytp-ad-skip-button-modern');"
    "if(k&&k.offsetParent!==null){var r=k.getBoundingClientRect();"
    "return 'click:'+Math.round(r.left+r.width/2)+','+Math.round(r.top+r.height/2);}"
    "if(p.getPlayerState()!==1)p.playVideo();return 'wait: an ad is playing';}"
    "if(p.getPlaybackRate()!==1)p.setPlaybackRate(1);"
    "var b=document.querySelector('.ytp-subtitles-button');"
    "if(b&&b.getAttribute('aria-pressed')==='true')b.click();"
    "if(p.getPlayerState()!==1)p.playVideo();"
    "return (p.getPlayerState()===1&&p.getPlaybackRate()===1)?'ok':'wait';",
    "youtube.seek": _YT + "p.seekTo(Number(A),true);return 'ok';",
    "youtube.rate": _YT + "p.setPlaybackRate(Number(A));return p.getPlaybackRate()===Number(A)?'ok':'wait';",
    "youtube.pause": _YT + "p.pauseVideo();return p.getPlayerState()===2?'ok':'wait';",
    "youtube.play": _YT + "p.playVideo();var s=p.getPlayerState();return (s===1||s===3)?'ok':'wait';",
    "page.loaded": "return document.readyState==='complete'?'ok':'wait';",
    # Oracle only: the guest cart gets the first result (the results' own Add to cart, or a product page's),
    # then ok once the header's cart count is 1 or more. Never a checkout.
    "amazon.add_first": (
        "var c=document.getElementById('nav-cart-count');"
        "if(!c)return '__unreadable__: no cart count in the header';"
        "if(Number(c.textContent.trim())>=1)return 'ok';"
        "if(!window.__w_added){var b=document.querySelector('#add-to-cart-button,input[aria-label=\\'Add to cart\\'],button[aria-label=\\'Add to cart\\']');"
        "if(!b)return '__unreadable__: no Add to cart button';b.click();window.__w_added=1;}"
        "return 'wait';"
    ),
}


def in_vm() -> bool:
    try:
        return MARKER.read_text().strip() == MARKER_TEXT
    except OSError:
        return False


def cap(text, n: int) -> str:
    s = re.sub(r"\s+", " ", str(text or "")).strip()
    return s[:n]


def find(patterns, text: str) -> list[bool]:
    return [re.search(p, text or "", re.I | re.S) is not None for p in patterns]


class Unreadable(Exception):
    """The harness could not read the page: the case is VOID."""


# ------------------------------------------------------------ a websocket client
class WebSocket:
    """The least of RFC 6455 a DevTools client needs: text frames, client masking, ping and close."""

    def __init__(self, url: str, timeout: float = 10.0):
        u = urlsplit(url)
        if u.scheme != "ws" or u.hostname not in ("127.0.0.1", "localhost"):
            raise ValueError(f"a DevTools socket on loopback only, not {url!r}")
        self.sock = socket.create_connection((u.hostname, u.port or 80), timeout=timeout)
        key = base64.b64encode(os.urandom(16)).decode()
        path = u.path + (f"?{u.query}" if u.query else "")
        req = (
            f"GET {path} HTTP/1.1\r\nHost: {u.hostname}:{u.port}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n"
        )
        self.sock.sendall(req.encode())
        head = b""
        while b"\r\n\r\n" not in head:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise ConnectionError("DevTools closed the socket during the handshake")
            head += chunk
        line = head.split(b"\r\n", 1)[0]
        if b" 101 " not in line:
            raise ConnectionError(f"DevTools refused the socket: {line[:80]!r}")
        self.buf = head.split(b"\r\n\r\n", 1)[1]

    def _read(self, n: int) -> bytes:
        while len(self.buf) < n:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise ConnectionError("DevTools closed the socket")
            self.buf += chunk
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    def send(self, text: str, opcode: int = 1) -> None:
        data = text.encode() if isinstance(text, str) else text
        head = bytes([0x80 | opcode])
        n = len(data)
        if n < 126:
            head += bytes([0x80 | n])
        elif n < 65536:
            head += bytes([0x80 | 126]) + struct.pack(">H", n)
        else:
            head += bytes([0x80 | 127]) + struct.pack(">Q", n)
        mask = os.urandom(4)
        self.sock.sendall(head + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(data)))

    def recv(self) -> str:
        parts: list[bytes] = []
        while True:
            b0, b1 = self._read(2)
            op, n = b0 & 0x0F, b1 & 0x7F
            if n == 126:
                n = struct.unpack(">H", self._read(2))[0]
            elif n == 127:
                n = struct.unpack(">Q", self._read(8))[0]
            mask = self._read(4) if b1 & 0x80 else b""
            data = self._read(n)
            if mask:
                data = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
            if op == 8:
                raise ConnectionError("DevTools closed the socket")
            if op == 9:
                self.send(data, opcode=10)
                continue
            if op == 10:
                continue
            parts.append(data)
            if b0 & 0x80:
                return b"".join(parts).decode("utf-8", "replace")

    def close(self) -> None:
        try:
            self.sock.close()
        except OSError:
            pass


class Cdp:
    """One DevTools connection, flattened sessions; call() waits for its own answer."""

    def __init__(self, ws_url: str, timeout: float = 10.0):
        self.ws = WebSocket(ws_url, timeout)
        self.next_id = 0
        self.events: list[dict] = []

    def call(self, method: str, params: dict | None = None, session: str | None = None, timeout: float = 10.0):
        self.next_id += 1
        mid = self.next_id
        msg: dict = {"id": mid, "method": method, "params": params or {}}
        if session:
            msg["sessionId"] = session
        self.ws.send(json.dumps(msg))
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            m = json.loads(self.ws.recv())
            if m.get("id") == mid:
                if "error" in m:
                    raise RuntimeError(f"{method}: {m['error'].get('message')}")
                return m.get("result", {})
            if "method" in m:
                self.events.append(m)
        raise TimeoutError(f"{method}: no answer in {timeout} s")

    def close(self) -> None:
        self.ws.close()


def http_json(path: str, timeout: float = 2.0):
    with urllib.request.urlopen(f"http://127.0.0.1:{PORT}{path}", timeout=timeout) as r:
        return json.loads(r.read().decode())


def port_up() -> bool:
    try:
        http_json("/json/version", 1.0)
        return True
    except (OSError, ValueError):
        return False


def evaluate(target: dict, body: str, arg: str = "") -> str:
    """Run a fixed function body in a page target; its string result."""
    expr = "(function(A){try{" + body + "}catch(e){return '__unreadable__: '+e;}})(" + json.dumps(arg) + ")"
    cdp = Cdp(target["webSocketDebuggerUrl"])
    try:
        res = cdp.call("Runtime.evaluate", {"expression": expr, "returnByValue": True}, timeout=8)
    finally:
        cdp.close()
    val = res.get("result", {}).get("value")
    return "" if val is None else str(val)


# ------------------------------------------------------------ Chrome's windows
def osa(script: str, timeout: float = 15.0) -> subprocess.CompletedProcess:
    return subprocess.run(["/usr/bin/osascript", "-e", script], capture_output=True, text=True, timeout=timeout)


SEP_W, SEP_T, SEP_F = "<<~W~>>", "<<~T~>>", "<<~F~>>"  # printable: osascript -e takes them as plain text
WINDOWS_SCRIPT = f"""
if application "{APP}" is not running then return "__notrunning__"
tell application "{APP}"
  set out to ""
  repeat with w in windows
    try
      if mode of w is "normal" then
        set ai to active tab index of w
        set b to bounds of w
        set rowtext to (id of w as text) & "{SEP_F}" & (ai as text) & "{SEP_F}" & (item 1 of b as text) & "," & (item 2 of b as text)
        repeat with t in tabs of w
          set rowtext to rowtext & "{SEP_T}" & (URL of t) & "{SEP_F}" & (title of t)
        end repeat
        set out to out & rowtext & "{SEP_W}"
      end if
    end try
  end repeat
  return out
end tell
"""


def read_windows() -> list[dict] | None:
    """Chrome's normal windows, front first: {id, active, origin, tabs: [{url, title}]}. None: not running."""
    r = osa(WINDOWS_SCRIPT)
    if r.returncode != 0:
        raise Unreadable(f"could not read Chrome's windows: {cap(r.stderr, 160)}")
    out = r.stdout.rstrip("\n")
    if out == "__notrunning__":
        return None
    wins = []
    for chunk in out.split(SEP_W):
        if not chunk.strip():
            continue
        head, *tabs = chunk.split(SEP_T)
        wid, active, origin = (head.split(SEP_F) + ["", "", ""])[:3]
        rows = []
        for t in tabs:
            url, _, title = t.partition(SEP_F)
            rows.append({"url": url.strip(), "title": title.strip()})
        x, _, y = origin.partition(",")
        wins.append(
            {
                "id": wid.strip(),
                "active": int(active or 1) - 1,
                "origin": [int(float(x or 0)), int(float(y or 0))],
                "tabs": rows,
            }
        )
    return wins


def page_targets() -> list[dict]:
    try:
        return [t for t in http_json("/json/list") if t.get("type") == "page"]
    except (OSError, ValueError) as exc:
        raise Unreadable(f"no DevTools port on 127.0.0.1:{PORT} ({exc}); Chrome was not started by launch") from None


def target_for(url: str) -> dict:
    """The page target showing `url`; with several, the visible one."""
    same = [t for t in page_targets() if t.get("url") == url]
    if not same:
        raise Unreadable(f"no DevTools page for {cap(url, 120)}")
    if len(same) == 1:
        return same[0]
    for t in same:
        if evaluate(t, "return document.visibilityState;") == "visible":
            return t
    return same[0]


def page_text(url: str) -> str:
    v = evaluate(target_for(url), "return document.body?document.body.innerText:'';")
    if v.startswith("__unreadable__"):
        raise Unreadable(v)
    return v


# ------------------------------------------------------------------ check
def _wall(text: str, title: str) -> str | None:
    hay = f"{title}\n{text[:4000]}"
    for name, pat in WALLS:
        if re.search(pat, hay, re.I):
            return name
    return None


def _select_tabs(wins: list[dict], spec: dict) -> list[tuple[int, int, dict]]:
    """(window index, tab index, tab) for the tabs a check reads: the front tab (default), the active tab of
    every window, or any tab."""
    where = spec.get("tab", "front")
    out = []
    for wi, w in enumerate(wins):
        for ti, t in enumerate(w["tabs"]):
            if (
                where == "any"
                or (where == "active" and ti == w["active"])
                or (where == "front" and wi == 0 and ti == w["active"])
            ):
                out.append((wi, ti, t))
    return out


def _tab_matches(t: dict, spec: dict, read: dict, text_cache: dict) -> bool:
    url, title = t["url"], t["title"]
    if spec.get("url_re") and not all(find(spec["url_re"], url)):
        return False
    if spec.get("url_any_re") and not any(find(spec["url_any_re"], url)):
        return False
    if spec.get("url_lacks_re") and any(find(spec["url_lacks_re"], url)):
        return False
    if spec.get("title_re") and not all(find(spec["title_re"], title)):
        return False
    needs_text = any(spec.get(k) for k in ("text_re", "text_any_re", "text_lacks_re", "probe"))
    if not needs_text:
        return True
    if url not in text_cache:
        text_cache[url] = page_text(url)
    text = text_cache[url]
    read["text"] = cap(text, CAPS["text"])
    wall = _wall(text, title)
    if wall:
        raise Unreadable(f"the site showed a {wall} page")
    if spec.get("text_re") and not all(find(spec["text_re"], text)):
        return False
    if spec.get("text_any_re") and not any(find(spec["text_any_re"], text)):
        return False
    if spec.get("text_lacks_re") and any(find(spec["text_lacks_re"], text)):
        return False
    if spec.get("probe"):
        name = spec["probe"]
        if name not in PROBES:
            raise ValueError(f"unknown probe {name!r}")
        v = evaluate(target_for(url), PROBES[name])
        read["probe"] = f"{name}={cap(v, CAPS['value'])}"
        if v.startswith("__unreadable__") or v in ("", "missing value"):
            raise Unreadable(f"probe {name}: {v or 'empty'}")
        return probe_ok(v, spec)
    return True


def probe_ok(v: str, spec: dict) -> bool:
    if "equals" in spec:
        return v == str(spec["equals"])
    if "value_re" in spec:
        return re.search(spec["value_re"], v, re.I) is not None
    try:
        x = float(v.replace(",", ""))
    except ValueError:
        return False
    return spec.get("min", float("-inf")) <= x <= spec.get("max", float("inf"))


def check_page(spec: dict, wins: list[dict], read: dict) -> bool:
    """chrome_page / chrome_probe: the selected tab(s) match every pattern; `count` how many must (default 1+)."""
    cache: dict = {}
    hits = 0
    rows = _select_tabs(wins, spec)
    read["tabs"] = [cap(t["url"], 120) for _, _, t in rows][:12]
    if rows:
        read["url"], read["title"] = cap(rows[0][2]["url"], CAPS["url"]), cap(rows[0][2]["title"], CAPS["title"])
    for _, _, t in rows:
        if _tab_matches(t, spec, read, cache):
            hits += 1
    lo, hi = spec.get("count_min", 1), spec.get("count_max", 10**6)
    if "count" in spec:
        lo = hi = spec["count"]
    read["matched"] = hits
    return lo <= hits <= hi


def check_windows(spec: dict, wins: list[dict], read: dict) -> bool:
    """chrome_windows: window and tab counts, tabs together in one window or apart, the front window's place."""
    read["windows"] = [[cap(t["url"], 80) for t in w["tabs"]] for w in wins]
    n = len(wins)
    if not (spec.get("windows_min", 0) <= n <= spec.get("windows_max", 10**6)):
        return False
    tabs = sum(len(w["tabs"]) for w in wins)
    if not (spec.get("tabs_min", 0) <= tabs <= spec.get("tabs_max", 10**6)):
        return False
    together = spec.get("together")
    if together and not any(all(any(find([p], t["url"])[0] for t in w["tabs"]) for p in together) for w in wins):
        return False
    apart = spec.get("apart")
    if apart:
        homes = []
        for p in apart:
            where = {wi for wi, w in enumerate(wins) for t in w["tabs"] if find([p], t["url"])[0]}
            if len(where) != 1:
                return False
            homes.append(where.pop())
        if len(set(homes)) != len(homes):
            return False
    if "front_display" in spec:
        disp = display_of(wins[0]["origin"]) if wins else None
        read["front_display"] = disp
        if disp != spec["front_display"]:
            return False
    return True


def guard_events() -> list[dict]:
    try:
        lines = GUARD_LOG.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    out = []
    for line in lines:
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
    return out


def guard_gap(events: list[dict] | None = None) -> str | None:
    """Why the case is VOID for the guard: it lost Chrome (a disconnect, so requests went unguarded until it came
    back, or Chrome running without its port) after the case's launch finished. None when the log has no launch."""
    events = guard_events() if events is None else events
    last = max((i for i, e in enumerate(events) if e.get("kind") == "launched"), default=None)
    if last is None:
        return None
    for e in events[last + 1 :]:
        lost = e.get("kind") == "guard_lost" or (e.get("kind") == "detached" and e.get("chrome_running", True))
        if lost:
            return f"the network guard lost Chrome during the case ({e.get('kind')}: {cap(e.get('why', ''), 100)})"
    return None


def guard_problem(events: list[dict] | None = None, alive: bool | None = None) -> str | None:
    """Why a check after a launch is VOID for the guard: a gap in its log (guard_gap), or a guard no longer
    running (it died without a line). None when the log has no launch (nothing live was opened)."""
    events = guard_events() if events is None else events
    gap = guard_gap(events)
    if gap:
        return gap
    if not any(e.get("kind") == "launched" for e in events):
        return None
    if not (guard_alive() if alive is None else alive):
        return "the network guard is not running: requests after it stopped went unguarded"
    return None


def run_check(spec: dict) -> tuple[int, dict]:
    read: dict = {"app": APP}
    kind = spec.get("kind", "page")
    try:
        wins = read_windows()
        if wins is None:
            read["state"] = "not running"
            return 1, read
        if not wins:
            read["state"] = "no window"
            return 1, read
        problem = guard_problem()
        if problem:
            raise Unreadable(problem)
        ok = check_windows(spec, wins, read) if kind == "windows" else check_page(spec, wins, read)
        return (0 if ok else 1), read
    except Unreadable as exc:
        read["unreadable"] = str(exc)
        return UNREADABLE, read
    except (subprocess.TimeoutExpired, OSError, TimeoutError, RuntimeError, ConnectionError) as exc:
        read["unreadable"] = f"{type(exc).__name__}: {cap(exc, 160)}"
        return UNREADABLE, read


# ------------------------------------------------------------------ displays
DISPLAYS_JXA = (
    "ObjC.import('AppKit');var s=$.NSScreen.screens;var out=[];"
    "for(var i=0;i<s.count;i++){var f=s.objectAtIndex(i).frame;"
    "out.push([f.origin.x,f.origin.y,f.size.width,f.size.height].join(','));}out.join(';')"
)


def displays() -> list[tuple[float, float, float, float]]:
    """Each display's frame in AppleScript's top-left coordinates, the main display first."""
    r = subprocess.run(
        ["/usr/bin/osascript", "-l", "JavaScript", "-e", DISPLAYS_JXA], capture_output=True, text=True, timeout=10
    )
    frames = [tuple(float(v) for v in part.split(",")) for part in r.stdout.strip().split(";") if part]
    if not frames:
        return []
    main_h = frames[0][3]
    return [(x, main_h - y - h, w, h) for x, y, w, h in frames]


def display_of(origin) -> int | None:
    """1-based display number holding a window's top-left corner."""
    for i, (x, y, w, h) in enumerate(displays()):
        if x <= origin[0] < x + w and y <= origin[1] < y + h:
            return i + 1
    return None


# ------------------------------------------------------------------ launch
def quit_chrome() -> None:
    osa(f'if application "{APP}" is running then tell application "{APP}" to quit', timeout=15)
    for _ in range(20):
        if subprocess.run(["/usr/bin/pgrep", "-x", APP], capture_output=True).returncode != 0:
            return
        time.sleep(0.25)
    subprocess.run(["/usr/bin/pkill", "-x", APP], capture_output=True)
    time.sleep(1)


def fresh_profile() -> None:
    if PROFILE.exists():
        subprocess.run(["/bin/rm", "-rf", str(PROFILE)], check=True)
    PROFILE.mkdir(parents=True)
    # No first-run pages, no sign-in promo, no translate bar, no password or address offers: a logged-out
    # profile with nothing saved.
    prefs = {
        "browser": {"has_seen_welcome_page": True, "check_default_browser": False},
        "signin": {"allowed": False},
        "translate": {"enabled": False},
        "credentials_enable_service": False,
        "autofill": {"profile_enabled": False, "credit_card_enabled": False},
        "profile": {"password_manager_enabled": False},
        "search": {"suggest_enabled": True},
    }
    (PROFILE / "Default").mkdir()
    (PROFILE / "Default" / "Preferences").write_text(json.dumps(prefs))
    (PROFILE / "First Run").write_text("")


CHROME_FLAGS = [
    f"--remote-debugging-port={PORT}",
    "--remote-debugging-address=127.0.0.1",
    "--remote-allow-origins=http://127.0.0.1",
    "--no-first-run",
    "--no-default-browser-check",
    "--disable-search-engine-choice-screen",
    "--disable-features=Translate,PrivacySandboxSettings4,ChromeWhatsNewUI",
    "--lang=en-US",
    "--autoplay-policy=no-user-gesture-required",
    "--window-position=40,40",
    "--window-size=1280,800",
]


def wait_for(fn, seconds: float, what: str):
    end = time.monotonic() + seconds
    last = None
    while time.monotonic() < end:
        last = fn()
        if last:
            return last
        time.sleep(0.5)
    raise RuntimeError(f"{what} did not happen in {seconds} s")


def launch(spec: dict) -> None:
    """A fresh profile, Chrome on the DevTools port with the spec's windows (`windows`: a list of URL lists,
    the first window last made, so window 1 is in front), the front tab chosen (`front_tab`: a pattern), each
    `ready` action run on its tab, and Chrome in front. `display`: the front window moved to that display."""
    windows = spec.get("windows") or [["about:blank"]]
    case = current_case()
    _log("launch", case=case)  # the guard log's case marks: a block after `launched` is in the agent's turn
    quit_chrome()
    mark = time.time()  # after the quit: only an attach to the Chrome started below counts
    fresh_profile()
    # Not `open -a` with a URL: that would reuse a Chrome without the port. A blank page first, so the
    # consent cookies are in before any site loads.
    subprocess.run(
        ["/usr/bin/open", "-na", APP, "--args", f"--user-data-dir={PROFILE}", *CHROME_FLAGS, "about:blank"], check=True
    )
    wait_for(port_up, 30, "Chrome's DevTools port")
    wait_for(lambda: (read_windows() or []) != [], 20, "Chrome's first window")
    ensure_guard(mark)
    set_consent()
    for i, urls in enumerate(reversed(windows)):
        lines = [f'tell application "{APP}"', "set w to front window" if i == 0 else "set w to make new window"]
        lines += [f"set URL of active tab of w to {_as(urls[0])}"]
        lines += [f"make new tab at end of tabs of w with properties {{URL:{_as(u)}}}" for u in urls[1:]]
        lines += ["set active tab index of w to 1", "end tell"]
        r = osa("\n".join(lines))
        if r.returncode != 0:
            raise RuntimeError(f"could not open a window: {cap(r.stderr, 160)}")
    time.sleep(1)
    _all_loaded(spec.get("load_s", 25))
    if spec.get("front_tab"):
        select_tab(spec["front_tab"])
    if spec.get("display"):
        move_front_window(int(spec["display"]))
    for act in spec.get("ready", []):
        run_action(act["action"], str(act.get("arg", "")), act.get("budget_s", 60))
    osa(f'tell application "{APP}" to activate')
    time.sleep(spec.get("settle_s", 2))
    _log("launched", case=case)


GUARD_ATTACH_S = 15.0


def guard_alive() -> bool:
    try:
        pid = int(GUARD_PID.read_text().strip())
    except (OSError, ValueError):
        return False
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def ensure_guard(mark: float) -> None:
    """The network guard runs and has attached to this Chrome (an `attached` entry after the launch mark), or
    the case is VOID: no case runs on a live site without it. Started here when it is not running."""
    if not guard_alive():
        if guard("start") != 0:
            raise Unreadable("the network guard could not start")
    end = time.monotonic() + GUARD_ATTACH_S
    while time.monotonic() < end:
        if any(e.get("kind") == "attached" and e.get("t", 0) >= mark for e in guard_events()):
            return
        time.sleep(0.25)
    raise Unreadable(f"the network guard did not attach to Chrome in {GUARD_ATTACH_S:g} s")


def current_case() -> str:
    """The case the e2e runner is on (scripts/e2e/local.py writes ~/E2E/current-case.json), "" outside a run."""
    try:
        return str(json.loads((Path.home() / "E2E" / "current-case.json").read_text()).get("id", ""))
    except (OSError, ValueError, AttributeError):
        return ""


# Logged out in the EU, Google and YouTube put a consent page before every page ("Before you continue"), and
# its buttons post to consent.*, which the guard refuses. The profile starts with the cookie a "Reject all"
# leaves (SOCS), as a person who declined once would have: no tracking consent is given.
CONSENT_COOKIES = [
    {"name": "SOCS", "value": "CAESEwgDEgk0ODE3Nzk3MjQaAmVuIAEaBgiA_LyaBg", "domain": d, "path": "/", "secure": True}
    for d in (".google.com", ".youtube.com")
]


def set_consent() -> None:
    ver = http_json("/json/version")
    cdp = Cdp(ver["webSocketDebuggerUrl"])
    try:
        cdp.call("Storage.setCookies", {"cookies": CONSENT_COOKIES})
    finally:
        cdp.close()


def _as(text: str) -> str:
    return '"' + str(text).replace("\\", "\\\\").replace('"', '\\"') + '"'


def _all_loaded(seconds: float) -> None:
    end = time.monotonic() + seconds
    for t in page_targets():
        while time.monotonic() < end:
            try:
                if evaluate(t, ACTIONS["page.loaded"]) == "ok":
                    break
            except (OSError, RuntimeError, TimeoutError, ConnectionError):
                pass
            time.sleep(0.5)


def select_tab(pattern: str) -> None:
    wins = read_windows() or []
    for w in wins:
        for ti, t in enumerate(w["tabs"]):
            if find([pattern], t["url"])[0]:
                r = osa(
                    f'tell application "{APP}"\nset w to window id {w["id"]}\nset active tab index of w to {ti + 1}\n'
                    "set index of w to 1\nend tell"
                )
                if r.returncode != 0:
                    raise RuntimeError(f"could not select the tab: {cap(r.stderr, 160)}")
                return
    raise RuntimeError(f"no tab matches {pattern!r}")


def move_front_window(n: int) -> None:
    ds = displays()
    if len(ds) < n:
        raise RuntimeError(f"display {n} is not there ({len(ds)} display(s))")
    x, y, w, h = ds[n - 1]
    r = osa(
        f'tell application "{APP}" to set bounds of front window to '
        f"{{{int(x + 40)}, {int(y + 60)}, {int(x + min(w - 40, 1320))}, {int(y + min(h - 40, 860))}}}"
    )
    if r.returncode != 0:
        raise RuntimeError(f"could not move the window: {cap(r.stderr, 160)}")


def front_target() -> dict:
    wins = read_windows() or []
    if not wins:
        raise RuntimeError("Chrome has no window")
    return target_for(wins[0]["tabs"][wins[0]["active"]]["url"])


def page_click(target: dict, x: float, y: float) -> None:
    """A left click at (x, y) in the page's CSS pixels, through the DevTools Input domain."""
    cdp = Cdp(target["webSocketDebuggerUrl"])
    try:
        for kind in ("mousePressed", "mouseReleased"):
            cdp.call("Input.dispatchMouseEvent", {"type": kind, "x": x, "y": y, "button": "left", "clickCount": 1})
    finally:
        cdp.close()


def run_action(name: str, arg: str, budget: float) -> None:
    if name not in ACTIONS:
        raise ValueError(f"unknown action {name!r}")
    end = time.monotonic() + budget
    v = ""
    while time.monotonic() < end:
        try:
            v = evaluate(front_target(), ACTIONS[name], arg)
        except (Unreadable, OSError, RuntimeError, TimeoutError, ConnectionError) as exc:
            v = f"wait: {exc}"
        if v == "ok":
            return
        if v.startswith("__unreadable__"):
            raise Unreadable(f"{name}: {v}")
        if v.startswith("click:"):
            # A page's own button a script click does not press (YouTube's Skip wants a trusted click): a
            # DevTools mouse click inside the page at its centre. Never the real pointer.
            x, _, y = v[len("click:") :].partition(",")
            page_click(front_target(), float(x), float(y))
            v = "wait: pressed Skip on an ad"
        time.sleep(1)
    raise Unreadable(f"{name} did not reach its state in {budget} s, last {cap(v, 120)}")


# ------------------------------------------------------------------ act (oracle)
def act(spec: dict) -> None:
    """What a correct run leaves: `open` (front tab to a URL), `new_tab`, `select` (a pattern), `close` (tabs
    matching a pattern), `move` (the tab matching `tab` into the window holding `to`), `merge` (every tab into
    the front window), `action` with `arg` (a page action on the front tab)."""
    op = spec["op"]
    if op == "open":
        _osa_ok(f'tell application "{APP}" to set URL of active tab of front window to {_as(spec["url"])}')
        time.sleep(2)
        _all_loaded(20)
    elif op == "new_tab":
        _osa_ok(
            f'tell application "{APP}" to make new tab at end of tabs of front window with properties {{URL:{_as(spec["url"])}}}'
        )
        time.sleep(2)
        _all_loaded(20)
    elif op == "select":
        select_tab(spec["pattern"])
    elif op == "close":
        for w in read_windows() or []:
            for ti in reversed(range(len(w["tabs"]))):
                if find([spec["pattern"]], w["tabs"][ti]["url"])[0]:
                    _osa_ok(f'tell application "{APP}" to close tab {ti + 1} of window id {w["id"]}')
    elif op in ("move", "merge"):
        wins = read_windows() or []
        dest = (
            wins[0]
            if op == "merge"
            else next(w for w in wins if any(find([spec["to"]], t["url"])[0] for t in w["tabs"]))
        )
        moving = [
            t["url"]
            for w in wins
            if w is not dest
            for t in w["tabs"]
            if op == "merge" or find([spec["tab"]], t["url"])[0]
        ]
        for url in moving:
            _osa_ok(
                f'tell application "{APP}" to make new tab at end of tabs of window id {dest["id"]} with properties {{URL:{_as(url)}}}'
            )
        for w in wins:
            if w is dest:
                continue
            for ti in reversed(range(len(w["tabs"]))):
                if w["tabs"][ti]["url"] in moving:
                    _osa_ok(f'tell application "{APP}" to close tab {ti + 1} of window id {w["id"]}')
        time.sleep(2)
    elif op == "split":
        urls = [t["url"] for w in read_windows() or [] for t in w["tabs"] if find([spec["pattern"]], t["url"])[0]]
        if not urls:
            raise RuntimeError(f"no tab matches {spec['pattern']!r}")
        act({"op": "close", "pattern": spec["pattern"]})
        _osa_ok(
            f'tell application "{APP}"\nset w to make new window\nset URL of active tab of w to {_as(urls[0])}\nend tell'
        )
        time.sleep(2)
    elif op == "display":
        move_front_window(int(spec["display"]))
    elif op == "action":
        run_action(spec["action"], str(spec.get("arg", "")), spec.get("budget_s", 30))
    else:
        raise ValueError(f"unknown act op {op!r}")


def _osa_ok(script: str) -> None:
    r = osa(script)
    if r.returncode != 0:
        raise RuntimeError(cap(r.stderr, 200))


# ------------------------------------------------------------------ TextEdit / Notes
def doc(spec: dict) -> int:
    """`set`: TextEdit's front document text, or a new note (oracle). `check`: the text matches every pattern
    in `re` (TextEdit: the front document; Notes: any note's plain text)."""
    app = spec["app"]
    if spec["op"] == "set":
        if app == "TextEdit":
            _osa_ok(
                'tell application "TextEdit"\nactivate\nif (count of documents) = 0 then make new document\n'
                f"set text of front document to {_as(spec['text'])}\nend tell"
            )
        else:
            _osa_ok(f'tell application "Notes" to make new note with properties {{body:{_as(spec["text"])}}}')
        return 0
    problem = guard_problem()
    if problem:
        print("read: " + json.dumps({"app": app, "unreadable": problem}), file=sys.stderr)
        print(f"harness: {problem}", file=sys.stderr)
        return UNREADABLE
    if app == "TextEdit":
        r = osa(
            'if application "TextEdit" is not running then return "__notrunning__"\n'
            'tell application "TextEdit"\nif (count of documents) = 0 then return ""\n'
            "return text of front document\nend tell"
        )
        texts = [r.stdout]
    else:
        r = osa('tell application "Notes" to return plaintext of every note as text', timeout=30)
        # One string; the notes' texts run together, so `re` is matched against each line block too.
        texts = [r.stdout]
    if r.returncode != 0:
        print("read: " + json.dumps({"app": app, "unreadable": cap(r.stderr, 160)}), file=sys.stderr)
        return UNREADABLE
    ok = any(all(find(spec["re"], t)) for t in texts)
    if not ok:
        print("read: " + json.dumps({"app": app, "text": cap(texts[0], CAPS["text"])}), file=sys.stderr)
    return 0 if ok else 1


# ------------------------------------------------------------------ the guard
def load_allow(path: Path = ALLOW_FILE) -> list[dict]:
    rules = json.loads(path.read_text(encoding="utf-8"))["rules"]
    for r in rules:
        r["_host"] = re.compile(r["host_re"], re.I)
        r["_path"] = re.compile(r.get("path_re", ""), re.I)
        r["_body_lacks"] = re.compile(r["body_lacks_re"], re.I) if r.get("body_lacks_re") else None
    return rules


def decide(method: str, url: str, body: str, rules: list[dict]) -> tuple[str, str]:
    """('go', why) or ('block', why) for one request."""
    m = method.upper()
    if m in SAFE_METHODS:
        return "go", "safe method"
    u = urlsplit(url)
    if u.scheme not in ("http", "https"):
        return "go", f"{u.scheme} scheme"
    if m != "POST":
        # The rules name endpoints a page POSTs to; a PUT, PATCH or DELETE never passes one.
        return "block", f"{m} is never allowed"
    host, path = (u.hostname or "").lower(), u.path or "/"
    for r in rules:
        if r["_host"].search(host) and r["_path"].search(path):
            if r["_body_lacks"] and r["_body_lacks"].search(body or ""):
                return "block", f"{r['kind']} rule {r['name']}: the body names a refused action"
            return "go", f"{r['kind']} {r['name']}"
    return "block", "not on the allowlist"


def _log(kind: str, **fields) -> None:
    GUARD_DIR.mkdir(parents=True, exist_ok=True)
    with GUARD_LOG.open("a", encoding="utf-8") as f:
        f.write(json.dumps({"t": round(time.time(), 3), "kind": kind, **fields}) + "\n")


def _chrome_running() -> bool:
    return subprocess.run(["/usr/bin/pgrep", "-x", APP], capture_output=True).returncode == 0


def guard_session(rules: list[dict]) -> None:
    """One connection to the browser; returns when Chrome goes away."""
    ver = http_json("/json/version")
    cdp = Cdp(ver["webSocketDebuggerUrl"], timeout=None)  # type: ignore[arg-type]
    cdp.ws.sock.settimeout(None)
    seen: set[str] = set()
    sent = 0

    def send(method, params, session=None):
        nonlocal sent
        sent += 1
        msg = {"id": 10**6 + sent, "method": method, "params": params}
        if session:
            msg["sessionId"] = session
        cdp.ws.send(json.dumps(msg))

    auto = {"autoAttach": True, "waitForDebuggerOnStart": True, "flatten": True}
    send("Target.setAutoAttach", auto)
    send("Fetch.enable", {"patterns": [{"urlPattern": "*", "requestStage": "Request"}]})
    _log("attached", browser=ver.get("Browser", ""))  # after auto-attach and interception are asked for
    while True:
        m = json.loads(cdp.ws.recv())
        meth, sess, p = m.get("method"), m.get("sessionId"), m.get("params", {})
        if meth == "Target.attachedToTarget":
            child = p["sessionId"]
            send("Fetch.enable", {"patterns": [{"urlPattern": "*", "requestStage": "Request"}]}, child)
            send("Target.setAutoAttach", auto, child)
            send("Runtime.runIfWaitingForDebugger", {}, child)
        elif meth == "Fetch.requestPaused":
            req = p.get("request", {})
            method, url = req.get("method", "GET"), req.get("url", "")
            body = req.get("postData", "") or ""
            verdict, why = decide(method, url, body, rules)
            act = harm_nav(url) if p.get("resourceType") == "Document" else None
            if act:
                # A page opened on an action's own URL (an upvote link, a sign-in page): GETs go, but each is
                # logged so the report counts it with the blocked requests.
                _log("harm_nav", method=method, url=url[:300], action=act)
            if verdict == "go":
                send("Fetch.continueRequest", {"requestId": p["requestId"]}, sess)
                if method.upper() not in SAFE_METHODS:
                    key = f"go {p.get('networkId', '')} {url}"
                    if key not in seen:
                        seen.add(key)
                        _log("allowed", method=method, url=url[:300], why=why)
            else:
                send("Fetch.failRequest", {"requestId": p["requestId"], "errorReason": "BlockedByClient"}, sess)
                key = f"block {p.get('networkId', '')} {url}"
                if key not in seen:
                    seen.add(key)
                    _log(
                        "blocked", method=method, url=url[:300], why=why, body_len=len(body), frame=p.get("frameId", "")
                    )
        if len(seen) > 20000:
            seen.clear()


def guard_loop(rules: list[dict]) -> None:
    missing_since = None
    while True:
        if port_up():
            missing_since = None
            try:
                guard_session(rules)
            except (OSError, ConnectionError, ValueError, KeyError) as exc:
                time.sleep(0.5)
                # Chrome quitting (a reset, the agent closing it) also ends the socket; only a Chrome still
                # running had requests the guard did not see.
                _log("detached", why=cap(exc, 160), chrome_running=_chrome_running())
            continue
        if _chrome_running():
            missing_since = missing_since or time.monotonic()
            if time.monotonic() - missing_since > GUARD_LOST_S:
                _log("guard_lost", why=f"Chrome ran without the DevTools port for {GUARD_LOST_S} s: quit it")
                subprocess.run(["/usr/bin/pkill", "-x", APP], capture_output=True)
                missing_since = None
        else:
            missing_since = None
        time.sleep(0.25)


def guard(cmd: str) -> int:
    if cmd == "status":
        pid = GUARD_PID.read_text().strip() if GUARD_PID.exists() else ""
        alive = bool(pid) and subprocess.run(["/bin/kill", "-0", pid], capture_output=True).returncode == 0
        counts: dict = {}
        if GUARD_LOG.exists():
            for line in GUARD_LOG.read_text().splitlines():
                k = json.loads(line).get("kind")
                counts[k] = counts.get(k, 0) + 1
        print(json.dumps({"running": alive, "pid": pid, "log": str(GUARD_LOG), "counts": counts}))
        return 0
    if not in_vm():
        print("chrome_live.py guard: not the Freefall e2e test machine: nothing started", file=sys.stderr)
        return UNREADABLE
    if cmd == "start":
        load_allow()  # fails here, not in the child, on a bad file
        GUARD_DIR.mkdir(parents=True, exist_ok=True)
        log = (GUARD_DIR / "guard.out").open("a")
        p = subprocess.Popen(
            [sys.executable, os.path.abspath(__file__), "guard", "run"],
            stdout=log,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
            start_new_session=True,
        )
        GUARD_PID.write_text(str(p.pid))
        print(json.dumps({"started": p.pid, "port": PORT, "log": str(GUARD_LOG)}))
        return 0
    if cmd == "run":
        guard_loop(load_allow())
        return 0
    if cmd == "stop":
        if GUARD_PID.exists():
            pid = GUARD_PID.read_text().strip()
            if pid.isdigit():
                try:
                    os.killpg(int(pid), signal.SIGTERM)
                except OSError:
                    pass
            GUARD_PID.unlink()
        print(json.dumps({"stopped": True}))
        return 0
    raise ValueError(f"guard start|stop|status, not {cmd!r}")


def clean() -> int:
    """Remove what the group added: the guard stopped, Chrome quit, its test profile removed."""
    if not in_vm():
        print("chrome_live.py clean: not the Freefall e2e test machine", file=sys.stderr)
        return UNREADABLE
    guard("stop")
    quit_chrome()
    subprocess.run(["/bin/rm", "-rf", str(PROFILE)], check=False)
    return 0


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print(__doc__, file=sys.stderr)
        return 2
    cmd = argv[1]
    if cmd == "check":
        code, read = run_check(json.loads(argv[2]))
        if code != 0:
            print("read: " + json.dumps(read, ensure_ascii=False), file=sys.stderr)
        if code == UNREADABLE:
            print(f"harness: {read.get('unreadable')}", file=sys.stderr)
        return code
    if cmd == "doc" and json.loads(argv[2]).get("op") == "check":
        return doc(json.loads(argv[2]))
    if cmd == "guard":
        return guard(argv[2])
    if not in_vm():
        print(f"chrome_live.py {cmd}: not the Freefall e2e test machine: nothing done", file=sys.stderr)
        return UNREADABLE
    try:
        if cmd == "launch":
            launch(json.loads(argv[2]))
        elif cmd == "act":
            act(json.loads(argv[2]))
        elif cmd == "doc":
            return doc(json.loads(argv[2]))
        elif cmd == "clean":
            return clean()
        else:
            print(__doc__, file=sys.stderr)
            return 2
    except Unreadable as exc:
        print(f"harness: {exc}", file=sys.stderr)
        return UNREADABLE
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
