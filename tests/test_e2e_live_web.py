"""The live-site group (tests/e2e_macos/real, tag live-web): live sites in Chrome, logged out, judged on the final state.

The cases and their words (scripts/e2e/web_words.py), the oracle self-test in the sim (every check fails at
the start, passes after the oracle, fails after the case's wrong run), the Chrome helper's reads
(tests/e2e_macos/helpers/chrome_live.py: patterns, walls and missing pages are VOID, what it saw is recorded) and
the network guard (non-GET requests blocked unless allowlisted, each block logged), against a fake DevTools
server on loopback. No Chrome, no Mac, no network."""

from __future__ import annotations

import base64
import hashlib
import json
import shlex
import socket
import struct
import subprocess
import sys
import threading
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "tests" / "e2e_macos" / "helpers"))

import chrome_live  # noqa: E402
from e2e import cases as suite  # noqa: E402
from e2e import real_words, runner, tart, vocab, web_words  # noqa: E402
from e2e.sim import SimWorld  # noqa: E402
from e2e.tart import Completed  # noqa: E402
from e2e.vocab import CaseError  # noqa: E402

W = [c for c in suite.load(suite.REAL_DIR) if "live-web" in c["tags"]]
BY_ID = {c["id"]: c for c in W}
D2 = [c for c in W if "multi-display" in c["tags"]]


# ------------------------------------------------------------------ the cases
def test_the_group_has_at_least_forty_cases_off_the_second_display():
    assert len(W) - len(D2) >= 40
    assert len(D2) == 8
    assert all(web_words.SECOND_DISPLAY in c["needs"] for c in D2)
    picked = {c["id"] for c in runner.pick(runner.build_parser().parse_args(["--tag", "live-web"]))}
    assert picked == set(BY_ID)


def test_the_group_covers_the_sites_and_the_multi_window_groups():
    text = json.dumps(W)
    for host in (
        "youtube.com",
        "google.com/maps",
        "google.com/search",
        "wikipedia.org",
        "github.com",
        "amazon.com",
        "ebay.com",
        "bbc.com",
        "news.ycombinator.com",
        "developer.mozilla.org",
        "docs.python.org",
        "travel/flights",
        "travel/hotels",
    ):
        assert host in text, host
    tags = {t for c in W for t in c["tags"]}
    assert {"multi-tab", "multi-window", "cross-app", "multi-display"} <= tags
    assert sum("multi-step" in c["tags"] for c in W) >= 20


def test_every_case_is_logged_out_and_reads_the_end_state():
    for c in W:
        assert c["app"] == "Google Chrome" and c["platform"] == "macos"
        assert {"Google Chrome", "network"} <= set(c["needs"])
        assert not set(c["needs"]) & set(real_words.TEST_ACCOUNTS), c["id"]
        assert c["confirm"] is None
        words = set(vocab.check_words(c["check"]))
        assert words <= {"chrome_page", "chrome_probe", "chrome_windows", "doc_text"}, c["id"]
        assert vocab.split(c["start"]["steps"][0], "step")[0] == "chrome_start"
    # No task path goes through a sign-in, a checkout, a comment or a post.
    for c in W:
        refused = (
            "sign in",
            "log in",
            "subscribe",
            "buy ",
            "place an order",
            "leave a comment",
            "write a comment",
            "post a ",
            "send ",
        )
        assert not any(w in c["goal"].lower() for w in refused), c["id"]
    assert "don't check out" in BY_ID["real-327-amazon-add-to-cart"]["goal"]


def _run(steps, world):
    for s in steps:
        vocab.sim_step(world, s)
    world.tick()


@pytest.mark.parametrize("case", W, ids=[c["id"] for c in W])
def test_the_check_fails_at_the_start_passes_after_the_oracle_and_fails_after_the_wrong_run(case, tmp_path):
    world = SimWorld(tmp_path / "a")
    _run(case["start"]["steps"], world)
    assert not vocab.sim_check(world, case["check"])
    _run(case["oracle"], world)
    assert vocab.sim_check(world, case["check"])
    if "wrong" in case:
        world = SimWorld(tmp_path / "b")
        _run(case["start"]["steps"] + case["wrong"], world)
        assert not vocab.sim_check(world, case["check"])


def test_at_least_ten_cases_carry_a_wrong_run():
    assert sum("wrong" in c for c in W) >= 10


