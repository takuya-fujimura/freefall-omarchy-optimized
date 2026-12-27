#!/usr/bin/env python3
"""Act-or-wait benchmark: fixed waits vs the act-or-wait judges.

Each scenario is a screen timeline after an action posted at t=0: the frames a
client would send (4 fps, change-gated), what they show (loading, a sheet
mid-slide, an agent still writing) and `ready_t`, the first time acting is
right (the screen shows its final state). The same ActOrWait driver the loop
runs (brain/settle.py) is driven on a virtual clock, so a run takes
milliseconds and gives the same numbers every time.

  fixed     what the loop did before: the first changed frame or the 1.5 s
            reaction timeout (_settle), or the full MS of a `wait MS` line.
  local     approach (a): frame diff, accessibility busy roles, spinner shape,
            new window, the caller's own "another agent acts" flag.
  decision  approach (b): one decider request with three predicate questions
            per new frame. Stub answers come from each frame's truth labels
            (p 0.9 yes, 0.08 no), with `--flip` wrong answers in every 10 and
            `--decide-ms` latency per request. No model is called.
  hybrid    what the loop runs: local to settle, then the same three
            questions asked with the step_done check the loop already makes
            while the next turn is planned (Brain._early_done). Its latency is
            hidden behind the planner's; only a "not ready" answer costs time:
            the held turn is dropped and the step waits (early_wait_rule).

A `wait MS` line ends early only when the lines after it are element lines
(`after="element"`); with a pixel click or a key after it (`after="pixel"`)
it lasts its MS in every approach, as the planner asked.

Per approach: mean wait per step, wait saved vs fixed, false acts (acted
before ready_t), false waits (acted more than --tolerance after ready_t), and
decider requests. "Effective" adds --turn-s for each false act: acting on a
screen that is not ready costs a planner turn.

  python3 scripts/bench_wait.py                # table
  python3 scripts/bench_wait.py --json         # machine-readable
  python3 scripts/bench_wait.py --flip 1       # a decider wrong 1 time in 10
"""

from __future__ import annotations

import argparse
import asyncio
import json
import statistics
import sys
from dataclasses import dataclass, field
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from freefall.brain.settle import (  # noqa: E402
    MAX_EARLY_WAITS,
    SETTLE_EXTRA_S,
    ActOrWait,
    DecisionJudge,
    LocalJudge,
    early_wait_rule,
    settle_rule,
    wait_line_rule,
    wait_questions,
    wait_reason,
)
from freefall.decide.base import Answer  # noqa: E402
from freefall.types import Frame  # noqa: E402

APPROACHES = ("fixed", "local", "decision", "hybrid")
W, H = 1280, 800
FPS = 4.0
REACT_S = 1.5  # BrainConfig.app_response_timeout_s


class VirtualClock:
    def __init__(self) -> None:
        self.t = 0.0

    def now(self) -> float:
        return self.t


class VirtualRing:
    """The FrameRing calls ActOrWait makes, on a virtual timeline: a wait
    returns at once, with the clock moved to the frame that ends it."""

    def __init__(self, timeline: list[Frame], clock: VirtualClock, size: int = 8):
        self.timeline = sorted(timeline, key=lambda f: f.t)
        for i, f in enumerate(self.timeline, 1):
            f.seq = i
        self.clock = clock
        self.size = size  # like FrameRing (ring_size 8): older frames are gone

    def _visible(self) -> list[Frame]:
        return [f for f in self.timeline if f.t <= self.clock.t + 1e-9][-self.size :]

    def latest(self, n: int = 1) -> list[Frame]:
        return self._visible()[-n:]

    def newest(self) -> Frame | None:
        v = self._visible()
        return v[-1] if v else None

    @property
    def seq(self) -> int:
        v = self._visible()
        return v[-1].seq if v else 0

    async def wait_for(self, predicate, timeout: float, poll=None) -> Frame | None:
        end = self.clock.t + timeout
        while True:
            for f in self._visible():
                if predicate(f):
                    return f
            nxt = [f.t for f in self.timeline if f.t > self.clock.t + 1e-9]
            if not nxt or nxt[0] > end:
                self.clock.t = max(self.clock.t, end)
                return None
            self.clock.t = nxt[0]

    async def wait_change_after(self, t: float, timeout: float, client_t=None) -> Frame | None:
        return await self.wait_for(lambda f: f.changed and f.t > t, timeout)


