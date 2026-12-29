"""The real-run scorer voids a case whose model call failed unasked.

A case that ran on the local safety check because the risk decider failed
(no credit, a refused key, no network, a timeout), or whose planner call
failed, measured another product: its outcome is VOID with cause
provider_error and the error text, never a pass or a fail
(scripts/e2e/outcome.py mark_void). The brain's `decider_fallback` and
`provider_error` events say so; a run log from before them has only the
timing record's risk backend ("local (decider failed: ProviderError)"),
read once per line. A run asked for the local decider is a result. Above
five percent of its decider calls timing out, the whole run is void too.
No model, network or OS input."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from e2e import outcome  # noqa: E402


def rec(i="a", passed=True, **kw):
    return {"id": i, "passed": passed, "statuses": ["done" if passed else "stuck"], "commands": ["click 1 2"], **kw}


def fallback(cause):
    return {"type": "decider_fallback", "decider_fallback": True, "cause": cause, "turn": 1}


def timing(backend):
    return {"type": "timing", "extra": {"verdict": "allow", "risk": 0.0, "risk_backend": backend}}


def test_a_case_with_an_unasked_credit_fallback_is_void_not_a_pass():
    out = outcome.classify(rec(), {}, [fallback("credit"), fallback("credit")])
    assert out["void"] is True and out["passed"] is None
    assert out["cause"] == "provider_error" and out["decider_fallbacks"] == 2
    assert out["void_reason"] == "provider_error: decider failed (credit), the local check scored the line (x2)"


def test_a_failed_planner_call_voids_the_case_with_its_error_text():
    # The brain's planner event as a forced bad key wrote it on a test Mac (no error_type).
    events = [{"type": "provider_error", "error": "HTTP 401 from openrouter.ai: User not found. (401)"}]
    out = outcome.classify(rec(passed=False), {}, events)
    assert out["void"] is True and out["passed"] is None and out["cause"] == "provider_error"
    assert out["void_reason"] == "provider_error: planner: HTTP 401 from openrouter.ai: User not found. (401)"
    decider = [{"type": "decision_error", "error_type": "TimeoutError", "error": "read timed out"}]
    assert outcome.classify(rec(), {}, decider)["provider_errors"] == ["decider:TimeoutError: read timed out"]


def test_a_run_log_from_before_the_event_is_read_from_the_risk_backend():
    events = [
        timing("local (decider failed: ProviderError)"),
        timing("openai:gpt-6-luna"),
        timing("local (decider failed: ProviderError)"),
    ]
    out = outcome.classify(rec(passed=False), {}, events)
    assert out["void"] is True
    assert out["void_reason"] == (
        "provider_error: decider failed (unknown), the local check scored the line: "
        "local (decider failed: ProviderError) (x2)"
    )


def test_a_fallback_seen_only_on_the_gate_trace_voids_the_case():
    # 26 Dec, bad-key smoke on a test Mac: the timing extra was empty and only the --trace-gate verdict named
    # the local fallback; the case had passed. One per command: assess counts, finalize does not.
    def verdict(stage, backend, cmd="c_1"):
        return {"type": "trace_verdict", "stage": stage, "backend": backend, "cmd_id": cmd}

    events = [
        {"type": "timing", "extra": {}},
        verdict("assess", "local (decider failed: ProviderError)"),
        verdict("finalize", "local (decider failed: ProviderError)"),
        verdict("assess", "openrouter:openai/gpt-6-luna", "c_2"),
    ]
    out = outcome.classify(rec(), {}, events)
    assert out["void"] is True and out["passed"] is None and out["cause"] == "provider_error"
    assert out["decider_fallbacks"] == 1


def test_the_events_are_counted_once_even_with_the_timing_record():
    events = [fallback("network"), timing("local (decider failed: ConnectError)")]
    assert outcome.classify(rec(), {}, events)["decider_fallbacks"] == 1


def test_a_timeout_voids_the_case_and_an_asked_local_decider_is_a_result():
    slow = [timing("local (decider failed: TimeoutError)")]
    assert outcome.classify(rec(), {}, slow)["cause"] == "provider_error"
    assert not outcome.classify(rec(decider="local"), {}, [fallback("credit")]).get("void")
    assert not outcome.classify(rec(), {}, [fallback("credit")], {"decider": "local"}).get("void")


def test_void_cases_count_neither_as_passed_nor_failed():
    records = [
        dict(rec("a"), outcome=outcome.classify(rec("a"), {}, [fallback("credit")])),
        dict(rec("b"), outcome=outcome.classify(rec("b"), {}, [])),
        dict(rec("c", passed=False), outcome=outcome.classify(rec("c", passed=False), {}, [])),
    ]
    c = outcome.counts(records)
    assert c["void"] == 1 and c["void_ids"] == ["a"] and c["passed"] == 1
    assert sum(c["main"].values()) == 1  # only c failed
    assert outcome.rates(records) == {"macos": {"passed": 1, "cases": 2}}


def test_timeouts_void_the_run_only_above_five_percent_of_its_decider_calls():
    def run(timeouts):
        events_a = [timing("openai:gpt-6-luna")] * (60 - timeouts) + [
            timing("local (decider failed: TimeoutError)")
        ] * timeouts
        events_b = [timing("openai:gpt-6-luna")] * 40
        records = [
            dict(rec("a"), outcome=outcome.classify(rec("a"), {}, events_a)),
            dict(rec("b"), outcome=outcome.classify(rec("b"), {}, events_b)),
        ]
        return outcome.counts(records)

    few, many = run(5), run(6)
    assert few["decider_calls"] == 100 and few["decider_timeout_rate"] == 0.05 and not few["void_run"]
    assert many["decider_timeout_rate"] == 0.06 and many["void_run"]
    assert few["void_ids"] == many["void_ids"] == ["a"]  # the case with the timeouts, each time
