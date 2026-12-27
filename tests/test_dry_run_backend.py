"""The dry run stands in for the live backend: it refuses what live refuses,
and it does not grow with every event of a long run.

`--dry-run` is the default for `freefall run` and for every app session that
does not act, so this backend sees the whole session. It recorded any kind it
was handed, so a plan that the live backend would refuse with "unknown event
kind" passed in dry run, and it kept every event it ever saw for the length of
the run.
"""

from __future__ import annotations

import pytest

from freefall.act.events import OSEvent
from freefall.act.quartz import DryRunBackend

KEEP = 1000  # what a long run keeps: the bound the backend documents

KINDS = ("mouse_move", "mouse_down", "mouse_up", "mouse_drag", "key_down", "key_up", "scroll", "unicode", "sleep")


@pytest.mark.parametrize("kind", KINDS)
def test_every_kind_the_planner_emits_is_accepted(kind):
    backend = DryRunBackend()
    backend.post(OSEvent(kind))
    assert [e.kind for e in backend.posted] == [kind]


@pytest.mark.parametrize("kind", ["typo", "keydown", "", "SCROLL"])
def test_a_kind_the_live_backend_would_refuse_is_refused_here_too(kind):
    backend = DryRunBackend()
    with pytest.raises(ValueError, match="unknown event kind"):
        backend.post(OSEvent(kind))
    assert backend.posted == []


def test_a_long_run_keeps_only_the_recent_events():
    backend = DryRunBackend()
    for i in range(KEEP + 500):
        backend.post(OSEvent("mouse_move", x=float(i), y=0.0))
    assert len(backend.posted) == KEEP
    # The newest are the ones kept: the last event posted is still the last one recorded.
    assert backend.posted[-1].x == float(KEEP + 499)
    assert backend.posted[0].x == float(KEEP + 500 - KEEP)


def test_a_short_run_keeps_everything():
    backend = DryRunBackend()
    for _ in range(3):
        backend.post(OSEvent("key_down", key="shift"))
    assert len(backend.posted) == 3
