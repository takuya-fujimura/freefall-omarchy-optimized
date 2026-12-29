"""A click on a surface the element table has no rows for (Control Center)
holds the next look until UNLISTED_CLICK_HOLD_S after the click: the first
changed frame there is often only the pointer arriving, and a turn planned on
it clicked the same point again, outside the panel that had opened."""

import asyncio
from types import SimpleNamespace

import pytest

from freefall.brain import loop
from freefall.elements import ElementTable


def brain(verb="click", rows=None, table=True, truncated=False, now=10.1, sent=10.0):
    frame = SimpleNamespace(width=1280, height=800, seq=23)
    t = ElementTable("t1", 22, 1280, 800, dict(rows or {}), truncated=truncated) if table else None
    logged = []
    b = SimpleNamespace(
        _last_mutating_cmd=SimpleNamespace(verb=verb),
        _last_dispatch_t=sent,
        ring=SimpleNamespace(newest=lambda: frame),
        elements=SimpleNamespace(for_frame=lambda w, h: t),
        clock=SimpleNamespace(now=lambda: now),
        _log=lambda type_, **f: logged.append((type_, f)),
    )
    return b, logged


def hold(monkeypatch, b):
    slept = []

    async def fake_sleep(s):
        slept.append(round(s, 3))

    monkeypatch.setattr(loop.asyncio, "sleep", fake_sleep)
    asyncio.run(loop.Brain._hold_unlisted_click(b))
    return slept


def test_a_click_with_an_empty_table_waits_out_the_hold(monkeypatch):
    b, logged = brain(now=10.1, sent=10.0)
    assert hold(monkeypatch, b) == [round(loop.UNLISTED_CLICK_HOLD_S - 0.1, 3)]
    assert logged == [("unlisted_click_hold", {"ms": round((loop.UNLISTED_CLICK_HOLD_S - 0.1) * 1000)})]


def test_a_double_click_with_an_empty_table_waits_too(monkeypatch):
    b, _ = brain(verb="double")
    assert len(hold(monkeypatch, b)) == 1


def test_no_wait_once_the_hold_has_passed(monkeypatch):
    b, logged = brain(now=10.0 + loop.UNLISTED_CLICK_HOLD_S + 0.2, sent=10.0)
    assert hold(monkeypatch, b) == []
    assert logged == []


@pytest.mark.parametrize(
    "kw",
    [
        {"rows": {1: {"role": "AXButton", "title": "Focus"}}},  # a table with rows
        {"table": False},  # no table at all
        {"truncated": True},  # a capped table proves nothing
        {"verb": "el_press"},  # an element press is read back by its table
        {"verb": "press"},  # keys
    ],
)
def test_no_wait_when_the_table_reads_the_screen_or_the_line_is_no_click(monkeypatch, kw):
    b, _ = brain(**kw)
    assert hold(monkeypatch, b) == []


def test_no_wait_without_an_element_source(monkeypatch):
    b, _ = brain()
    b.elements = None
    assert hold(monkeypatch, b) == []