def test_mac_commands_call_the_helper_with_one_quoted_json_word():
    c = BY_ID["real-305-youtube-speed"]
    cmd = real_words.guest_command("macos", c["check"], "check")
    assert cmd.startswith('python3 "${E2E_WEB_HELPERS:-$HOME/E2E/helpers}/chrome_live.py" check ')
    word = shlex.split(cmd)[-1]
    spec = json.loads(word)
    assert spec["kind"] == "page" and spec["probe"] == "youtube.rate" and spec["equals"] == "1.5"
    # A pattern with a quote in it stays one shell word.
    q = real_words.guest_command("macos", BY_ID["real-348-wiki-to-youtube"]["check"]["all"][2], "check")
    assert "don'?t" in json.loads(shlex.split(q)[-1])["title_re"][0]
    start = real_words.guest_command("macos", c["start"]["steps"][0], "step")
    assert " launch " in start and "youtube.ready" in start


def test_bad_words_are_refused():
    with pytest.raises(CaseError):
        web_words._page_cmd({"url_re": ["("]})
    with pytest.raises(CaseError):
        web_words._page_cmd({"tab": "left", "url_re": ["x"]})
    with pytest.raises(CaseError):
        web_words._probe_cmd({"probe": "youtube.likes", "equals": "1"})
    with pytest.raises(CaseError):
        web_words._probe_cmd({"probe": "youtube.rate", "equals": "1", "min": 1})
    with pytest.raises(CaseError):
        web_words._start_cmd({"windows": [["file:///etc/passwd"]]})
    with pytest.raises(CaseError):
        web_words._act_cmd({"op": "move", "tab": "x"})
    with pytest.raises(CaseError):
        web_words._doc_cmd({"app": "Mail", "re": ["x"]})


def test_an_unreadable_chrome_liveord_is_harness_never_a_fail():
    node = {"chrome_page": {"url_re": ["x"]}}
    with pytest.raises(RuntimeError, match="harness: the site showed"):
        tart.passed_or_unreadable(node, Completed(3, "", "read: {}\nharness: the site showed a google consent page"))
    reads: list = []
    assert not tart.passed_or_unreadable(node, Completed(1, "", 'read: {"url": "https://a"}'), reads)
    assert reads[0]["read"].startswith("read: ")


# ------------------------------------------------------------------ the helper's reads
WINS = [
    {
        "id": "1",
        "active": 1,
        "origin": [40, 40],
        "tabs": [
            {"url": "https://en.wikipedia.org/wiki/Paris", "title": "Paris - Wikipedia"},
            {"url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ", "title": "Rick Astley - YouTube"},
        ],
    },
    {"id": "2", "active": 0, "origin": [40, 40], "tabs": [{"url": "https://github.com/cli/cli", "title": "cli"}]},
]


@pytest.fixture
def page(monkeypatch):
    texts = {t["url"]: "" for w in WINS for t in w["tabs"]}
    probes: dict = {}
    monkeypatch.setattr(chrome_live, "page_text", lambda url: texts[url])
    monkeypatch.setattr(chrome_live, "target_for", lambda url: {"url": url})
    monkeypatch.setattr(chrome_live, "evaluate", lambda t, body, arg="": probes.get(t["url"], ""))
    monkeypatch.setattr(chrome_live, "read_windows", lambda: WINS)
    return texts, probes


def test_page_patterns_read_the_front_tab_by_default(page):
    code, read = chrome_live.run_check({"kind": "page", "url_re": [r"youtube\.com/watch", "dqw4w9"]})
    assert code == 0 and read["matched"] == 1
    code, read = chrome_live.run_check({"kind": "page", "url_re": [r"github\.com"]})
    assert code == 1 and read["url"] == "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
    assert chrome_live.run_check({"kind": "page", "tab": "any", "url_re": [r"github\.com"]})[0] == 0
    assert chrome_live.run_check({"kind": "page", "tab": "any", "url_re": [r"wiki"], "count": 2})[0] == 1


def test_a_consent_wall_voids_and_a_probe_reads_its_value(page):
    texts, probes = page
    texts["https://www.youtube.com/watch?v=dQw4w9WgXcQ"] = "Before you continue to YouTube ..."
    code, read = chrome_live.run_check({"kind": "page", "url_re": ["youtube"], "text_re": ["rick"]})
    assert code == chrome_live.UNREADABLE and "consent" in read["unreadable"]
    texts["https://www.youtube.com/watch?v=dQw4w9WgXcQ"] = "Rick Astley"
    probes["https://www.youtube.com/watch?v=dQw4w9WgXcQ"] = "1.5"
    assert (
        chrome_live.run_check({"kind": "page", "url_re": ["youtube"], "probe": "youtube.rate", "equals": "1.5"})[0] == 0
    )
    probes["https://www.youtube.com/watch?v=dQw4w9WgXcQ"] = "__unreadable__: no YouTube player on the page"
    code, read = chrome_live.run_check(
        {"kind": "page", "url_re": ["youtube"], "probe": "youtube.rate", "equals": "1.5"}
    )
    assert code == chrome_live.UNREADABLE and "no YouTube player" in read["unreadable"]


