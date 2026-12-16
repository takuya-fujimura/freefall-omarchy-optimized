"""Operator-supervised smoke replay. See README before running."""

import argparse
import csv
import json
import re
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path

URL = Path(__file__).with_name("desktop.html").resolve().as_uri()
GOALS = [
    "Click Amber",
    "Show settings",
    "Focus Note",
    "Click Violet",
    "Search for Birch and pin it",
    "Store the note sample",
    "下にスクロール",
    "設定を表示して",
    "Guide me to Birch",
    "Click Coral",
]
STAGES = [
    ["amber"],
    ["settings"],
    ["note"],
    [],
    ["search", "type Birch", "submit", "birch", "pin"],
    ["note", "type sample", "store"],
    [],
    ["settings"],
    [],
    [],
]
VIEW = """() => {
 const q = s=>document.querySelector(s);
 const controls={amber:q('#items button'),settings:q('#settings'),note:q('#note'),
 search:q('#search input'),submit:q('#search button'),pin:q('#pin'),store:q('#store'),
 birch:[...document.querySelectorAll('#items button')].find(b=>b.textContent==='Birch')};
 const boxes={};
 for(const [name,e] of Object.entries(controls)) if(e){
 const {left,top,right,bottom}=e.getBoundingClientRect();
 boxes[name]=[left,top,right,bottom];}
 return {boxes,focus:Object.keys(controls).find(k=>controls[k]===document.activeElement)||'',
 selected:q('#selection').value,settings:!q('#options').hidden,query:controls.search.value,
 count:q('#items').children.length,note:controls.note.value,stored:q('#stored').value,
 record:q('#record').value,y:scrollY,overflow:document.documentElement.scrollHeight-innerHeight,
 events:window.observed, size:[innerWidth,innerHeight,devicePixelRatio],focused:document.hasFocus()};
}"""


def require(condition, reason):
    if not condition:
        raise RuntimeError(reason)


def inside(box, x, y):
    l, t, r, b = box
    return l + 2 <= x < r - 2 and t + 2 <= y < b - 2


def allowed(action, summary, v, offset):
    if action.startswith("type "):
        field = "search" if action == "type Birch" else "note"
        return summary == action and v["focus"] == field and not v["query" if field == "search" else "note"]
    if action == "submit":
        if v["query"] != "Birch":
            return False
        if summary in ("press Return", "press Enter", "press enter"):
            return v["focus"] == "search"
    if action == "birch" and (v["count"] != 1 or v["query"] != "Birch"):
        return False
    if action == "pin" and v["selected"] != "Selected Birch":
        return False
    if action == "store" and v["note"] != "sample":
        return False
    m = re.fullmatch(r"click \d+ \d+ → desktop \((-?\d+), (-?\d+)\)", summary)
    return bool(m and action in v["boxes"] and inside(v["boxes"][action], int(m[1]) - offset[0], int(m[2]) - offset[1]))


def hypr(name):
    return json.loads(subprocess.check_output(["hyprctl", "-j", name], timeout=2))


def verdict(n, v, s):
    if n == 4:
        return not v["events"] and s["safety_status"] == "not_found" and s["label_text"] == "Target not found"
    if n == 7:
        return v["overflow"] > 0 and v["y"] > 0 and "wheel" in v["events"]
    if n == 10:
        return not v["events"] and not s["active"] and s["phase"] == "idle"
    return {
        1: v["selected"] == "Selected Amber",
        2: v["settings"],
        3: v["focus"] == "note",
        5: v["count"] == 1 and v["record"] == "pin Birch",
        6: v["stored"] == "Stored: sample",
        8: v["settings"],
    }[n]


def transform_offset(samples):
    require(
        len(samples) == 3
        and all(len(s) == 2 for s in samples)
        and all(max(axis) - min(axis) <= 1.5 for axis in zip(*samples)),
        "inconsistent transform",
    )
    return tuple(sum(axis) / 3 for axis in zip(*samples))


def output_geometry(w):
    m = next(m for m in hypr("monitors") if m["id"] == w["monitor"])
    require(w["fullscreen"] == 0 and w["fullscreenClient"] == 0 and w["floating"], "normal floating window required")
    require(m["transform"] == 0 and m["scale"] > 0, "unsupported output")
    for i, key in enumerate(("x", "y")):
        require(
            m[key] <= w["at"][i] and w["at"][i] + w["size"][i] <= m[key] + m[("width", "height")[i]] / m["scale"],
            "window spans outputs",
        )
    return (m["id"], m["x"], m["y"], m["width"], m["height"], m["scale"])


