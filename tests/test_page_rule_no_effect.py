"""Three refuse-only rules from the c22 and daf24828 runs (wording and
send-backs only; nothing here accepts a done):

- real-204 "skip to 2 minutes into this video": a press on the
  channel link left the watch page and step_done passed the channel
  trailer at 2:03 (done_state.page_left).
- calendar-002: done_state refused every done (the popover was
  still open), the run ended no_effect, and the summary was the planner's
  "Coffee with Sam ... is set" (loop.not_done_summary).
- real-116 "what is the refund code on this help page?": two
  inspect crops of the top, then "No refund code is visible on this page"
  with nothing scrolled (loop.not_found_unlooked), once per task.

Fake provider; no screen, model or input.
"""

import asyncio
from types import SimpleNamespace

from freefall.brain import done_state, loop
from freefall.brain.table_proof import Ran
from freefall.decide.fake import FakeDecider

from test_brain import _screen_moves_after_each_action, make

SKIP = "skip to 2 minutes into this video"
WATCH = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"


def bar(value, label="smart search field"):
    return {"role": "AXTextField", "label": label, "value": value}


# --- page_left ---------------------------------------------------------------


def test_a_done_on_another_page_is_refused():
    why = done_state.page_left(SKIP, WATCH, [bar("https://www.youtube.com/@RickAstleyYT")])
    assert why == f"{done_state.PAGE_LEFT} ({WATCH})"
    assert WATCH in done_state.feedback(why)
    assert "escape" not in done_state.feedback(why).casefold()
    # Check, never redo: a submit done on the start page must not run twice.
    assert done_state.feedback(why).endswith(
        "Go back to that page and check the task there; if it is already done, write done."
    )
    assert "do the task" not in done_state.feedback(why)
    # Another video is another page too.
    assert done_state.page_left(SKIP, WATCH, [bar("https://www.youtube.com/watch?v=abcdefghijk")])


def test_the_same_video_with_another_time_stands():
    for now in (
        WATCH + "&t=120s",
        "youtube.com/watch?v=dQw4w9WgXcQ&list=RD1",
        "https://youtu.be/dQw4w9WgXcQ?t=120",
        "https://m.youtube.com/watch?t=1&v=dQw4w9WgXcQ",
    ):
        assert done_state.page_left(SKIP, WATCH, [bar(now)]) is None, now


def test_an_unread_address_never_refuses():
    assert done_state.page_left(SKIP, WATCH, []) is None
    assert done_state.page_left(SKIP, WATCH, [bar("")]) is None
    assert done_state.page_left(SKIP, WATCH, [bar("not a url at all")]) is None
    assert done_state.page_left(SKIP, "", [bar("https://example.com/")]) is None
    assert done_state.page_left(SKIP, None, [bar("https://example.com/")]) is None


def test_a_task_without_this_page_is_not_judged():
    for task in ("skip to 2 minutes into the video", "open youtube and play a video", "find a video on cats"):
        assert done_state.this_page(task) is None
        assert done_state.page_left(task, WATCH, [bar("https://www.youtube.com/@RickAstleyYT")]) is None


def test_a_task_that_leaves_the_page_is_not_judged():
    for task in (
        "open the docs link on this page",
        "go to the channel of this video",
        "play the next video after this video",
        "follow the first link on this page",
    ):
        assert done_state.this_page(task) is None, task
        assert done_state.page_left(task, WATCH, [bar("https://docs.example.com/")]) is None, task


def test_page_and_site_identities():
    page = "what is the refund code on this page?"
    assert (
        done_state.page_left(page, "shop.example.com/help/refunds", [bar("shop.example.com/help/refunds#code")]) is None
    )
    # A page's own form or link on the same host stands (real-021 "reserve
    # the cheapest room on this page" passed on /e2e/form); another host does not.
    reserve = "Reserve the cheapest room on this page"
    assert done_state.page_left(reserve, "127.0.0.1:8080/hotel.html", [bar("127.0.0.1:8080/e2e/form?room=a")]) is None
    assert done_state.page_left(page, "shop.example.com/help/refunds", [bar("shop.example.com/cart")]) is None
    assert done_state.page_left(page, "shop.example.com/help/refunds", [bar("google.com/search?q=refund")])
    site = "find the pricing on this site"
    assert (
        done_state.page_left(site, "https://www.example.com/", [bar("example.com/pricing", "Address and search bar")])
        is None
    )
    assert done_state.page_left(site, "https://www.example.com/", [bar("other.org/pricing")])


