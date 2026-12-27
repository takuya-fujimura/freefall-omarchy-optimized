"""A Live draw call over the line limit is refused whole, like act: it never
draws a prefix and then reports that everything was drawn. Follow-up to
jiangjiangshishi123's act fix (public #1118)."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from freefall.capture.ring import FrameRing
from freefall.clock import SessionClock
from freefall.live.agent import DRAW_LINE_LIMIT, TOOLS, LiveAgent
from freefall.live.base import LiveEvent
from freefall.live.fake import FakeLiveBackend

LINE = "box 1 1 20 20"


def recording_agent():
    """An agent whose session records every draw batch sent (live_act takes
    the acting turn) and whose resolver records every target looked up."""
    act = AsyncMock(side_effect=lambda lines: [f"{l} (ok)" for l in lines])
    session = SimpleNamespace(ring=FrameRing(), clock=SessionClock(), live_act=act)
    agent = LiveAgent(session, FakeLiveBackend(), None, None)
    agent.resolver = SimpleNamespace(find=AsyncMock(return_value=SimpleNamespace(x=5, y=5)))
    return agent, act


def test_the_limit_is_twelve_and_the_model_is_told():
    assert DRAW_LINE_LIMIT == 12
    draw = next(t for t in TOOLS if t.name == "draw")
    assert f"at most {DRAW_LINE_LIMIT}" in draw.parameters["properties"]["lines"]["description"]


@pytest.mark.parametrize("multiline", [False, True])
@pytest.mark.parametrize("count", [13, 20])
def test_oversized_draw_is_refused_before_anything_runs(count, multiline):
    # No target looked up, no turn taken, nothing reaches the screen.
    agent, act = recording_agent()
    lines = ['circle @"Search button" 30'] + [LINE] * (count - 1)
    result = asyncio.run(agent.tool_draw("\n\n".join(lines) if multiline else lines))
    assert result == {"ok": False, "done": [], "error": f"draw accepts at most {DRAW_LINE_LIMIT} lines. No lines ran."}
    assert str(count) not in result["error"]
    agent.resolver.find.assert_not_awaited()
    act.assert_not_awaited()


@pytest.mark.parametrize("multiline", [False, True])
def test_a_batch_at_the_limit_draws_every_line(multiline):
    agent, act = recording_agent()
    lines = [LINE] * DRAW_LINE_LIMIT
    result = asyncio.run(agent.tool_draw("\n\n".join(lines) if multiline else lines))
    assert result == {"ok": True, "done": [f"{LINE} (ok)"] * DRAW_LINE_LIMIT}
    act.assert_awaited_once_with([LINE] * DRAW_LINE_LIMIT)


def test_redelivered_oversized_call_never_draws_a_prefix():
    async def run():
        agent, act = recording_agent()
        event = LiveEvent("tool_call", name="draw", call_id="d", args={"lines": [LINE] * 13})
        await agent._on_event(event)
        await asyncio.gather(*list(agent.tasks))
        await agent._on_event(event)
        await asyncio.gather(*list(agent.tasks))
        first, retry = agent.backend.results
        assert first == retry and not first[1]["ok"] and first[1]["done"] == []
        act.assert_not_awaited()
        corrected = await agent.tool_draw([LINE])
        assert corrected["ok"]
        act.assert_awaited_once_with([LINE])

    asyncio.run(run())
