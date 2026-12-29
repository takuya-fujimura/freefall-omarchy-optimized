#!/usr/bin/env python3
"""Recall and false triggers of the offline `addressed_to_agent` decision.

For each fixed set of English transcripts it prints recall (requests that
reach the planner, probability >= 0.5, the voice pipeline's final threshold)
and false triggers (background lines that reach it), then every miss:

- addressed_set.json: the issue's lines and ten desktop scenarios;
- addressed_heldout.json: a second reviewer's lines;
- addressed_room_review.json and addressed_room_blind.json: speech to people
  in a room, from the code review probe and from a writer who saw neither
  the rules nor the other sets (never tuned on);
- addressed_oatnayuy.json: the issue author's own labelled lines. When its
  'pairs' hold the author's full set, 'holdout.size' pairs picked with
  'holdout.seed' are reported apart from the rest (they were not used to
  tune the rules), and their indexes are printed.

No model, no network, no microphone.

  python scripts/score_addressed.py             # counts
  python scripts/score_addressed.py --misses    # also every line on the wrong side
"""

from __future__ import annotations

import argparse
import asyncio
import json
import random
import sys
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from freefall.decide.base import addressed_to_agent  # noqa: E402
from freefall.decide.local import LocalDecider  # noqa: E402

VOICE = ROOT / "tests" / "fixtures" / "voice"
THRESHOLD = 0.5


@dataclass
class Score:
    name: str
    requests: int = 0
    reached: int = 0
    background: int = 0
    triggered: int = 0
    misses: list[str] = field(default_factory=list)
    triggers: list[str] = field(default_factory=list)


def holdout(pairs: list, seed: int, size: int) -> list[int]:
    """Indexes of the held-out pairs: fixed by the seed, sorted."""
    return sorted(random.Random(seed).sample(range(len(pairs)), min(size, len(pairs))))


def sets() -> list[tuple[str, list[str], list[str]]]:
    """(name, requests, background) for every fixed set."""
    data = json.loads((VOICE / "addressed_set.json").read_text())
    req = list(data["issue"]["request"]) + [t for s in data["scenarios"].values() for t in s["request"]]
    bg = list(data["issue"]["background"]) + [t for s in data["scenarios"].values() for t in s["background"]]
    out = [("addressed_set", req, bg)]
    held = json.loads((VOICE / "addressed_heldout.json").read_text())
    out.append(("second reviewer", held["request"], held["background"]))
    review = json.loads((VOICE / "addressed_room_review.json").read_text())
    out.append(("room, review probe", review["request"], review["background"]))
    blind = json.loads((VOICE / "addressed_room_blind.json").read_text())
    out.append(("room, blind writer", [], blind["background"]))
    author = json.loads((VOICE / "addressed_oatnayuy.json").read_text())
    out.append(("oatnayuy, posted lines", author["request"], author["background"]))
    pairs = author.get("pairs") or []
    if pairs:
        out_idx = set(holdout(pairs, author["holdout"]["seed"], author["holdout"]["size"]))
        tune = [p for i, p in enumerate(pairs) if i not in out_idx]
        kept = [p for i, p in enumerate(pairs) if i in out_idx]
        parts = ((f"{len(tune)} tuning", tune), (f"{len(kept)} held-out", kept), (f"all {len(pairs)}", pairs))
        for label, these in parts:
            out.append((f"oatnayuy, {label} pairs", [p["request"] for p in these], [p["background"] for p in these]))
    return out


async def _probability(decider: LocalDecider, text: str) -> float:
    (a,) = await decider.decide([addressed_to_agent()], text=text)
    return a.probability


def score(name: str, requests: list[str], background: list[str]) -> Score:
    decider = LocalDecider()
    s = Score(name, requests=len(requests), background=len(background))
    for t in requests:
        if asyncio.run(_probability(decider, t)) >= THRESHOLD:
            s.reached += 1
        else:
            s.misses.append(t)
    for t in background:
        if asyncio.run(_probability(decider, t)) >= THRESHOLD:
            s.triggered += 1
            s.triggers.append(t)
    return s


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--misses", action="store_true", help="list every missed request and false trigger")
    args = ap.parse_args()
    author = json.loads((VOICE / "addressed_oatnayuy.json").read_text())
    if author.get("pairs"):
        h = author["holdout"]
        print(f"held-out pairs (seed {h['seed']}): {holdout(author['pairs'], h['seed'], h['size'])}")
    for name, req, bg in sets():
        s = score(name, req, bg)
        print(f"{s.name:28} recall {s.reached}/{s.requests}   false triggers {s.triggered}/{s.background}")
        if args.misses:
            for t in s.misses:
                print(f"    missed   {t}")
            for t in s.triggers:
                print(f"    triggers {t}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