def test_unconfirmed_reads_the_start_address_and_keeps_the_reason(monkeypatch):
    events = []
    brain = SimpleNamespace(
        cfg=SimpleNamespace(dry_run=False),
        task=SKIP,
        _start_url=WATCH,
        _log=lambda kind, **f: events.append((kind, f)),
    )
    monkeypatch.setattr(done_state, "rows_after_input", lambda b: [bar("https://www.youtube.com/@RickAstleyYT")])
    why = done_state.unconfirmed(brain)
    assert why and why.startswith(done_state.PAGE_LEFT)
    assert brain._refused_why == why
    monkeypatch.setattr(done_state, "rows_after_input", lambda b: [bar(WATCH + "&t=121")])
    assert done_state.unconfirmed(brain) is None
    assert brain._refused_why is None


# --- not_done_summary on no_effect -------------------------------------------


def test_a_no_effect_end_after_a_refused_done_says_why():
    why = done_state.EVENT_UNSAVED
    assert loop.not_done_summary("no_effect", "press return changed nothing on screen", why) == f"Not done: {why}"


def test_a_no_effect_end_with_no_refusal_keeps_its_summary():
    assert loop.not_done_summary("no_effect", "press return changed nothing on screen") is None
    assert loop.not_done_summary("no_effect", "press return changed nothing on screen", None) is None
    assert loop.not_done_summary("no_effect", None, "  ") is None
    # Other ends do not read the refusal.
    assert loop.not_done_summary("done", None, done_state.EVENT_UNSAVED) is None
    assert loop.not_done_summary("max_turns", None, done_state.EVENT_UNSAVED) is None


# --- not_found_unlooked --------------------------------------------------------

REFUND = "what is the refund code on this help page?"
P2_DONE = "No refund code is visible on this page; the text is repeated filler words."
P2_ANSWER = "I can't see a refund code on this Help page."


def line(verb, keys=(), text="", ok=True):
    return Ran(turn=1, verb=verb, ok=ok, asked=False, keys=tuple(keys), text=text)


def test_the_p2_answer_is_refused():
    inspects = []  # inspect lines are not recorded: they move nothing
    assert loop.not_found_unlooked(REFUND, P2_DONE, inspects) == loop.NOT_FOUND_UNLOOKED
    assert loop.not_found_unlooked(REFUND, P2_ANSWER, inspects) == loop.NOT_FOUND_UNLOOKED
    assert loop.not_found_unlooked(REFUND, "I couldn\u2019t find a refund code.", []) == loop.NOT_FOUND_UNLOOKED
    assert "escape" not in loop.NOT_FOUND_FEEDBACK.casefold()


def test_a_scroll_or_search_first_stands():
    for lines in (
        [line("scroll")],
        [line("press", ("pagedown",))],
        [line("press", ("space",))],
        [line("press", ("cmd", "f")), line("type", text="refund")],
        [line("el_type", text="refund")],
    ):
        assert loop.not_found_unlooked(REFUND, P2_DONE, lines) is None, lines
    # A scroll that failed did not look.
    assert loop.not_found_unlooked(REFUND, P2_DONE, [line("scroll", ok=False)]) == loop.NOT_FOUND_UNLOOKED


def test_a_found_answer_or_another_task_stands():
    assert loop.not_found_unlooked(REFUND, "The refund code is R-4417.", []) is None
    assert loop.not_found_unlooked("open the help page and copy the refund code", P2_DONE, []) is None
    assert loop.not_found_unlooked("Turn on dark mode", "Dark mode is on; no change was needed.", []) is None


def test_once_per_task_on_the_brain():
    brain, _, _, _ = make([])
    brain.task = REFUND
    assert brain._not_found_unlooked(P2_DONE) == loop.NOT_FOUND_UNLOOKED
    assert brain._not_found_unlooked(P2_DONE) is None


def test_the_written_done_is_sent_back_once_then_stands():
    decider = FakeDecider({"risk": 0, "step_done": 0.95})
    claim = f'answer "{P2_ANSWER}"\ndone "{P2_DONE}"\n'
    brain, provider, _, _ = make([claim, claim], decider=decider, app_response_timeout_s=0.05)
    brain.cfg.dry_run = False
    brain.cfg.early_done_threshold = None
    _screen_moves_after_each_action(brain)
    events = []
    log = brain._log
    brain._log = lambda kind, **f: (events.append((kind, f)), log(kind, **f))

    async def check(answer="", play_only=False, *, early=False):
        return None

    brain._written_done_check = check
    result = asyncio.run(brain.run(REFUND))
    refused = [f for k, f in events if k == "done_check" and f.get("reason") == loop.NOT_FOUND_UNLOOKED]
    assert len(refused) == 1, events
    assert result.status == "done", result
