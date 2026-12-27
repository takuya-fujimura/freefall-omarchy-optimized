"""session.created names a missing model key for the Windows and Linux
clients, so they say how to fix it before their consent question and first
frame (public #2555). The Mac app and clients that send no platform never get
the field."""

import asyncio
import json

import pytest

from ws_test_server import socket_dir, ws_connection

from freefall.config import Config
from freefall.server import Hub

KEY = "OPENROUTER_API_KEY"


async def _created(platform, provider):
    hub = Hub(Config(provider=provider, decider="fake", stt="fake:search"), owner_token=None)
    create = {"mode": "dry-run", "modes": ["dry-run"]}
    if platform is not None:
        create["platform"] = platform
    with socket_dir() as tmp:
        async with ws_connection(hub.websocket, tmp + "/ws") as ws:
            await ws.send(json.dumps({"type": "session.create", "data": create}))
            async with asyncio.timeout(5):
                while True:
                    event = json.loads(await ws.recv())
                    assert event["type"] != "error", event
                    if event["type"] == "session.created":
                        return event["data"]


def created(platform, provider="openrouter:test"):
    return asyncio.run(_created(platform, provider))


@pytest.mark.parametrize("platform", ["windows", "linux"])
def test_windows_and_linux_clients_get_the_missing_key_name(monkeypatch, platform):
    monkeypatch.delenv(KEY, raising=False)
    assert created(platform)["missing_key_env"] == KEY


@pytest.mark.parametrize("platform", ["macos", None])
def test_mac_and_clients_without_a_platform_never_get_it(monkeypatch, platform):
    monkeypatch.delenv(KEY, raising=False)
    assert "missing_key_env" not in created(platform)


def test_a_set_key_or_a_model_without_one_is_not_reported(monkeypatch):
    monkeypatch.setenv(KEY, "placeholder-value")
    data = created("linux")
    assert "missing_key_env" not in data
    assert "placeholder-value" not in json.dumps(data), "the value is never sent"
    monkeypatch.delenv(KEY, raising=False)
    assert "missing_key_env" not in created("linux", provider="fake:demo")