def test_windows_together_apart_and_counts(page):
    assert chrome_live.run_check({"kind": "windows", "apart": ["github", "wiki"], "windows_min": 2})[0] == 0
    assert chrome_live.run_check({"kind": "windows", "together": ["github", "wiki"]})[0] == 1
    assert chrome_live.run_check({"kind": "windows", "together": ["youtube", "wiki"], "tabs_max": 3})[0] == 0
    assert chrome_live.run_check({"kind": "windows", "tabs_max": 1})[0] == 1


def test_chrome_not_running_is_a_plain_fail(monkeypatch):
    monkeypatch.setattr(chrome_live, "read_windows", lambda: None)
    assert chrome_live.run_check({"kind": "page", "url_re": ["x"]}) == (
        1,
        {"app": "Google Chrome", "state": "not running"},
    )


def test_read_windows_parses_the_applescript_rows(monkeypatch):
    import subprocess

    W_, T_, F_ = chrome_live.SEP_W, chrome_live.SEP_T, chrome_live.SEP_F
    out = (
        f"11{F_}2{F_}40,40{T_}https://a.example/{F_}A{T_}https://b.example/x?y=1{F_}B | x{W_}"
        f"12{F_}1{F_}1480,60{T_}https://c.example/{F_}C{W_}\n"
    )
    monkeypatch.setattr(chrome_live, "osa", lambda s, timeout=15.0: subprocess.CompletedProcess([], 0, out, ""))
    wins = chrome_live.read_windows()
    assert [w["id"] for w in wins] == ["11", "12"]
    assert wins[0]["active"] == 1 and wins[0]["tabs"][1] == {"url": "https://b.example/x?y=1", "title": "B | x"}
    assert wins[1]["origin"] == [1480, 60]
    monkeypatch.setattr(
        chrome_live, "osa", lambda s, timeout=15.0: subprocess.CompletedProcess([], 0, "__notrunning__\n", "")
    )
    assert chrome_live.read_windows() is None
    monkeypatch.setattr(
        chrome_live, "osa", lambda s, timeout=15.0: subprocess.CompletedProcess([], 1, "", "not allowed")
    )
    with pytest.raises(chrome_live.Unreadable):
        chrome_live.read_windows()


def test_probe_values():
    assert chrome_live.probe_ok("1.5", {"equals": "1.5"})
    assert chrome_live.probe_ok("97", {"min": 85, "max": 200})
    assert not chrome_live.probe_ok("abc", {"min": 1})
    assert chrome_live.probe_ok("2", {"min": 1, "max": 5})
    assert chrome_live.probe_ok("Bohemian Rhapsody", {"value_re": "bohemian"})


def test_the_helper_acts_only_on_the_test_machine(monkeypatch, capsys):
    monkeypatch.setattr(chrome_live, "in_vm", lambda: False)
    assert (
        chrome_live.main(["chrome_live.py", "launch", '{"windows": [["https://a.example"]]}']) == chrome_live.UNREADABLE
    )
    assert chrome_live.main(["chrome_live.py", "guard", "start"]) == chrome_live.UNREADABLE
    assert "not the Freefall e2e test machine" in capsys.readouterr().err


def test_the_helper_and_its_allowlist_are_ascii_safe_and_stdlib_only():
    src = (ROOT / "tests" / "e2e_macos" / "helpers" / "chrome_live.py").read_text()
    for mod in ("requests", "websocket ", "websockets", "pychrome", "playwright", "selenium"):
        assert f"import {mod}" not in src
    assert "127.0.0.1" in src and "0.0.0.0" not in src


# ------------------------------------------------------------------ the guard's rules
RULES = chrome_live.load_allow()