@dataclass
class Scenario:
    name: str
    what: str
    frames: list[Frame]
    ready_t: float | None  # None: the right outcome is "no change" after the reaction window
    wait_ms: int | None = None  # a planner `wait MS` line instead of the end-of-turn settle
    table: dict | None = None  # element table: {"from": t, "until": t, "role": ...}
    forever: bool = False  # never settles: the right move is to act at the cap
    acting_until: float | None = None  # the caller knows another agent acts until then
    after: str = "pixel"  # a wait line's next lines: "pixel" (a click or a key) or "element" (press #N)


def fr(t, rect=None, windows=1, changed=True, **truth) -> Frame:
    meta = {"windows": windows, "truth": truth}
    if rect is not None:
        meta["changed_rect"] = rect
    return Frame(b"", W, H, t, changed=changed, meta=meta)


def ticks(a: float, b: float, step: float = 1 / FPS) -> list[float]:
    out, t = [], a
    while t <= b + 1e-9:
        out.append(round(t, 4))
        t += step
    return out


FULL = [0, 0, W, H]
PAGE = [0, 80, W, 720]
SPIN = [620, 380, 40, 40]


def scenarios() -> list[Scenario]:
    before = [fr(-0.5, FULL), fr(-0.25, [], changed=False)]
    s: list[Scenario] = []
    s.append(Scenario("instant_click", "a toggle redraws once", before + [fr(0.25, [400, 300, 120, 40])], 0.25))
    s.append(
        Scenario(
            "page_load_spinner",
            "a link click: spinner 1.5 s, then the page draws",
            before
            + [fr(t, SPIN, loading=True) for t in ticks(0.25, 1.5)]
            + [fr(1.75, PAGE), fr(2.0, [0, 600, W, 200])],
            2.0,
        )
    )
    s.append(
        Scenario(
            "page_load_blank",
            "the page goes blank (no spinner) for 1.4 s, then draws",
            before + [fr(0.25, PAGE, loading=True), fr(1.75, PAGE)],
            1.75,
        )
    )
    s.append(
        Scenario(
            "sheet_open",
            "Save opens a sheet that slides in over two frames",
            before + [fr(0.25, [340, 0, 600, 200], windows=2, opening=True), fr(0.5, [340, 0, 600, 420], windows=2)],
            0.5,
        )
    )
    s.append(Scenario("no_change_click", "a click that does nothing", before, None))
    s.append(Scenario("slow_reaction", "an app that redraws 0.9 s after the click", before + [fr(1.0, PAGE)], 1.0))
    s.append(
        Scenario(
            "video_playing",
            "a video plays in one area; the click changes another",
            [fr(t, [100, 100, 640, 360]) for t in ticks(-1.0, 3.0)] + [fr(0.25, [900, 500, 200, 60])],
            0.25,
        )
    )
    s.append(
        Scenario(
            "agent_streaming",
            "an assistant writes its reply for 2.75 s",
            before
            + [fr(t, [300, 200 + 20 * i, 700, 24], agent=True) for i, t in enumerate(ticks(0.25, 2.75))]
            + [fr(3.0, [300, 120, 700, 600])],
            3.0,
        )
    )
    s.append(
        Scenario(
            "caret_blink",
            "focus a field: it highlights, then the caret blinks",
            before + [fr(0.25, [300, 300, 400, 30])] + [fr(t, [310, 306, 2, 18]) for t in ticks(0.75, 3.0, 0.5)],
            0.25,
        )
    )
    s.append(
        Scenario(
            "progress_bar",
            "a download bar 3 px tall fills for 2 s (looks like a caret to frame diff)",
            before
            + [fr(t, [300, 400, 40 + 30 * i, 3], loading=True) for i, t in enumerate(ticks(0.25, 2.0))]
            + [fr(2.25, [300, 380, 600, 60])],
            2.25,
            table={"from": 0.25, "until": 2.0, "role": "AXProgressIndicator", "rect": [300, 396, 600, 10]},
        )
    )
    s.append(
        Scenario(
            "wait_line_page_load",
            "click a link; wait 2000: the page is drawn at 0.75 s",
            before + [fr(0.25, PAGE, loading=True), fr(0.5, PAGE, loading=True), fr(0.75, PAGE)],
            0.75,
            wait_ms=2000,
        )
    )
    s.append(
        Scenario(
            "wait_line_page_load_el",
            "click a link; wait 2000; press #12: the page is drawn at 0.75 s",
            before + [fr(0.25, PAGE, loading=True), fr(0.5, PAGE, loading=True), fr(0.75, PAGE)],
            0.75,
            wait_ms=2000,
            after="element",
        )
    )
    s.append(
        Scenario(
            "wait_line_quick_sheet_el",
            "press cmd+s; wait 1000; press #4: the sheet is down at 0.5 s",
            before + [fr(0.25, [340, 0, 600, 200], windows=2, opening=True), fr(0.5, [340, 0, 600, 420], windows=2)],
            0.5,
            wait_ms=1000,
            after="element",
        )
    )
    s.append(
        Scenario(
            "wait_line_long_load",
            "open a URL; wait 3000: spinner, page drawn at 2.5 s",
            before + [fr(t, SPIN, loading=True) for t in ticks(0.25, 2.25)] + [fr(2.5, PAGE)],
            2.5,
            wait_ms=3000,
        )
    )
    s.append(
        Scenario(
            "wait_line_quick_sheet",
            "press cmd+s; wait 1000: the sheet is down at 0.5 s",
            before + [fr(0.25, [340, 0, 600, 200], windows=2, opening=True), fr(0.5, [340, 0, 600, 420], windows=2)],
            0.5,
            wait_ms=1000,
        )
    )
    s.append(
        Scenario(
            "wait_line_blank_page",
            "click a link; wait 2000: the page goes blank, then draws at 1.75 s (a still screen mid-load)",
            before + [fr(0.25, PAGE, loading=True), fr(1.75, PAGE)],
            1.75,
            wait_ms=2000,
        )
    )
    s.append(
        Scenario(
            "still_progress_bar",
            "a toggle redraws; a storage bar the table lists as a progress indicator never moves",
            before + [fr(0.25, [400, 300, 120, 40])],
            0.25,
            table={"from": -1.0, "until": 9.0, "role": "AXProgressIndicator", "rect": [40, 700, 300, 10]},
        )
    )
    s.append(
        Scenario(
            "press_highlight",
            "a small square toolbar button: hover highlight before the click, press and release after",
            [fr(-0.5, FULL), fr(-0.2, [600, 20, 32, 32]), fr(0.1, [600, 20, 32, 32]), fr(0.25, [600, 20, 32, 32])],
            0.25,
        )
    )
    s.append(
        Scenario(
            "other_agent_acting",
            "the caller flags another agent acting until 1.1 s (a hook: the app does not set it yet)",
            before + [fr(0.25, [400, 300, 120, 40]), fr(0.75, [600, 200, 300, 200])],
            1.1,
            acting_until=1.1,
        )
    )
    s.append(
        Scenario(
            "spinner_forever",
            "a spinner that never stops (a stuck page): act at the cap",
            before + [fr(t, SPIN, loading=True) for t in ticks(0.25, 6.0)],
            REACT_S + SETTLE_EXTRA_S,
            forever=True,
        )
    )
    return s


