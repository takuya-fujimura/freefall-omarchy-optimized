"""Speed benchmark: from the end of speech to what the user sees.

    .venv/bin/python scripts/bench_speed.py                 # 30 runs per scenario, seed 1
    .venv/bin/python scripts/bench_speed.py --runs 5 --scenario search
    PYTHONPATH=/other/checkout/src .venv/bin/python scripts/bench_speed.py --label before
    .venv/bin/python scripts/bench_speed.py --loop --runs 20 --stt-ms 0 --jitter 0 --endpoint release:0
    .venv/bin/python scripts/bench_speed.py --launch --runs 20

`--loop` times the agent loop step by step on three fixed tasks (see
loop_steps); `--launch` times a fresh brain process to a simulated client's
first frame (see launch_runs).

No microphone, no screen, no model, no network. Each run plays a spoken
request from tests/fixtures/voice-bench (committed WAVs made with macOS
`say`) through the brain's real wire: the
binary PCM path a client mic uses, then `input.audio.end`. The brain is the
real Hub, Session, Brain and safety gate in this process. The speech-to-text,
the planner (fake:scripted) and the decider (fake) are stand-ins with fixed,
seeded latencies, and the client is a simulated FixtureApp (a search
field, a Search button and a result label, rendered with PIL), so every number
is a property of Freefall's own pipeline under those stated latencies, not of
any model or Mac.

Clocks, all on the client, measured from the end of speech (the last voiced
20 ms frame of the WAV, as it was sent):

  endpoint     the client said the utterance ended (input.audio.end)
  feedback     the first thing the overlay can show for this request: a
               status label, a pointer target, ink, a confirmation or a
               written answer
  pointer      the first feedback that shows where an action will land (a
               target the overlay can fly to, or ink)
  action       the client acknowledged the first command that acts
               (click, type, press, scroll, ...)
  answer       the first written answer (`say`)
  done         the task's final state reached the client

The end of speech is found with an energy endpoint (audio/vad.py, the
hands-free path) run over the same chunks the client sends. `--endpoint
release:MS` instead releases the talk keys MS after the end of speech, the
push-to-talk path.

Every random choice (simulated latency jitter, background noise) comes from
`--seed`, so two runs of the same command and brain print the same table up to
event-loop scheduling noise.
"""

from __future__ import annotations

import argparse
import array
import asyncio
import json
import os
import platform
import random
import shutil
import struct
import tempfile
import subprocess
import sys
import time
import uuid
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
FIX = ROOT / "tests" / "fixtures" / "voice-bench"
RATE = 24000  # the wire's PCM rate
CHUNK_S = 0.04  # the Mac client's default chunk
HEADER = struct.Struct(">BdI")
ACTS = {"click", "double", "right", "type", "press", "scroll", "drag", "focus", "open", "hold", "release", "key"}
# The simulated FixtureApp, in frame pixels (x0 y0 x1 y1).
W, H = 872, 576
BANNER = (0, H - 96, W, H)  # --busy-screen: an animated banner, not in the accessibility table

# Frames handed to a model in this process (the planner, and the decider for
# risk, completion and stale-plan questions): what a cloud model would be
# sent. Counted where the fake model, the fake decider and Codex take their
# images (count_model_frames), so the brain itself is unchanged.
MODEL_FRAMES = {"planner": 0, "decider": 0}
# --loop: the stand-in decider answers step_done from the simulated app's
# state (the goal reached or not) instead of a fixed probability, so a task of
# several steps runs its steps. It judges what the frame it is given shows, as
# a real decider would: the app's state when that frame was drawn, never a
# change the brain has not seen yet. Called with the image seqs; None outside
# --loop.
JUDGE: dict = {"goal": None}
# Every model call of the current run, as a provider would receive it: who
# (planner or decider), the request text, and a short hash and the frame seq
# of each image. model_call_stats() turns it into what a provider prompt
# cache and duplicate-image checks see.
MODEL_CALLS: list[dict] = []


def _image_ids(images) -> tuple[list[str], list[int]]:
    import hashlib

    return [hashlib.sha1(f.jpeg).hexdigest()[:12] for f in images], [getattr(f, "seq", 0) for f in images]


def count_model_frames():
    """Count images at the model calls of this process; returns the undo."""
    from freefall.decide.fake import FakeDecider
    from freefall.providers.chatgpt import ChatGPTProvider
    from freefall.providers.fake import FakeProvider

    saved = [(FakeProvider, "stream", FakeProvider.stream), (ChatGPTProvider, "stream", ChatGPTProvider.stream)]
    saved.append((FakeDecider, "decide", FakeDecider.decide))
    for cls, _, orig in saved[:2]:

        def stream(self, messages, *, images=(), _orig=orig, **kw):
            MODEL_FRAMES["planner"] += len(images)
            hashes, seqs = _image_ids(images)
            text = "\x00".join(f"{m.role}:{m.content}" for m in messages)
            system = next((m.content for m in messages if m.role == "system"), "")
            MODEL_CALLS.append(dict(who="planner", text=text, system=system, images=hashes, seqs=seqs))
            return _orig(self, messages, images=images, **kw)

        cls.stream = stream
    orig_decide = FakeDecider.decide

    async def decide(self, questions, *, images=(), **kw):
        MODEL_FRAMES["decider"] += len(images)
        hashes, seqs = _image_ids(images)
        MODEL_CALLS.append(dict(who="decider", text=kw.get("text", ""), images=hashes, seqs=seqs))
        answers = await orig_decide(self, questions, images=images, **kw)
        goal = JUDGE["goal"]
        if goal is not None:
            for a in answers:
                if a.name == "step_done":
                    a.probability = 0.95 if goal(seqs) else 0.05
        return answers

    FakeDecider.decide = decide

    def undo() -> None:
        for cls, name, orig in saved:
            setattr(cls, name, orig)

    return undo


def model_call_stats(calls: list[dict]) -> dict:
    """What a provider prompt cache and a duplicate-image check would see in one run.

    prefix_kept   per planner call after the first: the share of the previous
                  call's text this call starts with (1.0 = the previous request
                  is a prefix of this one, so a prompt cache can hit all of it)
    system_same   planner calls whose system prompt equals the first call's
    images_sent   images in all model calls; images_unique by content hash;
                  repeat_images = sent - unique (the same picture uploaded again);
                  same_frame_twice: requests carrying one frame seq twice"""
    planner = [c for c in calls if c["who"] == "planner"]
    kept = []
    for prev, cur in zip(planner, planner[1:]):
        a, b = prev["text"], cur["text"]
        n = 0
        for x, y in zip(a, b):
            if x != y:
                break
            n += 1
        kept.append(round(n / max(1, len(a)), 3))
    images = [h for c in calls for h in c["images"]]
    return {
        "planner_calls": len(planner),
        "decider_calls": sum(1 for c in calls if c["who"] == "decider"),
        "prefix_kept": kept,
        "system_same": sum(1 for c in planner if c["system"] == planner[0]["system"]) if planner else 0,
        "images_sent": len(images),
        "images_unique": len(set(images)),
        "repeat_images": len(images) - len(set(images)),
        "same_frame_twice": sum(1 for c in calls if len(c["seqs"]) != len(set(c["seqs"]))),
    }


FIELD = (40, 120, 652, 168)
BUTTON = (668, 120, 800, 168)


def pct(xs: list[float], q: float) -> float | None:
    """Linear-interpolated percentile, or None for no values."""
    xs = sorted(x for x in xs if x is not None)
    if not xs:
        return None
    k = (len(xs) - 1) * q
    lo = int(k)
    hi = min(lo + 1, len(xs) - 1)
    return xs[lo] + (xs[hi] - xs[lo]) * (k - lo)


@dataclass(frozen=True)
class Scenario:
    name: str
    transcript: str  # what the stand-in speech-to-text returns
    script: str  # the scripted planner's replies (one turn per "---")
    expect: str  # how success is checked: "search", "answer", "scroll", "find"
    audio: str | None = None  # the fixture recording played (default: the name); its words do not matter