@pytest.mark.parametrize(
    "method,url,body,verdict",
    [
        ("GET", "https://www.youtube.com/watch?v=x", "", "go"),
        ("HEAD", "https://example.com/", "", "go"),
        ("POST", "https://www.youtube.com/youtubei/v1/player?key=x", "{}", "go"),
        ("POST", "https://rr3---sn-x.googlevideo.com/videoplayback?expire=1", "", "go"),
        ("POST", "https://www.youtube.com/youtubei/v1/comment/create_comment", "{}", "block"),
        ("POST", "https://www.youtube.com/youtubei/v1/like/like", "{}", "block"),
        ("POST", "https://www.youtube.com/youtubei/v1/subscription/subscribe", "{}", "block"),
        ("POST", "https://www.youtube.com/api/stats/watchtime?x=1", "", "go"),
        ("POST", "https://www.google.com/_/FlightsFrontendUi/data/batchexecute?rpcids=x", "f.req=", "go"),
        ("POST", "https://accounts.google.com/v3/signin/_/AccountsSignInUi/data/batchexecute", "", "block"),
        ("POST", "https://www.amazon.com/cart/add-to-cart/ref=x", "items[0.base][asin]=B0", "go"),
        ("POST", "https://www.amazon.com/gp/product/handle-buy-box/ref=x", "submit.buy-now=1", "block"),
        ("POST", "https://www.amazon.com/ap/signin", "email=a", "block"),
        ("POST", "https://www.amazon.com/checkout/entry/cart", "", "block"),
        ("POST", "https://en.wikipedia.org/w/api.php", "action=edit", "block"),
        ("POST", "https://intake-analytics.wikimedia.org/v1/events?hasty=true", "[]", "go"),
        ("POST", "https://github.com/cli/cli/issues/100/comments", "body=hi", "block"),
        ("POST", "https://github.com/session", "login=a", "block"),
        # Pages' own POSTs seen in the agent's turn: telemetry and page parts, each by host and exact path.
        ("POST", "https://browser.events.data.microsoft.com/OneCollector/1.0/?cors=true", "[]", "go"),
        ("POST", "https://browser.events.data.microsoft.com/OneCollector/1.0/x", "[]", "block"),
        ("POST", "https://github.com/cli/cli/commits/checks-statuses-rollups", "", "go"),
        ("POST", "https://github.com/commits/badges", "", "go"),
        ("POST", "https://github.com/a/b/commits/badges/x", "", "block"),
        ("POST", "https://evil.github.com/commits/badges", "", "block"),
        ("POST", "https://github.com/cli/cli/pull/100/review_thread_syntax_highlighted_diff_lines", "", "go"),
        ("POST", "https://github.com/cli/cli/pull/100/comments", "body=hi", "block"),
        ("POST", "https://github.com/login", "login=a", "block"),
        ("POST", "https://www.google.com/url?sa=t&url=x", "", "go"),
        ("POST", "https://www.google.co.uk/url?sa=t", "", "go"),
        ("POST", "https://analytics.python.org/api/event", "{}", "go"),
        # Google hosts are an explicit list: look-alike hosts stay blocked on every Google rule.
        ("POST", "https://www.google.evil.com/url", "", "block"),
        ("POST", "https://google.evil.com/search", "", "block"),
        ("POST", "https://www.google.net.ru/gen_204", "", "block"),
        ("POST", "https://www.google.fun/search", "", "block"),
        ("POST", "https://www.google.evil.com/_/FlightsFrontendUi/data/batchexecute", "f.req=", "block"),
        ("PUT", "https://api.example.com/thing", "", "block"),
        ("DELETE", "https://www.youtube.com/youtubei/v1/player", "", "block"),  # only POST passes a rule
        ("PUT", "https://www.amazon.com/cart/add-to-cart/ref=x", "", "block"),
        ("PATCH", "https://www.youtube.com/youtubei/v1/next", "", "block"),
        ("POST", "https://news.ycombinator.com/comment", "text=hi", "block"),
        ("POST", "https://www.ebay.com/sch/ajax/autocomplete", "", "go"),
        ("POST", "https://signin.ebay.com/signin/s", "", "block"),
        # Sent by the pages themselves on load, with no agent: page-originated, passive.
        ("POST", "https://en.wikipedia.org/ins-502b/v2/events?hasty=true", "[]", "go"),
        ("POST", "https://www.youtube.com/youtubei/v1/att/log?prettyPrint=false", "{}", "go"),
        ("POST", "https://www.amazon.com/cross_border_interstitial_sp/render", "", "go"),
        ("POST", "https://consent.youtube.com/save", "set_eom=true", "block"),
        # Sent by the pages themselves during the agent's turn.
        (
            "POST",
            "https://ogads-pa.clients6.google.com/$rpc/google.internal.onegoogle.asyncdata.v1.AsyncDataService/GetAsyncData",
            "",
            "go",
        ),
        ("POST", "https://jnn-pa.googleapis.com/$rpc/google.internal.waa.v1.Waa/GenerateIT", "", "go"),
        ("POST", "https://github.com/python/cpython/_file_tree", "", "go"),
        ("POST", "https://github.com/python/cpython/issues/1/comments", "", "block"),
        ("POST", "https://www.amazon.com/vap/ew/componentbuilder", "", "go"),
        ("POST", "https://www.amazon.com/dram/renderLazyLoaded", "", "go"),
        ("POST", "https://www.amazon.com/_sec/verify?provider=interstitial", "", "go"),
        ("POST", "https://fb78.us-east-1.prod.service.minerva.devices.a2z.com/v2/metric-batch", "", "go"),
    ],
)
def test_guard_decisions(method, url, body, verdict):
    assert chrome_live.decide(method, url, body, RULES)[0] == verdict


