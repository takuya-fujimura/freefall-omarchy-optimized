"""Drive in Private mode (one shared app): system shortcuts and screenshot
chords are refused before they reach the client, with the rest of that turn.
Posted to the system they would type into Spotlight or the app switcher, or
copy the whole screen for a later paste into the shared app."""

import asyncio

import pytest
from brain_host import as_brain_host
from test_brain import make
from test_server import client

from freefall.brain.loop import global_shortcut, private_drive_shortcut
from freefall.commands import parse_line


def press(keys):
    return parse_line(f"press {keys}", width=100, height=100)


@pytest.mark.parametrize(
    "keys",
    [
        "cmd+space",
        "cmd+tab",
        "cmd+shift+tab",
        "option+cmd+space",
        "cmd+shift+3",
        "cmd+shift+4",
        "cmd+shift+5",
        "cmd+ctrl+shift+3",
        "cmd+ctrl+shift+4",
        "ctrl+shift+cmd+5",
        "rightcmd+shift+3",
    ],
)
def test_private_drive_refuses_system_shortcuts_and_screenshots(keys):
    assert private_drive_shortcut(press(keys), "macos"), keys


@pytest.mark.parametrize("keys", ["cmd+3", "cmd+shift+6", "cmd+v", "cmd+c", "shift+3", "cmd+shift+t", "return"])
def test_ordinary_shortcuts_still_run(keys):
    assert not private_drive_shortcut(press(keys), "macos"), keys
    assert not private_drive_shortcut(parse_line('type "cmd+shift+3"', width=100, height=100), "macos")


def test_a_screenshot_chord_is_refused_with_the_rest_of_its_turn(monkeypatch):
    as_brain_host(monkeypatch, "macos")
    scripts = [
        'press cmd+ctrl+shift+3\npress cmd+v\ndone "pasted"\n',
        'type "hello"\ndone "typed"\n',
    ]
    brain, provider, backend, _ = make(
        scripts,
        private_drive=True,
        platform="macos",
        app_client=True,
        app_response_timeout_s=0.05,
        early_done_threshold=None,
    )
    brain.cfg.dry_run = False
    result = asyncio.run(brain.run("put a screenshot in the note"))
    # Neither the chord nor the paste after it reached the client.
    keys = [e.key for e in backend.posted if e.kind == "key_down"]
    assert "3" not in keys and "v" not in keys
    ctx2 = provider.calls[1]["messages"][1].content
    assert "refused: in Private mode keys go only to the shared app" in ctx2
    assert "(skipped: an earlier line was refused)" in ctx2
    assert result.turns == 2


def test_spotlight_is_refused_in_private_drive(monkeypatch):
    as_brain_host(monkeypatch, "macos")
    brain, provider, backend, _ = make(
        ['press cmd+space\ntype "Terminal"\npress return\ndone "ok"\n', 'done "ok"\n'],
        private_drive=True,
        platform="macos",
        app_client=True,
        app_response_timeout_s=0.05,
        early_done_threshold=None,
    )
    brain.cfg.dry_run = False
    asyncio.run(brain.run("open Terminal"))
    assert backend.posted == []


def test_the_session_sets_private_drive_only_for_drive_with_a_shared_app():
    async def run():
        async with client("drive", drive_consent=True, target_app="FixtureApp", capture="app") as (_, s):
            assert s.brain().cfg.private_drive
        async with client("drive", drive_consent=True, capture="screen") as (_, s):
            assert not s.brain().cfg.private_drive
        async with client("background", target_app="FixtureApp", capture="app") as (_, s):
            assert not s.brain().cfg.private_drive

    asyncio.run(run())


@pytest.mark.parametrize(
    "line",
    [
        "press win",
        "press win+s",
        "press win+r",
        "press win+tab",
        "press win+shift+s",
        "press rightwin+shift+s",
        "press win+v",
        "press win+e",
        "press win+d",
        "press win+x",
        "press win+l",
        "press ctrl+esc",
        "press ctrl+shift+esc",
        "press alt+tab",
        "press alt+shift+tab",
        "press alt+esc",
        "press alt+shift+esc",
        "hold win",
        "hold rightwin",
    ],
)
def test_windows_system_shortcuts_are_refused(line):
    cmd = parse_line(line, width=100, height=100)
    assert global_shortcut(cmd, "windows"), line
    assert private_drive_shortcut(cmd, "windows"), line


@pytest.mark.parametrize("line", ["press win+shift+s", "press win+g", "press win+alt+r"])
def test_windows_screenshot_and_capture_chords_are_refused_in_private_drive(line):
    cmd = parse_line(line, width=100, height=100)
    assert private_drive_shortcut(cmd, "windows"), line