SCENARIOS = {
    s.name: s
    for s in (
        Scenario(
            "search",
            "Type Jev into the search field, then press the Search button.",
            'type #1 "Jev"\npress #2\n---\ndone "searched for Jev"\n',
            "search",
        ),
        Scenario(
            "answer",
            "What does the result label say?",
            'say "It says No search yet."\ndone "answered"\n',
            "answer",
        ),
        Scenario("scroll", "Scroll down.", 'done "nothing to do"\n', "scroll"),
        Scenario("find", "Open the find bar.", 'press cmd+f\n---\ndone "find bar open"\n', "find"),
        Scenario(
            "click",
            "Click the Search button.",
            f'click {(BUTTON[0] + BUTTON[2]) // 2} {(BUTTON[1] + BUTTON[3]) // 2}\n---\ndone "clicked Search"\n',
            "click",
        ),
    )
}

# --loop: three fixed tasks on the fuller simulated FixtureApp (the real
# FixtureApp's search results, opened label and inline Actions menu), each
# timed step by step. Element numbers are the fixture's fixed `n` values
# (BenchFixture.elements). The stand-in decider says a step is done only when
# the app shows the goal, so a task takes as many planner turns as it needs.
LOOP_SCENARIOS = {
    s.name: s
    for s in (
        Scenario(
            "loop-search",
            "Type Jev into the search field, then press the Search button.",
            'type #1 "Jev"\npress #2\n---\ndone "searched for Jev"\n',
            "search",
            audio="search",
        ),
        Scenario(
            "loop-open",
            "Search for Jev, then open the second result.",
            'type #1 "Jev"\npress #2\n---\npress #5\n---\ndone "opened the second result"\n',
            "open",
            audio="search",
        ),
        Scenario(
            "loop-menu",
            "Open the Actions menu and choose Archive.",
            'press #8\n---\npress #10\n---\ndone "archived from the menu"\n',
            "menu",
            audio="click",
        ),
    )
}

# --loop --scenario loop-fail: a batch whose last action fails (the simulated
# Mac has no "Reports" to open), every turn, with a goal that is never reached.
# It counts how many failing batches the loop runs before it stops on its own.
# --loop --scenario loop-split: the search task with the typing and the press
# in two turns, so a check after the first turn sees the query typed but not
# searched; a verifier that calls that done fails it.
# None of these (nor loop-vary below) is one of the three fixed tasks, so
# --loop alone leaves them out.
LOOP_EXTRA = {
    "loop-fail": Scenario(
        "loop-fail",
        "Open the Reports folder, then search for Jev in it.",
        'type #1 "Jev"\nopen "Reports"\n',
        "never",
        audio="search",
    ),
    "loop-split": Scenario(
        "loop-split",
        "Type Jev into the search field, then press the Search button.",
        'type #1 "Jev"\n---\npress #2\n---\ndone "searched for Jev"\n',
        "search",
        audio="search",
    ),
    # --loop --scenario loop-vary: loop-fail with other words typed each turn,
    # so no two batches in a row are the same: it counts the failing batches
    # that run when the same-batch check cannot catch them.
    "loop-vary": Scenario(
        "loop-vary",
        "Open the Reports folder, then search for Jev in it.",
        'type #1 "Jev"\nopen "Reports"\n---\ntype #1 " Reports"\nopen "Reports folder"\n---\n'
        'type #1 " in Reports"\nopen "Documents"\n',
        "never",
        audio="search",
    ),
    # --loop --scenario loop-cycle: two presses on labels that do nothing,
    # one per turn, in turn: no batch is the one before it and nothing fails,
    # so it counts the turns that run with no change on screen.
    "loop-cycle": Scenario(
        "loop-cycle",
        "Open the Reports folder, then search for Jev in it.",
        "\n---\n".join(["press #3", "press #7"] * 4) + "\n",
        "never",
        audio="search",
    ),
}
LOOPISH = {**LOOP_SCENARIOS, **LOOP_EXTRA}
# Run only by name (not in "all"): the answer task with a written answer of
# a few sentences, the length of a real one, so the card's time to its first
# words and to the whole answer differ by the time the model takes to write it.
ANSWER_EXTRA = {
    "answer-long": Scenario(
        "answer-long",
        "What does the result label say?",
        'say "The result label under the search field says No search yet. Nothing has been searched in this '
        "window so far, so there are no results to show. Type a name into the search field and press the "
        'Search button, and the label will list what was found."\ndone "answered"\n',
        "answer",
        audio="answer",
    ),
}
ALL_SCENARIOS = {**SCENARIOS, **LOOPISH, **ANSWER_EXTRA}

RESULTS = [(40, 250 + 26 * i, 400, 270 + 26 * i) for i in range(3)]
OPENED = (40, 340, 400, 356)
ACTIONS = (668, 400, 800, 440)
MENU = [(676, 336, 792, 358), (676, 362, 792, 384)]  # Rename, Archive: drawn above Actions


