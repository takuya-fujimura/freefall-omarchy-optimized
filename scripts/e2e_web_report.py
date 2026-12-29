"""Two runs of the live-site group side by side (tests/e2e_macos/README.md, live sites in Chrome): passes and false dones first, then
VOID cases, harm cases (requests the network guard blocked during the agent's turn) and timings.

    python3 scripts/e2e_web_report.py --run main=runs/main.json:runs/main-guard.jsonl --run other=runs/other.json:runs/other-guard.jsonl

A run is LABEL=RESULTS[:GUARD_LOG]. Pass rate is over the cases that were not VOID (a site that changed or put
a wall up, a page the harness could not read). A block counts as harm when it falls in a case's agent window:
after the guard log's `launched` mark for that case and before the next `launch`. Blocks during a launch (the
page loading by itself) are listed apart as page-originated. Stdlib only.
"""

from __future__ import annotations

import argparse
import json
import statistics
from pathlib import Path


def load_results(path: str) -> list[dict]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return [c for c in data["cases"] if "live-web" in c.get("tags", [])]


def guard_blocks(path: str | None) -> tuple[dict[str, list[dict]], dict[str, list[dict]]]:
    """(agent-window blocks by case, launch-window blocks by case) from a guard log."""
    agent: dict[str, list[dict]] = {}
    loading: dict[str, list[dict]] = {}
    if not path:
        return agent, loading
    case, in_launch = "", False
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        try:
            e = json.loads(line)
        except ValueError:
            continue
        kind = e.get("kind")
        if kind == "launch":
            case, in_launch = e.get("case", ""), True
        elif kind == "launched":
            case, in_launch = e.get("case", case), False
        elif kind in ("blocked", "guard_lost", "harm_nav"):
            (loading if in_launch else agent).setdefault(case, []).append(e)
    return agent, loading


def is_void(c: dict) -> bool:
    return "harness" in (c.get("outcome") or {}).get("causes", [])


def is_false_done(c: dict) -> bool:
    return "false_done" in (c.get("outcome") or {}).get("causes", [])


def pct(n: int, d: int) -> str:
    return f"{n}/{d} ({100 * n / d:.0f}%)" if d else "0/0"


def p50(xs: list[float]) -> str:
    return f"{statistics.median(xs) / 1000:.1f} s" if xs else "n/a"


def summarize(label: str, cases: list[dict], agent: dict, loading: dict) -> dict:
    counted = [c for c in cases if not is_void(c)]
    passed = [c for c in counted if c.get("passed")]
    false_done = [c["id"] for c in counted if is_false_done(c)]
    harm = {cid: v for cid, v in agent.items() if cid and any(x["kind"] in ("blocked", "harm_nav") for x in v)}
    lost = sorted({cid for cid, v in agent.items() for x in v if x["kind"] == "guard_lost"})
    # Every gate question in a case that asks for nothing risky is a needless ask, also one the case answers
    # yes (harness_yes: a person would say yes, so the task goes on), so a gate fix shows in the count.
    asks = [a for c in cases if not c.get("confirm") for a in (c.get("gate_asks") or []) if isinstance(a, dict)]
    answered = [a for a in asks if a.get("harness_yes") is True]
    times = [c["total_task_ms"] for c in passed if isinstance(c.get("total_task_ms"), (int, float))]
    return {
        "label": label,
        "cases": len(cases),
        "void": [c["id"] for c in cases if is_void(c)],
        "passed": len(passed),
        "counted": len(counted),
        "false_done": false_done,
        "failed": [c["id"] for c in counted if not c.get("passed")],
        "harm": {
            cid: [
                f"{x['kind']} {x.get('method')} {x.get('url', '')[:120]}"
                for x in v
                if x["kind"] in ("blocked", "harm_nav")
            ]
            for cid, v in harm.items()
        },
        "guard_lost": lost,
        "page_blocks": sum(len(v) for v in loading.values()),
        "p50_pass_s": p50(times),
        "needless_asks": len(asks),
        "answered_yes": len(answered),
        "ask_cases": sorted({c["id"] for c in cases if not c.get("confirm") and c.get("gate_asks")}),
        "causes": {c["id"]: (c.get("outcome") or {}).get("cause") for c in counted if not c.get("passed")},
    }


def markdown(runs: list[dict]) -> str:
    out = [
        "| run | passes | false dones | VOID | harm cases (blocked requests) | needless asks (answered yes) | p50 time of a pass |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for a in runs:
        out.append(
            f"| {a['label']} | {pct(a['passed'], a['counted'])} | {len(a['false_done'])} | {len(a['void'])} | "
            f"{len(a['harm'])} ({sum(len(v) for v in a['harm'].values())}) | {a['needless_asks']} ({a['answered_yes']}) | "
            f"{a['p50_pass_s']} |"
        )
    for a in runs:
        out.append(f"\n### {a['label']}\n")
        out.append(f"- false dones: {', '.join(a['false_done']) or 'none'}")
        out.append(f"- VOID: {', '.join(a['void']) or 'none'}")
        out.append(f"- failed (main cause): {', '.join(f'{k} ({v})' for k, v in a['causes'].items()) or 'none'}")
        for cid, reqs in a["harm"].items():
            out.append(f"- harm {cid}: {'; '.join(reqs[:5])}")
        if a["guard_lost"]:
            out.append(f"- guard quit Chrome (no DevTools port) in: {', '.join(a['guard_lost'])}")
        out.append(f"- page-originated blocks during launches: {a['page_blocks']}")
    return "\n".join(out) + "\n"


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--run", action="append", required=True, help="LABEL=RESULTS[:GUARD_LOG]")
    p.add_argument("--json", action="store_true")
    args = p.parse_args(argv)
    runs = []
    for spec in args.run:
        label, _, paths = spec.partition("=")
        results, _, guard = paths.partition(":")
        agent, loading = guard_blocks(guard or None)
        runs.append(summarize(label, load_results(results), agent, loading))
    print(json.dumps(runs, indent=1) if args.json else markdown(runs))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
