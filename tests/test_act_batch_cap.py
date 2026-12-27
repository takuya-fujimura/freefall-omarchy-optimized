"""One act batch cap, and every caller reads the same number.

The Live `act` tool refused more than 12 lines per call, but that number lived
in the Live agent alone: `SessionBrain.raw` - the one place every caller's
lines end up - took any number of them, so an MCP `freefall_act` call, or a
Live call that grew its own list, could queue hundreds of input actions at
once. Every other model-facing input in the brain is bounded (2000-char type
text, 200-char point instructions, 32 draw ids, 2000-char memory); the act
batch was not.

The cap now lives in `freefall.commands.MAX_ACT_LINES`, `raw` refuses a bigger
batch before parsing or posting a single line, and the Live tool reads the same
constant. Nothing runs in a refused batch, so a caller is never asked to retry
a partly-run one.

Offline: the real ws harness and a stubbed dispatch for `raw`; a recording
bridge for the MCP tool description. No model, no screen, no input.
"""

import asyncio

import pytest
from brain_host import as_brain_host
from test_server import client, send

from freefall import commands

# Read this way so the file fails on the old brain's behaviour, not on an import.
MAX_ACT_LINES = getattr(commands, "MAX_ACT_LINES", 12)


def test_a_batch_over_the_cap_is_refused_whole(monkeypatch):
    async def run():
        as_brain_host(monkeypatch, "macos")
        async with client(platform="macos") as (ws, s):
            await send(ws, "client.state", frontmost_app="Finder")
            brain = s.brain()
            dispatched = []

            async def dispatch(cmd, timing, frame):
                dispatched.append(cmd.as_written)

            monkeypatch.setattr(brain, "_dispatch", dispatch)
            lines = [f"click {10 + i} 10" for i in range(MAX_ACT_LINES + 1)]
            with pytest.raises(ValueError) as refused:
                await brain.raw(lines)
            assert f"at most {MAX_ACT_LINES}" in str(refused.value)
            assert f"{len(lines)} lines" in str(refused.value)
            assert "none ran" in str(refused.value)
            assert dispatched == []  # not one line was parsed or posted

    asyncio.run(run())


def test_a_line_that_is_not_a_string_is_refused_as_an_invalid_batch(monkeypatch):
    async def run():
        as_brain_host(monkeypatch, "macos")
        async with client(platform="macos") as (ws, s):
            await send(ws, "client.state", frontmost_app="Finder")
            brain = s.brain()
            dispatched = []

            async def dispatch(cmd, timing, frame):
                dispatched.append(cmd.as_written)

            monkeypatch.setattr(brain, "_dispatch", dispatch)
            with pytest.raises(ValueError) as refused:
                await brain.raw(["click 10 10", 42])
            assert "every line must be a string" in str(refused.value)
            assert dispatched == []

    asyncio.run(run())


def test_a_batch_at_the_cap_still_runs(monkeypatch):
    async def run():
        as_brain_host(monkeypatch, "macos")
        async with client(platform="macos") as (ws, s):
            await send(ws, "client.state", frontmost_app="Finder")
            brain = s.brain()

            async def dispatch(cmd, timing, frame):
                timing.extra.update(verdict="allow")
                brain.timings.append(timing)
                brain.confirmed.append(f"{cmd.as_written} (ok)")

            monkeypatch.setattr(brain, "_dispatch", dispatch)
            lines = [f"click {10 + i} 10" for i in range(MAX_ACT_LINES)]
            assert await brain.raw(lines) == [f"{line} (ok)" for line in lines]

    asyncio.run(run())


def test_the_live_tool_and_the_brain_use_the_same_cap():
    from freefall.live.agent import ACT_LINE_LIMIT

    assert ACT_LINE_LIMIT == MAX_ACT_LINES


class IdleBridge:
    async def call(self, op, **args):
        return []

    async def close(self):
        pass


def test_the_mcp_tool_description_names_the_cap():
    from mcp.shared.memory import create_connected_server_and_client_session

    from freefall.mcp import build

    async def run():
        async with create_connected_server_and_client_session(build(IdleBridge())) as c:
            act = next(tool for tool in (await c.list_tools()).tools if tool.name == "freefall_act")
            assert f"At most {MAX_ACT_LINES} lines" in act.description

    asyncio.run(run())