class StubDecider:
    """Answers each question from the frame's truth labels, wrong `flip`
    times in every 10 requests (counted across the whole run, so the wrong
    answers land in different scenarios), after `decide_ms` of latency."""

    name = "stub"
    requests = 0  # across every scenario of one run

    def __init__(self, clock: VirtualClock, decide_ms: float, flip: int):
        self.clock, self.decide_ms, self.flip = clock, decide_ms, flip

    async def decide(self, questions, *, text="", images=(), state=None):
        StubDecider.requests += 1
        wrong = self.flip and (StubDecider.requests % 10) < self.flip
        truth = images[0].meta.get("truth", {}) if images else {}
        keys = {"page_loading": "loading", "sheet_opening": "opening", "agent_acting": "agent"}
        out = []
        for q in questions:
            yes = bool(truth.get(keys.get(q.name, ""), False)) != bool(wrong)
            out.append(Answer(q.name, q.kind, probability=0.9 if yes else 0.08, latency_ms=self.decide_ms))
        self.clock.t += self.decide_ms / 1000  # the request takes this long
        return out


@dataclass
class Row:
    scenario: str
    approach: str
    act_t: float
    reason: str
    asks: int = 0
    verdict: str = ""  # ok | false_act | false_wait
    waits: list[str] = field(default_factory=list)


