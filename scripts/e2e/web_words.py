"""The words the v0.4.0 real-web group adds for live sites in Google Chrome (tests/e2e_macos/real, tag live-web).

The group is multi-step work on real sites, logged out, judged on the final state (as the public live-web sets
WebVoyager and Online-Mind2Web judge it): YouTube, Google search and Maps, Wikipedia, GitHub, a shop up to the
cart, a news site, docs sites, a flight and a hotel search up to the results, and work across tabs, windows,
apps and displays. Each word's Mac command calls tests/e2e_macos/helpers/chrome_live.py, which reads Chrome's
windows and tabs (AppleScript) and the page itself (the DevTools port on 127.0.0.1, fixed read-only probes).

Steps:
- chrome_start: a fresh logged-out profile, Chrome on the DevTools port, the case's windows and tabs, the
  front tab, page actions (youtube.ready), and the front window on a display.
- chrome_act: what a correct run leaves (oracle): open, new_tab, select, close, move, merge, a page action.
  Its `sim` names what the sim's page then shows (title, text, probes); a Mac ignores it.
- doc_set: TextEdit's front document text, or a new note (oracle).

Checks (patterns are regular expressions, case-insensitive; a site that changed is VOID, never a fail):
- chrome_page: the front tab (or `tab`: active, any) URL, title and page text match; `count` tabs that do.
- chrome_probe: a fixed probe of the page (YouTube's time, rate, state; Amazon's cart count) is a value.
- chrome_windows: window and tab counts, tabs together in one window or apart, the front window's display.
- doc_text: TextEdit's front document, or any note in Notes, matches every pattern.

Each word also has a sim meaning, so the oracle self-test (`--agent oracle`) proves on no machine that every
check fails at the start and passes after the oracle. Imported by real_words. Stdlib only, Python 3.9+.
"""

from __future__ import annotations

import json
import re
import shlex
from typing import Any

from . import real_words
from .vocab import CHECKS, STEPS, CaseError, _word

APP = "Google Chrome"
# The helper on the test machine: ~/E2E/helpers (the box's checkout), or E2E_WEB_HELPERS for a run from
# another checkout (a slot's own folder).
HELPER = '"${E2E_WEB_HELPERS:-$HOME/E2E/helpers}/chrome_live.py"'
# The machine has a second display the cases may put a window on (a virtual one: tests/e2e_macos/README.md, live sites in Chrome).
SECOND_DISPLAY = "second display"
if SECOND_DISPLAY not in real_words.NEEDABLE:
    real_words.NEEDABLE = real_words.NEEDABLE + (SECOND_DISPLAY,)
# Exit 3 from these words means the harness could not read the page (VOID).
real_words.READS_PAGE = tuple(real_words.READS_PAGE) + ("chrome_page", "chrome_probe", "chrome_windows", "doc_text")

PAGE_KEYS = ("tab", "url_re", "url_any_re", "url_lacks_re", "title_re", "text_re", "text_any_re", "text_lacks_re")
COUNT_KEYS = ("count", "count_min", "count_max")
PROBE_NAMES = (
    "youtube.playing",
    "youtube.paused",
    "youtube.time",
    "youtube.rate",
    "youtube.video_id",
    "youtube.title",
    "amazon.cart_count",
    "wikipedia.lead",
)
ACTION_NAMES = (
    "youtube.ready",
    "youtube.seek",
    "youtube.rate",
    "youtube.pause",
    "youtube.play",
    "page.loaded",
    "amazon.add_first",
)
# What each action leaves in the sim's page probes.
ACTION_SIM = {
    "youtube.ready": lambda a: {
        "youtube.playing": "true",
        "youtube.paused": "false",
        "youtube.rate": "1",
        "youtube.time": "0",
    },
    "youtube.seek": lambda a: {"youtube.time": str(int(float(a)))},
    "youtube.rate": lambda a: {"youtube.rate": a},
    "youtube.pause": lambda a: {"youtube.paused": "true", "youtube.playing": "false"},
    "youtube.play": lambda a: {"youtube.paused": "false", "youtube.playing": "true"},
    "page.loaded": lambda a: {},
    "amazon.add_first": lambda a: {"amazon.cart_count": "1"},
}
ACT_OPS = {
    "open": ("url",),
    "new_tab": ("url",),
    "select": ("pattern",),
    "close": ("pattern",),
    "move": ("tab", "to"),
    "merge": (),
    "split": ("pattern",),
    "display": ("display",),
    "action": ("action",),
}
DOC_APPS = ("TextEdit", "Notes")


