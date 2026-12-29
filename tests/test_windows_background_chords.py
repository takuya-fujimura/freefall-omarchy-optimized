"""Windows Background posts window messages, and the Windows client refuses
any key line with ctrl, alt, shift, win or fn in it. The brain refuses such a
line before it is sent, skips the rest of the turn and tells the planner to
use menu items or buttons, so the run replans instead of ending on the
client's refusal. Windows foreground and macOS are unchanged."""

import asyncio

import pytest

from freefall.brain.loop import windows_background_chord
from freefall.commands import parse_line

from brain_host import as_brain_host
from test_brain import make


def line(text):
    return parse_line(text, width=100, height=100)


def keys_down(backend):
    return [e.key for e in backend.posted if e.kind == "key_down"]


def test_modifier_lines_are_recognised_on_windows_only():
    chords = ("press ctrl+s", "press alt+f4", "press shift+tab", "press win+r", "press rightctrl+c", "hold shift")
    plain = ("press return", "press tab", "press down", 'type "Hello"', "click 10 10", "hold mouse")
    for text in chords:
        assert windows_background_chord(line(text), "windows"), text
    for text in plain:
        assert not windows_background_chord(line(text), "windows"), text
    for platform in ("macos", "linux"):
        for text in chords:
            assert not windows_background_chord(line(text), platform), (platform, text)


def run(monkeypatch, platform, background, scripts, host=None):
    as_brain_host(monkeypatch, host or platform)
    brain, provider, backend, _ = make(
        scripts,
        background=background,
        platform=platform,
        app_client=True,
        app_response_timeout_s=0.05,
        early_done_threshold=None,
    )
    brain.cfg.dry_run = False
    result = asyncio.run(brain.run("save the file"))
    return result, provider, backend


@pytest.mark.parametrize("chord", ["ctrl+s", "alt+f", "shift+tab"])
def test_windows_background_refuses_a_chord_and_replans(monkeypatch, chord):
    scripts = [
        f'press {chord}\ntype "notes"\npress return\ndone "saved"\n',
        'click 10 10\ndone "saved"\n',
    ]
    result, provider, backend = run(monkeypatch, "windows", True, scripts)
    # Nothing of the refused turn reached the app, and its done was not taken.
    assert keys_down(backend) == []
    assert not any(e.kind == "text" for e in backend.posted)
    # The run went on: the planner wrote turn 2 and its click was sent (it
    # changes nothing on the fake screen, so the done ends unverified, never
    # stopped).
    assert result.turns >= 2 and result.status != "stopped"
    assert any(e.kind != "key_down" for e in backend.posted)
    ctx2 = provider.calls[1]["messages"][1].content
    refusal = next(x for x in ctx2.splitlines() if f"press {chord} refused:" in x)
    assert "in Background mode on Windows, keys with ctrl, alt, shift or win are not sent" in refusal
    assert "menu items or buttons" in refusal and "The rest of that turn was skipped." in refusal
    assert "(skipped: an earlier line was refused)" in ctx2


def test_windows_background_system_shortcut_keeps_its_own_words(monkeypatch):
    scripts = ['press alt+tab\ndone "switched"\n', 'click 10 10\ndone "ok"\n']
    _, provider, _ = run(monkeypatch, "windows", True, scripts)
    ctx2 = provider.calls[1]["messages"][1].content
    refusal = next(x for x in ctx2.splitlines() if "press alt+tab refused:" in x)
    assert "system shortcuts (app search, the app switcher) do nothing" in refusal
    assert "menu items" not in refusal


@pytest.mark.parametrize(
    ("platform", "background", "chord", "down"),
    [
        ("windows", False, "ctrl+s", "control"),  # Windows foreground (Drive): sent as before
        ("macos", True, "cmd+s", "cmd"),  # macOS Background: sent as before
        ("macos", False, "cmd+s", "cmd"),
    ],
)
def test_foreground_and_macos_still_send_the_chord(monkeypatch, platform, background, chord, down):
    scripts = [f'press {chord}\ndone "saved"\n', 'done "saved"\n']
    _, provider, backend = run(monkeypatch, platform, background, scripts)
    assert down in keys_down(backend)
    assert not any("refused" in c["messages"][1].content for c in provider.calls[1:])


@pytest.mark.parametrize("platform", [None, "macos"])
def test_a_session_not_named_windows_sends_the_chord_on_a_windows_brain(monkeypatch, platform):
    # Background on a brain running on Windows, for a session that names no
    # platform or names macOS (the server tests' sessions): only the Windows
    # client refuses chords, and it always names Windows.
    as_brain_host(monkeypatch, "windows")
    for text in ("press ctrl+s", "press control+tab", "hold shift"):
        assert not windows_background_chord(line(text), platform), (platform, text)
    scripts = ['press ctrl+s\ndone "saved"\n', 'done "saved"\n']
    _, provider, backend = run(monkeypatch, platform, True, scripts, host="windows")
    assert "control" in keys_down(backend)
    assert not any("refused" in c["messages"][1].content for c in provider.calls[1:])
