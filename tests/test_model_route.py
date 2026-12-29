"""A model run goes through OpenRouter only (scripts/e2e/runner.py).

route_refusal refuses to start a real-model run whose planner or decider
calls OpenAI directly, or that leaves the decider to the brain's config
default (openai:gpt-6-luna, the direct route). The sim, the oracle and a
fake provider call no model and always start. route_of is what the results
JSON logs as the effective provider and model id. No model, network or OS
input."""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from e2e import runner  # noqa: E402

PLANNER = "openrouter:anthropic/claude-haiku-5.5"


def args(**kw):
    base = {"backend": "local", "agent": "freefall", "provider": PLANNER, "decider": runner.OPENROUTER_DECIDER}
    return SimpleNamespace(**{**base, **kw})


def test_the_openrouter_route_starts():
    assert runner.route_refusal(args()) is None


def test_a_direct_openai_decider_or_planner_is_refused():
    assert "OpenAI directly" in runner.route_refusal(args(decider="openai:gpt-6-luna"))
    assert "OpenAI directly" in runner.route_refusal(args(decider="structured:openai:gpt-6-luna"))
    assert "planner" in runner.route_refusal(args(provider="openai:gpt-6-luna"))


def test_a_model_run_without_a_decider_is_refused():
    assert "pass --decider" in runner.route_refusal(args(decider=None))


def test_runs_that_call_no_model_always_start():
    assert runner.route_refusal(args(backend="sim", decider=None)) is None
    assert runner.route_refusal(args(agent="oracle", decider="openai:gpt-6-luna")) is None
    assert runner.route_refusal(args(provider="fake:steps", decider=None)) is None


def test_an_asked_local_decider_starts():
    assert runner.route_refusal(args(decider="local")) is None


def test_the_logged_route_names_provider_and_model():
    assert runner.route_of(runner.OPENROUTER_DECIDER) == {
        "spec": runner.OPENROUTER_DECIDER,
        "provider": "openrouter",
        "model": "openai/gpt-6-luna",
    }
    assert runner.route_of(PLANNER)["model"] == "anthropic/claude-haiku-5.5"
    assert runner.route_of(None)["provider"] is None