@pytest.mark.parametrize(
    "line",
    [
        "press ctrl+l",
        "press ctrl+c",
        "press ctrl+v",
        "press ctrl+shift+s",
        "press ctrl+shift+t",
        "press ctrl+space",
        "press alt+left",
        "press shift+3",
        "press return",
        "hold ctrl",
        "hold alt",
        "hold shift",
    ],
)
def test_ordinary_windows_shortcuts_stay_allowed(line):
    cmd = parse_line(line, width=100, height=100)
    assert not global_shortcut(cmd, "windows"), line
    assert not private_drive_shortcut(cmd, "windows"), line


@pytest.mark.parametrize(
    "line",
    [
        "press super",
        "press super+space",
        "press super+tab",
        "press super+l",
        "press alt+tab",
        "press alt+shift+tab",
        "press alt+esc",
        "press alt+f2",
        "hold super",
    ],
)
def test_linux_system_shortcuts_are_refused(line):
    cmd = parse_line(line, width=100, height=100)
    assert global_shortcut(cmd, "linux"), line
    assert private_drive_shortcut(cmd, "linux"), line


@pytest.mark.parametrize(
    "platform, line, held",
    [
        # macOS screenshot chords split across hold + press / hold / type
        ("macos", "press 3", ("cmd", "shift")),
        ("macos", "press 4", ("rightcmd", "rightshift")),
        ("macos", "press shift+5", ("cmd",)),
        ("macos", "hold 3", ("cmd", "shift")),
        ("macos", "hold cmd", ("shift", "3")),
        ("macos", 'type "3"', ("cmd", "shift")),
        ("macos", 'type "a4b"', ("cmd", "shift", "control")),
        # macOS system shortcuts split or padded
        ("macos", "press space", ("cmd",)),
        ("macos", "hold space", ("rightcmd",)),
        ("macos", 'type " "', ("cmd",)),
        ("macos", "press cmd+fn+space", ()),
        ("macos", "press tab", ("cmd",)),
        ("macos", 'type "\t"', ("cmd",)),
        ("macos", "press cmd+option+escape", ()),
        ("macos", "press escape", ("cmd", "option")),
        # Windows / Linux split chords
        ("windows", "press tab", ("option",)),
        ("windows", "hold tab", ("rightoption",)),
        ("windows", 'type "\t"', ("option",)),
        ("windows", "press escape", ("control",)),
        ("windows", "press s", ("cmd", "shift")),
        ("windows", 'type "r"', ("cmd",)),
        ("linux", "press tab", ("option",)),
        ("linux", "press f2", ("option",)),
    ],
)
def test_split_and_held_shortcuts_are_refused(platform, line, held):
    cmd = parse_line(line, width=100, height=100)
    assert private_drive_shortcut(cmd, platform, held=held), (platform, line, held)


@pytest.mark.parametrize(
    "platform, line, held",
    [
        ("macos", "hold cmd", ()),
        ("macos", "hold shift", ("cmd",)),
        ("macos", "press cmd+shift+space", ()),
        ("macos", "press c", ("cmd",)),
        ("macos", 'type "3"', ("shift",)),
        ("macos", 'type "cmd+shift+3"', ()),
        ("macos", "click 10 10", ("cmd",)),
        ("windows", "press s", ("control", "shift")),
        ("windows", 'type "r"', ("shift",)),
    ],
)
def test_benign_held_actions_are_not_refused(platform, line, held):
    cmd = parse_line(line, width=100, height=100)
    assert not private_drive_shortcut(cmd, platform, held=held), (platform, line, held)


def test_split_screenshot_in_private_drive_is_refused_and_releases_held_keys(monkeypatch):
    as_brain_host(monkeypatch, "macos")
    scripts = [
        'hold cmd\nhold shift\npress 3\npress cmd+v\ndone "pasted"\n',
        'type "hello"\ndone "typed"\n',
    ]
    brain, provider, backend, _ = make(
        scripts,
        private_drive=True,
        platform="macos",
        app_client=True,
        app_response_timeout_s=0.05,
        early_done_threshold=None,
    )
    brain.cfg.dry_run = False
    result = asyncio.run(brain.run("put a screenshot in the note"))
    keys_down = [e.key for e in backend.posted if e.kind == "key_down"]
    keys_up = [e.key for e in backend.posted if e.kind == "key_up"]
    assert "3" not in keys_down and "v" not in keys_down
    # Modifiers held earlier in the refused turn were released before turn 2.
    assert "cmd" in keys_up and "shift" in keys_up
    assert brain.gate.held == set()
    assert brain.executor.held.keys == []
    ctx2 = provider.calls[1]["messages"][1].content
    assert "refused: in Private mode keys go only to the shared app" in ctx2
    assert "(skipped: an earlier line was refused)" in ctx2
    assert result.turns == 2


