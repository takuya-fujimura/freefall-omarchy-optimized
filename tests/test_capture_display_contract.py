"""The display layer's contract.

`pick_display` decides which screen a run captures and acts on, and every
caller treats a refused capture as a `CaptureError`. Both halves of that were
wrong on the failure paths: an index past the end silently captured a different
screen, and the failures came out as import and driver errors. These tests drive
the macOS path through a fake Quartz and the Windows path through a fake user32,
so the Windows code runs on the maintainer's Linux CI for the first time.
"""

from __future__ import annotations

import ctypes
import sys
from types import SimpleNamespace

import pytest

from freefall.capture import displays
from freefall.capture.errors import CaptureError
from freefall.types import DisplayGeometry


# ------------------------------------------------------------------- Quartz
def install_quartz(
    monkeypatch,
    *,
    displays_: list[dict] | None = None,
    list_error: int = 0,
    cursor: tuple[float, float] = (10.0, 10.0),
    mode: tuple[int, int] | None = (1280, 2560),
    main: int | None = None,
):
    """Install a fake Quartz. `displays_` entries are (id, x, y, w, h, is_main)."""
    entries = (
        displays_
        if displays_ is not None
        else [
            {"id": 1, "x": 0, "y": 0, "w": 1280, "h": 800},
            {"id": 2, "x": -1920, "y": 0, "w": 1920, "h": 1080},
        ]
    )

    def bounds(did):
        e = next(x for x in entries if x["id"] == did)
        return SimpleNamespace(
            origin=SimpleNamespace(x=e["x"], y=e["y"]),
            size=SimpleNamespace(width=e["w"], height=e["h"]),
        )

    def mode_for(_did):
        return None if mode is None else SimpleNamespace()

    quartz = SimpleNamespace(
        CGGetActiveDisplayList=lambda count, _a, _b: (
            list_error,
            [e["id"] for e in entries] if not list_error else [],
            len(entries) if not list_error else 0,
        ),
        CGMainDisplayID=lambda: main if main is not None else (entries[0]["id"] if entries else 1),
        CGDisplayBounds=bounds,
        CGDisplayCopyDisplayMode=mode_for,
        CGDisplayModeGetWidth=lambda _m: mode[0] if mode else 0,
        CGDisplayModeGetPixelWidth=lambda _m: mode[1] if mode else 0,
        CGEventCreate=lambda _none: object(),
        CGEventGetLocation=lambda _ev: SimpleNamespace(x=cursor[0], y=cursor[1]),
    )
    monkeypatch.setitem(sys.modules, "Quartz", quartz)
    monkeypatch.setattr(sys, "platform", "darwin")
    return quartz


def test_an_index_past_the_last_display_is_refused(monkeypatch):
    """--display 3 on a two-display Mac used to capture display 2 without a word."""
    install_quartz(monkeypatch)
    with pytest.raises(CaptureError) as caught:
        displays.pick_display(3)
    message = str(caught.value)
    assert "does not exist" in message and "2" in message


def test_the_refusal_says_which_displays_exist(monkeypatch):
    install_quartz(monkeypatch)
    with pytest.raises(CaptureError) as caught:
        displays.pick_display(9)
    message = str(caught.value)
    assert "1 = 1280x800 (main)" in message and "2 = 1920x1080" in message


def test_a_negative_index_is_refused(monkeypatch):
    """-1 used to mean "the display under the cursor", silently, like 0."""
    install_quartz(monkeypatch)
    with pytest.raises(CaptureError) as caught:
        displays.pick_display(-1)
    assert "not a display number" in str(caught.value)


def test_no_displays_is_a_capture_error(monkeypatch):
    install_quartz(monkeypatch, displays_=[])
    with pytest.raises(CaptureError) as caught:
        displays.pick_display(0)
    assert "no active display" in str(caught.value)


def test_a_failed_display_list_names_the_error(monkeypatch):
    """An empty list means "asleep or locked"; a failed call is something else."""
    install_quartz(monkeypatch, list_error=1000)
    with pytest.raises(CaptureError) as caught:
        displays.pick_display(0)
    assert "1000" in str(caught.value)


def test_missing_quartz_says_what_is_missing(monkeypatch):
    monkeypatch.setitem(sys.modules, "Quartz", None)
    monkeypatch.setattr(sys, "platform", "darwin")
    with pytest.raises(CaptureError) as caught:
        displays.list_displays()
    assert "Quartz" in str(caught.value)


