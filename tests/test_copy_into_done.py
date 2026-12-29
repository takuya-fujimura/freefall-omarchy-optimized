"""A copy-into task's written done goes back once when the copied text was
cut short or never arrived (done_proof.copy_not_pasted). The copied text is
what the Mac client read from the clipboard after the agent's own cmd+c
(Executor.copiedText, observed.copied_text); the brain keeps it apart from
`observed` and reports only its length in refusal reasons.

multi-005: a drag that stopped short copied "Local library"
of the headline "Local library opens late", and the note held only that.

Fake planner and decider, dry-run backend: no model, screen or input.
"""

import asyncio

from freefall import typed_text
from freefall.act.executor import MAX_COPIED_CHARS, take_copied_text
from freefall.brain import done_proof as dp
from freefall.brain import table_proof as tp
from freefall.decide.fake import FakeDecider
from freefall.elements import ElementStore
from test_brain import make
from test_elements import table

TASK = "Copy the first headline from the news page into a new note called Headline"
PAGE = [
    dict(role="AXStaticText", value="News", x=4, y=4, w=60, h=12),
    dict(role="AXStaticText", value="Local library opens late", x=4, y=20, w=100, h=12),
    dict(role="AXStaticText", value="From Monday until nine.", x=4, y=36, w=100, h=12),
]


def page_table():
    return table(*[dict(r, n=i) for i, r in enumerate(PAGE, 1)], seq=1)


def note(body):
    return [dict(role="AXTextArea", title="Note", value=body)]


def copied(text, src=None):
    r = tp.Ran(turn=1, verb="press", ok=True, asked=False, keys=("cmd", "c"), table=src or page_table())
    r.copied = text
    return [r]


def test_a_selection_cut_short_goes_back():
    why = dp.copy_not_pasted(TASK, copied("Local library"), note("Local library"))
    assert why is not None and "only the start of a longer line" in why
    assert dp.written_done_check(TASK, copied("Local library"), note("Local library"), None) == why


def test_the_whole_headline_pasted_stands():
    assert (
        dp.copy_not_pasted(TASK, copied("Local library opens late"), note("Headline\nLocal library opens late")) is None
    )


def test_a_long_paste_is_found_by_its_start_in_a_capped_table_value():
    long = "2 cups flour, 2 eggs, 1 cup milk, 1 tbsp sugar, 1 tsp baking powder, a pinch of salt, butter for the pan"
    capped = note("Pancakes " + long[:100])  # the client caps table values
    lines = copied(long, table(dict(n=1, role="AXStaticText", value=long[:120], x=1, y=1, w=9, h=9), seq=1))
    assert dp.copy_not_pasted("Copy the ingredients into a new note called Pancakes", lines, capped) is None


def test_copied_text_that_never_arrived_goes_back():
    why = dp.copy_not_pasted(TASK, copied("Local library opens late"), note("Headline"))
    assert why is not None and "no field after the paste holds" in why


def test_the_reason_never_quotes_copied_text_even_when_visible():
    why = dp.copy_not_pasted(TASK, copied("Local library opens late"), note("Headline"))
    assert "Local" not in why and "the copied 24 characters" in why
    short = dp.copy_not_pasted(TASK, copied("Local"), note("x"))
    assert "Lo" not in short and "the copied 5 characters" in short


def test_the_reason_for_a_partial_copy_also_omits_the_clipboard():
    why = dp.copy_not_pasted(TASK, copied("Local library"), note("Local library"))
    assert "Local" not in why and "the copied 13 characters" in why


def test_a_remembered_password_copied_and_not_pasted_never_reaches_the_reason():
    typed_text.remember("hunter2-Secret!", "password")
    try:
        why = dp.copy_not_pasted(TASK, copied("hunter2-Secret!"), note("Headline"))
        assert why == "no field after the paste holds the copied 15 characters: paste it where the task asks"
        assert "hunter" not in why and "Secret" not in why
    finally:
        typed_text.forget_all()