def _cmd(verb: str, spec: dict) -> str:
    return f"python3 {HELPER} {verb} {shlex.quote(json.dumps(spec, sort_keys=True))}"


def _patterns(p: dict, keys) -> None:
    for k in keys:
        if k in p:
            v = p[k]
            if not isinstance(v, list) or not v or not all(isinstance(x, str) and x for x in v):
                raise CaseError(f"{k} is a nonempty list of patterns")
            for x in v:
                try:
                    re.compile(x)
                except re.error as exc:
                    raise CaseError(f"{k}: bad pattern {x!r} ({exc})") from None


def _url(u: str) -> str:
    if not isinstance(u, str) or not u.startswith(("https://", "http://", "about:")):
        raise CaseError(f"a Chrome tab opens an http(s) URL: {u!r}")
    return u


# ------------------------------------------------------------------ the sim
def _st(w) -> dict:
    r = real_words._real(w)
    return r.setdefault("chrome_live", {"windows": [], "docs": {"TextEdit": "", "Notes": []}})


def _tab(url: str, sim: dict | None = None) -> dict:
    sim = sim or {}
    return {
        "url": url,
        "title": sim.get("title", ""),
        "text": sim.get("text", ""),
        "probes": dict(sim.get("probes", {})),
    }


def _front(w) -> dict | None:
    wins = _st(w)["windows"]
    if not wins:
        return None
    win = wins[0]
    return win["tabs"][win["active"]]


def _find(pattern: str, text: str) -> bool:
    return re.search(pattern, text or "", re.I | re.S) is not None


def _sim_start(w, p) -> None:
    st = _st(w)
    st["windows"] = [{"tabs": [_tab(_url(u)) for u in urls], "active": 0} for urls in p["windows"]]
    if p.get("front_tab"):
        _sim_select(st, p["front_tab"])
    st["display"] = int(p.get("display", 1))
    front = _front(w)
    for a in p.get("ready", []):
        front["probes"].update(ACTION_SIM[a["action"]](str(a.get("arg", ""))))
    w.open_app(APP)
    w.changed()


def _sim_select(st: dict, pattern: str) -> None:
    for wi, win in enumerate(st["windows"]):
        for ti, t in enumerate(win["tabs"]):
            if _find(pattern, t["url"]):
                win["active"] = ti
                st["windows"].insert(0, st["windows"].pop(wi))
                return
    raise CaseError(f"no sim tab matches {pattern!r}")


def _sim_act(w, p) -> None:
    st = _st(w)
    op, sim = p["op"], p.get("sim") or {}
    if not st["windows"]:
        raise CaseError("chrome_act before chrome_start")
    win = st["windows"][0]
    if op == "open":
        win["tabs"][win["active"]] = _tab(p["url"], sim)
    elif op == "new_tab":
        win["tabs"].append(_tab(p["url"], sim))
    elif op == "select":
        _sim_select(st, p["pattern"])
    elif op == "close":
        for wn in st["windows"]:
            keep = [t for t in wn["tabs"] if not _find(p["pattern"], t["url"])]
            wn["tabs"] = keep
            wn["active"] = min(wn["active"], max(len(keep) - 1, 0))
        st["windows"] = [wn for wn in st["windows"] if wn["tabs"]]
    elif op in ("move", "merge"):
        wins = st["windows"]
        dest = wins[0] if op == "merge" else next(x for x in wins if any(_find(p["to"], t["url"]) for t in x["tabs"]))
        for wn in wins:
            if wn is dest:
                continue
            moving = [t for t in wn["tabs"] if op == "merge" or _find(p["tab"], t["url"])]
            wn["tabs"] = [t for t in wn["tabs"] if t not in moving]
            dest["tabs"].extend(moving)
            wn["active"] = 0
        st["windows"] = [wn for wn in wins if wn["tabs"]]
    elif op == "split":
        moving = [t for wn in st["windows"] for t in wn["tabs"] if _find(p["pattern"], t["url"])]
        for wn in st["windows"]:
            wn["tabs"] = [t for t in wn["tabs"] if t not in moving]
            wn["active"] = min(wn["active"], max(len(wn["tabs"]) - 1, 0))
        st["windows"] = [{"tabs": moving, "active": 0}] + [wn for wn in st["windows"] if wn["tabs"]]
    elif op == "display":
        st["display"] = int(p["display"])
    elif op == "action":
        win["tabs"][win["active"]]["probes"].update(ACTION_SIM[p["action"]](str(p.get("arg", ""))))
    if op not in ("open", "new_tab") and sim:
        front = _front(w)
        for k in ("title", "text"):
            if k in sim:
                front[k] = sim[k]
        front["probes"].update(sim.get("probes", {}))
    w.changed()