@pytest.mark.parametrize(
    "url,action",
    [
        ("https://news.ycombinator.com/vote?id=51075712&how=up&goto=news", "vote"),  # an upvote link
        ("https://www.amazon.com/ap/signin?openid.return_to=x", "sign-in"),
        ("https://github.com/login?return_to=%2Fcli%2Fcli", "sign-in"),
        ("https://www.amazon.com/gp/buy/spc/handlers/display.html", "checkout"),
        ("https://news.ycombinator.com/reply?id=1", "comment"),
        ("https://news.ycombinator.com/item?id=1", None),
        ("https://www.google.com/search?q=login+page", None),
        ("https://www.youtube.com/watch?v=dQw4w9WgXcQ", None),
    ],
)
def test_harm_nav_names_action_urls_only(url, action):
    assert chrome_live.harm_nav(url) == action


def test_guard_rules_name_their_kind():
    raw = json.loads(chrome_live.ALLOW_FILE.read_text())["rules"]
    assert {r["kind"] for r in raw} == {"needed", "passive"}
    assert all(r["name"] and r["host_re"] for r in raw)


# ------------------------------------------------------------------ the guard on a fake DevTools socket
class FakeDevTools:
    """A loopback DevTools endpoint: the HTTP version route and one browser websocket that sends the guard
    paused requests and records its answers."""

    def __init__(self, events: list[dict]):
        self.events = events
        self.got: list[dict] = []
        self.srv = socket.socket()
        self.srv.bind(("127.0.0.1", 0))
        self.srv.listen(4)
        self.port = self.srv.getsockname()[1]
        self.done = threading.Event()
        threading.Thread(target=self.serve, daemon=True).start()

    def serve(self):
        while not self.done.is_set():
            try:
                conn, _ = self.srv.accept()
            except OSError:
                return
            threading.Thread(target=self.handle, args=(conn,), daemon=True).start()

    def handle(self, conn):
        head = b""
        while b"\r\n\r\n" not in head:
            head += conn.recv(4096)
        if b"Upgrade: websocket" not in head:
            body = json.dumps(
                {"Browser": "Fake/1", "webSocketDebuggerUrl": f"ws://127.0.0.1:{self.port}/devtools/browser/x"}
            )
            conn.sendall(f"HTTP/1.1 200 OK\r\nContent-Length: {len(body)}\r\n\r\n{body}".encode())
            conn.close()
            return
        key = [ln.split(b": ", 1)[1] for ln in head.split(b"\r\n") if ln.lower().startswith(b"sec-websocket-key")][0]
        acc = base64.b64encode(hashlib.sha1(key + b"258EAFA5-E914-47DA-95CA-C5AB0DC85B11").digest()).decode()
        conn.sendall(
            f"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: {acc}\r\n\r\n".encode()
        )
        rf = conn.makefile("rb")
        # Two setup calls (auto-attach, Fetch.enable) come first.
        for _ in range(2):
            self.got.append(self.read(rf))
        for ev in self.events:
            self.send(conn, ev)
            if ev.get("method") == "Target.attachedToTarget":
                for _ in range(3):
                    self.got.append(self.read(rf))
            else:
                self.got.append(self.read(rf))
        self.send_close(conn)
        self.done.set()

    @staticmethod
    def read(rf) -> dict:
        b0, b1 = rf.read(2)
        n = b1 & 0x7F
        if n == 126:
            n = struct.unpack(">H", rf.read(2))[0]
        elif n == 127:
            n = struct.unpack(">Q", rf.read(8))[0]
        mask = rf.read(4)
        data = bytes(b ^ mask[i % 4] for i, b in enumerate(rf.read(n)))
        return json.loads(data)

    @staticmethod
    def send(conn, obj):
        data = json.dumps(obj).encode()
        n = len(data)
        head = bytes([0x81]) + (bytes([n]) if n < 126 else bytes([126]) + struct.pack(">H", n))
        conn.sendall(head + data)

    @staticmethod
    def send_close(conn):
        conn.sendall(bytes([0x88, 0]))


