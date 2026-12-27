"""A client that disconnects ends the waits it owes.

`Session.request` waits for the client to answer (30 s for a command's
acknowledgement, 2 s for an element query, 60 s for a confirmation). When the
client goes away the answer never comes, so every one of those waits sat out
its full timeout with nothing to wait for: a companion that disconnected
mid-command kept the run busy for 30 s before reporting an outcome it could
have had immediately.
"""

import asyncio
import time
from unittest.mock import AsyncMock

import pytest

from freefall.config import Config
from freefall.server.session import Session


@pytest.fixture
def session():
    s = Session(Config(provider="fake", decider="fake"), ws=object())
    s.emit = AsyncMock()
    return s


@pytest.mark.parametrize(("kind", "timeout"), [("computer.commands", 30), ("ax.query", 2), ("computer.confirm", 60)])
def test_a_wait_ends_when_the_client_disconnects(session, kind, timeout):
    async def run():
        started = time.monotonic()
        waiter = asyncio.create_task(session.request("k1", kind, timeout, cmds=[]))
        await asyncio.sleep(0.05)  # the request is out and waiting
        await session.close()
        result = await asyncio.wait_for(waiter, 1.0)
        return result, time.monotonic() - started

    result, elapsed = asyncio.run(run())
    assert result is None  # no answer arrived, and none will
    assert elapsed < 1.0  # not the 2 s, 30 s or 60 s it used to wait


def test_a_wait_that_already_has_its_answer_is_left_alone(session):
    async def run():
        waiter = asyncio.create_task(session.request("k2", "computer.commands", 30, cmds=[]))
        await asyncio.sleep(0.05)
        session.resolve("k2", {"ok": True})
        await session.close()
        return await asyncio.wait_for(waiter, 1.0)

    assert asyncio.run(run()) == {"ok": True}
