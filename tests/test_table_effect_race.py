"""Public #3394 and #3409 (hariom-hp), inside table_change_backs' rule: a line whose effect
shows only in the element table, read for a frame after the line, lets
step_done judge the done; the table update may arrive before the client's
acknowledgement. Only a change to the acted element's own row (or inside it)
or a newly opened menu, popover, sheet or dialog counts (table_change_backs).
A clock that ticks, a capped table, a frame whose split metadata has not come,
a toast that appears, or a badge elsewhere never lifts the no-change refusal.

Fake planner and decider, dry-run backend: no model, screen or input.
"""

import asyncio

import pytest

from freefall.brain.loop import table_change_backs
from freefall.commands import Command
from freefall.decide.fake import FakeDecider
from freefall.elements import ElementStore
from freefall.types import Frame
from test_brain import DISPLAY, _live
from test_elements import payload

SIZE = (1280, 831)
REFUSED = "did not take effect"
# The result label a press or click at (746, 519) acts on, a Send button, and a badge elsewhere.
LABEL = dict(n=4, role="AXStaticText", value="No search yet", id="result-label", x=700, y=500, w=100, h=40)
SEND = dict(n=5, role="AXButton", title="Send", id="send-button", x=700, y=600, w=80, h=30)
BADGE = dict(n=6, role="AXStaticText", value="5 unread", id="unread", x=20, y=20, w=70, h=14)
TOAST = dict(n=7, role="AXStaticText", value="Invoice sent", id="toast", x=900, y=40, w=200, h=30)
CLICK_LABEL = ['click 746 519\ndone "opened"\n', 'done "already open"\n']


def run(
    script=CLICK_LABEL,
    *,
    task="open search results",
    before=(LABEL, SEND, BADGE),
    after=(dict(LABEL, value="3 results"), SEND, BADGE),
    p=0.9,
    decider=None,
    verify_done=True,
    captured=1.6,
    meta=None,
    saw_meta=False,
    before_truncated=False,
    after_truncated=False,
):
    """A line, then done in the same turn. After the line the client sends a
    frame with the same pixels and an element table `after`, before it
    acknowledges the line (the line was posted at client time 1.5)."""
    decider = decider or FakeDecider({"risk": 0, "step_done": p})
    brain, planner, _, _ = _live(
        script, decider=decider, early_done_threshold=None, background=True, verify_done=verify_done
    )
    brain.elements = ElementStore()
    brain.elements.receive(dict(payload(*before, seq=1, size=SIZE), truncated=before_truncated))
    original = brain.executor.execute

    async def execute(cmd, frame):
        res = await original(cmd, frame)
        if cmd.verb == "click":
            t = brain.clock.now()
            if saw_meta:
                # A client that sends split metadata: an earlier frame had it.
                old = {"captured": 1.4, "meta_received": True}
                brain.ring.push(Frame(frame.jpeg, *SIZE, t, display=DISPLAY, changed=False, meta=old))
            if meta is None:
                fmeta, posted_t = {"captured": captured}, t + 0.05
            else:
                # No `captured` yet: judged by arrival, after the acknowledgement.
                fmeta, posted_t = dict(meta), t - 0.05
            brain.ring.push(Frame(frame.jpeg, *SIZE, t, display=DISPLAY, changed=False, meta=fmeta))
            seq = brain.ring.seq
            brain.elements.receive(dict(payload(*after, table="t2", seq=seq, size=SIZE), truncated=after_truncated))
            res.posted_client_t, res.posted_t = 1.5, posted_t
        return res

    brain.executor.execute = execute
    result = asyncio.run(brain.run(task))
    second = planner.calls[1]["messages"][1].content if len(planner.calls) > 1 else ""
    judged = [c["text"] for c in decider.calls if "step_done" in c["questions"]]
    return result, planner, second, judged


def refused(result, planner, second, judged):
    return len(planner.calls) == 2 and REFUSED in second and not judged


def _rows(*els):
    return {e["n"]: dict(e) for e in els}


