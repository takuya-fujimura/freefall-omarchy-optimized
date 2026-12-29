"""Summarize anonymous monotonic-ms traces or benchmark synthetic vision sequences.

Each JSONL row represents one trial: steps, ok, and optional event timestamps.
Response is the final response in the sequence. Timings include failed trials with both timestamps.
Missing observations remain null. Synthetic trials never send OS input.
"""

import argparse
import json
import math
import os

from bench_skydive_gap import measure, prepare, score

STAGES = ("speech_end", "vad", "transcript", "inference", "first_token", "response", "input", "effect")


def summarize(rows):
    def stats(values):
        values.sort()
        return {
            "n": len(values),
            **{
                key: round(values[math.ceil(len(values) * p) - 1], 2) if values else None
                for key, p in (("p50", 0.50), ("p95", 0.95))
            },
        }

    for row in rows:
        if set(row) - set(STAGES) - {"ok", "steps"} or type(row.get("steps")) is not int or row["steps"] < 1:
            raise ValueError("Expected an anonymous trial with a positive step count")
        times = [row[k] for k in STAGES if row.get(k) is not None]
        if any(not math.isfinite(t) for t in times) or sorted(times) != times:
            raise ValueError("Expected finite monotonic timestamps")
        if type(row["ok"]) is not bool:
            raise ValueError("Expected boolean trial outcome")
    pairs = list(zip(STAGES, STAGES[1:])) + [
        ("inference", "response"),
        ("speech_end", "input"),
        ("speech_end", "effect"),
    ]
    return {
        "trials": len(rows),
        "failures": sum(not r["ok"] for r in rows),
        "ms": {
            f"{a}_to_{b}": stats([r[b] - r[a] for r in rows if r.get(a) is not None and r.get(b) is not None])
            for a, b in pairs
        },
    }


def trial(args, steps, tint):
    valid = True
    requests = [prepare(args, 1280, 720, tint + i) for i in range(steps)]
    row = {"steps": steps, "ok": False}
    for i, (request, center) in enumerate(requests):
        payload = json.loads(request.data)
        payload["chat_template_kwargs"] = {"enable_thinking": False}
        payload["max_tokens"] = 512
        request.data = json.dumps(payload).encode()
        try:
            start, first, end, answer = measure(request)
        except (OSError, ValueError, TimeoutError):
            row.pop("response", None)
            return row
        if not i:
            row.update(inference=start * 1000, first_token=first * 1000)
        row["response"] = end * 1000
        if not score(answer, center).endswith(" pass"):
            valid = False
    row["ok"] = valid
    return row


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--trace", type=argparse.FileType("r"))
    source.add_argument("--synthetic", action="store_true")
    args = parser.parse_args()
    if args.trace:
        rows = [json.loads(line) for line in args.trace]
    else:
        args.model = os.environ["FREEFALL_MODEL"]
        args.base_url = os.environ["FREEFALL_LLM_URL"].rstrip("/")
        args.headers = {"Content-Type": "application/json"}
        if key := os.getenv("FREEFALL_API_KEY"):
            args.headers["Authorization"] = "Bearer " + key
        rows = [trial(args, n, 40 + i * 4 + (n > 1)) for i in range(30) for n in (1, 3)]
    if any(type(r.get("steps")) is not int for r in rows):
        raise ValueError("Invalid step count")
    print(
        json.dumps(
            {n: summarize([r for r in rows if r["steps"] == n]) for n in sorted({r["steps"] for r in rows})}, indent=2
        )
    )


if __name__ == "__main__":
    main()