def test_another_platform_says_there_is_no_enumeration(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    with pytest.raises(CaptureError) as caught:
        displays.list_displays()
    assert "linux" in str(caught.value)


def test_the_list_is_main_first_then_left_to_right(monkeypatch):
    install_quartz(
        monkeypatch,
        displays_=[
            {"id": 7, "x": 1280, "y": 0, "w": 1280, "h": 800},
            {"id": 3, "x": 0, "y": 0, "w": 1280, "h": 800},
            {"id": 9, "x": -1280, "y": 0, "w": 1280, "h": 800},
        ],
        main=3,
    )
    found = displays.list_displays()
    assert [d.display_id for d in found] == [3, 9, 7]
    assert found[0].is_main and not found[1].is_main


def test_the_cursor_picks_the_display_it_is_on(monkeypatch):
    install_quartz(monkeypatch, cursor=(-100.0, 40.0))
    assert displays.pick_display(0).display_id == 2


def test_a_retina_scale_is_the_pixel_ratio(monkeypatch):
    install_quartz(monkeypatch, mode=(1280, 2560))
    assert displays.list_displays()[0].scale == 2.0


# ------------------------------------------------------------------- Win32
@pytest.fixture
def fake_user32(monkeypatch):
    """A fake user32 installed before displays_win is imported."""
    state = {"monitors": [], "cursor": (5, 6), "info_ok": True, "cursor_ok": True, "enum_ok": True}

    def enum_display_monitors(_hdc, _rect, callback, _param):
        if not state["enum_ok"]:
            return 0
        for monitor in state["monitors"]:
            callback(monitor["handle"], None, None, 0)
        return 1

    def get_monitor_info(handle, info_ptr):
        monitor = next(m for m in state["monitors"] if m["handle"] == handle)
        if not state["info_ok"]:
            return 0
        info = ctypes.cast(info_ptr, ctypes.POINTER(displays_win._MONITORINFOEXW)).contents
        info.rcMonitor.left, info.rcMonitor.top = monitor["left"], monitor["top"]
        info.rcMonitor.right, info.rcMonitor.bottom = monitor["right"], monitor["bottom"]
        info.dwFlags = 1 if monitor["main"] else 0
        info.szDevice = monitor["device"]
        return 1

    def get_cursor_pos(point_ptr):
        if not state["cursor_ok"]:
            return 0
        point = ctypes.cast(point_ptr, ctypes.POINTER(ctypes.c_long * 2)).contents
        point[0], point[1] = state["cursor"]
        return 1

    fake = SimpleNamespace(
        # Per-monitor DPI awareness v2 succeeds, so ensure_dpi_aware returns early.
        SetProcessDpiAwarenessContext=lambda _context: 1,
        EnumDisplayMonitors=enum_display_monitors,
        GetMonitorInfoW=get_monitor_info,
        GetCursorPos=get_cursor_pos,
    )
    monkeypatch.setattr(ctypes, "WinDLL", lambda *a, **k: fake, raising=False)
    # WinDLL and WINFUNCTYPE are Windows-only names; the structures and
    # wintypes are defined on every platform.
    monkeypatch.setattr(ctypes, "WINFUNCTYPE", ctypes.CFUNCTYPE, raising=False)
    monkeypatch.setattr(ctypes, "get_last_error", lambda: 87, raising=False)
    monkeypatch.delitem(sys.modules, "freefall.capture.displays_win", raising=False)
    monkeypatch.setattr(sys, "platform", "win32")
    global displays_win
    import freefall.capture.displays_win as displays_win

    # A ctypes callback instance does not call the Python function when it is
    # called from Python, so the enumeration calls the plain function here.
    monkeypatch.setattr(displays_win, "_MONITORENUMPROC", lambda fn: fn)

    yield state, displays_win
    sys.modules.pop("freefall.capture.displays_win", None)


def two_monitors():
    return [
        {"handle": 1, "device": "\\\\.\\DISPLAY2", "left": -1920, "top": 0, "right": 0, "bottom": 1080, "main": False},
        {"handle": 2, "device": "\\\\.\\DISPLAY1", "left": 0, "top": 0, "right": 2560, "bottom": 1440, "main": True},
    ]


def test_windows_lists_monitors_with_negative_origins(fake_user32):
    state, displays_win = fake_user32
    state["monitors"] = two_monitors()
    found = displays_win.list_displays()
    assert [d.display_id for d in found] == [1, 2]
    assert found[0].is_main and found[0].scale == 1.0
    assert (found[1].x, found[1].width_pt) == (-1920.0, 1920.0)


def test_windows_refuses_when_a_monitor_cannot_be_read(fake_user32):
    """A dropped monitor renumbers the rest, so --display 2 would capture
    another screen than the one the user asked for."""
    state, displays_win = fake_user32
    state["monitors"] = two_monitors()
    state["info_ok"] = False
    with pytest.raises(CaptureError) as caught:
        displays_win.list_displays()
    assert "monitors" in str(caught.value)


def test_windows_enumeration_failure_is_a_capture_error(fake_user32):
    state, displays_win = fake_user32
    state["monitors"] = two_monitors()
    state["enum_ok"] = False
    with pytest.raises(CaptureError) as caught:
        displays_win.list_displays()
    assert "EnumDisplayMonitors" in str(caught.value)


def test_windows_cursor_failure_is_a_capture_error(fake_user32):
    state, displays_win = fake_user32
    state["cursor_ok"] = False
    with pytest.raises(CaptureError) as caught:
        displays_win.cursor_position()
    assert "GetCursorPos" in str(caught.value)


def test_windows_cursor_is_physical_pixels(fake_user32):
    state, displays_win = fake_user32
    state["cursor"] = (-1500, 200)
    assert displays_win.cursor_position() == (-1500.0, 200.0)


def test_display_at_picks_the_monitor_a_point_falls_in():
    left = DisplayGeometry(2, -1920, 0, 1920, 1080, scale=1.0, is_main=False)
    main = DisplayGeometry(1, 0, 0, 2560, 1440, scale=1.0, is_main=True)
    assert displays.display_at(-1.0, 10.0, [main, left]) is left
    assert displays.display_at(2559.0, 1439.0, [main, left]) is main
    assert displays.display_at(2560.0, 0.0, [main, left]) is None