def test_split_typed_spotlight_is_refused_and_releases_cmd(monkeypatch):
    as_brain_host(monkeypatch, "macos")
    scripts = ['hold cmd\ntype " "\ndone "opened"\n', 'done "ok"\n']
    brain, provider, backend, _ = make(
        scripts,
        private_drive=True,
        platform="macos",
        app_client=True,
        app_response_timeout_s=0.05,
        early_done_threshold=None,
    )
    brain.cfg.dry_run = False
    asyncio.run(brain.run("open Spotlight"))
    assert not any(e.kind == "unicode" for e in backend.posted)
    assert "cmd" in [e.key for e in backend.posted if e.kind == "key_up"]
    assert brain.gate.held == set()


def test_windows_private_drive_refuses_snipping_tool_and_split_alt_tab(monkeypatch):
    as_brain_host(monkeypatch, "windows")
    scripts = [
        'press win+shift+s\ndone "snipped"\n',
        'hold alt\npress tab\ndone "switched"\n',
        'type "hello"\ndone "typed"\n',
    ]
    brain, provider, backend, _ = make(
        scripts,
        private_drive=True,
        platform="windows",
        app_client=True,
        app_response_timeout_s=0.05,
        early_done_threshold=None,
    )
    brain.cfg.dry_run = False
    result = asyncio.run(brain.run("work inside Notepad"))
    keys_down = [e.key for e in backend.posted if e.kind == "key_down"]
    keys_up = [e.key for e in backend.posted if e.kind == "key_up"]
    assert "cmd" not in keys_down and "s" not in keys_down and "tab" not in keys_down
    assert "option" in keys_up
    assert brain.gate.held == set()
    assert result.turns == 3


def test_background_mode_refuses_split_spotlight_and_releases_cmd(monkeypatch):
    as_brain_host(monkeypatch, "macos")
    scripts = ['hold cmd\npress space\ntype "Terminal"\ndone "ok"\n', 'done "ok"\n']
    brain, _, backend, _ = make(
        scripts,
        background=True,
        platform="macos",
        app_client=True,
        app_response_timeout_s=0.05,
        early_done_threshold=None,
    )
    brain.cfg.dry_run = False
    asyncio.run(brain.run("open Terminal"))
    assert "space" not in [e.key for e in backend.posted if e.kind == "key_down"]
    assert not any(e.kind == "unicode" for e in backend.posted)
    assert "cmd" in [e.key for e in backend.posted if e.kind == "key_up"]
    assert brain.gate.held == set()


def test_refused_shortcut_leaves_held_mouse_button_for_safe_let_go(monkeypatch):
    as_brain_host(monkeypatch, "macos")
    scripts = [
        'move 10 10\nhold mouse\nmove 80 80\nhold cmd\npress space\ndone "ok"\n',
        'done "ok"\n',
    ]
    brain, _, backend, _ = make(
        scripts,
        private_drive=True,
        platform="macos",
        app_client=True,
        app_response_timeout_s=0.05,
        early_done_threshold=None,
    )
    brain.cfg.dry_run = False
    asyncio.run(brain.run("drag inside app"))
    # cmd was released right after the refusal; the mouse button was NOT dropped
    # at (80, 80) — _let_go_before_exit moved it back to (10, 10) before mouse_up.
    assert "space" not in [e.key for e in backend.posted if e.kind == "key_down"]
    assert "cmd" in [e.key for e in backend.posted if e.kind == "key_up"]
    mouse_up_idx = next(i for i, e in enumerate(backend.posted) if e.kind == "mouse_up")
    pointer = [e for e in backend.posted[:mouse_up_idx] if e.kind in ("mouse_move", "mouse_drag")]
    assert len(pointer) >= 3
    assert (pointer[-1].x, pointer[-1].y) == (pointer[0].x, pointer[0].y)
    assert (pointer[-1].x, pointer[-1].y) != (pointer[1].x, pointer[1].y)


def test_client_reported_held_modifiers_refuse_private_drive_screenshot(monkeypatch):
    as_brain_host(monkeypatch, "macos")

    async def run():
        async with client("drive", drive_consent=True, target_app="FixtureApp", capture="app") as (_, s):
            s.platform = "macos"
            s.state["held"] = ["cmd", "shift"]
            brain = s.brain()
            assert brain.cfg.private_drive
            assert brain.gate.held == set()
            assert brain.refuses(parse_line("press 3", width=100, height=100))
            assert not brain.refuses(parse_line("press 6", width=100, height=100))

    asyncio.run(run())