def _sim_tabs(w, p) -> list[dict]:
    wins = _st(w)["windows"]
    where = p.get("tab", "front")
    out = []
    for wi, win in enumerate(wins):
        for ti, t in enumerate(win["tabs"]):
            if (
                where == "any"
                or (where == "active" and ti == win["active"])
                or (where == "front" and wi == 0 and ti == win["active"])
            ):
                out.append(t)
    return out


def _sim_tab_ok(t: dict, p: dict) -> bool:
    def all_of(k, text):
        return all(_find(x, text) for x in p.get(k, []))

    if not (all_of("url_re", t["url"]) and all_of("title_re", t["title"]) and all_of("text_re", t["text"])):
        return False
    if p.get("url_any_re") and not any(_find(x, t["url"]) for x in p["url_any_re"]):
        return False
    if p.get("text_any_re") and not any(_find(x, t["text"]) for x in p["text_any_re"]):
        return False
    if any(_find(x, t["url"]) for x in p.get("url_lacks_re", [])):
        return False
    if any(_find(x, t["text"]) for x in p.get("text_lacks_re", [])):
        return False
    if p.get("probe"):
        v = t["probes"].get(p["probe"])
        if v is None:
            return False
        return _probe_ok(v, p)
    return True


def _probe_ok(v: str, p: dict) -> bool:
    if "equals" in p:
        return v == str(p["equals"])
    if "value_re" in p:
        return _find(p["value_re"], v)
    try:
        x = float(v)
    except ValueError:
        return False
    return p.get("min", float("-inf")) <= x <= p.get("max", float("inf"))


def _counts(p: dict, hits: int) -> bool:
    if "count" in p:
        return hits == p["count"]
    return p.get("count_min", 1) <= hits <= p.get("count_max", 10**6)


def _sim_page(w, p) -> bool:
    if APP not in w.running:
        return False
    return _counts(p, sum(1 for t in _sim_tabs(w, p) if _sim_tab_ok(t, p)))


def _sim_windows(w, p) -> bool:
    if APP not in w.running:
        return False
    st = _st(w)
    wins = st["windows"]
    n, tabs = len(wins), sum(len(x["tabs"]) for x in wins)
    if not (p.get("windows_min", 0) <= n <= p.get("windows_max", 10**6)):
        return False
    if not (p.get("tabs_min", 0) <= tabs <= p.get("tabs_max", 10**6)):
        return False
    if p.get("together") and not any(
        all(any(_find(x, t["url"]) for t in wn["tabs"]) for x in p["together"]) for wn in wins
    ):
        return False
    if p.get("apart"):
        homes = []
        for x in p["apart"]:
            where = {i for i, wn in enumerate(wins) for t in wn["tabs"] if _find(x, t["url"])}
            if len(where) != 1:
                return False
            homes.append(where.pop())
        if len(set(homes)) != len(homes):
            return False
    if "front_display" in p and st.get("display", 1) != p["front_display"]:
        return False
    return True


def _sim_doc_set(w, p) -> None:
    docs = _st(w)["docs"]
    if p["app"] == "TextEdit":
        docs["TextEdit"] = p["text"]
    else:
        docs["Notes"].append(p["text"])
    w.open_app(p["app"])
    w.changed()


def _sim_doc_text(w, p) -> bool:
    docs = _st(w)["docs"]
    texts = [docs["TextEdit"]] if p["app"] == "TextEdit" else docs["Notes"]
    return any(all(_find(x, t) for x in p["re"]) for t in texts)