def test_a_press_on_a_named_element_counts_only_its_own_row():
    press = Command("el_press", {"element": dict(LABEL)}, "press #4")
    before = _rows(LABEL, SEND, BADGE)
    assert table_change_backs(press, before, _rows(dict(LABEL, value="3 results"), SEND, BADGE))
    assert not table_change_backs(press, before, _rows(LABEL, SEND, dict(BADGE, value="6 unread")))
    assert not table_change_backs(press, before, _rows(LABEL, SEND, BADGE, TOAST))
    # A ticking clock on the pressed element itself is no effect either.
    clock = dict(LABEL, value="Fri 12:04 PM")
    assert not table_change_backs(press, _rows(clock), _rows(dict(clock, value="Fri 12:05 PM")))


def test_typed_text_is_looked_for_in_the_values_as_read():
    # The clock blanking never hides text that was already there: "12"
    # typed into a field holding "12:30" is no effect, as on main.
    field = dict(n=8, role="AXTextField", id="time", x=100, y=100, w=120, h=24)
    typed = Command("type", {"text": "12"}, 'type "12"')
    assert not table_change_backs(typed, _rows(dict(field, value="12:30")), _rows(dict(field, value="12")))
    assert table_change_backs(typed, _rows(dict(field, value="")), _rows(dict(field, value="12")))


def test_a_click_on_a_named_element_whose_own_row_changes_before_the_ack_lets_the_verifier_decide():
    result, planner, second, judged = run()
    assert result.status == "done" and result.summary == "opened" and len(planner.calls) == 1, result
    assert judged and "3 results" in judged[-1]


def test_a_legacy_jpeg_only_stream_still_counts():
    # No split metadata ever on this stream: the frame counts once it is after the line.
    result, planner, second, judged = run(meta={})
    assert result.status == "done" and result.summary == "opened", result


def test_a_frame_whose_split_metadata_has_not_arrived_backs_nothing():
    assert refused(*run(meta={}, saw_meta=True))


@pytest.mark.parametrize("which", ["before", "after"])
def test_a_capped_table_backs_nothing(which):
    assert refused(*run(before_truncated=which == "before", after_truncated=which == "after"))


@pytest.mark.parametrize("field", ["value", "title", "label"])
@pytest.mark.parametrize("ticks", [("10:41", "10:42"), ("Fri 12:04 PM", "Fri 12:05 PM"), ("11:59:59", "12:00:00")])
def test_a_clock_that_ticks_on_the_clicked_element_backs_nothing(field, ticks):
    clock = dict(n=4, role="AXStaticText", id="clock", x=700, y=500, w=100, h=40)
    before, after = (dict(clock, **{field: ticks[0]}),), (dict(clock, **{field: ticks[1]}),)
    assert refused(*run(task="check the clock", before=before, after=after))


def test_a_toast_that_appears_is_not_the_clicks_effect():
    # "send the invoice": the click on Send changed nothing; a toast row naming the invoice appears.
    assert refused(
        *run(
            ['click 740 615\ndone "sent"\n', 'done "already open"\n'],
            task="send the invoice to Sam",
            after=(LABEL, SEND, BADGE, TOAST),
        )
    )


def test_a_badge_elsewhere_that_changes_is_not_the_clicks_effect():
    assert refused(*run(after=(LABEL, SEND, dict(BADGE, value="6 unread"))))


def test_the_verifier_still_decides():
    result, planner, second, judged = run(p=0.2)
    assert result.status != "done" and judged
    assert "Verifier thinks the task is not done yet" in second and REFUSED not in second


def test_a_missing_verdict_is_unverified():
    class MissingVerdict(FakeDecider):
        async def decide(self, questions, *, text="", images=(), state=None):
            if any(q.name == "step_done" for q in questions):
                return []
            return await super().decide(questions, text=text, images=images, state=state)

    result, planner, second, judged = run(decider=MissingVerdict({"risk": 0}))
    assert result.status == "unverified" and len(planner.calls) == 1