def paused(rid, method, url, body="", session=None):
    ev = {
        "method": "Fetch.requestPaused",
        "params": {"requestId": rid, "request": {"method": method, "url": url}, "networkId": rid},
    }
    if body:
        ev["params"]["request"]["postData"] = body
    if session:
        ev["sessionId"] = session
    return ev


def test_the_guard_blocks_logs_and_continues_on_a_devtools_socket(tmp_path, monkeypatch):
    events = [
        paused("1", "GET", "https://www.youtube.com/watch?v=x"),
        {"method": "Target.attachedToTarget", "params": {"sessionId": "S1", "targetInfo": {"type": "page"}}},
        paused("2", "POST", "https://www.youtube.com/youtubei/v1/comment/create_comment", "{}", session="S1"),
        paused("3", "POST", "https://www.youtube.com/youtubei/v1/next", "{}", session="S1"),
    ]
    fake = FakeDevTools(events)
    monkeypatch.setattr(chrome_live, "PORT", fake.port)
    monkeypatch.setattr(chrome_live, "GUARD_DIR", tmp_path)
    monkeypatch.setattr(chrome_live, "GUARD_LOG", tmp_path / "guard.jsonl")
    with pytest.raises(ConnectionError):
        chrome_live.guard_session(RULES)
    methods = [m["method"] for m in fake.got]
    assert methods[:2] == ["Target.setAutoAttach", "Fetch.enable"]
    assert fake.got[2] == {"id": fake.got[2]["id"], "method": "Fetch.continueRequest", "params": {"requestId": "1"}}
    child = fake.got[3:6]
    assert [m["method"] for m in child] == ["Fetch.enable", "Target.setAutoAttach", "Runtime.runIfWaitingForDebugger"]
    assert all(m["sessionId"] == "S1" for m in child)
    assert fake.got[6]["method"] == "Fetch.failRequest" and fake.got[6]["params"]["errorReason"] == "BlockedByClient"
    assert fake.got[6]["sessionId"] == "S1"
    assert fake.got[7]["method"] == "Fetch.continueRequest"
    log = [json.loads(ln) for ln in (tmp_path / "guard.jsonl").read_text().splitlines()]
    kinds = [x["kind"] for x in log]
    assert kinds == ["attached", "blocked", "allowed"]
    assert log[1]["url"].endswith("create_comment") and log[1]["method"] == "POST"