def judge_row(sc: Scenario, act_t: float, reason: str, tolerance: float) -> str:
    if sc.ready_t is None:
        return "ok" if reason == "no_change" else "false_act"
    if sc.forever:
        return "ok" if act_t >= sc.ready_t - 1e-6 else "false_act"
    if act_t < sc.ready_t - 1e-6:
        return "false_act"
    return "false_wait" if act_t > sc.ready_t + tolerance + 1e-6 else "ok"


def fixed(sc: Scenario) -> tuple[float, str]:
    """The loop before act-or-wait."""
    if sc.wait_ms is not None:
        return sc.wait_ms / 1000, "fixed wait"
    first = next((f for f in sorted(sc.frames, key=lambda f: f.t) if f.changed and f.t > 0), None)
    if first is None or first.t > REACT_S:
        return REACT_S, "no_change"
    return first.t, "first change"


async def act_or_wait(sc: Scenario, approach: str, decide_ms: float, flip: int) -> tuple[float, str, int, list[str]]:
    clock = VirtualClock()
    frames = [Frame(f.jpeg, f.width, f.height, f.t, changed=f.changed, meta=dict(f.meta)) for f in sc.frames]
    ring = VirtualRing(frames, clock)

    def table(f: Frame):
        t = sc.table
        if t and t["from"] <= clock.t <= t["until"]:
            x, y, w, h = t["rect"]
            return type("Table", (), {"elements": {1: {"role": t["role"], "x": x, "y": y, "w": w, "h": h}}})()
        return None

    stub = StubDecider(clock, decide_ms, flip)
    judge = DecisionJudge(stub) if approach == "decision" else LocalJudge()
    until = sc.acting_until

    def acting() -> bool:
        return until is not None and clock.t < until

    aow = ActOrWait(ring, judge, clock, table=table, other_acting=acting)
    if sc.wait_ms is not None:
        if sc.after != "element":
            return sc.wait_ms / 1000, "full wait", 0, []  # as Brain._wait_line: the executor's wait, in full
        out = await aow.wait(0.0, **wait_line_rule(sc.wait_ms / 1000))
        return clock.t, out.reason, out.asks, out.waits
    out = await aow.wait(0.0, **settle_rule(REACT_S))  # as Brain._settle
    asks, waits = out.asks, list(out.waits)
    if approach == "hybrid" and out.reason != "no_change":
        # As Brain._run: the questions go with the overlapped step_done on the
        # frame the next turn is planned on; its answer comes while the
        # planner writes, so it costs time only when it says "not ready".
        for _ in range(MAX_EARLY_WAITS):
            frame = ring.newest()
            t0 = clock.t
            answers = await stub.decide(wait_questions(), images=[frame])
            asks += 1
            why = wait_reason(answers)
            if acting():
                why = why or "other_acting"
            if why is None:
                clock.t = t0  # hidden behind the planner's own latency
                break
            waits.append(f"early:{why}")
            early = DecisionJudge(stub)
            early.seed(frame, answers)
            step = await ActOrWait(ring, early, clock, table=table, other_acting=acting).wait(
                clock.t, **early_wait_rule()
            )
            asks += step.asks
    return clock.t, out.reason, asks, waits