class BenchFixture:
    """A simulated FixtureApp: a search field, a Search button and a result
    label rendered with PIL, its accessibility table, a find bar and a
    scroll offset. Commands change its state like the real app would."""

    def __init__(self, full: bool = False):
        self.query = ""
        self.result = "No search yet"
        self.focused = False
        self.find_open = False
        self.scrolled = 0
        self.busy = False  # --busy-screen
        self.tick = 0
        # --loop: search results, an opened label and an inline Actions menu,
        # as in the real FixtureApp. Off for the other scenarios, so their
        # frames and element tables stay as they were recorded.
        self.full = full
        self.results: list[str] = []
        self.opened = "Nothing opened"
        self.menu_open = False
        self.capture_ms: list[float] = []  # drawing each frame (the capture stand-in)
        self.encode_ms: list[float] = []  # JPEG encoding each frame

    def render(self) -> bytes:
        t = time.perf_counter()
        im = self.draw()
        t1 = time.perf_counter()
        buf = BytesIO()
        im.save(buf, "JPEG", quality=70)
        self.capture_ms.append((t1 - t) * 1000)
        self.encode_ms.append((time.perf_counter() - t1) * 1000)
        return buf.getvalue()

    def draw(self) -> Image.Image:
        im = Image.new("RGB", (W, H), (236, 236, 236))
        d = ImageDraw.Draw(im)
        d.text((40, 60), "Fixture", fill=(0, 0, 0))
        d.rectangle(FIELD, fill=(255, 255, 255), outline=(60, 120, 255) if self.focused else (180, 180, 180), width=2)
        d.text((FIELD[0] + 8, FIELD[1] + 16), self.query or "Search", fill=(0, 0, 0) if self.query else (150, 150, 150))
        d.rectangle(BUTTON, fill=(60, 120, 255))
        d.text((BUTTON[0] + 40, BUTTON[1] + 16), "Search", fill=(255, 255, 255))
        d.text((40, 220), self.result, fill=(0, 0, 0))
        if self.scrolled:  # the page moved: the brain checks a scroll on the next frame
            d.text((40, 260), f"Scrolled {self.scrolled}", fill=(0, 0, 0))
        if self.busy:  # a live banner (a video, a ticker): pixels change, the accessibility table does not
            d.rectangle(BANNER, fill=(30, 30, 40))
            d.rectangle((0, BANNER[1], (self.tick * 53) % W, BANNER[1] + 12), fill=(255, 170, 0))
            d.text((24, BANNER[1] + 40), f"LIVE {self.tick}", fill=(255, 255, 255))
        if self.full:
            for r, text in zip(RESULTS, self.results, strict=False):
                d.text((r[0], r[1] + 4), text, fill=(20, 80, 220))
            d.text((OPENED[0], OPENED[1]), self.opened, fill=(90, 90, 90))
            d.rectangle(ACTIONS, fill=(255, 255, 255), outline=(180, 180, 180))
            d.text((ACTIONS[0] + 36, ACTIONS[1] + 14), "Actions", fill=(0, 0, 0))
            if self.menu_open:
                d.rectangle((668, 330, 800, 392), fill=(250, 250, 250), outline=(160, 160, 160))
                for r, text in zip(MENU, ("Rename", "Archive"), strict=True):
                    d.text((r[0] + 4, r[1] + 4), text, fill=(0, 0, 0))
        return im

    def elements(self) -> list[dict]:
        """What the client's AX read returns for this fixture (ax.elements)."""

        def box(r):
            return dict(x=r[0], y=r[1], w=r[2] - r[0], h=r[3] - r[1])

        extra = []
        if self.full:
            extra += [
                dict(n=4 + i, role="AXLink", title=text, id=f"result-{i + 1}", **box(r))
                for i, (r, text) in enumerate(zip(RESULTS, self.results, strict=False))
            ]
            extra.append(dict(n=7, role="AXStaticText", value=self.opened, id="opened-label", **box(OPENED)))
            extra.append(dict(n=8, role="AXButton", title="Actions", id="actions-button", **box(ACTIONS)))
            if self.menu_open:
                extra += [
                    dict(n=9 + i, role="AXMenuItem", title=t, id=f"menu-{t.lower()}", **box(r))
                    for i, (r, t) in enumerate(zip(MENU, ("Rename", "Archive"), strict=True))
                ]
        return [
            dict(
                n=1,
                role="AXTextField",
                placeholder="Search",
                id="search-field",
                **({"value": self.query} if self.query else {}),
                **box(FIELD),
            ),
            dict(n=2, role="AXButton", title="Search", id="search-button", **box(BUTTON)),
            dict(n=3, role="AXStaticText", value=self.result, id="result-label", **box((40, 220, 400, 236))),
            *extra,
        ]

    def search(self) -> None:
        self.result = f"Results for {self.query}" if self.query else "Type something first"
        if self.full:
            self.results = [f"{self.query} result {i}" for i in (1, 2, 3)] if self.query else []
            self.opened = "Nothing opened"

    def goal(self, expect: str) -> bool:
        """The task's end state, read from the app (what success and the --loop verifier check)."""
        return {
            "search": self.result == "Results for Jev",
            "open": self.opened == "Opened Jev result 2",
            "menu": self.opened == "Archive from the menu",
            "scroll": self.scrolled > 0,
            "find": self.find_open,
            "click": self.result != "No search yet",
            "never": False,
        }[expect]

    def apply(self, line: str) -> bool:
        """Run one command line; True when the picture changed."""
        parts = line.split()
        if not parts:
            return False
        if parts[0] == "press" and len(parts) > 1 and parts[1] in ("cmd+f", "ctrl+f"):
            changed = not self.find_open
            self.find_open = True
            return changed
        if parts[0] == "scroll":
            self.scrolled += 1
            return True
        before = (self.query, self.result, self.focused, self.opened, self.menu_open)
        if len(parts) > 1 and parts[1].startswith("#"):  # element command: press #N, type #N "...", focus #N
            n = int(parts[1][1:])
            if parts[0] in ("press", "focus", "type") and n == 1:
                self.focused = True
            if parts[0] == "type" and n == 1:
                self.query += line.split(" ", 2)[2].strip().strip('"')
            if parts[0] == "press" and n == 2:
                self.focused = False
                self.search()
            if self.full and parts[0] == "press":
                if 4 <= n < 4 + len(self.results):
                    self.opened = f"Opened {self.results[n - 4]}"
                elif n == 8:
                    self.menu_open = not self.menu_open
                elif n in (9, 10) and self.menu_open:
                    self.opened = f"{('Rename', 'Archive')[n - 9]} from the menu"
                    self.menu_open = False
        elif parts[0] == "click":
            x, y = int(parts[1]), int(parts[2])
            inside = lambda r: r[0] <= x <= r[2] and r[1] <= y <= r[3]  # noqa: E731
            self.focused = inside(FIELD)
            if inside(BUTTON):
                self.search()
        elif parts[0] == "type" and self.focused:
            self.query += line.split(" ", 1)[1].strip().strip('"')
        elif parts[0] == "press" and parts[1] == "return" and self.focused:
            self.search()
        return (self.query, self.result, self.focused, self.opened, self.menu_open) != before


def shown_goal(shown: dict[int, bool], seqs: list[int]) -> bool:
    """The goal as the newest of `seqs` showed it when it was drawn; a
    question without a known frame is judged on the newest frame sent."""
    known = [s for s in seqs if s in shown]
    if known:
        return shown[max(known)]
    return shown[max(shown)] if shown else False


class BenchSTT:
    """Stand-in speech-to-text: the scenario's transcript after a fixed delay."""

    name = "bench"

    def __init__(self, text: str, delay_s: float):
        self.text, self.delay_s = text, delay_s

    async def transcribe(self, pcm: bytes, rate: int) -> str:
        await asyncio.sleep(self.delay_s)
        return self.text


def load_pcm(name: str) -> bytes:
    from freefall.audio import read_wav
    from freefall.audio.sources import resample

    pcm, rate = read_wav(FIX / f"{name}.wav")
    return resample(pcm, rate, RATE)


def last_voiced_s(pcm: bytes, rate: int = RATE, threshold_db: float = -40.0) -> float:
    """End of the last voiced 20 ms frame (bench_live's definition of speech end)."""
    from freefall.audio.vad import rms_dbfs

    step = rate // 50 * 2
    end = 0.0
    for i in range(0, len(pcm), step):
        if rms_dbfs(pcm[i : i + step]) > threshold_db:
            end = min(len(pcm), i + step) / 2 / rate
    return end


def noise(n_samples: int, rng: random.Random, level: int = 30) -> bytes:
    """Quiet room noise (about -60 dBFS), seeded."""
    return array.array("h", (int(rng.gauss(0, level)) for _ in range(n_samples))).tobytes()


def mix_noise(pcm: bytes, rng: random.Random) -> bytes:
    a = array.array("h")
    a.frombytes(pcm)
    n = array.array("h")
    n.frombytes(noise(len(a), rng))
    return array.array("h", (max(-32768, min(32767, x + y)) for x, y in zip(a, n, strict=True))).tobytes()


def make_endpointer(spec: str):
    """A callable fed each sent chunk; True once the utterance has ended."""
    if spec.startswith("release:"):
        return None
    from freefall.audio.vad import EnergyVAD

    vad = EnergyVAD(rate=RATE)
    return lambda chunk: any(e.kind == "end" for e in vad.feed(chunk))


def fan(n_samples: int, rng: random.Random, level: float = 600.0) -> bytes:
    """Steady low-passed noise, about -35 dBFS: a fan or hum close to the mic."""
    out = array.array("h")
    lp = 0.0
    for _ in range(n_samples):
        lp = 0.9 * lp + 0.1 * rng.gauss(0, 1)
        out.append(max(-32768, min(32767, int(lp * level * 4.4))))
    return out.tobytes()


def replay_cases() -> dict[str, tuple[bytes, bytes]]:
    """name -> (what the mic hears, the speech alone): every bench request,
    plus "Scroll down" followed by a fan and by a cough."""
    from freefall.audio import read_wav
    from freefall.audio.sources import resample

    cases = {p.stem: (load_pcm(p.stem),) * 2 for p in sorted(FIX.glob("*.wav"))}
    scroll = load_pcm("scroll")
    cough_pcm, cough_rate = read_wav(ROOT / "tests" / "fixtures" / "voice" / "cough.wav")
    gap = b"\0\0" * int(RATE * 0.3)
    cases["scroll+cough"] = (scroll + gap + resample(cough_pcm, cough_rate, RATE), scroll)
    cases["scroll+fan"] = (scroll, scroll)  # the fan is added per run, after the speech
    return cases