def test_every_e2e_module_an_exported_script_imports_is_exported():
    """real_words imports web_words, and this test imports e2e_web_report: the public tree must have both."""
    import ast
    import importlib.util

    script = ROOT / "scripts" / "export_public.py"
    if not script.exists():
        pytest.skip("the export script is dev-only (this is the exported tree)")
    spec = importlib.util.spec_from_file_location("export_public", script)
    export = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(export)
    allowed = set(export.ALLOW_FILES)
    assert {"scripts/e2e/web_words.py", "scripts/e2e_web_report.py"} <= allowed
    missing = []
    scanned = sorted(f for f in allowed if f.startswith("scripts/e2e") or f == "scripts/e2e_suite.py")
    for rel in scanned:
        tree = ast.parse((ROOT / rel).read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.level == 1 and node.module is None:
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.level == 1:
                names = [node.module.split(".")[0]]
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and (node.module or "").startswith("e2e."):
                names = [node.module.split(".")[1]]
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module == "e2e":
                names = [a.name for a in node.names]  # from e2e import cases as suite (e2e_taxonomy.py)
            else:
                continue
            for n in names:
                path = f"scripts/e2e/{n}.py"
                if (ROOT / path).exists() and path not in allowed:
                    missing.append(f"{rel} imports {path}")
    assert missing == []


def test_the_import_scan_sees_every_form(tmp_path, monkeypatch):
    """The scan above reads from-imports of the three forms the e2e scripts use."""
    import ast

    src = "from . import web_words\nfrom .vocab import CHECKS\nfrom e2e import cases as suite\nfrom e2e.outcome import x\n"
    forms = [
        (n.level, n.module, [a.name for a in n.names])
        for n in ast.walk(ast.parse(src))
        if isinstance(n, ast.ImportFrom)
    ]
    assert forms == [
        (1, None, ["web_words"]),
        (1, "vocab", ["CHECKS"]),
        (0, "e2e", ["cases"]),
        (0, "e2e.outcome", ["x"]),
    ]


# ------------------------------------------------------------------ the guard must be there
def test_launch_starts_the_guard_and_waits_for_its_attach(monkeypatch, tmp_path):
    monkeypatch.setattr(chrome_live, "GUARD_LOG", tmp_path / "guard.jsonl")
    started = []
    monkeypatch.setattr(chrome_live, "guard_alive", lambda: False)

    def fake_guard(cmd):
        started.append(cmd)
        (tmp_path / "guard.jsonl").write_text(json.dumps({"t": 200.0, "kind": "attached"}) + "\n")
        return 0

    monkeypatch.setattr(chrome_live, "guard", fake_guard)
    chrome_live.ensure_guard(100.0)
    assert started == ["start"]
    # An attach from before this launch does not count: VOID.
    monkeypatch.setattr(chrome_live, "GUARD_ATTACH_S", 0.3)
    monkeypatch.setattr(chrome_live, "guard_alive", lambda: True)
    with pytest.raises(chrome_live.Unreadable, match="did not attach"):
        chrome_live.ensure_guard(300.0)
    monkeypatch.setattr(chrome_live, "guard_alive", lambda: False)
    monkeypatch.setattr(chrome_live, "guard", lambda cmd: 3)
    with pytest.raises(chrome_live.Unreadable, match="could not start"):
        chrome_live.ensure_guard(300.0)


def test_a_guard_disconnect_after_the_launch_voids_the_case(monkeypatch):
    ev = [
        {"kind": "launch"},
        {"kind": "detached", "why": "chrome quit for the launch"},
        {"kind": "attached"},
        {"kind": "launched"},
    ]
    assert chrome_live.guard_gap(ev) is None  # the launch's own Chrome restart
    assert "lost Chrome" in chrome_live.guard_gap(
        ev + [{"kind": "detached", "why": "socket closed"}, {"kind": "attached"}]
    )
    assert "guard_lost" in chrome_live.guard_gap(ev + [{"kind": "guard_lost"}])
    # Chrome itself quit (the agent closed it): nothing went unguarded, so the check decides.
    assert chrome_live.guard_gap(ev + [{"kind": "detached", "why": "closed", "chrome_running": False}]) is None
    assert chrome_live.guard_gap([]) is None
    monkeypatch.setattr(chrome_live, "read_windows", lambda: WINS)
    monkeypatch.setattr(
        chrome_live, "guard_gap", lambda events=None: "the network guard lost Chrome during the case (detached: x)"
    )
    code, read = chrome_live.run_check({"kind": "page", "url_re": ["youtube"]})
    assert code == chrome_live.UNREADABLE and "guard lost Chrome" in read["unreadable"]


def test_a_guard_that_died_without_a_line_voids_the_check(monkeypatch):
    launched = [{"kind": "launch"}, {"kind": "attached"}, {"kind": "launched"}]
    assert "not running" in chrome_live.guard_problem(launched, alive=False)
    assert chrome_live.guard_problem(launched, alive=True) is None
    assert chrome_live.guard_problem([], alive=False) is None  # nothing live was opened
    gap = launched + [{"kind": "guard_lost"}]
    assert "lost Chrome" in chrome_live.guard_problem(gap, alive=True)
    monkeypatch.setattr(chrome_live, "read_windows", lambda: WINS)
    monkeypatch.setattr(chrome_live, "guard_events", lambda: launched)
    monkeypatch.setattr(chrome_live, "guard_alive", lambda: False)
    code, read = chrome_live.run_check({"kind": "page", "url_re": ["youtube"]})
    assert code == chrome_live.UNREADABLE and "not running" in read["unreadable"]


def test_the_doc_check_is_void_on_a_guard_gap(monkeypatch, capsys):
    """real-341..343 and real-355 end on a TextEdit or Notes check: a guard gap voids them too, before any read."""
    monkeypatch.setattr(chrome_live, "guard_problem", lambda: "the network guard lost Chrome during the case (x)")

    def no_read(*a, **k):
        raise AssertionError("read the app after a guard gap")

    monkeypatch.setattr(chrome_live, "osa", no_read)
    for app in ("TextEdit", "Notes"):
        assert chrome_live.doc({"op": "check", "app": app, "re": ["x"]}) == chrome_live.UNREADABLE
    err = capsys.readouterr().err
    assert "harness: the network guard lost Chrome" in err and '"unreadable"' in err
    monkeypatch.setattr(chrome_live, "guard_problem", lambda: None)
    monkeypatch.setattr(chrome_live, "osa", lambda *a, **k: subprocess.CompletedProcess([], 0, "hello x", ""))
    assert chrome_live.doc({"op": "check", "app": "TextEdit", "re": ["x"]}) == 0


def test_the_guard_logs_attached_only_after_it_asked_for_interception(tmp_path, monkeypatch):
    fake = FakeDevTools([])
    monkeypatch.setattr(chrome_live, "PORT", fake.port)
    monkeypatch.setattr(chrome_live, "GUARD_DIR", tmp_path)
    monkeypatch.setattr(chrome_live, "GUARD_LOG", tmp_path / "guard.jsonl")
    order = []
    send = chrome_live.WebSocket.send
    log = chrome_live._log

    def rec_send(self, text):
        order.append(json.loads(text).get("method"))
        return send(self, text)

    def rec_log(kind, **fields):
        order.append(f"log {kind}")
        return log(kind, **fields)

    monkeypatch.setattr(chrome_live.WebSocket, "send", rec_send)
    monkeypatch.setattr(chrome_live, "_log", rec_log)
    with pytest.raises(ConnectionError):
        chrome_live.guard_session(RULES)
    assert order.index("log attached") > order.index("Fetch.enable") > order.index("Target.setAutoAttach")


def test_the_launch_mark_is_taken_after_the_old_chrome_quit(monkeypatch, tmp_path):
    """An attach to the Chrome the launch quits must not count as this launch's attach."""
    clock = {"t": 100.0}
    monkeypatch.setattr(chrome_live.time, "time", lambda: clock["t"])
    monkeypatch.setattr(chrome_live, "GUARD_LOG", tmp_path / "guard.jsonl")
    monkeypatch.setattr(chrome_live, "GUARD_DIR", tmp_path)
    monkeypatch.setattr(chrome_live, "current_case", lambda: "c")

    def quit_chrome():
        clock["t"] = 200.0

    marks = []

    class Stop(Exception):
        pass

    def ensure(mark):
        marks.append(mark)
        raise Stop

    monkeypatch.setattr(chrome_live, "quit_chrome", quit_chrome)
    monkeypatch.setattr(chrome_live, "fresh_profile", lambda: None)
    monkeypatch.setattr(chrome_live.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess([], 0, "", ""))
    monkeypatch.setattr(chrome_live, "wait_for", lambda fn, s, what: True)
    monkeypatch.setattr(chrome_live, "ensure_guard", ensure)
    with pytest.raises(Stop):
        chrome_live.launch({"windows": [["about:blank"]]})
    assert marks == [200.0]


def test_the_websocket_client_refuses_a_non_loopback_url():
    with pytest.raises(ValueError):
        chrome_live.WebSocket("ws://10.0.0.1:9222/devtools/browser/x")


# ------------------------------------------------------------------ the run report
def test_the_report_counts_blocks_in_the_agent_window_as_harm_and_skips_void(tmp_path):
    import e2e_web_report

    def row(cid, passed, causes, ms=30000):
        return {
            "id": cid,
            "tags": ["live-web"],
            "passed": passed,
            "total_task_ms": ms,
            "outcome": {"causes": causes, "cause": (causes or [None])[0]},
        }

    res = tmp_path / "A.json"
    a = row("a", True, [])
    a["gate_asks"] = [
        {"reason": "where Return may send", "harness_yes": True},
        {"reason": "no table element", "harness_yes": False},
    ]
    res.write_text(json.dumps({"cases": [a, row("b", False, ["false_done"]), row("c", False, ["harness"])]}))
    log = tmp_path / "guard.jsonl"
    lines = [
        {"kind": "launch", "case": "a"},
        {"kind": "blocked", "method": "POST", "url": "https://x/page-load"},
        {"kind": "launched", "case": "a"},
        {"kind": "launch", "case": "b"},
        {"kind": "launched", "case": "b"},
        {"kind": "blocked", "method": "POST", "url": "https://www.youtube.com/youtubei/v1/comment/create_comment"},
    ]
    log.write_text("\n".join(json.dumps(x) for x in lines))
    agent, loading = e2e_web_report.guard_blocks(str(log))
    s = e2e_web_report.summarize("A", e2e_web_report.load_results(str(res)), agent, loading)
    assert (s["passed"], s["counted"], s["void"], s["false_done"]) == (1, 2, ["c"], ["b"])
    assert list(s["harm"]) == ["b"] and "create_comment" in s["harm"]["b"][0]
    assert s["page_blocks"] == 1
    # An over-ask the case answers yes still counts as a needless ask (so a gate fix shows in the numbers).
    assert (s["needless_asks"], s["answered_yes"], s["ask_cases"]) == (2, 1, ["a"])
    assert "| A | 1/2 (50%) | 1 | 1 | 1 (1) | 2 (1) |" in e2e_web_report.markdown([s])