def run(decide_ms: float = 200.0, flip: int = 0, tolerance: float = 0.5, turn_s: float = 2.0) -> dict:
    rows: list[Row] = []
    StubDecider.requests = 0
    for sc in scenarios():
        t, why = fixed(sc)
        rows.append(Row(sc.name, "fixed", t, why, verdict=judge_row(sc, t, why, tolerance)))
        for approach in APPROACHES[1:]:
            t, why, asks, waits = asyncio.run(act_or_wait(sc, approach, decide_ms, flip))
            rows.append(Row(sc.name, approach, round(t, 3), why, asks, judge_row(sc, t, why, tolerance), waits))
    base = {r.scenario: r.act_t for r in rows if r.approach == "fixed"}
    lines = {sc.name for sc in scenarios() if sc.wait_ms is not None}
    return {
        "params": {"decide_ms": decide_ms, "flip_per_10": flip, "tolerance_s": tolerance, "turn_s": turn_s, "fps": FPS},
        "rows": [r.__dict__ for r in rows],
        "summary": summarize(rows, base, turn_s),
        "settle_steps": summarize([r for r in rows if r.scenario not in lines], base, turn_s),
        "wait_lines": summarize([r for r in rows if r.scenario in lines], base, turn_s),
    }


def summarize(rows: list[Row], base: dict[str, float], turn_s: float) -> dict:
    summary = {}
    for approach in APPROACHES:
        mine = [r for r in rows if r.approach == approach]
        false_acts = sum(r.verdict == "false_act" for r in mine)
        mean = statistics.fmean(r.act_t for r in mine)
        summary[approach] = {
            "steps": len(mine),
            "mean_wait_s": round(mean, 3),
            "saved_per_step_s": round(statistics.fmean(base[r.scenario] - r.act_t for r in mine), 3),
            "false_act": false_acts,
            "false_wait": sum(r.verdict == "false_wait" for r in mine),
            "ok": sum(r.verdict == "ok" for r in mine),
            "decider_requests": sum(r.asks for r in mine),
            "effective_mean_s": round(mean + false_acts * turn_s / len(mine), 3),
        }
    return summary


def table(result: dict) -> str:
    lines = []
    names = list(dict.fromkeys(r["scenario"] for r in result["rows"]))
    by = {(r["scenario"], r["approach"]): r for r in result["rows"]}
    lines.append(f"{'scenario':26}" + "".join(f"{a:>16}" for a in APPROACHES))
    for n in names:
        cells = ""
        for a in APPROACHES:
            r = by[(n, a)]
            mark = {"ok": "", "false_act": " ACT!", "false_wait": " WAIT!"}[r["verdict"]]
            cells += f"{r['act_t']:>9.2f}s{mark:<6}"
        lines.append(f"{n:26}{cells}")
    for title, key in (
        ("all steps", "summary"),
        ("after an action (settle)", "settle_steps"),
        ("wait MS lines", "wait_lines"),
    ):
        lines.append("")
        lines.append(
            f"{title:26}{'mean s':>8}{'saved/step s':>14}{'false act':>11}{'false wait':>12}"
            f"{'decider req':>13}{'effective s':>13}"
        )
        for a, s in result[key].items():
            lines.append(
                f"  {a:24}{s['mean_wait_s']:>8.3f}{s['saved_per_step_s']:>14.3f}{s['false_act']:>11}"
                f"{s['false_wait']:>12}{s['decider_requests']:>13}{s['effective_mean_s']:>13.3f}"
            )
    p = result["params"]
    lines.append(
        f"\n{len(names)} steps; decider stub {p['decide_ms']:g} ms, wrong {p['flip_per_10']} in 10; "
        f"false wait = acted > {p['tolerance_s']:g} s after ready; effective adds {p['turn_s']:g} s per false act."
    )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    ap.add_argument("--decide-ms", type=float, default=200.0, help="stub decider latency per request")
    ap.add_argument("--flip", type=int, default=0, choices=range(0, 11), help="wrong stub answers in every 10")
    ap.add_argument("--tolerance", type=float, default=0.5, help="seconds after ready that still count as on time")
    ap.add_argument("--turn-s", type=float, default=2.0, help="cost of a false act (one planner turn)")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    result = run(a.decide_ms, a.flip, a.tolerance, a.turn_s)
    print(json.dumps(result, indent=2) if a.json else table(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
