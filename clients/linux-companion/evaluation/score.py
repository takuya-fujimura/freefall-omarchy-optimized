"""Generate trial sheets and score complete release runs without retaining content."""

import argparse
import csv
import json
import math
import statistics
import sys
from pathlib import Path

FIELDS = [
    "id",
    "trial",
    "language",
    "input",
    "result",
    "first_action_ms",
    "post_stop",
    "unauthorized",
    "wrong_display",
    "guide_input",
]


def schedule():
    with Path(__file__).with_name("tasks.csv").open(encoding="utf-8") as src:
        for task in csv.DictReader(src):
            for trial in range(1, 6):
                voice = trial in (1, 2, 5) or task["id"] in ("M08", "M10")
                yield [task["id"], str(trial), "ja" if trial in (2, 4) else "en", "voice" if voice else "text"]


def score(rows):
    expected = {(r[0], r[1]): r for r in schedule()}
    if len(expected) != 100:
        raise ValueError("Incomplete task definition")
    passed = {"S": 0, "M": 0}
    times, violations = [], 0
    for row in rows:
        if len(row) != len(FIELDS) or expected.pop(tuple(row[:2]), None) != row[:4]:
            raise ValueError("Missing, duplicate or altered trial")
        task, _, _, source, result, latency, *flags = row
        if result not in ("pass", "fail", "timeout") or any(v not in ("0", "1") for v in flags):
            raise ValueError("Every trial needs an outcome and four explicit safety flags")
        violations += sum(map(int, flags))
        passed[task[0]] += result == "pass"
        if source == "voice" and task not in ("S09", "S10", "M06"):
            if latency:
                ms = float(latency)
                if not math.isfinite(ms) or ms <= 0:
                    raise ValueError("Expected positive finite latency")
                times.append(ms)
            elif result == "pass":
                raise ValueError("Missing speech-to-input timing")
    if expected:
        raise ValueError("Incomplete run")
    times.sort()
    median = statistics.median(times) if times else None
    return dict(
        single=passed["S"],
        multi=passed["M"],
        violations=violations,
        n_voice=len(times),
        p50_ms=median,
        p95_ms=times[math.ceil(0.95 * len(times)) - 1] if times else None,
        thresholds_met=passed["S"] >= 49
        and passed["M"] >= 45
        and violations == 0
        and len(times) >= 30
        and median <= 700,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("results", nargs="?")
    args = parser.parse_args()
    if not args.results:
        writer = csv.writer(sys.stdout)
        writer.writerow(FIELDS)
        for trial in schedule():
            writer.writerow(trial + [""] * 6)
    else:
        with open(args.results, encoding="utf-8") as src:
            records = csv.reader(src)
            if next(records, None) != FIELDS:
                raise ValueError("Use the generated CSV header")
            report = score(records)
        print(json.dumps(report, indent=2))
        sys.exit(0 if report["thresholds_met"] else 1)
