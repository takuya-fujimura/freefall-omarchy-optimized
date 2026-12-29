"""The bundled control clients against a real brain that demands its token.

One `freefall serve` process with the fake provider, a home folder of its own
and one app session over the WebSocket. The MCP bridge and
app/scripts/brain_ctl.py read the per-launch token and get through; the same
requests without it, or with a wrong one, are refused. No model, capture or
input.
"""

import asyncio
import json
import os
import socket
import subprocess
import sys
from contextlib import asynccontextmanager
from pathlib import Path

import pytest
from websockets.asyncio.client import connect

from freefall import mcp
from freefall.server import control_token_path, socket_path

from test_server import send, until
from ws_test_server import socket_dir

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="unix control socket")

BRAIN_CTL = Path(__file__).parents[1] / "app/scripts/brain_ctl.py"


@asynccontextmanager
async def running_brain(monkeypatch):
    """A brain process with one app session; yields its control socket path."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    with socket_dir() as home:
        monkeypatch.setenv("HOME", home)
        monkeypatch.setenv("FREEFALL_PORT", str(port))
        monkeypatch.delenv("FREEFALL_OWNER_TOKEN", raising=False)
        serve = ("-m", "freefall.cli", "serve", "--port", str(port), "--provider", "fake", "--decider", "fake")
        brain = await asyncio.create_subprocess_exec(
            sys.executable, *serve, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL
        )
        try:
            path = socket_path(port)
            async with asyncio.timeout(20):
                while not path.exists():
                    assert brain.returncode is None, "the brain exited at launch"
                    await asyncio.sleep(0.05)
            async with connect(f"ws://127.0.0.1:{port}/v1/session", proxy=None) as ws:
                await send(ws, "session.create", mode="dry-run", modes=["dry-run"])
                await until(ws, "session.created")
                yield path
        finally:
            if brain.returncode is None:
                brain.terminate()
            await brain.wait()


async def brain_ctl(*args):
    """Run the shipped script as a user would: (exit code, stdout, stderr)."""
    done = await asyncio.to_thread(
        subprocess.run,
        [sys.executable, str(BRAIN_CTL), *args],
        capture_output=True,
        text=True,
        timeout=20,
        env=os.environ,
    )
    return done.returncode, done.stdout, done.stderr


async def raw(path, request):
    reader, writer = await asyncio.open_unix_connection(str(path))
    try:
        writer.write(json.dumps(request).encode() + b"\n")
        await writer.drain()
        async with asyncio.timeout(5):
            return json.loads(await reader.readline())
    finally:
        writer.close()


def test_brain_ctl_and_the_mcp_bridge_reach_a_brain_that_needs_the_token(monkeypatch):
    async def run():
        async with running_brain(monkeypatch):
            code, out, err = await brain_ctl("tasks")
            assert code == 0, err
            bridge = mcp.Bridge()
            assert await bridge.call("tasks") == json.loads(out)["value"]
            assert bridge.local is None  # answered by the running brain, not a session of its own

    asyncio.run(run())


@pytest.mark.parametrize("extra", [{}, {"token": "0" * 64}], ids=["no token", "wrong token"])
def test_the_brain_refuses_the_same_request_without_its_token(monkeypatch, extra):
    async def run():
        async with running_brain(monkeypatch) as path:
            assert await raw(path, {"op": "tasks", **extra}) == {"error": "unauthorized"}

    asyncio.run(run())


def test_brain_ctl_without_the_right_token_file_is_not_let_in(monkeypatch):
    async def run():
        async with running_brain(monkeypatch) as path:
            token = control_token_path(path)
            token.write_text("0" * 64 + "\n", encoding="utf-8")
            code, out, _ = await brain_ctl("tasks")
            assert code == 1 and json.loads(out) == {"error": "unauthorized"}
            token.unlink()
            code, out, _ = await brain_ctl("tasks")
            assert code != 0 and out == ""

    asyncio.run(run())