def test_direct_act_refuses_split_private_drive_shortcut_and_releases_cmd(monkeypatch):
    as_brain_host(monkeypatch, "macos")

    async def run():
        async with client("drive", drive_consent=True, target_app="FixtureApp", capture="app") as (_, s):
            s.platform = "macos"
            sent = []

            async def fake_request(key, kind, timeout, **data):
                if kind == "computer.commands":
                    sent.extend(c["line"] for c in data["cmds"])
                return {"ok": True, "at": s.clock.now()}

            s.request = fake_request
            out = await s.brain().raw(["hold cmd", "press space", 'type "Terminal"'])
            assert sent == ["hold cmd", "release cmd"]
            assert any("press space (refused: private mode)" in line for line in out)
            assert any('type "Terminal" (skipped: an earlier line was refused)' in line for line in out)

    asyncio.run(run())


# The chord lists main already had (SESSION_COMBOS_MACOS, SYSTEM_COMBOS_MACOS,
# the macOS screenshot chords with and without control): each one still
# refused in one press, and split across hold lines with its last key pressed
# or typed. The lists are the brain's own, not a copy.
def _main_chords():
    from freefall.brain.loop import GLOBAL_COMBOS, SCREENSHOT_COMBOS

    out = [(os_name, c) for os_name, combos in GLOBAL_COMBOS.items() for c in combos]
    out += [(os_name, c) for os_name, combos in SCREENSHOT_COMBOS.items() for c in combos]
    out += [("macos", {"cmd", "shift", "control", k}) for k in "345"]
    return out


MODS = ("control", "cmd", "option", "shift")


@pytest.mark.parametrize("platform, chord", _main_chords())
def test_every_listed_chord_is_refused_whole_and_split(platform, chord):
    from freefall.brain.loop import EXACT_COMBOS

    mods = [k for k in MODS if k in chord]
    main = [k for k in chord if k not in MODS]
    keys = "+".join(mods + main)
    assert private_drive_shortcut(press(keys), platform), keys
    if not main:
        return
    split = parse_line(f"press {main[0]}", width=100, height=100)
    assert private_drive_shortcut(split, platform, held=mods), (mods, main)
    if (platform, chord) not in [(p, c) for p, cs in EXACT_COMBOS.items() for c in cs]:
        assert private_drive_shortcut(press("fn+" + keys), platform), keys


def test_exact_entries_are_entries_of_the_one_list():
    from freefall.brain.loop import EXACT_COMBOS, GLOBAL_COMBOS

    for os_name, exact in EXACT_COMBOS.items():
        for c in exact:
            assert c in GLOBAL_COMBOS[os_name], (os_name, c)


@pytest.mark.parametrize(
    "held, line",
    [
        (("control", "cmd"), "press q"),
        (("control", "cmd"), 'type "q"'),
        (("cmd", "option"), "press escape"),
        (("cmd", "shift"), "hold q"),
    ],
)
def test_split_lock_and_force_quit_chords_are_refused(held, line):
    cmd = parse_line(line, width=100, height=100)
    assert global_shortcut(cmd, "macos", held=held), (held, line)


@pytest.mark.parametrize("mode", ["private_drive", "background"])
def test_split_lock_chord_never_reaches_the_client_and_the_next_turn_runs(monkeypatch, mode):
    as_brain_host(monkeypatch, "macos")
    brain, provider, backend, _ = make(
        ['hold control\nhold cmd\npress q\ndone "locked"\n', 'press space\ndone "ok"\n'],
        platform="macos",
        app_client=True,
        app_response_timeout_s=0.05,
        early_done_threshold=None,
        **{mode: True},
    )
    brain.cfg.dry_run = False
    result = asyncio.run(brain.run("lock the screen"))
    downs = [e.key for e in backend.posted if e.kind == "key_down"]
    ups = [e.key for e in backend.posted if e.kind == "key_up"]
    assert "q" not in downs
    assert {"control", "cmd"} <= set(ups)
    # The released modifiers are not counted as held: space alone runs.
    assert downs[-1] == "space"
    assert brain.gate.held == set()
    assert result.turns == 2
    assert "press q refused" in provider.calls[1]["messages"][1].content


def test_refused_hold_win_does_not_leave_win_counted_as_held(monkeypatch):
    as_brain_host(monkeypatch, "windows")
    brain, provider, backend, _ = make(
        ['hold win\npress r\ndone "run box"\n', 'press a\ndone "ok"\n'],
        platform="windows",
        app_client=True,
        app_response_timeout_s=0.05,
        early_done_threshold=None,
        background=True,
    )
    brain.cfg.dry_run = False
    result = asyncio.run(brain.run("open the run box"))
    downs = [e.key for e in backend.posted if e.kind == "key_down"]
    assert "cmd" not in downs and "r" not in downs
    assert downs == ["a"]
    assert brain.gate.held == set()
    assert result.turns == 2
