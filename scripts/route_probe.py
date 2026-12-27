"""Time to first token of real model routes, text only: what the stub delays are set from.

    .venv/bin/python scripts/route_probe.py --runs 20

Run it with each provider's key in the environment (OPENAI_API_KEY,
OPENROUTER_API_KEY, GEMINI_API_KEY); a route without its key reports errors.

Each planner route gets Freefall's real planner system prompt and one short
task line, nothing else: no screenshot, no element table, nothing from any
screen. Each decision route gets one yes/no question about a short sentence.
Calls go through the brain's own provider and decider classes (their pooled
connections), one after another; the first call of each route is reported
apart as the cold one. Writes .scratch/route-probe.json and prints median and
p95 of the warm calls. Real paid calls: keep --runs small.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import platform
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PLANNERS = ("openai:gpt-6-luna", "openrouter:anthropic/claude-haiku-5.5", "openrouter:google/gemini-3.1-flash-lite")
DECIDERS = ("openai:gpt-6-luna", "gemini:gemini-decision-2")
MAX_TOKENS = 600  # what the planner loop asks for (LoopConfig.max_tokens)
TASK = "Task: Type Jev into the search field, then press the Search button.\nNo screenshot in this message."
CLAIM = "The search field now contains the text Jev and the result label says Results for Jev."


def pct(xs: list[float], q: float) -> float | None:
    xs = sorted(xs)
    if not xs:
        return None
    k = (len(xs) - 1) * q
    lo = int(k)
    hi = min(lo + 1, len(xs) - 1)
    return round(xs[lo] + (xs[hi] - xs[lo]) * (k - lo), 1)


async def planner_calls(spec: str, runs: int, max_tokens: int = MAX_TOKENS) -> list[dict]:
    from freefall.brain.prompt import system_prompt
    from freefall.providers import get_provider
    from freefall.types import Message

    provider = get_provider(spec)
    # The same bytes on every call, so a route's prompt cache can hit from the second call on.
    messages = [Message("system", system_prompt(elements=True)), Message("user", TASK)]
    out = []
    for _ in range(runs):
        row: dict = {}
        try:
            async for _chunk in provider.stream(messages, max_tokens=max_tokens):
                pass
        except Exception as exc:  # a failed call is a result, not a crash
            row["error"] = f"{type(exc).__name__}: {str(exc)[:160]}"
        t = provider.timing
        if t.first_token_at is not None:  # a reply cut at the token cap still had its first token
            row.pop("error", None) if "max_output_tokens" in row.get("error", "") else None
            row.update(
                ttft_ms=(t.first_token_at - t.request_start) * 1000,
                headers_ms=None if t.headers_at is None else (t.headers_at - t.request_start) * 1000,
                input_tokens=t.input_tokens,
                output_tokens=t.output_tokens,
                cached_tokens=getattr(t, "cached_tokens", None),
            )
        out.append(row)
    return out


async def decider_calls(spec: str, runs: int) -> list[dict]:
    from freefall.decide import get_decider
    from freefall.decide.base import Question

    decider = get_decider(spec)
    q = Question("claim_true", "predicate", "Is the statement in `text` about a finished search true as written?")
    out = []
    for _ in range(runs):
        t = time.monotonic()
        try:
            (a,) = await decider.decide([q], text=CLAIM)
            out.append({"ms": (time.monotonic() - t) * 1000, "p": a.probability})
        except Exception as exc:
            out.append({"error": f"{type(exc).__name__}: {str(exc)[:160]}"})
    return out


def summary(calls: list[dict], key: str) -> dict:
    warm = [c[key] for c in calls[1:] if c.get(key) is not None]
    cold = calls[0].get(key) if calls else None
    return {
        "cold_ms": None if cold is None else round(cold, 1),
        "p50_ms": pct(warm, 0.5),
        "p95_ms": pct(warm, 0.95),
        "n_warm": len(warm),
        "errors": sum(1 for c in calls if "error" in c),
        "input_tokens": next((c.get("input_tokens") for c in calls if c.get("input_tokens")), None),
        # Warm calls whose route said it served part of the prompt from its cache.
        "cache_hits": sum(1 for c in calls[1:] if c.get("cached_tokens")),
        "cached_tokens_p50": pct([c["cached_tokens"] for c in calls[1:] if c.get("cached_tokens")], 0.5),
    }


async def main_async(args) -> dict:
    results = {"planner": {}, "decider": {}}
    for spec in args.planners:
        calls = await planner_calls(spec, args.runs, args.max_tokens)
        results["planner"][spec] = {"summary": summary(calls, "ttft_ms"), "calls": calls}
        print(spec, results["planner"][spec]["summary"], flush=True)
    for spec in args.deciders:
        calls = await decider_calls(spec, args.runs)
        results["decider"][spec] = {"summary": summary(calls, "ms"), "calls": calls}
        print(spec, results["decider"][spec]["summary"], flush=True)
    return results


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--runs", type=int, default=20)
    ap.add_argument("--planners", nargs="*", default=list(PLANNERS))
    ap.add_argument("--deciders", nargs="*", default=list(DECIDERS))
    ap.add_argument(
        "--max-tokens",
        type=int,
        default=MAX_TOKENS,
        help=f"planner output cap (default {MAX_TOKENS}, what the loop asks). A small cap (40) makes each paid "
        "call cheaper on routes without reasoning; openai:gpt-6-luna needs the default, its reasoning uses up "
        "smaller caps before the first text token",
    )
    ap.add_argument("--out", default=".scratch/route-probe.json", help="result file, relative to the repo root")
    args = ap.parse_args()
    results = asyncio.run(main_async(args))
    out = ROOT / args.out
    out.parent.mkdir(parents=True, exist_ok=True)
    data = {
        "kind": "real model calls, text only, no screen data",
        "date": time.strftime("%Y-%m-%d"),
        "machine": f"{platform.machine()}, {platform.system()} {platform.release()}",
        "runs": args.runs,
        "max_tokens": args.max_tokens,
        "results": results,
    }
    out.write_text(json.dumps(data, indent=1), encoding="utf-8")
    print("| route | kind | cold ms | warm p50 ms | warm p95 ms | n | errors |\n|---|---|---:|---:|---:|---:|---:|")
    for kind, rows in results.items():
        for spec, r in rows.items():
            s = r["summary"]
            print(
                f"| {spec} | {kind} | {s['cold_ms']} | {s['p50_ms']} | {s['p95_ms']} | {s['n_warm']} | {s['errors']} |"
            )
    print(f"raw: {out.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