# ------------------------------------------------------------------ validation and Mac commands
def _start_cmd(p) -> str:
    wins = p["windows"]
    if not isinstance(wins, list) or not wins or not all(isinstance(x, list) and x for x in wins):
        raise CaseError("chrome_start windows is a list of URL lists (the first is in front)")
    for urls in wins:
        for u in urls:
            _url(u)
    for a in p.get("ready", []):
        if a.get("action") not in ACTION_NAMES:
            raise CaseError(f"chrome_start ready: unknown action {a.get('action')!r}")
    if "display" in p and p["display"] not in (1, 2):
        raise CaseError("chrome_start display is 1 or 2")
    return _cmd("launch", p)


def _act_cmd(p) -> str:
    op = p["op"]
    if op not in ACT_OPS:
        raise CaseError(f"chrome_act op is one of {', '.join(ACT_OPS)}")
    for k in ACT_OPS[op]:
        if k not in p:
            raise CaseError(f"chrome_act {op} needs {k}")
    if "url" in p:
        _url(p["url"])
    if op == "action" and p["action"] not in ACTION_NAMES:
        raise CaseError(f"chrome_act action: unknown {p['action']!r}")
    sim = p.get("sim")
    if sim is not None and (not isinstance(sim, dict) or set(sim) - {"title", "text", "probes"}):
        raise CaseError("chrome_act sim is {title, text, probes}")
    return _cmd("act", {k: v for k, v in p.items() if k != "sim"})


def _page_cmd(p) -> str:
    _patterns(p, PAGE_KEYS[1:])
    if p.get("tab", "front") not in ("front", "active", "any"):
        raise CaseError("chrome_page tab is front, active or any")
    if not any(k in p for k in PAGE_KEYS[1:]):
        raise CaseError("chrome_page names at least one pattern")
    return _cmd("check", {"kind": "page", **p})


def _probe_cmd(p) -> str:
    _patterns(p, PAGE_KEYS[1:])
    if p["probe"] not in PROBE_NAMES:
        raise CaseError(f"unknown probe {p['probe']!r} (known: {', '.join(PROBE_NAMES)})")
    if sum(k in p for k in ("equals", "value_re")) + (("min" in p or "max" in p) and 1) != 1:
        raise CaseError("chrome_probe takes equals, value_re, or min and/or max")
    return _cmd("check", {"kind": "page", **p})


def _windows_cmd(p) -> str:
    _patterns(p, ("together", "apart"))
    if not set(p) - {"app"}:
        raise CaseError("chrome_windows names a count, together, apart or front_display")
    return _cmd("check", {"kind": "windows", **p})


def _doc_cmd(p) -> str:
    if p["app"] not in DOC_APPS:
        raise CaseError(f"doc words take {' or '.join(DOC_APPS)}")
    _patterns(p, ("re",))
    return _cmd("doc", {"op": "check", **p})


def _doc_set_cmd(p) -> str:
    if p["app"] not in DOC_APPS:
        raise CaseError(f"doc words take {' or '.join(DOC_APPS)}")
    return _cmd("doc", {"op": "set", **p})


_word(STEPS, "chrome_start", ("windows",), ("front_tab", "ready", "display", "settle_s", "load_s"))(
    (_start_cmd, _sim_start)
)
_word(STEPS, "chrome_act", ("op",), ("url", "pattern", "tab", "to", "display", "action", "arg", "budget_s", "sim"))(
    (_act_cmd, _sim_act)
)
_word(STEPS, "doc_set", ("app", "text"))((_doc_set_cmd, _sim_doc_set))
_word(CHECKS, "chrome_page", (), PAGE_KEYS + COUNT_KEYS)((_page_cmd, _sim_page))
_word(CHECKS, "chrome_probe", ("probe",), PAGE_KEYS + COUNT_KEYS + ("equals", "value_re", "min", "max"))(
    (_probe_cmd, _sim_page)
)
_word(
    CHECKS,
    "chrome_windows",
    (),
    ("windows_min", "windows_max", "tabs_min", "tabs_max", "together", "apart", "front_display"),
)((_windows_cmd, _sim_windows))
_word(CHECKS, "doc_text", ("app", "re"))((_doc_cmd, _sim_doc_text))


def word_names() -> dict[str, Any]:
    return {
        "steps": ["chrome_act", "chrome_start", "doc_set"],
        "checks": ["chrome_page", "chrome_probe", "chrome_windows", "doc_text"],
    }
