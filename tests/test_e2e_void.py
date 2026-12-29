"""A run whose risk decider fell back to the local check is VOID, not a result.

A case with a decider fallback the run did not ask for (the brain's
`decider_fallback` events) measured another product: the suite runner
(scripts/e2e/runner.py) ends it as VOID with the count, never as a pass or
a fail, and --check exits 6 (the code ff-run.sh's guard uses). A few
decider timeouts happen on healthy runs: they void only with
--void-on-timeout. No model, network or OS input."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from e2e import record, runner  # noqa: E402


def args(**kw):
    return argparse.Namespace(**{"decider": None, "noisy_decider": None, "void_on_timeout": False, **kw})


def case(i, passed, fallbacks=()):
    return {"id": i, "passed": passed, "decider_fallbacks": list(fallbacks), "steps": []}


def test_the_run_log_s_decider_fallback_events_reach_the_case_record():
    events = [
        {"t": 0.0, "type": "task_start"},
        {"t": 1.0, "type": "decider_fallback", "decider_fallback": True, "cause": "credit", "turn": 1},
        {"t": 2.0, "type": "decider_fallback", "decider_fallback": True, "cause": "credit", "turn": 2},
    ]
    assert record.parse(events)["decider_fallbacks"] == ["credit", "credit"]


def test_an_unrequested_fallback_voids_the_case_and_counts_neither_way():
    recs = [
        runner.mark_void(case("a", True, ["credit", "credit"]), args()),
        runner.mark_void(case("b", False, ["network"]), args()),
        runner.mark_void(case("c", True), args()),
        runner.mark_void(case("d", False), args()),
    ]
    assert [r.get("void", False) for r in recs] == [True, True, False, False]
    assert recs[0]["passed"] is None and recs[0]["void_reason"] == "decider fallback x2 (credit)"
    s = runner.summarize(recs)
    assert s["void"] == 2 and s["void_ids"] == ["a", "b"] and s["decider_fallbacks"] == 3
    assert s["passed"] == 1 and s["passed_ids"] == ["c"] and s["failed_ids"] == ["d"]
    assert s["pass_rate"] == 0.5  # of the two scored cases


def test_a_fallback_the_run_asked_for_is_a_result():
    assert not runner.mark_void(case("a", True, ["credit"]), args(decider="local")).get("void")
    assert not runner.mark_void(case("a", True, ["other"]), args(noisy_decider=0.2)).get("void")


def test_timeouts_alone_void_only_when_asked():
    assert not runner.mark_void(case("a", True, ["timeout", "timeout"]), args()).get("void")
    assert runner.mark_void(case("a", True, ["timeout"]), args(void_on_timeout=True))["void"]
    assert (
        runner.mark_void(case("a", True, ["timeout", "credit"]), args())["void_reason"]
        == "decider fallback x1 (credit)"
    )


def test_a_recorded_void_row_is_neither_missing_nor_failed_and_a_real_failure_wins(tmp_path, monkeypatch):
    monkeypatch.setattr(runner, "commit", lambda: "abc")
    row = dict(checks=[], planner="p", decider="d", machine_id="m", via="cli", commit="abc", command="c")
    rows = [dict(row, id="a", passed=None, void=True), dict(row, id="b", passed=True)]
    path = tmp_path / "results.json"

    def write(rows):
        path.write_text(json.dumps({"meta": {"commit": "abc"}, "cases": rows}))

    write(rows)
    chosen = [{"id": "a"}, {"id": "b"}]
    assert runner.recheck(path, chosen, args(check=True, allow_commit_diff=False)) == 6
    write(rows + [dict(row, id="c", passed=False)])
    assert runner.recheck(path, chosen + [{"id": "c"}], args(check=True, allow_commit_diff=False)) == 1


def test_timeouts_void_the_run_only_above_five_percent_of_its_decider_calls():
    def run(timeouts):
        recs = [
            runner.mark_void(dict(case("a", True, ["timeout"] * timeouts), decider_calls=60), args()),
            runner.mark_void(dict(case("b", True), decider_calls=40), args()),
        ]
        return runner.summarize(recs)

    few, many = run(5), run(6)
    assert few["decider_calls"] == 100 and few["decider_timeout_rate"] == 0.05 and not few["void_run"]
    assert many["decider_timeout_rate"] == 0.06 and many["void_run"] and many["void"] == 0
    # An asked-for local decider is never counted.
    asked = runner.mark_void(dict(case("a", True, ["timeout"] * 50), decider_calls=60), args(decider="local"))
    assert not runner.summarize([asked])["void_run"]


def test_a_fallback_in_any_repeat_voids_the_case():
    runs = iter(
        [
            dict(case("r", False, ["credit"]), decider_calls=3, outcome={"claim": "x", "cause": "y"}),
            dict(case("r", True), decider_calls=4, outcome={"claim": "x", "cause": "y"}),
        ]
    )
    rec = runner._repeated({"id": "r", "repeat": 2}, lambda one: next(runs))
    assert rec["decider_calls"] == 7 and rec["decider_fallbacks"] == ["credit"]
    rec = runner.mark_void(rec, args())
    assert rec["void"] and rec["passed"] is None
