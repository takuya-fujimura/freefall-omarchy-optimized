"""Public #3394: in Background mode the app behind the window in front can
change without a pixel changing. A click whose effect shows only in the
client's element table, read for a frame captured after the click, is not
refused as "did not take effect": step_done judges the done, and its question
carries that table. A table change alone is never a success: without
verification, without a post-action frame, with a table read before that
frame or an unchanged table, the no-change refusal stands.

Fake planner and decider, dry-run backend: no model, screen or input.
"""

import asyncio

from freefall.decide.fake import FakeDecider
from freefall.elements import ElementStore
from freefall.types import Frame
from test_brain import DISPLAY, _live
from test_elements import RESULT, table

SIZE = (1280, 831)
REFUSED = "did not take effect"
# The label the click lands on (746, 519), and a clock elsewhere in the window.
LABEL = dict(RESULT, x=700, y=500, w=100, h=40)
CLOCK = dict(n=5, role="AXStaticText", value="10:41", id="clock", x=4, y=34, w=80, h=14)


def run(*, p=0.9, captured=1.6, push_frame=True, new_table="changed", verify_done=True):
    """A click, then done in the same turn. After the click the client sends a
    frame with the same pixels (captured on the client clock; the click was
    posted at 1.5) and an element table: `changed` (the result label now says
    "3 results"), `unchanged` (an `unchanged` update for the same table),
    `stale` (new contents, but read for a frame before the post-action one)
    or None (no table update), or `elsewhere` (only the clock elsewhere in
    the window changed: not tied to the click, as reviewed).
    The label the click lands on is what changes in the other cases."""
    decider = FakeDecider({"risk": 0, "step_done": p})
    brain, planner, _, _ = _live(
        ['click 746 519\ndone "opened"\n', 'done "already open"\n'],
        decider=decider,
        early_done_threshold=None,
        background=True,
        verify_done=verify_done,
    )
    brain.elements = ElementStore()
    brain.elements.put(table(LABEL, CLOCK, seq=1, size=SIZE))
    original = brain.executor.execute

    async def execute(cmd, frame):
        res = await original(cmd, frame)
        if cmd.verb == "click":
            t = brain.clock.now()
            seq = brain.ring.seq
            if push_frame:
                meta = {"captured": captured}
                brain.ring.push(Frame(frame.jpeg, *SIZE, t, display=DISPLAY, changed=False, meta=meta))
            after = brain.ring.seq
            if new_table == "changed":
                brain.elements.put(table(dict(LABEL, value="3 results"), CLOCK, table="t2", seq=after, size=SIZE))
            elif new_table == "elsewhere":
                brain.elements.put(table(LABEL, dict(CLOCK, value="10:42"), table="t2", seq=after, size=SIZE))
            elif new_table == "stale":
                brain.elements.put(table(dict(LABEL, value="3 results"), CLOCK, table="t2", seq=seq, size=SIZE))
            elif new_table == "unchanged":
                brain.elements.receive(dict(table="t1", frame_seq=after, frame=list(SIZE), unchanged=True))
            res.posted_client_t, res.posted_t = 1.5, t + 0.05
        return res

    brain.executor.execute = execute
    result = asyncio.run(brain.run("open search results"))
    second = planner.calls[1]["messages"][1].content if len(planner.calls) > 1 else ""
    judged = [c["text"] for c in decider.calls if "step_done" in c["questions"]]
    return result, planner, second, judged


def test_a_click_shown_only_in_a_new_table_is_judged_not_refused():
    result, planner, second, judged = run()
    assert result.status == "done" and result.verified_p == 0.9
    assert len(planner.calls) == 1 and REFUSED not in second
    # The verifier was asked with the new table it judged by.
    assert judged and "3 results" in judged[-1]


def test_a_new_table_alone_is_no_success_when_the_verifier_says_not_done():
    result, planner, second, judged = run(p=0.1)
    assert result.status != "done"
    assert judged and "3 results" in judged[0]
    assert "Verifier thinks the task is not done yet" in second


def test_an_unchanged_table_keeps_the_refusal():
    result, planner, second, judged = run(new_table="unchanged")
    assert len(planner.calls) == 2 and REFUSED in second
    assert not judged  # the refused done was never put to the verifier


def test_no_table_update_keeps_the_refusal():
    result, planner, second, judged = run(new_table=None)
    assert len(planner.calls) == 2 and REFUSED in second and not judged


def test_a_table_read_before_the_post_action_frame_keeps_the_refusal():
    result, planner, second, judged = run(new_table="stale")
    assert len(planner.calls) == 2 and REFUSED in second and not judged


def test_a_frame_captured_before_the_click_backs_nothing():
    result, planner, second, judged = run(captured=1.4)
    assert len(planner.calls) == 2 and REFUSED in second and not judged


def test_no_post_action_frame_backs_nothing():
    """A done with no frame after the click: the table cannot be tied to the
    click's effect, so the done is refused as before."""
    result, planner, second, judged = run(push_frame=False)
    assert len(planner.calls) == 2 and REFUSED in second and not judged


def test_without_verification_a_new_table_never_passes_a_done():
    result, planner, second, judged = run(verify_done=False)
    assert len(planner.calls) == 2 and REFUSED in second and not judged


def test_a_table_change_elsewhere_than_the_click_keeps_the_refusal():
    """As reviewed: a clock, a list refreshing or a notification in
    the same table is not the click's effect. The done is refused as on main
    and never put to the verifier."""
    result, planner, second, judged = run(new_table="elsewhere")
    assert len(planner.calls) == 2 and REFUSED in second and not judged