def replay(args) -> dict:
    """End of speech only: feed each case through audio/vad.py's EnergyVAD in
    40 ms chunks (no realtime, no brain) with seeded room noise and a 3 s tail.
    Records when it ended relative to the last voiced sample of the speech, and
    whether it ended before that (a cut-off: the rest of the request is lost)."""
    from freefall.audio.vad import EnergyVAD

    rng = random.Random(args.seed)
    step = int(RATE * CHUNK_S) * 2
    out: dict = {}
    for name, (heard, speech) in replay_cases().items():
        speech_end = last_voiced_s(speech)
        runs = []
        for _ in range(args.runs):
            pcm = mix_noise(heard, rng)
            tail_n = RATE * 3
            tail = fan(tail_n, rng) if name == "scroll+fan" else noise(tail_n, rng)
            pcm += tail
            vad = EnergyVAD(rate=RATE)
            end_s = None
            for i in range(0, len(pcm), step):
                if any(e.kind == "end" for e in vad.feed(pcm[i : i + step])):
                    end_s = min(len(pcm), i + step) / 2 / RATE
                    break
            runs.append(
                {
                    "endpoint_ms": None if end_s is None else round((end_s - speech_end) * 1000),
                    "cut_off": end_s is not None and end_s < speech_end,
                    "no_end": end_s is None,
                }
            )
        out[name] = runs
    return out


def replay_table(results: dict) -> str:
    rows = [
        "| audio | endpoint p50 / p95 | cut off early | no end within 3 s |",
        "|---|---:|---:|---:|",
    ]
    for name, runs in results.items():
        xs = [r["endpoint_ms"] for r in runs if r["endpoint_ms"] is not None and not r["cut_off"]]
        m, p = pct(xs, 0.5), pct(xs, 0.95)
        cell = "-" if m is None else f"{m:.0f} / {p:.0f}"
        cut = sum(r["cut_off"] for r in runs)
        never = sum(r["no_end"] for r in runs)
        rows.append(f"| {name} | {cell} | {cut}/{len(runs)} | {never}/{len(runs)} |")
    return "\n".join(rows)


def make_codex_stub(folder: Path) -> tuple[Path, Path]:
    """A `codex` executable that is tests/codex_stub.py (no model, no network),
    and the settings file it loads. Freefall gives Codex a trimmed
    environment, so the settings travel in that file. BENCH_CODEX_START_MS
    delays `app-server` before it answers: a cold start of that length."""
    folder.mkdir(parents=True, exist_ok=True)
    settings = folder / "settings.json"
    settings.write_text("{}")
    exe = folder / "codex"
    exe.write_text(
        f"#!{sys.executable}\nimport json, os, runpy, sys, time\n"
        f"os.environ.update(json.load(open({str(settings)!r}, encoding='utf-8')))\n"
        "if sys.argv[1:2] == ['app-server']:\n"
        "    time.sleep(float(os.environ.get('BENCH_CODEX_START_MS') or 0) / 1000)\n"
        f"runpy.run_path({str(ROOT / 'tests' / 'codex_stub.py')!r}, run_name='__main__')\n",
        encoding="utf-8",
    )
    exe.chmod(0o755)
    return exe, settings


