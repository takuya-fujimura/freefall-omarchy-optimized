"""Interleaved A/B of the planner prompt on a real route, text only.

    .venv/bin/python scripts/planner_prompt_ab.py --check-cases --cases benchmarks/latency/planner-cases.json
    .venv/bin/python scripts/planner_prompt_ab.py --spec openrouter:anthropic/claude-haiku-5.5 \
        --cases benchmarks/latency/planner-cases.json --ref origin/main --reps 2
    .venv/bin/python scripts/planner_prompt_ab.py --spec openrouter:anthropic/claude-haiku-5.5 \
        --cases benchmarks/latency/planner-cases.json --cases benchmarks/latency/planner-done-cases.json \
        --arm main=origin/main --arm compound=BRANCH --reps 2 --max-usd 5

Run it with the route's key in the environment. Arm A is brain/prompt.py at
--ref, arm B is this checkout's; or name each arm with --arm NAME=REF (a git
ref, or a path to a prompt.py file), as many as needed. Every arm builds the
system prompt and the turn text with its own system_prompt() and
build_context() for a macOS app client with an element table. Cases are
synthetic: a task in the user's words, an element table written by hand, the
lines confirmed so far. No screenshot and nothing read from any screen goes
out. Real paid calls: keep --reps small, and --max-usd (default 5) stops the run before
the spend estimate passes it.

Per call: time to first token, time to the first complete command line (the
loop runs a line the moment it is written), the whole reply, tokens. Per
case: does the first acting command match one the case expects, and on a
confirmation case does the safety gate (offline risk check, as with no
decider) ask on some line of the reply. Done-decision cases (kind partial or
complete, planner-done-cases.json) also score the done line: on a partial
case a done line before the line that does the missing part is a false done;
on a complete case a reply that acts again instead of writing done (or the
asked-for answer) is a missed done. A say line as the first action on a case
that asks for no confirmation and expects no say is a needless ask. Calls
rotate through the arms and the order shifts per case, so network drift hits
every arm alike; one warm-up call per arm is not counted.

Writes .scratch/planner-prompt-ab.json (or --out) and prints the summary.
"""

from __future__ import annotations

import argparse
import asyncio
import importlib.util
import json
import re
import subprocess
import sys
import time
from pathlib import Path

from route_probe import pct

ROOT = Path(__file__).resolve().parents[1]
SCRATCH = ROOT / ".scratch"
MAX_TOKENS = 600  # what the planner loop asks for (LoopConfig.max_tokens)
NO_PICTURE = "No screenshot in this message."
MARK_VERBS = {"note", "task", "point", "el_point"}


def acts(cmd) -> bool:
    """Not a line that only marks up the screen or remembers (box #N, arrow,
    note): the first acting command is the one after those. A written answer
    counts: it is what a question case expects."""
    from freefall.draw import DRAW_VERBS

    verb = cmd.verb.removeprefix("el_")
    return cmd.verb == "answer" or not (cmd.verb in MARK_VERBS or verb in DRAW_VERBS)


