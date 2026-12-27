"""Interleaved A/B of the model-call transport on real routes, text only.

    .venv/bin/python scripts/model_call_ab.py --spec openrouter:anthropic/claude-haiku-5.5 --pairs 20
    .venv/bin/python scripts/model_call_ab.py --spec openrouter:anthropic/claude-haiku-5.5 --pairs 20 --gap 20
    .venv/bin/python scripts/model_call_ab.py --spec openai:gpt-6-luna --pairs 20 --max-tokens 600

Run it with the route's key in the environment. Every call sends the same
bytes as scripts/route_probe.py: Freefall's real planner system prompt and
one task line, no screenshot, no element table, nothing from any screen.
Real paid calls: keep --pairs small.

Calls alternate between arm A and arm B, so network drift hits both alike;
each arm has its own connection pool and its first call is reported apart.
A is v0.3.1: streamed replies left the end of their body unread (httpx then
closes the connection), idle pooled connections were kept 5 s, and OpenAI
Responses opened a new client per call. B is this checkout: drained
replies, KEEPALIVE_S, the pooled client. --gap is the pause between two
calls of one arm.

Writes .scratch/model-call-ab.json (or --out) and prints the summary. The
runs behind the model-call row of benchmarks/latency/parts.json are in
benchmarks/latency/model-call-ab.json.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import time
from pathlib import Path

import httpx
from route_probe import TASK, pct

ROOT = Path(__file__).resolve().parents[1]


async def run(args) -> dict:
    from freefall.brain.prompt import system_prompt
    from freefall.providers import _http, get_provider
    from freefall.types import Message

    provider = get_provider(args.spec)
    messages = [Message("system", system_prompt(elements=True)), Message("user", TASK)]
    real = {"client": _http.client, "drain": _http.drain, "limits": _http.LIMITS}

    async def no_drain(rest):
        return None

    pools: dict = {"A": {}, "B": {}}
    rows: dict = {"A": [], "B": []}
    for i in range(args.pairs * 2):
        arm = "A" if i % 2 == 0 else "B"
        _http._clients = pools[arm]
        fresh = None
        if arm == "A":
            _http.LIMITS = httpx.Limits(keepalive_expiry=5.0)
            _http.drain = no_drain
            if args.spec.startswith("openai:"):
                fresh = httpx.AsyncClient(timeout=60)
                _http.client = lambda base_url="", c=fresh: c
        else:
            _http.LIMITS, _http.drain, _http.client = real["limits"], real["drain"], real["client"]
        row: dict = {}
        try:
            async for _ in provider.stream(messages, max_tokens=args.max_tokens):
                pass
        except Exception as exc:  # a failed call is a result, not a crash
            row["error"] = f"{type(exc).__name__}: {str(exc)[:160]}"
        finally:
            if fresh is not None:
                await fresh.aclose()
        t = provider.timing
        if t.first_token_at is not None:
            row.pop("error", None)
            row.update(
                ttft_ms=(t.first_token_at - t.request_start) * 1000,
                headers_ms=None if t.headers_at is None else (t.headers_at - t.request_start) * 1000,
                input_tokens=t.input_tokens,
                output_tokens=t.output_tokens,
            )
        rows[arm].append(row)
        if args.gap and i < args.pairs * 2 - 1:
            await asyncio.sleep(args.gap / 2)  # each arm sees about `gap` seconds between its own calls
    _http.LIMITS, _http.drain, _http.client = real["limits"], real["drain"], real["client"]
    summary = {}
    for arm, rs in rows.items():
        warm = [r["ttft_ms"] for r in rs[1:] if "ttft_ms" in r]
        heads = [r["headers_ms"] for r in rs[1:] if r.get("headers_ms") is not None]
        summary[arm] = {
            "first_ms": round(rs[0]["ttft_ms"], 1) if "ttft_ms" in rs[0] else None,
            "ttft_p50_ms": pct(warm, 0.5),
            "ttft_p95_ms": pct(warm, 0.95),
            "headers_p50_ms": pct(heads, 0.5),
            "n": len(warm),
            "errors": sum(1 for r in rs if "error" in r),
            "input_tokens": sum(r.get("input_tokens") or 0 for r in rs),
            "output_tokens": sum(r.get("output_tokens") or 0 for r in rs),
        }
    return {
        "kind": "real model calls, text only, no screen data",
        "not_a_simulator_run": True,
        "spec": args.spec,
        "pairs": args.pairs,
        "gap_s": args.gap,
        "max_tokens": args.max_tokens,
        "date": time.strftime("%Y-%m-%d"),
        "arms": summary,
        "calls": rows,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--spec", required=True)
    ap.add_argument("--pairs", type=int, default=20)
    ap.add_argument("--gap", type=float, default=0.0)
    ap.add_argument("--max-tokens", type=int, default=40)
    ap.add_argument("--out", default=".scratch/model-call-ab.json")
    args = ap.parse_args()
    res = asyncio.run(run(args))
    out = ROOT / args.out
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(res, indent=1), encoding="utf-8")
    print(json.dumps({k: v for k, v in res.items() if k != "calls"}, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