async def one_run(port: int, sc: Scenario, pcm: bytes, speech_end_s: float, args, rng: random.Random) -> dict:
    from websockets.asyncio.client import connect
    from websockets.exceptions import ConnectionClosed

    fx = BenchFixture(full=sc.name in LOOPISH)
    fx.busy = args.busy_screen
    shown: dict[int, bool] = {}  # frame seq -> the goal as that frame shows it
    if fx.full:
        JUDGE["goal"] = lambda seqs: shown_goal(shown, seqs)
    t0 = time.monotonic()
    seq = 0
    marks: dict[str, float] = {}
    said: list[str] = []
    # What the answer card was sent, in order: streamed words (str), a
    # withdrawal (None), a complete say line (("whole", text)).
    card: list = []
    acted: list[str] = []
    final: dict = {}
    done = asyncio.Event()

    def mark(key: str) -> None:
        marks.setdefault(key, time.monotonic())

    async with connect(f"ws://127.0.0.1:{port}/v1/session", max_size=8 << 20) as ws:

        async def event(kind, **data):
            await ws.send(
                json.dumps(dict(type=kind, id=uuid.uuid4().hex, session="", ts=time.monotonic() - t0, data=data))
            )

        last_table: list = [None, None]

        async def send_table(frame_seq):
            await asyncio.sleep(args.ax_ms / 1000)
            els = fx.elements()
            if els == last_table[1]:
                await event("ax.elements", table=last_table[0], frame_seq=frame_seq, frame=[W, H], unchanged=True)
                return
            last_table[:] = [f"e{frame_seq}", els]
            await event("ax.elements", table=last_table[0], frame_seq=frame_seq, frame=[W, H], elements=els)

        async def frame(changed):
            nonlocal seq
            seq += 1
            jpeg = fx.render()
            if fx.full:
                shown[seq] = fx.goal(sc.expect)
            await ws.send(HEADER.pack(1, time.monotonic() - t0, seq) + jpeg)
            await event("media.frame.meta", seq=seq, width=W, height=H, display=1, scale=2.0, changed_rect=changed)
            spawn(send_table(seq))

        background: set[asyncio.Task] = set()

        def spawn(coro) -> None:
            async def quiet():
                try:
                    await coro
                except ConnectionClosed:
                    pass  # the run ended while this frame or table was on its way

            task = asyncio.create_task(quiet())
            background.add(task)
            task.add_done_callback(background.discard)

        async def heartbeat():
            while True:
                await asyncio.sleep(1.0)
                await frame([])

        async def banner():
            """--busy-screen: the banner moves every --busy-ms, a large changed area."""
            while True:
                await asyncio.sleep(args.busy_ms / 1000)
                fx.tick += 1
                await frame([BANNER[0], BANNER[1], BANNER[2] - BANNER[0], BANNER[3] - BANNER[1]])

        async def later_frame():
            await asyncio.sleep(args.render_ms / 1000)
            await frame([0, 0, W, H // 2])

        async def speak():
            """Stream the request in real time, then end it like the client would."""
            await asyncio.sleep(0.3)
            step = int(RATE * CHUNK_S) * 2
            endpoint = make_endpointer(args.endpoint)
            release_s = speech_end_s + float(args.endpoint.split(":", 1)[1]) / 1000 if endpoint is None else None
            start = time.monotonic()
            marks["speech_end"] = start + speech_end_s
            i = 0
            tail = noise(step // 2, rng)
            while True:
                at = start + i * CHUNK_S
                await asyncio.sleep(max(0.0, at - time.monotonic()))
                chunk = pcm[i * step : (i + 1) * step] or tail
                await ws.send(HEADER.pack(2, time.monotonic() - t0, i + 1) + chunk)
                i += 1
                sent_s = i * CHUNK_S
                if endpoint is not None and endpoint(chunk) and sent_s >= speech_end_s:
                    break
                if release_s is not None and sent_s >= release_s:
                    break
                if sent_s > len(pcm) / 2 / RATE + 5:
                    break  # the endpoint never fired: end it anyway (counted below)
            mark("endpoint")
            await event("input.audio.end")

        await event(
            "session.create",
            client="bench-speed",
            displays=[],
            modes=["dry-run", "background"],
            mode="background",
            input_backend="sim",
            target_app="FixtureSim",
            # Shows a say line's words while they stream, as the Mac app does
            # (a brain without it sends each line only when it is complete).
            capabilities=["say.stream"],
        )
        await frame([0, 0, W, H])
        hb = asyncio.create_task(heartbeat())
        busy = asyncio.create_task(banner()) if args.busy_screen else None
        talker = None
        try:
            async with asyncio.timeout(args.timeout):
                async for raw in ws:
                    if isinstance(raw, bytes):
                        continue  # spoken replies (off by default) are not a written answer
                    msg = json.loads(raw)
                    kind, data = msg["type"], msg["data"]
                    if kind == "session.created":
                        talker = asyncio.create_task(speak())
                        continue
                    if "endpoint" not in marks:
                        continue  # nothing before the request counts as feedback for it
                    if kind == "computer.label.updated" and data.get("label") not in ("Listening", "Paused"):
                        mark("feedback")
                    elif kind in ("ink.draw", "confirm.request"):
                        mark("feedback")
                        if kind == "ink.draw":
                            mark("pointer")
                    elif kind == "computer.safety.started":
                        if data.get("target"):
                            mark("feedback")
                            mark("pointer")
                    elif kind == "say.partial":
                        # Words of a say line still streaming: the card shows them.
                        if data.get("withdrawn"):
                            card.append(None)
                        elif data.get("text"):
                            mark("feedback")
                            mark("answer")
                            card.append(data["text"])
                    elif kind == "say":
                        mark("feedback")
                        mark("answer")
                        mark("answer_full")
                        said.append(data.get("text", ""))
                        card.append(("whole", data.get("text", "")))
                    elif kind == "computer.commands":
                        mark("feedback")
                        if any(c.get("target") for c in data["cmds"]):
                            mark("pointer")
                        for c in data["cmds"]:
                            await asyncio.sleep(args.exec_ms / 1000)
                            verb = c["line"].split()[0]
                            if verb == "open":
                                # The simulated Mac has no app or folder by any name, as
                                # the real client answers for one it cannot find.
                                result = dict(cmd_id=c["cmd_id"], ok=False, error="open_not_found")
                                changed = False
                            else:
                                result = dict(cmd_id=c["cmd_id"], ok=True, at=time.monotonic() - t0)
                                changed = fx.apply(c["line"])
                            await event("computer.command.results", results=[result])
                            if verb in ACTS and result["ok"]:
                                mark("action")
                                acted.append(c["line"])
                            if changed:
                                spawn(later_frame())
                    if kind == "confirm.request":
                        await event("confirm.reply", confirm_id=data["confirm_id"], approved=True)
                    elif kind == "task.updated" and data.get("state") in ("done", "stopped"):
                        if data.get("title") == sc.transcript:
                            final.update(data)
                            mark("done")
                            done.set()
                            break
                    elif kind == "error" and data.get("code") in ("audio", "audio_busy", "audio_empty"):
                        final.update(state="error", note=data.get("message"))
                        break
        except TimeoutError:
            final.setdefault("state", "timeout")
        finally:
            for task in [hb, busy, talker, *background]:
                if task:
                    task.cancel()

    JUDGE["goal"] = None
    reached = any("No search yet" in s for s in said) if sc.expect == "answer" else fx.goal(sc.expect)
    # A goal that is never reached (loop-fail) succeeds when the loop stops on
    # its own without claiming it is done; every other goal must be reached.
    ok = (
        final.get("state") not in (None, "done", "timeout")
        if sc.expect == "never"
        else final.get("state") == "done" and reached
    )
    # The card shows the same answer, only earlier: streamed words are always
    # the start of the complete line that follows them, and never stay on the
    # card without one.
    same_card = card_consistent(card)
    ok = ok and same_card
    end = marks.get("speech_end")

    def since(key):
        return None if end is None or key not in marks else round((marks[key] - end) * 1000)

    out = {
        "ok": bool(ok),
        "state": final.get("state"),
        "note": final.get("note") or final.get("summary") or final.get("reason"),
        "endpoint_ms": since("endpoint"),
        "feedback_ms": since("feedback"),
        "pointer_ms": since("pointer"),
        "action_ms": since("action"),
        "answer_ms": since("answer"),
        "answer_full_ms": since("answer_full"),
        "answer_streamed": any(isinstance(c, str) for c in card),
        "same_card": same_card,
        "done_ms": since("done"),
        "acted": acted,
    }
    if fx.full:
        out["capture_ms"] = [round(x, 2) for x in fx.capture_ms]
        out["encode_ms"] = [round(x, 2) for x in fx.encode_ms]
    return out


def card_consistent(card: list) -> bool:
    """True when every run of streamed words (str) grows into the complete
    say line that ends it (("whole", text)), or is taken back (None) before
    anything else is shown: the card never shows words the answer does not
    start with, and none stay without their line."""
    words: str | None = None
    for item in card:
        if isinstance(item, str):
            if words is not None and not item.startswith(words):
                return False
            words = item
        elif item is None:
            words = None
        else:
            if words is not None and not item[1].startswith(words):
                return False
            words = None
    return words is None


def merged_ms(spans: list[tuple[float, float]]) -> float:
    """Total ms covered by (start, end) spans in seconds, overlaps counted once."""
    total, end = 0.0, None
    for a, b in sorted(s for s in spans if s[0] is not None and s[1] is not None and s[1] > s[0]):
        if end is None or a > end:
            total += b - a
            end = b
        elif b > end:
            total += b - end
            end = b
    return total * 1000


def loop_steps(events: list[dict]) -> dict:
    """--loop: one run's steps from the brain's own session log.

    A step is one planner call and the commands it wrote. Per step:
      frame_age   newest frame captured (on the brain) -> model request sent
      model       request sent -> its last command line ended (the stub's fixed wait plus streaming)
      action      a command line ended -> its input was posted (safety gate and any decision)
      app         input posted -> first changed frame after it
      verify      the step's last input posted -> the next step's planner request, or the end of the
                  task (waiting for the screen to change, the element table and the step_done decision)
      step        model request sent -> the next step's planner request, or the end of the task
    A planner turn started while a step was verified, then cancelled when it
    verified done, counts as a cancelled turn, not a step. Per run: idle is
    the task time when no model call, decider call or command dispatch was
    running (waits for frames and settling)."""
    start = next((e["t"] for e in events if e.get("type") == "task_start"), None)
    done = next((e for e in events if e.get("type") == "run_done"), None)
    turns = {e["turn"]: e for e in events if e.get("type") == "turn"}
    turns_done = {e["turn"]: e for e in events if e.get("type") == "turn_done"}
    timings = [e for e in events if e.get("type") == "timing"]
    decisions = [e for e in events if e.get("type") == "decision"]
    end_t = done["t"] if done else None
    requests = sorted(t["request_t"] for n, t in turns.items() if n in turns_done and t.get("request_t") is not None)
    steps = []
    busy: list[tuple[float, float]] = []
    cancelled = 0
    for n, t in sorted(turns.items()):
        req = t.get("request_t")
        if n not in turns_done:
            # Started while the last step was being verified, then cancelled
            # when it verified done: model time that ran, but no step.
            cancelled += 1
            busy.append((req, end_t))
            continue
        cmds = [c for c in timings if c.get("turn") == n]
        # The model's reply: to the end of its last command line (the turn
        # itself also waits for those commands to be dispatched).
        lines = [c["line_done_t"] for c in cmds if c.get("line_done_t") is not None]
        reply = max(lines) if lines else turns_done[n]["t"]
        busy.append((req, reply))
        posted = [c["dispatched_t"] for c in cmds if c.get("dispatched_t") is not None]
        nxt = next((r for r in requests if req is not None and r > req), end_t)
        last = max(posted, default=None)
        steps.append(
            {
                "frame_age_ms": None
                if t.get("frame_t") is None or req is None
                else round((req - t["frame_t"]) * 1000, 1),
                "model_ms": None if req is None or reply is None else round((reply - req) * 1000, 1),
                "action_ms": [c["clocks"]["dispatch"] for c in cmds if c.get("clocks", {}).get("dispatch") is not None],
                "app_ms": [
                    c["clocks"]["app_response"] for c in cmds if c.get("clocks", {}).get("app_response") is not None
                ],
                "verify_ms": None if last is None or nxt is None else round((nxt - last) * 1000, 1),
                "step_ms": None if req is None or nxt is None else round((nxt - req) * 1000, 1),
                "commands": len(cmds),
            }
        )
        busy += [(c.get("line_done_t"), c.get("dispatched_t")) for c in cmds]
    busy += [(d["t"] - d["ms"] / 1000, d["t"]) for d in decisions if d.get("ms") is not None]
    task_ms = None if start is None or end_t is None else (end_t - start) * 1000
    if start is not None and end_t is not None:
        busy = [(max(a, start), min(b, end_t)) for a, b in busy if a is not None and b is not None]
    return {
        "steps": steps,
        "task_ms": None if task_ms is None else round(task_ms, 1),
        "idle_ms": None if task_ms is None else round(task_ms - merged_ms(busy), 1),
        "cancelled_turns": cancelled,
        "decider_calls": len(decisions),
        "decision_ms": [d["ms"] for d in decisions if d.get("ms") is not None],
        "status": done.get("status") if done else None,
    }


async def _run_all(args) -> dict:
    from freefall.config import load_config
    from freefall.server import Hub
    from freefall.server import session as session_mod
    from websockets.asyncio.server import serve

    scratch = Path(args.scratch).resolve()  # absolute: Freefall trusts only an absolute Codex path
    runs_dir = scratch / f"speed-{args.label}"
    shutil.rmtree(runs_dir, ignore_errors=True)
    scratch.mkdir(parents=True, exist_ok=True)
    empty_config = isolate(scratch)
    try:
        from freefall.server import dispatch

        dispatch.SCRIPTED_VENDORS.clear()  # this process drives only the simulated fixture
    except (ImportError, AttributeError):
        pass
    rng = random.Random(args.seed)
    stt_holder: dict = {}
    session_mod.make_stt = lambda spec, cfg: stt_holder["stt"]  # the stand-in, for this process only
    overrides = {
        "provider": "fake:scripted",
        "decider": "fake",
        "runs_dir": str(runs_dir),
        "stt": "fake:",
        "data_dir": str(scratch / "data"),
    }
    codex_settings = None
    if args.planner == "codex-stub":
        exe, codex_settings = make_codex_stub(scratch / "codex-stub")
        overrides.update(provider="chatgpt:", codex_bin=str(exe), data_dir=str(scratch / "codex-stub" / "data"))
    cfg = load_config(str(empty_config), overrides)  # only this empty file: no user or project config
    cfg.log_sessions = True
    hub = Hub(cfg)
    names = (
        [args.scenario]
        if args.scenario != "all"
        else list(LOOP_SCENARIOS if getattr(args, "loop", False) else SCENARIOS)
    )
    out: dict = {}
    async with serve(hub.websocket, "127.0.0.1", args.port, max_size=8 << 20, origins=[None]):
        for name in names:
            sc = ALL_SCENARIOS[name]
            pcm_clean = load_pcm(sc.audio or name)
            speech_end_s = last_voiced_s(pcm_clean)
            script = scratch / f"speed-script-{args.label}-{name}.txt"
            script.write_text(sc.script)
            if codex_settings is not None:
                turns = [[ln for ln in t.splitlines() if ln.strip()] for t in sc.script.split("---")]
                codex_settings.write_text(
                    json.dumps(
                        {"CODEX_STUB_LINES": json.dumps(turns), "BENCH_CODEX_START_MS": str(args.codex_start_ms)}
                    )
                )
            runs = []
            for i in range(1, args.runs + 1):
                jitter = lambda: rng.uniform(1 - args.jitter, 1 + args.jitter)  # noqa: E731
                stt_holder["stt"] = BenchSTT(sc.transcript, args.stt_ms * jitter() / 1000)
                os.environ.update(
                    FREEFALL_FAKE_SCRIPT_FILE=str(script),
                    FREEFALL_FAKE_TTFT_MS=str(args.ttft_ms * jitter()),
                    FREEFALL_FAKE_CHUNK_MS="10",
                    FREEFALL_FAKE_DECIDE_MS=str(args.decide_ms),
                    FREEFALL_FAKE_ANSWERS=json.dumps({"step_done": 0.95, "risk": 0, "needs_replan": 0.05}),
                )
                pcm = mix_noise(pcm_clean, rng)
                before = set(runs_dir.glob("*.jsonl")) if runs_dir.exists() else set()
                MODEL_FRAMES.update(planner=0, decider=0)
                MODEL_CALLS.clear()
                r = await one_run(args.port, sc, pcm, speech_end_s, args, rng)
                await asyncio.sleep(0.2)  # let the session close its log
                r["planner_frames"], r["decider_frames"] = MODEL_FRAMES["planner"], MODEL_FRAMES["decider"]
                r["model_frames"] = r["planner_frames"] + r["decider_frames"]
                if codex_settings is not None:
                    from freefall.providers import chatgpt

                    await chatgpt.close_all()  # every run starts like a fresh app launch
                events = []
                for p in sorted(set(runs_dir.glob("*.jsonl")) - before):
                    events += [json.loads(x) for x in p.read_text().splitlines() if x.strip()]
                r["planner_turns"] = sum(1 for e in events if e.get("type") == "turn_done")
                r["replans_skipped"] = sum(1 for e in events if e.get("type") == "replan_skipped")
                r["run"] = i
                if name in LOOPISH:
                    r["loop"] = loop_steps(events)
                    r["model_calls"] = model_call_stats(MODEL_CALLS)
                runs.append(r)
                print(
                    f"{name} {i}: {'ok' if r['ok'] else 'FAIL'} state={r['state']} endpoint={r['endpoint_ms']} "
                    f"feedback={r['feedback_ms']} action={r['action_ms']} answer={r['answer_ms']} "
                    f"done={r['done_ms']} turns={r['planner_turns']} frames={r['model_frames']}"
                    + (f" task={r['loop']['task_ms']} idle={r['loop']['idle_ms']}" if "loop" in r else ""),
                    flush=True,
                )
            out[name] = runs
    return out


ISOLATED_PREFIXES = ("FREEFALL_", "FREEFALL_")


def isolate(scratch: Path) -> Path:
    """Keep a bench run off the user's own Freefall: HOME (and USERPROFILE)
    inside the scratch folder, so the acting lock, the control socket and
    every home-relative path are the bench's own and the real app is never
    refused a task while it runs; no API key and no FREEFALL_ or
    FREEFALL_ variable from the shell. Returns an empty config file to load
    instead of the user's and the project's. main_async puts the
    environment back afterwards."""
    home = scratch / "h"  # short: control socket paths must fit in 104 bytes
    home.mkdir(parents=True, exist_ok=True)
    for k in [k for k in os.environ if k.endswith("_API_KEY") or k.startswith(ISOLATED_PREFIXES)]:
        del os.environ[k]  # nothing in this process can call a model or read the user's settings
    os.environ.update(HOME=str(home), USERPROFILE=str(home))
    empty = scratch / "bench-config.toml"
    empty.write_text("", encoding="utf-8")
    return empty


async def main_async(args) -> dict:
    undo = count_model_frames()
    env = dict(os.environ)
    try:
        return await _run_all(args)
    finally:
        undo()  # tests run in the same process: leave the classes as they were
        os.environ.clear()
        os.environ.update(env)


COLUMNS = (
    ("endpoint", "endpoint_ms"),
    ("feedback", "feedback_ms"),
    ("pointer", "pointer_ms"),
    ("action", "action_ms"),
    ("answer", "answer_ms"),
    ("done", "done_ms"),
)


def mean_frames(runs: list[dict]) -> str:
    """Older runs have no frame measurements. Keep measured zeros in the mean."""
    counted = [r["model_frames"] for r in runs if r.get("model_frames") is not None]
    return "-" if not counted else f"{sum(counted) / len(counted):.1f}"


def table(results: dict) -> str:
    """p50 / p95 in ms from the end of speech; '-' where the scenario has no such event."""
    head = (
        "| scenario | "
        + " | ".join(f"{c} p50 / p95" for c, _ in COLUMNS)
        + " | planner calls | frames to model | success |"
    )
    rows = [head, "|---|" + "---:|" * (len(COLUMNS) + 3)]
    for name, runs in results.items():
        cells = []
        for _, key in COLUMNS:
            xs = [r[key] for r in runs if r[key] is not None]
            m, p = pct(xs, 0.5), pct(xs, 0.95)
            cells.append("-" if m is None else f"{m:.0f} / {p:.0f}")
        turns = sum(r["planner_turns"] for r in runs) / max(1, len(runs))
        frames = mean_frames(runs)
        ok = sum(1 for r in runs if r["ok"])
        rows.append(f"| {name} | " + " | ".join(cells) + f" | {turns:.1f} | {frames} | {ok}/{len(runs)} |")
    return "\n".join(rows)


def _mp(xs: list) -> str:
    """median / p90 of the values, '-' for none."""
    xs = [x for x in xs if x is not None]
    if not xs:
        return "-"
    m, p = pct(xs, 0.5), pct(xs, 0.9)
    fmt = "{:.1f}" if m < 10 else "{:.0f}"  # small counts and frame times keep a decimal
    return f"{fmt.format(m)} / {fmt.format(p)}"


def loop_table(results: dict) -> str:
    """--loop: median / p90 over runs (per run, per step or per frame, as named)."""
    rows = [
        "| task | success | steps | cancelled turns | commands | decider calls | screenshots per step | task ms | "
        "idle ms | capture ms (frame) | encode ms (frame) | frame age ms (step) | model ms (step) | "
        "action ms (command) | app ms (command) | verify ms (step) |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for name, runs in results.items():
        lp = [r["loop"] for r in runs if "loop" in r]
        steps = [s for x in lp for s in x["steps"]]
        shots = [r["model_frames"] / len(r["loop"]["steps"]) for r in runs if r.get("loop", {}).get("steps")]
        cells = [
            f"{sum(1 for r in runs if r['ok'])}/{len(runs)}",
            _mp([len(x["steps"]) for x in lp]),
            _mp([x["cancelled_turns"] for x in lp]),
            _mp([sum(s["commands"] for s in x["steps"]) for x in lp]),
            _mp([x["decider_calls"] for x in lp]),
            _mp(shots),
            _mp([x["task_ms"] for x in lp]),
            _mp([x["idle_ms"] for x in lp]),
            _mp([v for r in runs for v in r.get("capture_ms", [])]),
            _mp([v for r in runs for v in r.get("encode_ms", [])]),
            _mp([s["frame_age_ms"] for s in steps]),
            _mp([s["model_ms"] for s in steps]),
            _mp([v for s in steps for v in s["action_ms"]]),
            _mp([v for s in steps for v in s["app_ms"]]),
            _mp([s["verify_ms"] for s in steps]),
        ]
        rows.append(f"| {name} | " + " | ".join(cells) + " |")
    return "\n".join(rows)


def model_calls_table(results: dict) -> str:
    """--loop: what the model calls of each task look like to a provider (model_call_stats), median / p90."""
    rows = [
        "| task | planner calls | decider calls | prefix kept (planner call) | system prompt same | "
        "images sent | images unique | repeat images | requests with a frame twice |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for name, runs in results.items():
        mc = [r["model_calls"] for r in runs if "model_calls" in r]
        if not mc:
            continue
        cells = [
            _mp([m["planner_calls"] for m in mc]),
            _mp([m["decider_calls"] for m in mc]),
            _mp([k for m in mc for k in m["prefix_kept"]]),
            f"{sum(m['system_same'] for m in mc)}/{sum(m['planner_calls'] for m in mc)}",
            _mp([m["images_sent"] for m in mc]),
            _mp([m["images_unique"] for m in mc]),
            _mp([m["repeat_images"] for m in mc]),
            str(sum(m["same_frame_twice"] for m in mc)),
        ]
        rows.append(f"| {name} | " + " | ".join(cells) + " |")
    return "\n".join(rows)


def launch_table(results: dict) -> str:
    runs = results["launch"]
    rows = ["| from brain process start | median ms | p90 ms | n |", "|---|---:|---:|---:|"]
    for key, label in (
        ("listening_ms", "brain listening (first WebSocket connect)"),
        ("session_ms", "session created"),
        ("ready_ms", "ready: first frame captured, encoded and sent"),
    ):
        xs = [r[key] for r in runs if r.get(key) is not None]
        m, p = pct(xs, 0.5), pct(xs, 0.9)
        f = lambda v: "-" if v is None else f"{v:.0f}"  # noqa: E731
        rows.append(f"| {label} | {f(m)} | {f(p)} | {len(xs)}/{len(runs)} |")
    return "\n".join(rows)


def launch_runs(args) -> dict:
    """--launch: launch to ready, `args.runs` times. Each run starts a fresh
    brain process (`python -m freefall serve`, fake planner and decider,
    nothing hosted) with HOME inside the scratch folder (or, when that path is
    too long for its control socket, a short temporary one: launch_home), so
    it reads no user config and writes nothing to the real ~/.freefall or the
    app's brain.json. A simulated client connects as soon as the port
    answers, opens a session and sends its first frame. Clocks are ms from
    just before the process was started."""
    scratch = Path(args.scratch).resolve()
    scratch.mkdir(parents=True, exist_ok=True)  # the brains' working folder
    home, made = launch_home(scratch, args.port)
    try:
        return _launch_runs(args, scratch, home)
    finally:
        if made:
            shutil.rmtree(home, ignore_errors=True)


SOCKET_PATH_MAX = 103  # sun_path holds 104 bytes on macOS, the trailing NUL included


def socket_fits(home: Path, port: int) -> bool:
    return len(str(home / ".freefall" / f"control-{port}.sock").encode()) <= SOCKET_PATH_MAX


def launch_home(scratch: Path, port: int) -> tuple[Path, bool]:
    """HOME for the launched brains, and whether it was made for this run.
    scratch/h when the brain's control socket path under it fits; from a
    longer checkout path, a fresh private folder under the system temp
    directory (or /tmp when that one is long too), removed after the runs."""
    home = scratch / "h"
    if socket_fits(home, port):
        home.mkdir(parents=True, exist_ok=True)
        return home, False
    for base in (tempfile.gettempdir(), "/tmp"):
        # mkdtemp adds 8 characters to the prefix.
        if os.path.isdir(base) and socket_fits(Path(base) / "ffb-xxxxxxxx", port):
            return Path(tempfile.mkdtemp(prefix="ffb-", dir=base)), True  # 0700, empty
    raise SystemExit(f"no folder short enough for the brain's control socket (--scratch {scratch}); pass a shorter one")


def port_in_use(port: int) -> bool:
    """Something already answers on this loopback port (another bench run, a
    brain): a launched brain could not bind it, and the client would time
    that other server instead."""
    import socket

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", port)) == 0


def _launch_runs(args, scratch: Path, home: Path) -> dict:
    import freefall
    from websockets.asyncio.client import connect
    from websockets.exceptions import InvalidHandshake

    if port_in_use(args.port):
        raise SystemExit(f"port {args.port} is already in use (another bench run?); pass --port with a free one")

    env = {k: v for k, v in os.environ.items() if not k.endswith("_API_KEY") and not k.startswith(ISOLATED_PREFIXES)}
    # Path.home() reads HOME on POSIX and USERPROFILE on Windows.
    env.update(HOME=str(home), USERPROFILE=str(home), PYTHONPATH=str(Path(freefall.__file__).resolve().parents[1]))
    cmd = [sys.executable, "-m", "freefall", "serve", "--port", str(args.port), "--provider", "fake:scripted"]
    cmd += ["--decider", "fake", "--stt", "fake:", "--only-named-hosted"]

    async def client(t0: float) -> dict:
        marks: dict = {}
        deadline = t0 + args.timeout
        while time.monotonic() < deadline:
            try:
                ws = await connect(f"ws://127.0.0.1:{args.port}/v1/session", max_size=8 << 20, open_timeout=1)
                break
            except (OSError, InvalidHandshake):  # not listening yet
                await asyncio.sleep(0.005)
        else:
            return marks
        marks["listening_ms"] = (time.monotonic() - t0) * 1000
        async with ws:
            await ws.send(
                json.dumps(
                    dict(
                        type="session.create",
                        id=uuid.uuid4().hex,
                        session="",
                        ts=0.0,
                        data=dict(
                            client="bench-speed",
                            displays=[],
                            modes=["dry-run", "background"],
                            mode="background",
                            input_backend="sim",
                            target_app="FixtureSim",
                        ),
                    )
                )
            )
            async with asyncio.timeout(args.timeout):
                async for raw in ws:
                    if isinstance(raw, str) and json.loads(raw)["type"] == "session.created":
                        break
            marks["session_ms"] = (time.monotonic() - t0) * 1000
            fx = BenchFixture(full=True)
            await ws.send(HEADER.pack(1, time.monotonic() - t0, 1) + fx.render())
            meta = dict(seq=1, width=W, height=H, display=1, scale=2.0, changed_rect=[0, 0, W, H])
            await ws.send(json.dumps(dict(type="media.frame.meta", id=uuid.uuid4().hex, session="", ts=0.0, data=meta)))
            marks["ready_ms"] = (time.monotonic() - t0) * 1000
        return marks

    runs = []
    for i in range(1, args.runs + 1):
        t0 = time.monotonic()
        proc = subprocess.Popen(cmd, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, cwd=scratch)
        try:
            r = asyncio.run(client(t0))
        finally:
            proc.terminate()
            try:
                proc.wait(5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(5)
        r = {k: round(v, 1) for k, v in r.items()}
        r["run"] = i
        runs.append(r)
        print(f"launch {i}: " + " ".join(f"{k}={v}" for k, v in r.items() if k != "run"), flush=True)
    return {"launch": runs}


def machine() -> str:
    chip = ""
    if sys.platform == "darwin":
        try:
            chip = subprocess.run(
                ["sysctl", "-n", "machdep.cpu.brand_string"], capture_output=True, text=True, timeout=5
            ).stdout.strip()
        except (OSError, subprocess.SubprocessError):
            chip = ""
    return f"{chip or platform.processor() or platform.machine()}, {platform.system()} {platform.release()}, Python {platform.python_version()}"


def run_label(args: dict) -> dict:
    """What a result file is, said in the file itself: a simulator run with
    stand-ins, never a model run. Every file this script writes starts with
    these fields, so a number copied out of it keeps its meaning."""
    label = {"kind": "simulator", "not_a_real_model_run": True}
    if args.get("launch"):
        return {
            **label,
            "model": "none",
            "stub_delay_ms": None,
            "measures": "brain process start to a simulated client's first frame sent: no task, no model call",
        }
    if args.get("replay"):
        return {
            **label,
            "model": "none",
            "stub_delay_ms": None,
            "measures": "the energy endpoint on fixture audio only: no brain, no model",
        }
    codex = args.get("planner") == "codex-stub"
    return {
        **label,
        "model": "stub",
        "planner": "codex-stub" if codex else "fake:scripted",
        # The stand-in model's fixed time to first token. The Codex stand-in answers at once.
        "stub_delay_ms": 0.0 if codex else float(args["ttft_ms"]),
        "stub_decider_ms": float(args["decide_ms"]),
        "stub_stt_ms": float(args["stt_ms"]),
        "measures": "Freefall's own overhead with stand-in speech to text, model and safety decider at the "
        "stated delays, not the speed of any model",
    }


def result_file(saved: dict, results: dict) -> dict:
    return {
        **run_label(saved),
        "args": saved,
        "machine": machine(),
        "date": time.strftime("%Y-%m-%d"),
        "results": results,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--runs", type=int, default=30)
    ap.add_argument("--scenario", choices=["all", *ALL_SCENARIOS], default="all")
    ap.add_argument(
        "--loop",
        action="store_true",
        help="the agent loop step by step: three fixed tasks on the fuller simulated FixtureApp, each step's "
        "capture, encode, model, action and verify time, idle waits, screenshots per step and steps until done",
    )
    ap.add_argument(
        "--launch",
        action="store_true",
        help="launch to ready: a fresh brain process each run, to a simulated client's first frame sent",
    )
    ap.add_argument("--label", default="speed")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--port", type=int, default=8793)
    ap.add_argument("--endpoint", default="vad", help="vad (energy endpoint) or release:MS (push to talk)")
    ap.add_argument("--stt-ms", type=float, default=300, help="simulated speech-to-text time for one request")
    ap.add_argument("--ttft-ms", type=float, default=1200, help="simulated model time to first token")
    ap.add_argument("--decide-ms", type=float, default=400, help="simulated decision latency")
    ap.add_argument("--jitter", type=float, default=0.15, help="+/- fraction applied to the stt and ttft times")
    ap.add_argument("--exec-ms", type=float, default=20, help="simulated client execution per command")
    ap.add_argument("--render-ms", type=float, default=150, help="simulated app reaction + capture delay")
    ap.add_argument("--ax-ms", type=float, default=100, help="simulated AX table read after each frame")
    ap.add_argument("--timeout", type=float, default=30)
    ap.add_argument(
        "--busy-screen",
        action="store_true",
        help="an animated banner changes a large part of the screen every --busy-ms; it is not in the AX table",
    )
    ap.add_argument("--busy-ms", type=float, default=250, help="banner frame interval with --busy-screen")
    ap.add_argument("--scratch", default=str(ROOT / ".scratch" / "perf"))
    ap.add_argument(
        "--planner",
        choices=["fake", "codex-stub"],
        default="fake",
        help="fake: fake:scripted with --ttft-ms; codex-stub: the chatgpt: provider on tests/codex_stub.py, "
        "a fresh app-server every run that takes --codex-start-ms to start",
    )
    ap.add_argument("--codex-start-ms", type=float, default=1500, help="injected app-server start-up (codex-stub)")
    ap.add_argument(
        "--replay",
        action="store_true",
        help="end of speech only: replay every fixture (plus a fan and a cough) through the energy endpoint",
    )
    args = ap.parse_args()
    if not args.endpoint == "vad" and not args.endpoint.startswith("release:"):
        ap.error("--endpoint is vad or release:MS")
    import freefall

    print(f"brain from {Path(freefall.__file__).parent}")
    Path(args.scratch).mkdir(parents=True, exist_ok=True)
    saved = {k: v for k, v in vars(args).items() if k != "scratch"}  # no local paths in shared results
    if args.loop and args.scenario not in ("all", *LOOPISH):
        ap.error("--loop runs the loop- scenarios only")
    if args.launch:
        results = launch_runs(args)
        out = Path(args.scratch) / f"launch-result-{args.label}.json"
        out.write_text(json.dumps(result_file(saved, results), indent=1))
        print("\nSimulator run, no model: brain process start to the first frame, Freefall's own time.")
        print(f"{args.label}: {args.runs} launches\nmachine: {machine()}\ndate: {time.strftime('%Y-%m-%d')}")
        print(launch_table(results))
        return 0
    if args.replay:
        results = replay(args)
        out = Path(args.scratch) / f"endpoint-result-{args.label}.json"
        out.write_text(json.dumps(result_file(saved, results), indent=1))
        print(
            f"\n{args.label}: end-of-speech replay, {args.runs} runs per audio, seed {args.seed}\n"
            f"machine: {machine()}\ndate: {time.strftime('%Y-%m-%d')}\nms from the last voiced 20 ms of the speech"
        )
        print(replay_table(results))
        return 0
    results = asyncio.run(main_async(args))
    summary = (
        f"{args.label}: {args.runs} runs per scenario, seed {args.seed}, endpoint {args.endpoint}, "
        + (
            f"planner codex-stub (app-server start {args.codex_start_ms:.0f} ms, fresh each run), "
            if args.planner == "codex-stub"
            else f"ttft {args.ttft_ms:.0f} ms, "
        )
        + f"stt {args.stt_ms:.0f} ms, decision {args.decide_ms:.0f} ms, "
        + (f"busy screen every {args.busy_ms:.0f} ms, " if args.busy_screen else "")
        + f"jitter {args.jitter:.2f}\nmachine: {machine()}\ndate: {time.strftime('%Y-%m-%d')}\n"
        "ms from the end of speech"
    )
    out = Path(args.scratch) / f"speed-result-{args.label}.json"
    out.write_text(json.dumps(result_file(saved, results), indent=1))
    print("\nSimulator run with a stub model: Freefall's own overhead, not model speed.")
    print(summary)
    print(loop_table(results) if args.loop else table(results))
    if args.loop:
        print("\nModel calls as a provider sees them (prompt cache, repeated images):")
        print(model_calls_table(results))
    return 0


if __name__ == "__main__":
    sys.exit(main())