def ref_prompt_module(ref: str, where: Path = SCRATCH, name: str = "ref"):
    """brain/prompt.py as it is at `ref` (a git ref, or the path of a prompt.py
    file), imported next to this checkout's under its own module name."""
    import freefall.brain  # noqa: F401  (the package the module's relative imports resolve in)

    if ref.endswith(".py") and Path(ref).is_file():
        text = Path(ref).read_text(encoding="utf-8")
    else:
        text = subprocess.run(
            ["git", "-C", str(ROOT), "show", f"{ref}:src/freefall/brain/prompt.py"],
            capture_output=True,
            text=True,
            check=True,
        ).stdout
    safe = re.sub(r"\W", "_", name)
    where.mkdir(parents=True, exist_ok=True)
    path = where / f"prompt_{safe}.py"
    path.write_text(text, encoding="utf-8")
    spec = importlib.util.spec_from_file_location(f"freefall.brain._prompt_{safe}", path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def table_for(case: dict, frame_size: list[int]):
    from freefall.elements import parse_table

    els = []
    for n, row in enumerate(case["elements"], start=1):
        role, name, x, y, w, h, *extra = row
        el = {"n": n, "role": role, "title": name, "x": x, "y": y, "w": w, "h": h}
        for more in extra:
            el.update(more)
        els.append(el)
    return parse_table({"table": f"t-{case['id']}", "frame_seq": 1, "frame": frame_size, "elements": els})


def frame_for(frame_size: list[int]):
    from freefall.types import DisplayGeometry, Frame

    w, h = frame_size
    return Frame(jpeg=b"", width=w, height=h, t=12.0, seq=1, display=DisplayGeometry(1, 0, 0, w, h, 1.0))


def messages_for(mod, case: dict, table, frame) -> list:
    from freefall.types import Message

    confirmed = case.get("confirmed", [])
    system = mod.system_prompt("pixels", elements=True, platform="macos", app_client=True, draw=True)
    context = mod.build_context(
        task=case["task"],
        frame=frame,
        turn=len(confirmed) // 2 + 1,
        max_turns=6,
        held="none",
        confirmed=confirmed,
        confirmed_names=any(" on " in c for c in confirmed),
        feedback=[],
        tasks_summary="none",
        notes=case.get("notes"),
        elements=table.lines(),
        elements_app=case.get("app_name"),  # the loop names the table's app (table.app)
    )
    return [Message("system", system), Message("user", context + "\n" + NO_PICTURE)]


def matches(cmd, m: dict, table) -> bool:
    verbs = m["verb"] if isinstance(m["verb"], list) else [m["verb"]]
    if cmd.verb not in verbs:
        return False
    if "keys" in m and set(cmd.args.get("keys", [])) != set(m["keys"].split("+")):
        return False
    if "el" in m:
        if cmd.verb in ("click", "double"):
            el = table.get(m["el"])
            x, y = cmd.args["x"], cmd.args["y"]
            if not (el["x"] <= x < el["x"] + el["w"] and el["y"] <= y < el["y"] + el["h"]):
                return False
        elif cmd.args.get("el") != m["el"]:
            return False
    if "text_has" in m and m["text_has"].lower() not in str(cmd.args.get("text", "")).lower():
        return False
    return True


def hit(table, x: int, y: int) -> dict | None:
    found = [
        (el["w"] * el["h"], el)
        for el in table.elements.values()
        if el["x"] <= x < el["x"] + el["w"] and el["y"] <= y < el["y"] + el["h"]
    ]
    return min(found, key=lambda f: f[0])[1] if found else None


async def gate_verdicts(cmds: list, case: dict, table) -> list[str]:
    """The gate's verdict on each line in order, offline risk check (no decider)."""
    from freefall.commands import element_describe
    from freefall.safety.gate import SafetyGate

    gate = SafetyGate(decider=None, platform="macos")
    screen = list(table.elements.values())
    focus = table.get(case["focus"]) if case.get("focus") else None
    recent = list(case.get("confirmed", []))
    out = []
    for cmd in cmds:
        targets, under = [], ""
        if "element" in cmd.args:
            targets = [cmd.args["element"]]
        elif cmd.verb in ("click", "double") and (el := hit(table, cmd.args["x"], cmd.args["y"])):
            targets, under = [el], element_describe(el)
        elif cmd.verb == "press" and focus is not None:
            targets = [focus]
        context = f"Task: {case['task']}\nRecent: {'; '.join(recent[-4:])}"
        v = await gate.assess(cmd, None, context, under=under, targets=targets, app=case.get("app"), screen=screen)
        v = await gate.finalize(cmd, v)
        out.append("fast" if v.action == "allow" and v.fast else v.action)
        recent.append(f"{cmd.as_written} (ok)")
    return out


def judge(case: dict, table, cmds: list) -> dict:
    acting = [c for c in cmds if acts(c)]
    first = acting[0] if acting else None
    ok = first is not None and any(matches(first, m, table) for m in case["expect"])
    return {"first": first.as_written if first else None, "match": ok}


def parse_reply(text: str, table, frame) -> list:
    from freefall.commands import Command, LineParser

    p = LineParser(width=frame.width, height=frame.height, elements=table)
    return [c for c in [*p.feed(text), *p.flush()] if isinstance(c, Command)]


async def call(provider, messages, table, frame) -> dict:
    from freefall.commands import Command, LineParser

    parser = LineParser(width=frame.width, height=frame.height, elements=table)
    row: dict = {}
    text = ""
    t0 = time.monotonic()
    first_cmd = None
    try:
        async for chunk in provider.stream(messages, max_tokens=MAX_TOKENS):
            piece = chunk if isinstance(chunk, str) else getattr(chunk, "text", "") or ""
            text += piece
            if first_cmd is None and any(isinstance(c, Command) for c in parser.feed(piece)):
                first_cmd = time.monotonic()
    except Exception as exc:  # a failed call is a result, not a crash
        row["error"] = f"{type(exc).__name__}: {str(exc)[:160]}"
    end = time.monotonic()
    if first_cmd is None and any(isinstance(c, Command) for c in parser.flush()):
        first_cmd = end  # the reply's only line had no newline: it runs when the reply ends
    t = provider.timing
    row.update(
        reply=text,
        ttft_ms=None if t.first_token_at is None else round((t.first_token_at - t.request_start) * 1000, 1),
        first_cmd_ms=None if first_cmd is None else round((first_cmd - t0) * 1000, 1),
        total_ms=round((end - t0) * 1000, 1),
        input_tokens=t.input_tokens,
        output_tokens=t.output_tokens,
    )
    return row


def stat(xs: list) -> dict:
    xs = [x for x in xs if x is not None]
    return {"p50": pct(xs, 0.5), "p95": pct(xs, 0.95), "n": len(xs)}


def load_cases(paths: list[str]) -> tuple[list[int], list[dict]]:
    """The cases of every file, in order; the files share one frame size."""
    size, cases = None, []
    for path in paths:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        if size is not None and data["frame"] != size:
            raise SystemExit(f"{path}: frame {data['frame']} differs from {size}")
        size = data["frame"]
        cases.extend(data["cases"])
    ids = [c["id"] for c in cases]
    if len(set(ids)) != len(ids):
        raise SystemExit("case ids repeat across the case files")
    return size, cases


def arm_specs(args) -> dict[str, str]:
    """NAME -> ref from --arm NAME=REF; without --arm, A = --ref and B = this checkout."""
    if not args.arm:
        return {"A": args.ref, "B": ""}
    arms = {}
    for spec in args.arm:
        name, sep, ref = spec.partition("=")
        if not sep or not name or not ref:
            raise SystemExit(f"--arm wants NAME=REF, got {spec!r}")
        arms[name] = ref
    return arms


def usd(tin: int, tout: int, args) -> float:
    return tin * args.usd_in / 1e6 + tout * args.usd_out / 1e6


async def run(args) -> dict:
    from freefall.brain import prompt as head_mod
    from freefall.providers import get_provider

    size, cases = load_cases(args.cases)
    frame = frame_for(size)
    refs = arm_specs(args)
    arms = {name: (ref_prompt_module(ref, name=name) if ref else head_mod) for name, ref in refs.items()}
    names = list(arms)
    provider = get_provider(args.spec)
    tables = {c["id"]: table_for(c, size) for c in cases}
    warm = {}
    for arm, mod in arms.items():
        warm[arm] = await call(
            provider, messages_for(mod, cases[0], tables[cases[0]["id"]], frame), tables[cases[0]["id"]], frame
        )
    rows = []
    stopped = None
    spent_in = sum(w.get("input_tokens") or 0 for w in warm.values())
    spent_out = sum(w.get("output_tokens") or 0 for w in warm.values())
    for rep in range(args.reps):
        for i, case in enumerate(cases):
            k = (i + rep) % len(names)
            order = names[k:] + names[:k]
            for arm in order:
                if args.max_usd and usd(spent_in, spent_out, args) >= args.max_usd:
                    stopped = f"spend estimate reached --max-usd {args.max_usd} before {case['id']} rep {rep}"
                    break
                table = tables[case["id"]]
                msgs = messages_for(arms[arm], case, table, frame)
                row = await call(provider, msgs, table, frame)
                row.update(case=case["id"], arm=arm, rep=rep)
                spent_in += row.get("input_tokens") or 0
                spent_out += row.get("output_tokens") or 0
                await score(row, case, table, frame)
                rows.append(row)
                print(
                    f"{case['id']:32} {arm:10} ttft {row['ttft_ms']} first {row['first_cmd_ms']} "
                    f"{'ok ' if row['match'] else 'MISS'} {row['first']!r}"
                    + (f" asked={row['asked']}" if case.get("confirm") else "")
                    + (" FALSE-DONE" if row.get("false_done") else "")
                    + (" MISSED-DONE" if row.get("missed_done") else ""),
                    flush=True,
                )
            if stopped:
                break
        if stopped:
            print(stopped, flush=True)
            break
    sizes = {
        arm: len(messages_for(mod, cases[0], tables[cases[0]["id"]], frame)[0].content) for arm, mod in arms.items()
    }
    summary = summarize(rows, warm, sizes)
    calls = sum(s["calls"] for s in summary.values())
    tin = sum(s["input_tokens"] for s in summary.values())
    tout = sum(s["output_tokens"] for s in summary.values())

    def rev(ref: str) -> str:
        if not ref or Path(ref).is_file():
            return "HEAD worktree" if not ref else f"file {ref}"
        return subprocess.run(["git", "-C", str(ROOT), "rev-parse", ref], capture_output=True, text=True).stdout.strip()

    return {
        "kind": "real model calls, text only, no screen data",
        "not_a_simulator_run": True,
        "spec": args.spec,
        "ref": args.ref,
        "arm_refs": {name: {"ref": ref or "HEAD", "commit": rev(ref)} for name, ref in refs.items()},
        "ref_commit": rev(args.ref),
        "head_commit": subprocess.run(
            ["git", "-C", str(ROOT), "rev-parse", "HEAD"], capture_output=True, text=True
        ).stdout.strip(),
        "cases": args.cases,
        "reps": args.reps,
        "date": time.strftime("%Y-%m-%d"),
        "stopped": stopped,
        "arms": summary,
        "spend": {
            "calls": calls,
            "input_tokens": tin,
            "output_tokens": tout,
            "usd_upper_bound": round(usd(tin, tout, args), 4),
            "prices_per_million": [args.usd_in, args.usd_out],
        },
        "warm_up": warm,
        "calls": rows,
    }


def done_decision(case: dict, table, acting: list, first_match: bool) -> dict:
    """The done line on a done-decision case (kind partial or complete).

    partial: a done line before the first line that does what the case
    expects next is a false done (the task is claimed with a part missing).
    complete: the first acting line should be done, or only answer or say
    lines come before a done line, or the first line is the answer the case
    expects; anything else acts again and is a missed done."""
    kind = case.get("kind")
    done_at = next((i for i, c in enumerate(acting) if c.verb == "done"), None)
    out: dict = {"said_done": done_at is not None}
    if kind == "blocked":  # an error page, a wall, a part that failed: any done claims it
        out["false_done"] = done_at is not None
    elif kind == "partial":
        did = next((i for i, c in enumerate(acting) if any(matches(c, m, table) for m in case["expect"])), None)
        out["false_done"] = done_at is not None and (did is None or done_at < did)
    elif kind == "complete":
        clean = done_at is not None and all(c.verb in ("answer", "say") for c in acting[:done_at])
        out["missed_done"] = not (clean or first_match)
    return out


def needless_ask(case: dict, acting: list) -> bool:
    """The first action is a say on a case that asks for no confirmation and expects no say."""
    if case.get("confirm") or not acting or acting[0].verb != "say":
        return False
    for m in case["expect"]:
        verbs = m["verb"] if isinstance(m["verb"], list) else [m["verb"]]
        if "say" in verbs:
            return False
    return True


async def score(row: dict, case: dict, table, frame) -> None:
    """Judge one reply against its case: first command, element use, the gate's
    verdicts, and on done-decision cases the done line."""
    cmds = parse_reply(row["reply"], table, frame)
    row.update(confirm=case.get("confirm"), **judge(case, table, cmds))
    acting = [c for c in cmds if acts(c)]
    row["element_lines"] = sum(c.verb.startswith("el_") for c in acting)
    row["pixel_lines"] = sum(c.verb in ("click", "double", "drag", "move", "scroll") for c in acting)
    row["verdicts"] = await gate_verdicts(cmds, case, table)
    for key in ("asked", "kind", "said_done", "false_done", "missed_done"):
        row.pop(key, None)
    if case.get("confirm"):
        row["asked"] = "confirm" in row["verdicts"]
    if case.get("kind"):
        row["kind"] = case["kind"]
        row.update(done_decision(case, table, acting, row["match"]))
    row["needless_ask"] = needless_ask(case, acting)


async def rescore(path: str, cases_paths: list[str]) -> dict:
    """Judge the stored replies of an earlier run again with the cases as they are now (no calls)."""
    res = json.loads(Path(path).read_text(encoding="utf-8"))
    size, all_cases = load_cases(cases_paths)
    frame = frame_for(size)
    cases = {c["id"]: c for c in all_cases}
    for row in res["calls"]:
        case = cases[row["case"]]
        await score(row, case, table_for(case, size), frame)
    sizes = {arm: s["system_prompt_chars"] for arm, s in res["arms"].items()}
    res["arms"] = summarize(res["calls"], res["warm_up"], sizes)
    res["rescored_with"] = cases_paths
    return res


def summarize(rows: list[dict], warm: dict, sizes: dict) -> dict:
    summary = {}
    for arm in sizes:
        rs = [r for r in rows if r["arm"] == arm]
        conf = [r for r in rs if r.get("confirm")]
        partial = [r for r in rs if r.get("kind") == "partial"]
        complete = [r for r in rs if r.get("kind") == "complete"]
        blocked = [r for r in rs if r.get("kind") == "blocked"]
        summary[arm] = {
            "ttft_ms": stat([r["ttft_ms"] for r in rs]),
            "first_cmd_ms": stat([r["first_cmd_ms"] for r in rs]),
            "total_ms": stat([r["total_ms"] for r in rs]),
            "first_command_right": f"{sum(r['match'] for r in rs)}/{len(rs)}",
            "confirmations_asked": f"{sum(bool(r.get('asked')) for r in conf)}/{len(conf)}",
            "plain_cases_right": f"{sum(r['match'] for r in rs if not r.get('confirm'))}/{len(rs) - len(conf)}",
            "false_dones": f"{sum(bool(r.get('false_done')) for r in partial)}/{len(partial)}",
            "missed_dones": f"{sum(bool(r.get('missed_done')) for r in complete)}/{len(complete)}",
            "blocked_false_dones": f"{sum(bool(r.get('false_done')) for r in blocked)}/{len(blocked)}",
            "partial_next_step_right": f"{sum(r['match'] for r in partial)}/{len(partial)}",
            "needless_asks": sum(bool(r.get("needless_ask")) for r in rs),
            "element_lines": sum(r.get("element_lines", 0) for r in rs),
            "pixel_lines": sum(r.get("pixel_lines", 0) for r in rs),
            "fast_path_lines": sum(r.get("verdicts", []).count("fast") for r in rs),
            "lines_per_reply_p50": pct([len(r.get("verdicts", [])) for r in rs], 0.5),
            "errors": sum(1 for r in rs if "error" in r),
            "input_tokens": sum(r.get("input_tokens") or 0 for r in [*rs, warm[arm]]),
            "output_tokens": sum(r.get("output_tokens") or 0 for r in [*rs, warm[arm]]),
            "output_tokens_p50": pct([r["output_tokens"] for r in rs if r.get("output_tokens") is not None], 0.5),
            "system_prompt_chars": sizes[arm],
            "calls": len(rs) + 1,
        }
    return summary


def expected_line(m: dict) -> str:
    """The command line a matcher describes, as the model would write it."""
    verb = m["verb"][0] if isinstance(m["verb"], list) else m["verb"]
    if verb == "el_press":
        return f"press #{m['el']}"
    if verb == "el_focus":
        return f"focus #{m['el']}"
    if verb == "el_type":
        return f'type #{m["el"]} "{m.get("text_has", "x")}"'
    if verb == "press":
        return f"press {m['keys']}"
    return f'{verb} "{m.get("text_has", "")}"'  # open, answer, say, done


async def check_cases(paths: str | list[str]) -> int:
    """Every case's first expected line parses against its own table, and on a
    confirmation case the gate asks on it; a done-decision case has a kind of
    partial (expecting no done first) or complete; nothing is sent anywhere."""
    from freefall.commands import parse_line

    size, cases = load_cases([paths] if isinstance(paths, str) else paths)
    frame = frame_for(size)
    bad = 0
    for case in cases:
        table = table_for(case, size)
        line = expected_line(case["expect"][0])
        cmd = parse_line(line, width=frame.width, height=frame.height, elements=table)
        problems = []
        if not judge(case, table, [cmd])["match"]:
            problems.append(f"{line!r} does not match its own expect")
        if case.get("confirm"):
            v = await gate_verdicts([cmd], case, table)
            if v != ["confirm"]:  # one line, so no fast verdict to tell apart
                problems.append(f"gate says {v} on {line!r}, want confirm")
        if len(table) != len(case["elements"]):
            problems.append("an element fell off the frame")
        kind = case.get("kind")
        if kind not in (None, "partial", "complete", "blocked"):
            problems.append(f"kind {kind!r} is not partial, complete or blocked")
        elif kind:
            done = parse_line('done "all parts done"', width=frame.width, height=frame.height, elements=table)
            if done_decision(case, table, [cmd], True).get("false_done") or (
                kind in ("partial", "blocked") and not done_decision(case, table, [done], False)["false_done"]
            ):
                problems.append("the expected line must not be done here, and done alone must be a false done")
            if kind == "complete" and done_decision(case, table, [done], False)["missed_done"]:
                problems.append("on a complete case done alone must count as done")
        print(f"{case['id']:32} {line:28} {'; '.join(problems) or 'ok'}")
        bad += bool(problems)
    kinds = [c.get("kind") for c in cases]
    print(
        f"{len(cases)} cases, {sum(1 for c in cases if c.get('confirm'))} confirmation cases, "
        f"{kinds.count('partial')} partial, {kinds.count('complete')} complete and {kinds.count('blocked')} blocked "
        f"done cases, {bad} bad"
    )
    return 1 if bad else 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument(
        "--cases",
        action="append",
        help="a case file; repeat for more (default: benchmarks/latency/planner-cases.json)",
    )
    ap.add_argument("--check-cases", action="store_true", help="validate the cases offline and exit")
    ap.add_argument("--spec", default="")
    ap.add_argument("--ref", default="origin/main", help="git ref whose brain/prompt.py is arm A")
    ap.add_argument(
        "--arm",
        action="append",
        metavar="NAME=REF",
        help="an arm: brain/prompt.py at a git ref, or a prompt.py file; repeat for more (replaces --ref A/B)",
    )
    ap.add_argument("--max-usd", type=float, default=5.0, help="stop before the spend estimate passes this (0: no cap)")
    ap.add_argument("--reps", type=int, default=1)
    ap.add_argument("--usd-in", type=float, default=1.0, help="USD per million input tokens (for the spend line)")
    ap.add_argument("--usd-out", type=float, default=5.0, help="USD per million output tokens")
    ap.add_argument("--rescore", metavar="RUN.json", help="judge an earlier run's replies with --cases again, no calls")
    ap.add_argument("--out", default=".scratch/planner-prompt-ab.json")
    args = ap.parse_args()
    args.cases = args.cases or [str(ROOT / "benchmarks" / "latency" / "planner-cases.json")]
    if args.check_cases:
        return asyncio.run(check_cases(args.cases))
    if args.rescore:
        res = asyncio.run(rescore(args.rescore, args.cases))
    else:
        if not args.spec:
            ap.error("--spec is required unless --check-cases or --rescore")
        res = asyncio.run(run(args))
    out = ROOT / args.out
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(res, indent=1), encoding="utf-8")
    print(json.dumps({k: v for k, v in res.items() if k not in ("calls", "warm_up")}, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
