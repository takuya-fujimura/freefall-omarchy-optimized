"""Public #1582, #1595: on macOS 27.0 to 27.2 there is no Privacy & Security >
Accessibility row; the switch is under Device Control and Data Access, so the
doctor names that page there and nowhere else."""

from __future__ import annotations

import pytest

from freefall import app_status
from freefall.cli import doctor_fixes
from freefall.config import Config

PERMS = [
    ("Screen Recording", "ok", ""),
    ("Accessibility", "MISSING", ""),
    ("Input Monitoring", "ok", ""),
    ("Post events", "MISSING", ""),
]


def _control_fixes(mac: tuple[int, int]) -> list[str]:
    fixes = doctor_fixes(PERMS, {"openrouter"}, set(), Config(), host_app="Terminal", mac=mac)
    return [f for f in fixes if f.startswith(("Accessibility is off", "Post events is off"))]


@pytest.mark.parametrize("mac", [(27, 0), (27, 2)])
def test_doctor_names_device_control_on_27_before_point_3(mac):
    fixes = _control_fixes(mac)
    assert len(fixes) == 2
    for fix in fixes:
        assert "Open System Settings > Privacy & Security > Device Control and Data Access, turn on Terminal" in fix
        assert "> Accessibility," not in fix
        assert "Privacy_Accessibility" in fix  # the link itself is the same


@pytest.mark.parametrize("mac", [(14, 0), (26, 6), (27, 3), (28, 0)])
def test_doctor_text_is_unchanged_elsewhere(mac):
    fixes = _control_fixes(mac)
    assert len(fixes) == 2
    for fix in fixes:
        assert "Open System Settings > Privacy & Security > Accessibility, turn on Terminal" in fix
        assert "Device Control" not in fix


APP_STATUS = {
    "version": 1,
    "checked_at": "2027-01-15T07:57:00Z",
    "app_path": "/Applications/Freefall.app",
    "screen_recording": True,
    "accessibility": False,
    "microphone": "allowed",
    "model_key": "saved",
    "provider": "OpenAI",
    "problems": ["accessibility"],
}


@pytest.mark.parametrize("mac", [(27, 0), (27, 2)])
def test_app_status_names_device_control_on_27_before_point_3(mac):
    _, fixes = app_status.report(APP_STATUS, None, now=1_800_000_000.0, mac=mac)
    assert fixes == [
        "Freefall.app cannot read or use other apps, so no screen is sent and nothing is clicked or typed: "
        "Accessibility is off for Freefall. Open System Settings > Privacy & Security > Device Control and Data "
        "Access, turn on Freefall (not this terminal), then quit and reopen Freefall. Already on? Remove Freefall "
        "with - and add this copy with +."
    ]


@pytest.mark.parametrize("mac", [(14, 0), (26, 6), (27, 3), (28, 0)])
def test_app_status_text_is_unchanged_elsewhere(mac):
    _, fixes = app_status.report(APP_STATUS, None, now=1_800_000_000.0, mac=mac)
    assert len(fixes) == 1
    assert (
        "Open System Settings > Privacy & Security > Accessibility (on macOS 27.3 and later: System & App "
        "Protection Override), turn on Freefall" in fixes[0]
    )
    assert "Device Control" not in fixes[0]


def test_mac_version_reads_this_mac(monkeypatch):
    import platform

    monkeypatch.setattr("sys.platform", "darwin")
    monkeypatch.setattr(platform, "mac_ver", lambda: ("27.2.1", ("", "", ""), "arm64"))
    assert app_status.mac_version() == (27, 2)
    monkeypatch.setattr(platform, "mac_ver", lambda: ("", ("", "", ""), ""))
    assert app_status.mac_version() is None
    monkeypatch.setattr("sys.platform", "linux")
    assert app_status.mac_version() is None
