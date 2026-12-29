"""WireGate.reported_held fails closed on every unreadable held report.

A falsy value that is not a list (False, 0, "", {}, None) is as unreadable as
any other non-list: it counts as every modifier held, never as nothing held.
A missing field and an empty list still mean nothing is held."""

import pytest
from brain_host import as_brain_host

from freefall.config import Config
from freefall.decide.fake import FakeDecider
from freefall.safety.gate import MODIFIER_KEYS
from freefall.server.dispatch import WireGate
from freefall.server.session import Session


def reported(monkeypatch, state):
    as_brain_host(monkeypatch, "macos")
    s = Session(Config(decider="fake"))
    try:
        s.platform = "macos"
        s.state.pop("held", None)
        s.state.update(state)
        return WireGate(s, FakeDecider({"risk": 0})).reported_held()
    finally:
        s.tasks.close()


@pytest.mark.parametrize("value", [False, 0, "", {}, None, 0.0, (), set()])
def test_a_falsy_report_that_is_not_a_list_counts_as_every_modifier_held(monkeypatch, value):
    assert reported(monkeypatch, {"held": value}) == set(MODIFIER_KEYS)


@pytest.mark.parametrize("value", ["cmd", 1, {"cmd": True}, [1], ["cmd", None]])
def test_other_unreadable_reports_still_count_as_every_modifier_held(monkeypatch, value):
    assert reported(monkeypatch, {"held": value}) == set(MODIFIER_KEYS)


def test_no_report_and_an_empty_list_mean_nothing_held(monkeypatch):
    assert reported(monkeypatch, {}) == set()
    assert reported(monkeypatch, {"held": []}) == set()


def test_a_readable_report_is_named_as_the_gate_names_it(monkeypatch):
    assert reported(monkeypatch, {"held": ["ctrl", "mouse_left"]}) == {"control", "mouse"}
