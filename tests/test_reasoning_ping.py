"""Offline provider checks count the visible reply, not hidden reasoning."""

import asyncio

import pytest

from freefall import cli, providers
from freefall.config import Config


@pytest.mark.parametrize("visible", [True, False])
def test_reasoning_can_use_the_first_20_tokens(monkeypatch, visible):
    budgets = []

    class ReasoningModel:
        async def stream(self, messages, max_tokens):
            budgets.append(max_tokens)
            if visible and max_tokens > 20:
                yield "ok"

    monkeypatch.setattr(providers, "get_provider", lambda spec, cfg: ReasoningModel())
    success, detail = asyncio.run(cli._ping("openai-compatible:fixture", Config()))
    assert success is visible
    assert len(budgets) == 1
    if not visible:
        assert f"{budgets[0]}-token" in detail
