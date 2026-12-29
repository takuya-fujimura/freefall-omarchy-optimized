"""A written done is judged on a frame taken after the last input of any
kind (Brain._verify_done), a key press included.

r22 real-302 p1: press k went out at 19.48 s; the next turn's done was judged
on the frame of 19.32 s, which still showed Pause (k), and passed, while k had
paused the video. 52681446 waited for a frame after the input only when text
went in last.

Fake provider; no screen, model or input.
"""

import asyncio

from freefall.brain import done_proof, loop, table_proof
from freefall.brain.table_proof import Ran
from freefall.capture.ring import Frame
from freefall.decide.fake import FakeDecider

from test_brain import DISPLAY, make


class _Seen(FakeDecider):
    """The fake decider, keeping the frames each question was asked on."""

    def __init__(self, answers):
        super().__init__(answers)
        self.images = []

    async def decide(self, questions, text="", images=None, **kw):
        self.images.append(list(images or []))
        return await super().decide(questions, text=text, images=images, **kw)


def _brain():
    decider = _Seen({"risk": 0, "step_done": 0.9})
    brain, _, _, _ = make([], decider=decider, verify_done=True, dry_run=False)
    brain.task = "find a video on how to tie a tie on YouTube and play it"
    before = brain.ring.newest()
    rec = table_proof.record_for(brain)
    rec.lines.append(Ran(turn=3, verb="press", ok=True, asked=False, keys=("k",)))
    # press k went out after the newest frame: that frame does not show it.
    brain._seq_at_mutation = before.seq
    brain._last_posted_client_t = None
    # The client streams frames: two came during the run, this one the second.
    brain._run_seq0 = before.seq - 2
    logs = []
    real_log = brain._log

    def log(kind, **kw):
        logs.append((kind, kw))
        return real_log(kind, **kw)

    brain._log = log
    return brain, before, decider, logs


def test_a_done_after_a_key_press_waits_for_a_frame_that_shows_it():
    brain, before, decider, logs = _brain()

    async def go():
        async def later():
            await asyncio.sleep(0.2)
            return brain.ring.push(Frame(b"paused", before.width, before.height, brain.clock.now(), display=DISPLAY))

        task = asyncio.create_task(later())
        p = await brain._verify_done("Found and playing the video")
        return p, await task

    p, fresh = asyncio.run(go())
    assert p == 0.9
    assert ("done_check_frame", {"after_input": True, "seq": fresh.seq}) in logs
    # step_done was asked on the frame taken after the key press, never the one before.
    asked_on = [f for imgs in decider.images for f in imgs]
    assert asked_on and all(f.seq == fresh.seq for f in asked_on)


def test_no_frame_after_the_key_press_sends_the_done_back_once():
    brain, before, decider, logs = _brain()
    done_proof.WRITTEN_DONE_FRAME_S, saved = 0.05, done_proof.WRITTEN_DONE_FRAME_S
    try:
        assert asyncio.run(brain._verify_done("Found and playing the video")) == 0.0
        assert ("done_check", {"ok": False, "reason": loop.DONE_FRAME_STALE}) in logs
        assert brain.feedback[-1] == loop.DONE_FRAME_STALE_FEEDBACK
        assert "escape" not in loop.DONE_FRAME_STALE_FEEDBACK.casefold()
        assert not decider.images  # nothing was judged on the frame from before
        # The same input, and still nothing newer on screen: judged as always.
        assert asyncio.run(brain._verify_done("Found and playing the video")) == 0.9
        assert ("done_check_frame", {"after_input": False, "seq": before.seq}) in logs
        # A new input after a newer frame starts again: sent back once more.
        newer = brain.ring.push(Frame(b"later", before.width, before.height, brain.clock.now(), display=DISPLAY))
        brain._seq_at_mutation = newer.seq
        assert asyncio.run(brain._verify_done("Found and playing the video")) == 0.0
    finally:
        done_proof.WRITTEN_DONE_FRAME_S = saved


def test_a_frame_that_already_shows_the_input_is_judged_at_once():
    brain, before, decider, logs = _brain()
    brain._seq_at_mutation = before.seq - 1  # the newest frame came after the press
    assert asyncio.run(brain._verify_done("Found and playing the video")) == 0.9
    assert not [k for k, _ in logs if k in ("done_check_frame", "done_check")]


def test_no_input_yet_never_waits():
    brain, _, _, logs = _brain()
    brain._seq_at_mutation = None
    assert asyncio.run(brain._verify_done("Found and playing the video")) == 0.9
    assert not [k for k, _ in logs if k == "done_check_frame"]


def test_a_client_that_sent_only_its_first_frame_never_waits():
    # The session tests' fake clients send one frame and none after an input
    # (52681446): there is nothing to wait for, the done is judged as before.
    brain, before, _, logs = _brain()
    brain._run_seq0 = before.seq
    done_proof.WRITTEN_DONE_FRAME_S, saved = 5.0, done_proof.WRITTEN_DONE_FRAME_S
    try:
        assert asyncio.run(brain._verify_done("Found and playing the video")) == 0.9
    finally:
        done_proof.WRITTEN_DONE_FRAME_S = saved
    assert not [k for k, _ in logs if k in ("done_check_frame", "done_check")]


def test_the_next_look_waits_for_a_frame_after_the_acknowledgement():
    # editor-009: the settle ended on a frame that arrived before cmd+shift+k
    # was acknowledged; it still showed the line the key had removed.
    brain, before, _, logs = _brain()
    brain._last_dispatch_t = before.t + 0.01  # acknowledged after the newest frame arrived

    async def go():
        async def later():
            await asyncio.sleep(0.1)
            return brain.ring.push(Frame(b"removed", before.width, before.height, brain.clock.now(), display=DISPLAY))

        task = asyncio.create_task(later())
        await brain._hold_until_after_ack()
        return await task

    asyncio.run(go())
    assert [kw for k, kw in logs if k == "settle_after_ack"][0]["found"] is True


def test_no_hold_when_the_frame_came_after_the_acknowledgement_or_frames_do_not_stream():
    brain, before, _, logs = _brain()
    brain._last_dispatch_t = before.t - 0.01  # the newest frame arrived after the acknowledgement
    asyncio.run(brain._hold_until_after_ack())
    brain._last_dispatch_t = before.t + 0.01
    brain._run_seq0 = before.seq  # only the first frame: nothing to wait for
    asyncio.run(brain._hold_until_after_ack())
    assert not [k for k, _ in logs if k == "settle_after_ack"]


def test_one_frame_after_the_first_is_not_a_stream_and_a_frame_at_the_post_time_counts():
    brain, before, _, logs = _brain()
    brain._run_seq0 = before.seq - 1  # a test client's single frame after a click
    assert asyncio.run(brain._verify_done("Found and playing the video")) == 0.9
    assert not [k for k, _ in logs if k in ("done_check_frame", "done_check")]
    # A coarse client clock stamps the change with the post time itself: it counts.
    brain, before, _, _ = _brain()
    brain._seq_at_mutation = before.seq - 1
    brain._last_posted_client_t = 1.5
    at_post = Frame(b"at", before.width, before.height, brain.clock.now(), display=DISPLAY, meta={"captured": 1.5})
    assert brain._done_frame_shows_input(brain.ring.push(at_post))
    early = Frame(b"early", before.width, before.height, brain.clock.now(), display=DISPLAY, meta={"captured": 1.4})
    assert not brain._done_frame_shows_input(brain.ring.push(early))