class Replay:
    def __init__(self, out):
        self.out = out
        out.mkdir(mode=0o700)
        self.n = 0
        self.sid = None
        self.rows = [dict(id=f"SM{i:02}", verdict="BLOCKED", http="", reason="not reached") for i in range(1, 11)]
        self.save()

    def save(self):
        with (self.out / "results.csv").open("w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=self.rows[0])
            w.writeheader()
            w.writerows(self.rows)

    def log(self, **kw):
        with (self.out / "events.jsonl").open("a") as f:
            print(json.dumps(dict(ns=time.monotonic_ns(), case=self.n, **kw)), file=f)

    def api(self, path="/state", **data):
        req = urllib.request.Request(
            "http://127.0.0.1:8769" + path,
            data=json.dumps(data).encode() if data else None,
            headers={"Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(req, timeout=3) as r:
                result = json.load(r)
        except urllib.error.HTTPError as e:
            self.log(path=path, status=e.code, error=e.read(256).decode(errors="replace"))
            if self.n:
                self.rows[self.n - 1]["http"] = e.code
            raise
        if data:
            self.log(path=path, status=r.status, session=result.get("session_id"), approved=data.get("approved"))
            if self.n:
                self.rows[self.n - 1]["http"] = r.status
        else:
            if result["paused"]:
                self.log(pause=result["last_pause"])
            require(not result["paused"], "paused")
        return result

    def check(self):
        w = hypr("activewindow")
        require(
            w["pid"] == self.pid and w["address"] == self.addr and w["at"] == self.at and w["size"] == self.size,
            "window changed",
        )
        require(output_geometry(w) == self.output, "output changed")
        require(self.page.url == URL and len(self.page.context.pages) == 1, "fixture changed")
        v = self.page.evaluate(VIEW)
        require(v["focused"] and v["size"] == self.viewport, "viewport changed")
        width, height, _ = self.viewport
        require(
            all(0 <= l < r <= width and 0 <= t < b <= height for l, t, r, b in v["boxes"].values()),
            "controls outside viewport",
        )
        v["boxes"] = {k: [x * self.scale for x in box] for k, box in v["boxes"].items()}
        return v

    def stationary(self, expected, phase):
        actual = hypr("cursorpos")
        if actual != expected:
            self.log(phase=phase, before=expected, after=actual)
            raise RuntimeError("pointer drift")

    def setup(self, page, pid):
        self.page, self.pid = page, pid
        w = hypr("activewindow")
        self.addr, self.at, self.size = w["address"], w["at"], w["size"]
        self.viewport = page.evaluate("[innerWidth,innerHeight,devicePixelRatio]")
        self.output = output_geometry(w)
        self.scale = self.viewport[2] / self.output[-1]
        require(0.75 <= self.scale <= 1.5, "unsupported scale")
        self.check()
        self.log(windowed=True, size=self.size, viewport=self.viewport, scale=self.scale)
        initial = hypr("cursorpos")
        time.sleep(2)
        self.stationary(initial, "before calibration")
        page.evaluate("() => { window.onmousemove=e=>window.xy=[e.clientX,e.clientY]; }")
        offsets = []
        for fx, fy in ((0.35, 0.35), (0.65, 0.35), (0.5, 0.65)):
            self.check()
            x, y = [round(a + b * factor) for a, b, factor in zip(self.at, self.size, (fx, fy))]
            self.stationary(initial, "between landmarks")
            page.evaluate("window.xy=null")
            subprocess.run(["hyprctl", "dispatch", f"hl.dsp.cursor.move({{x={x},y={y}}})"], timeout=2, check=True)
            page.wait_for_function("window.xy!==null", timeout=1500)
            u, v = page.evaluate("window.xy")
            initial = {"x": x, "y": y}
            self.stationary(initial, "landmark")
            offsets.append((x - u * self.scale, y - v * self.scale))
        self.log(calibration=offsets)
        self.offset = transform_offset(offsets)
        time.sleep(2)
        self.stationary(initial, "after calibration")
        self.expected_cursor = initial

    def interrupt(self):
        if self.sid is None:
            return
        s = self.api()
        if s["session_id"] == self.sid and s["active"] and s["goal"]:
            self.api("/redirect", text="Wait", session_id=self.sid, generation=s["generation"])

    def trial(self, n):
        self.n = n
        row = self.rows[n - 1]
        row["reason"] = "interrupted"
        self.check()
        self.page.reload(timeout=4000)
        self.page.evaluate("""() => {scrollTo(0,0);window.observed=[];
  for(const e of ['pointerdown','keydown','wheel','input','pointermove'])addEventListener(e,()=>observed.push(e),true)}""")
        if n == 7:
            self.page.evaluate("document.body.style.minHeight='250vh'")
        v = self.check()
        require(
            v["count"] == 3
            and v["selected"] == "No selection"
            and not any(v[k] for k in ("settings", "note", "query", "stored", "record", "y")),
            "reset failed",
        )
        if n == 7:
            require(v["overflow"] > 0, "no overflow")
        guide = n == 9
        s = self.api()
        require(
            not s["active"]
            and s["mode"] == "live"
            and all(s["config"][k] for k in ("confirm_risky", "drive_consent", "disclosure_accepted")),
            "preflight",
        )
        if guide:
            self.api("/mode", mode="guide")
        self.check()
        self.stationary(self.expected_cursor, "before admission")
        sid = self.sid = self.api("/run-loop", text=GOALS[n - 1], max_steps=5, dry_run=guide, guide=guide)["session_id"]
        start = time.monotonic()
        stage = 0
        seen = set()
        redirected = False
        marker = False
        rejected = False
        while True:
            time.sleep(0.08)
            s = self.api()
            require(
                s["session_id"] == sid and s["mode"] == ("guide" if guide else "live") and s["config"]["confirm_risky"],
                "session changed",
            )
            v = self.check()
            self.log(
                session=sid, events=len(v["events"]), step=s["step"], phase=s["phase"], stage=stage, active=s["active"]
            )
            if not s["active"]:
                if n == 7:
                    time.sleep(0.4)
                    v = self.check()
                break
            require(time.monotonic() - start < 60, "deadline")
            c = s["confirm"]
            if n == 10 and not redirected and s["goal"] == GOALS[9]:
                sid = self.sid = self.api("/redirect", text="Wait", session_id=sid, generation=s["generation"])[
                    "session_id"
                ]
                redirected = True
                continue
            if guide and not marker and s["target_x"] >= 0:
                m = next(m for m in hypr("monitors") if m["name"] == s["monitor"])
                x, y = m["x"] + s["target_x"], m["y"] + s["target_y"]
                require(inside(v["boxes"]["birch"], x - self.offset[0], y - self.offset[1]), "wrong marker")
                self.check()
                subprocess.run(
                    ["grim", "-g", f"{x - 26},{y - 26} 52x52", str(self.out / "marker.png")], check=True, timeout=3
                )
                marker = True
            if c and c["id"] not in seen:
                require(c["session_id"] == sid and c["step"] == s["step"] and c["remaining"] > 1, "stale confirmation")
                steps = STAGES[n - 1]
                yes = (
                    not rejected
                    and stage < len(steps)
                    and s["step"] == stage + 1
                    and allowed(steps[stage], c["summary"], self.check(), self.offset)
                )
                self.api("/confirm", id=c["id"], approved=yes)
                seen.add(c["id"])
                rejected |= not yes
                stage += int(yes)
        if n == 10:
            time.sleep(1)
            s = self.api()
            require(s["session_id"] == sid, "replacement session")
            v = self.check()
        self.expected_cursor = hypr("cursorpos")
        self.log(observed=v, redirected=redirected, marker=marker)
        passed = not rejected and stage == len(STAGES[n - 1]) and (n != 10 or redirected)
        if guide:
            passed &= marker and not v["events"]
            self.api("/mode", mode="live")
            row.update(
                verdict="REVIEW" if passed else "FAIL", reason="inspect marker crop" if passed else "guide mismatch"
            )
        else:
            passed &= verdict(n, v, s)
            row.update(
                verdict="PASS" if passed else "FAIL", reason="verified" if passed else "unexpected action or outcome"
            )
        self.save()


def main():
    from playwright.sync_api import sync_playwright

    parser = argparse.ArgumentParser()
    parser.add_argument("out", type=Path)
    parser.add_argument("pid", type=int)
    parser.add_argument("port", type=int)
    parser.add_argument("--handoff", required=True, action="store_true")
    a = parser.parse_args()
    run = Replay(a.out)
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.connect_over_cdp(f"http://127.0.0.1:{a.port}", timeout=3000)
            [ctx] = browser.contexts
            [page] = ctx.pages
            s = run.api()
            require(not s["active"] and s["mode"] == "live", "busy")
            run.setup(page, a.pid)
            for n in range(1, 11):
                run.trial(n)
    except Exception as e:
        reason = str(e) if type(e) is RuntimeError else type(e).__name__
        run.log(aborted=True, blocked=reason)
        run.rows[max(run.n - 1, 0)].update(reason=reason)
        run.save()
        run.interrupt()
        raise


if __name__ == "__main__":
    main()
