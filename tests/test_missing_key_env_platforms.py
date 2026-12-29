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


def test_a_key_set_in_windows_after_the_brain_started_is_taken_at_once(monkeypatch, capsys):
    """User video (triage 13b): the Start menu brain started before the user
    set the key, and every run after said the key was missing. Windows gives
    a key set in Settings or with setx only to processes started later; the
    brain now reads it from there before it reports it missing."""
    from freefall import config

    # setenv first, so monkeypatch records the key as it was before this
    # test: the brain sets os.environ itself, and teardown must undo that.
    monkeypatch.setenv(KEY, "unused")
    monkeypatch.delenv(KEY)
    asked = []
    monkeypatch.setattr(config, "windows_env_value", lambda name: asked.append(name) or "placeholder-value")
    data = created("windows")
    assert "missing_key_env" not in data
    assert asked == [KEY], "only the key's own variable is read"
    assert "placeholder-value" not in json.dumps(data), "the value is never sent"
    err = capsys.readouterr().err
    assert f"note: {KEY} was set in the Windows environment variables after the brain started" in err
    assert "placeholder-value" not in err, "the value is never printed"
    import os

    assert os.environ[KEY] == "placeholder-value", "later calls read it from the environment"


def test_a_key_set_nowhere_is_still_reported(monkeypatch):
    from freefall import config

    monkeypatch.delenv(KEY, raising=False)
    monkeypatch.setattr(config, "windows_env_value", lambda name: None)
    assert created("windows")["missing_key_env"] == KEY


class _Registry:
    """A stand-in for winreg: {(root, path): {name: (value, kind)}}."""

    HKEY_CURRENT_USER = "user"
    HKEY_LOCAL_MACHINE = "system"
    REG_SZ = 1
    REG_EXPAND_SZ = 2
    REG_DWORD = 4

    def __init__(self, values):
        self.values = values

    def OpenKey(self, root, path):  # noqa: N802 (winreg's name)
        import contextlib

        if (root, path) not in self.values:
            raise OSError("no such key")
        return contextlib.nullcontext(self.values[(root, path)])

    @staticmethod
    def QueryValueEx(key, name):  # noqa: N802
        if name not in key:
            raise OSError("no such value")
        return key[name]

    @staticmethod
    def ExpandEnvironmentStrings(value):  # noqa: N802
        return value.replace("%KEYS%", "expanded")


def test_the_user_value_wins_over_the_system_one_as_for_a_new_process():
    from freefall.config import WINDOWS_ENV_KEYS, read_windows_env

    (user, system) = WINDOWS_ENV_KEYS
    reg = _Registry(
        {
            ("user", user[1]): {KEY: ("from-user", 1)},
            ("system", system[1]): {KEY: ("from-system", 1), "OTHER": ("%KEYS%-x", 2)},
        }
    )
    assert read_windows_env(reg, KEY) == "from-user"
    assert read_windows_env(reg, "OTHER") == "expanded-x", "REG_EXPAND_SZ is expanded"
    assert read_windows_env(reg, "MISSING") is None


def test_a_blank_or_non_text_value_is_no_key():
    from freefall.config import WINDOWS_ENV_KEYS, read_windows_env

    (user, system) = WINDOWS_ENV_KEYS
    reg = _Registry({("user", user[1]): {KEY: ("  ", 1)}, ("system", system[1]): {KEY: (7, 4)}})
    assert read_windows_env(reg, KEY) is None
    assert read_windows_env(_Registry({}), KEY) is None, "no Environment key at all"