def test_a_key_or_a_card_number_not_on_screen_is_never_quoted():
    for secret in ("sk-live-4f9a8b7c6d5e4f3a2b1c0d9e8f7a", "4242424242424242", "ghp_A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6"):
        why = dp.copy_not_pasted(TASK, copied(secret), note("Headline"))
        assert why is not None and secret[:4] not in why, why
        assert f"the copied {len(secret)} characters" in why


def test_tasks_and_runs_without_a_copy_are_not_judged():
    assert dp.copy_not_pasted("Write Local library in a new note", copied("Local library"), note("x")) is None
    plain = [tp.Ran(turn=1, verb="press", ok=True, asked=False, keys=("cmd", "c"))]
    assert dp.copy_not_pasted(TASK, plain, note("x")) is None  # the client reported no text
    assert dp.copy_not_pasted(TASK, copied("Local library opens late"), None) is None  # no table after


def test_a_fragment_inside_a_line_is_a_legitimate_copy():
    # Copying a code out of "Your code is R-4417" is not a selection cut short.
    src = table(dict(n=1, role="AXStaticText", value="Your code is R-4417", x=1, y=1, w=9, h=9), seq=1)
    lines = copied("R-4417", src)
    assert dp.copy_not_pasted("copy the code into the form", lines, [dict(role="AXTextField", value="R-4417")]) is None


def test_the_dispatcher_takes_the_text_out_of_observed():
    observed = {"copied": "text", "copied_text": "Local library opens late", "copied_chars": "24"}
    assert take_copied_text("press", observed) == "Local library opens late"
    assert "copied_text" not in observed and observed["copied_chars"] == "24"
    long = {"copied_text": "a" * 2000}
    assert len(take_copied_text("press", long)) == MAX_COPIED_CHARS
    assert take_copied_text("click", {"copied_text": "x"}) is None  # only a press line copies
    assert take_copied_text("press", {"copied_text": 5}) is None
    assert take_copied_text("press", None) is None


def test_the_e2e_trace_never_logs_the_copied_text():
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).parent / "e2e_macos" / "helpers"))
    import brain_trace

    out = brain_trace._no_copied_text(
        {"copied": "text", "copied_text": "Local library opens late", "copied_chars": "24"}
    )
    assert out == {"copied": "text", "copied_chars": "24"}


def test_the_loop_sends_a_cut_short_copy_back_once():
    decider = FakeDecider({"risk": 0, "step_done": 0.95})
    script = ["press cmd+c\n", 'done "Copied the first headline"\n', 'done "Copied the first headline"\n']
    brain, provider, _, _ = make(script, decider=decider, app_response_timeout_s=0.05)
    brain.cfg.dry_run = False
    brain.cfg.early_done_threshold = None
    brain.elements = ElementStore()
    frame = brain.ring.newest()
    brain.elements.put(
        table(*[dict(r, n=i) for i, r in enumerate(PAGE, 1)], seq=frame.seq, size=(frame.width, frame.height))
    )
    run = brain.executor.execute

    async def execute(cmd, f):
        res = await run(cmd, f)
        if cmd.verb == "press":
            res.copied_text = "Local library"
            brain.elements.put(
                table(
                    dict(n=1, role="AXTextArea", title="Note", value="Local library", x=1, y=1, w=9, h=9),
                    table="t2",
                    seq=brain.ring.newest().seq,
                )
            )
        return res

    brain.executor.execute = execute
    events = []
    log = brain._log
    brain._log = lambda kind, **f: (events.append((kind, f)), log(kind, **f))
    result = asyncio.run(brain.run(TASK))
    sent = [f for k, f in events if k == "done_sent_back"]
    assert len(sent) == 1 and "only the start of a longer line" in sent[0]["reason"], events
    # The second done comes while the table still gives the same reason: it ends unverified.
    assert result.status == "unverified", result
    assert "Local" not in sent[0]["reason"]
