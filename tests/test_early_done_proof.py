"""A step_done early done needs more than one yes on one frame.

An early done on one step_done yes can report a task done when it is not:
a 24-hour switch pressed twice, Calculator opened but nothing added, values
typed into fields that already held text, a question task ended with no
answer, a search typed again after the first try did not land, a frame
judged before the last press reached the screen. The run's
own lines show these (brain/done_proof): then the early done is not taken
and the planner's turn runs. A turn that ended on Return, an open or a link,
or acted by pointer or shortcut, needs a second, fresher frame to say done
too, and a task of several parts needs a yes for each part.

No model calls, no OS input: a scripted planner, a fake decider, the
dry-run backend.
"""

import asyncio
from types import SimpleNamespace

import pytest

from freefall.brain import done_proof as dp
from freefall.brain.table_proof import Ran
from freefall.decide.base import Answer
from freefall.decide.fake import FakeDecider
from freefall.elements import parse_table

from test_brain import _screen_moves_after_each_action, clicks, make

CHECKBOX = dict(role="AXCheckBox", x=770, y=272, w=14, h=14)
FIELD = dict(role="AXTextField", title="Exposure value", x=250, y=212, w=74, h=20)
TWO = dict(role="AXButton", title="2", label="2", x=180, y=280, w=36, h=36)
SIDEBAR = dict(role="AXButton", title="Show Sidebar", x=280, y=120, w=20, h=20)


def ran(turn, verb, element=None, text="", keys=()):
    return Ran(turn=turn, verb=verb, ok=True, asked=False, element=element, text=text, keys=tuple(keys))


def table(*rows):
    return parse_table(
        dict(table="t", frame_seq=9, frame=[1280, 800], elements=[dict(r, n=i) for i, r in enumerate(rows, 1)])
    )


# -- what the run's own lines say ------------------------------------------


def test_a_question_task_is_not_done_before_its_answer_is_said():
    lines = [ran(1, "el_press", SIDEBAR)]
    assert dp.contradicts("What time is the kickoff?", lines, question=True) is not None
    assert dp.contradicts("What time is the kickoff?", lines, question=True, spoke=True) is None


@pytest.mark.parametrize("presses, refused", [(1, False), (2, True), (3, False), (4, True)])
def test_a_switch_pressed_an_even_number_of_times_is_back_where_it_started(presses, refused):
    lines = [ran(2, "el_press", dict(CHECKBOX)) for _ in range(presses)]
    assert (dp.contradicts("use 24-hour time", lines, acting_turn=2) is not None) == refused


def test_two_different_unnamed_switches_are_counted_apart():
    lines = [ran(2, "el_press", dict(CHECKBOX)), ran(2, "el_press", dict(CHECKBOX, y=312))]
    assert dp.contradicts("use 24-hour time", lines, acting_turn=2) is None


@pytest.mark.parametrize("value, refused", [("0.01.0", True), ("1.0", False), ("1.0 EV", False), ("030", True)])
def test_a_field_holding_the_typed_text_glued_to_what_was_there(value, refused):
    typed = "30" if value == "030" else "1.0"
    lines = [ran(2, "el_type", dict(FIELD), text=typed)]
    after = table(dict(FIELD, value=value))
    assert (dp.contradicts("set exposure to 1.0", lines, after, acting_turn=2) is not None) == refused


ADD = dict(role="AXButton", title="Add to cart", x=118, y=224, w=90, h=24)


@pytest.mark.parametrize(
    "shown, refused",
    [("Added. Count: 6", True), ("Added. Count: 1", True), ("Added. Count: 2", False), ("Cart (3)", False),
     ("Quantity: 2", False), ("Qty: 3", True), ("Word count: 340", False), ("Count: 1,234", True), ("Back", False)],
)  # fmt: skip
def test_a_count_on_screen_that_is_not_the_number_the_task_names(shown, refused):
    # real-052 with the early-done guards: the store page opens "Added. Count: N"
    # after each press; the planner pressed again and again, and step_done said
    # 1.00 at a count of 6.
    store = table(dict(ADD))  # the store page the run started on: no count yet
    lines = [Ran(2, "el_press", True, False, element=dict(ADD), table=store), ran(2, "el_press", dict(ADD))]
    after = table(dict(role="AXStaticText", value=shown, x=132, y=95, w=120, h=16))
    assert (dp.contradicts("add two blue mugs to the cart", lines, after, acting_turn=2) is not None) == refused


def test_a_count_is_judged_from_where_it_started():
    def rows(*values):
        return [dict(role="AXStaticText", value=v) for v in values]

    # One already there: "add 2" ends at 3.
    assert dp.count_mismatch("add 2 mugs", rows("Quantity: 3"), before=rows("Quantity: 1")) is None
    assert dp.count_mismatch("add 2 mugs", rows("Quantity: 4"), before=rows("Quantity: 1")) is not None
    # A spreadsheet's status bar count that did not move is not about the task.
    assert dp.count_mismatch("add 2 rows below the total", rows("Count: 57"), before=rows("Count: 57")) is None
    # No table from before the run: where the count started is unknown.
    assert dp.count_mismatch("add 2 mugs", rows("Count: 6"), before=None) is None


def test_a_task_with_no_number_or_two_numbers_ignores_counts():
    rows = [dict(role="AXStaticText", value="Count: 6")]
    assert dp.count_mismatch("add a blue mug to the cart", rows, []) is None
    assert dp.count_mismatch("add 2 mugs and 3 plates", rows, []) is None
    assert dp.count_mismatch("add 6 mugs", rows, []) is None
    assert "Count: 6" in dp.count_mismatch("Add 2 mugs", rows, [])
    # A number that is not a quantity to add (review of the count rule).
    for task in (
        "set the timer to 5 minutes",
        "add the iPhone 15 to the cart",
        "increase font size to 14",
        "reply to the email from 3 days ago",
        "set volume to 50%",
    ):
        assert dp.count_mismatch(task, rows, []) is None, task


@pytest.mark.parametrize(
    "task, title, refused",
    [("pause the video", "Pause keyboard shortcut k", True),
     ("pause the video", "Pause (k)", True),
     ("pause the video", "Play keyboard shortcut k", False),
     ("play the video", "Play (k)", False),
     ("play the video", "Pause (k)", False),
     ("pause the video", "Pause all downloads now", False),
     ("open the playlist", "Pause (k)", False)],
)  # fmt: skip
def test_a_player_button_still_offering_what_the_task_asked_is_not_done(task, title, refused):
    # "Pause (k)" pressed, then pressed again on "Play keyboard shortcut k"
    # (renumbered 24 to 23 in one run): playing again, and the early done
    # passed at p 1.00.
    button = dict(role="button", title=title, x=78, y=576, w=40, h=30)
    after = table(button, dict(role="link", title="Next video", x=300, y=576, w=80, h=20))
    assert (dp.media_against_goal(task, list(after.elements.values())) is not None) == refused


def test_a_second_press_that_set_the_video_playing_is_not_done():
    first = dict(role="button", title="Pause (k)", x=78, y=538, w=40, h=30)
    lines = [ran(1, "el_press", dict(first)), ran(2, "el_press", dict(first, title="Play keyboard shortcut k"))]
    after = table(dict(first, title="Pause keyboard shortcut k"))
    assert "still says Pause" in dp.contradicts("pause the video", lines, after, acting_turn=2)


DOCK = [
    dict(role="checkbox", title="minimize-into-app", value="0", x=917, y=287, w=14, h=14),
    dict(role="checkbox", title="auto-hide-dock", value="0", x=917, y=328, w=14, h=14),
    dict(role="checkbox", title="animate-app-opening", value="1", x=917, y=361, w=14, h=14),
]


@pytest.mark.parametrize(
    "task, value, refused",
    [("Turn on automatically hide and show the Dock", "0", True),
     ("Turn on automatically hide and show the Dock", "1", False),
     ("Turn off automatically hide and show the Dock", "1", True),
     ("Turn off automatically hide and show the Dock", "0", False),
     ("check whether the Dock hides automatically", "0", False),
     ("Turn on Do Not Disturb", "0", False)],
)  # fmt: skip
def test_the_switch_the_task_sets_reading_the_other_way_is_not_done(task, value, refused):
    # settings-003: a second press turned the Dock setting back off, then the
    # early done passed. The table names it as the client does ("auto-hide-dock").
    rows = [dict(r, value=value) if r["title"] == "auto-hide-dock" else r for r in DOCK]
    assert (dp.toggle_against_goal(task, list(table(*rows).elements.values())) is not None) == refused
    if "Dock" in task and task.startswith("Turn"):
        lines = [ran(2, "el_press", dict(rows[1]))]
        assert (dp.contradicts(task, lines, table(*rows), acting_turn=2) is not None) == refused


def test_a_step_nothing_in_the_run_acted_on():
    task = "open calculator and add 2 and 2"
    # Calculator opened, then a press that adds nothing: "add 2 and 2" untouched.
    lines = [ran(1, "open", text="Calculator"), ran(2, "el_press", dict(SIDEBAR))]
    assert "add" in dp.contradicts(task, lines, acting_turn=2)
    # The 2 was pressed: the step was acted on.
    assert (
        dp.contradicts(task, [ran(1, "open", text="Calculator"), ran(2, "el_press", dict(TWO))], acting_turn=2) is None
    )
    # A pointer click may have done anything: the step check cannot tell.
    assert dp.contradicts(task, [ran(1, "open", text="Calculator"), ran(2, "click")], acting_turn=2) is None


def test_a_turn_that_only_opened_an_app_is_not_done():
    lines = [ran(1, "open", text="Calculator")]
    assert dp.contradicts("open calculator and add 2 and 2", lines, acting_turn=1) == "the last turn only opened an app"
    # A task that is only the open: not refused, it takes the second look instead.
    assert dp.contradicts("open the calculator", lines, acting_turn=1) is None
    assert dp.second_frame_reason(lines, 1) == "the last turn ended on an open"


def test_typing_again_what_an_earlier_turn_typed_is_not_done():
    lines = [ran(1, "type", text="new york"), ran(1, "press", keys=["return"]), ran(2, "type", text="New York ")]
    assert "typed again" in dp.contradicts("search this site for new york", lines, acting_turn=2)
    assert dp.contradicts("search this site for new york", lines[:2], acting_turn=1) is None


@pytest.mark.parametrize(
    "last, need",
    [
        (ran(2, "press", keys=["return"]), True),
        (ran(2, "open", text="Safari"), True),
        (ran(2, "el_press", dict(role="AXLink", title="Docs")), True),
        (ran(2, "click"), True),
        (ran(2, "press", keys=["cmd", "n"]), True),
        (ran(2, "el_press", dict(TWO)), False),
        (ran(2, "press", keys=["down"]), False),
        (ran(2, "el_type", dict(FIELD), text="cats\n"), True),  # a typed line break presses Return
        (ran(2, "el_type", dict(FIELD), text="cats"), False),
    ],
)
def test_which_turns_need_a_second_frame(last, need):
    assert (dp.second_frame_reason([last], 2) is not None) == need


def test_a_task_is_cut_into_its_parts():
    assert dp.split_parts("open calculator and add 2 and 2") == ["open calculator", "add 2 and 2"]
    assert dp.split_parts("add the title Neon Nights, then press Play") == ["add the title Neon Nights", "press Play"]
    assert dp.split_parts("use 24-hour time") == []
    # A part a screenshot cannot show is not asked about: keys only, or nothing left.
    assert dp.split_parts("type hello and press return") == []
    assert dp.split_parts("search for set and match on google") == []
    assert [q.name for q in dp.part_questions("open calculator and add 2 and 2")] == [
        "step_done_part_1",
        "step_done_part_2",
    ]


def test_a_long_run_of_spaces_or_dots_in_a_task_is_cut_at_once():
    # The trailing glue pattern has one quantifier: with nested ones a run of
    # spaces, newlines or dots backtracked exponentially (22 characters took
    # about a second, doubling with each one) on the event loop.
    # Judged on the best of 3 tries with the garbage collector off: in a long
    # run of the whole suite one collection pause took 0.35 s here, while the
    # call takes about 5 ms; the backtracking this guards took seconds.
    import gc
    import time

    for filler in (" " * 5000, "\n" * 5000, ". " * 2500, ", ;" * 1500):
        task = f"open Notes{filler}x and then type the report{filler}y"
        took = []
        gc.disable()
        try:
            for _ in range(3):
                t0 = time.perf_counter()
                parts = dp.split_parts(task)
                took.append(time.perf_counter() - t0)
        finally:
            gc.enable()
        assert min(took) < 0.05, filler[:3]
        assert len(parts) == 2 and parts[0].startswith("open Notes")
    assert dp.split_parts("open Notes, and then type hello, then ") == ["open Notes", "type hello"]


def test_the_lowest_answer_counts_and_a_missing_part_is_a_no():
    whole, part = Answer("step_done", "predicate", probability=0.95), Answer("step_done_part_1", "predicate", 0.3)
    assert dp.lowest([whole, part]) == 0.3
    assert dp.lowest([whole, Answer("step_done_part_1", "predicate")]) == 0.0
    assert dp.lowest([Answer("step_done", "predicate")]) is None


# -- in the loop --------------------------------------------------------------


def _live(scripts, decider):
    brain, provider, backend, _ = make(scripts, decider=decider, app_response_timeout_s=0.05)
    brain.cfg.dry_run = False
    _screen_moves_after_each_action(brain)
    logs = []
    brain.telemetry = type("T", (), {"event": lambda self, t, **f: logs.append({"type": t, **f})})()
    return brain, provider, backend, logs


def test_a_question_task_runs_the_turn_that_answers_it():
    # Turn 1 opens the mail; step_done says done at once. Before: the run
    # ended there with no answer. Now turn 2 runs and says the answer.
    decider = FakeDecider({"risk": 0, "step_done": 0.95})
    brain, provider, backend, logs = _live(["click 10 10\n", 'say "10 am"\ndone "answered"\n'], decider)
    result = asyncio.run(brain.run("What time is the project kickoff?"))
    assert result.status == "done" and result.turns == 2 and result.summary == "answered"
    refused = [e for e in logs if e["type"] == "early_done_refused"]
    assert refused and refused[0]["reason"] == "the task asks a question and no answer was said"


def test_a_part_the_decider_says_is_not_done_keeps_the_run_going():
    decider = FakeDecider({"risk": 0, "step_done": 0.95, "step_done_part_2": 0.1})
    brain, provider, backend, logs = _live(["click 10 10\n", 'click 20 20\ndone "added"\n'], decider)
    result = asyncio.run(brain.run("open calculator and add 2 and 2"))
    assert result.turns == 2 and len(clicks(backend)) == 2
    assert not any(e["type"] == "early_done" for e in logs)
    names = [q for call in decider.calls for q in call["questions"]]
    assert "step_done_part_1" in names and "step_done_part_2" in names


class Answers(FakeDecider):
    """step_done answers in turn from `seq`, then the last one."""

    def __init__(self, seq):
        super().__init__({"risk": 0})
        self.seq = list(seq)

    async def decide(self, questions, **kw):
        out = await super().decide(questions, **kw)
        for a in out:
            if a.name == "step_done":
                a.probability = self.seq.pop(0) if len(self.seq) > 1 else self.seq[0]
        return out


def test_the_second_frame_must_say_done_too(monkeypatch):
    # The turn ended on a pointer click; a newer frame arrives during the
    # second look, and on it step_done says not done: no early done.
    decider = Answers([0.95, 0.2, 0.9])
    brain, provider, backend, logs = _live(["click 10 10\n", 'click 20 20\ndone "x"\n'], decider)
    push = brain.ring.push
    real_sleep = asyncio.sleep

    async def sleep_then_frame(s, *a, **kw):
        if s == dp.SECOND_FRAME_S:
            f = brain.ring.newest()
            push(type(f)(f.jpeg + b"later", f.width, f.height, f.t, display=f.display))
        return await real_sleep(0)

    monkeypatch.setattr(dp, "SECOND_FRAME_S", 0.5)
    monkeypatch.setattr("freefall.brain.loop.asyncio.sleep", sleep_then_frame)
    result = asyncio.run(brain.run("t"))
    second = [e for e in logs if e["type"] == "early_done_second"]
    assert second and second[0]["p2"] == 0.2 and not second[0]["same_frame"]
    assert result.turns == 2 and len(clicks(backend)) == 2


def test_no_new_frame_on_the_second_look_keeps_the_first_answer():
    decider = FakeDecider({"risk": 0, "step_done": 0.95})
    brain, provider, backend, logs = _live(["click 10 10\n", 'click 20 20\ndone "x"\n'], decider)
    result = asyncio.run(brain.run("t"))
    assert result.status == "done" and result.turns == 1 and len(clicks(backend)) == 1
    second = [e for e in logs if e["type"] == "early_done_second"]
    assert second and second[0]["same_frame"]


def test_only_a_frame_after_the_last_input_is_judged():
    # Newer than the ring's newest frame when the last line went out, and,
    # when the client says when it captured the frame, captured after the
    # input (a coarse clock can give a later frame the same session time).
    brain, *_ = make(["click 10 10\n"])
    f = brain.ring.newest()

    def frame(seq, captured=None):
        return type(f)(f.jpeg, f.width, f.height, f.t, seq=seq, meta={} if captured is None else {"captured": captured})

    assert brain._shows_last_input(frame(1))  # no line ran yet
    brain._seq_at_mutation, brain._last_posted_client_t = 5, 2.0
    assert not brain._shows_last_input(frame(5))
    assert brain._shows_last_input(frame(6))
    assert not brain._shows_last_input(frame(6, captured=1.5))
    assert brain._shows_last_input(frame(6, captured=2.5))


def test_the_planner_is_told_to_keep_the_rest_of_a_document_it_edits():
    # editor-009: "remove the TODO line" became select all,
    # delete, save; the written done scored 0.99 on an empty file.
    from freefall.brain.prompt import _PROMPTS

    for platform, text in _PROMPTS.items():
        mod = "cmd" if platform == "macos" else "ctrl"
        assert f"select only that part and keep the rest; select all ({mod}+a) only to replace" in text


def test_a_pause_the_table_proves_is_kept():
    # "Pause (k)" pressed, then the button read "Play keyboard shortcut k"
    # and step_done said 0.05 (early) and 0.01 (written): the first true
    # done was lost, and a second press set the video playing.
    from freefall.brain import table_proof as tp

    pause = dict(role="button", title="Pause (k)", x=78, y=538, w=40, h=30)
    played = dict(pause, title="Play keyboard shortcut k")
    once = [ran(1, "el_press", dict(pause))]
    assert tp.pause_proved("pause the video", once, [played])
    assert tp.pause_proved("pause the video", once, [played], turn=1)
    assert not tp.pause_proved("pause the video", once, [played], turn=2)  # not the press this frame shows
    assert not tp.pause_proved("pause the video", once, [dict(pause, title="Pause keyboard shortcut k")])
    assert not tp.pause_proved("pause the video", once, [played, dict(pause, x=600, y=300)])  # another one playing
    assert not tp.pause_proved("pause the video", once, [dict(played, x=400)])  # not where it was pressed
    assert not tp.pause_proved("play the video, then pause it", once, [played])
    assert not tp.pause_proved("open the playlist", once, [played])
    twice = once + [ran(2, "el_press", dict(played))]
    assert not tp.pause_proved("pause the video", twice, [played])  # pressed Play since
    failed = [Ran(turn=1, verb="el_press", ok=False, asked=False, element=dict(pause))]
    assert not tp.pause_proved("pause the video", failed, [played])
    asked = [Ran(turn=1, verb="el_press", ok=True, asked=True, element=dict(pause))]
    assert not tp.pause_proved("pause the video", asked, [played])


@pytest.mark.parametrize(
    "task",
    ["pause the video and send the link to Bob",
     "pause the video and share it with Anna",
     "pause the song, then buy the album",
     "pause the video and delete the playlist",
     "open Notes and pause the video",
     "pause the video and open Notes",
     "pause the video and like it",
     "pause the video, mute it",
     "pause the video then mute it",
     "pause the video and leave a comment",
     "pause the video and tell me the title",
     "mute the tab and pause the video",
     "skip the ad then pause",
     "mets la vidéo en pause et coupe le son",
     "Video pause und dann leiser machen",
     "pon el video en pause y dale me gusta"],
)  # fmt: skip
def test_a_pause_proves_nothing_for_a_task_with_more_to_do(task):
    # The pause is proved, the rest is not: nothing was sent, shared,
    # bought, deleted, opened, liked or muted.
    from freefall.brain import table_proof as tp

    pause = dict(role="button", title="Pause (k)", x=78, y=538, w=40, h=30)
    played = dict(pause, title="Play keyboard shortcut k")
    once = [ran(1, "el_press", dict(pause))]
    assert not tp.pause_is_whole_task(task, once)
    assert not tp.pause_proved(task, once, [played])
    after = table(played)
    frame = type("F", (), dict(seq=after.frame_seq, width=after.width, height=after.height))()
    assert tp.prove(task, once, 2, after, frame) is not None
    assert tp.pause_is_whole_task("pause the video", once)
    assert tp.prove("pause the video", once, 2, after, frame) is None


@pytest.mark.parametrize(
    "task",
    ["pause the video", "Pause the YouTube video", "can you pause the video?", "pause it",
     "pause the music in Spotify", "press the pause button", "click pause", "hit pause on the video"],
)  # fmt: skip
def test_a_task_that_is_only_a_pause_is_proved_by_the_table(task):
    from freefall.brain import table_proof as tp

    pause = dict(role="button", title="Pause (k)", x=78, y=538, w=40, h=30)
    once = [ran(1, "el_press", dict(pause))]
    assert tp.pause_is_whole_task(task, once)
    assert tp.pause_proved(task, once, [dict(pause, title="Play keyboard shortcut k")])


# -- a written done: checks that send the run back once ---------------------

SEARCH = dict(role="AXSearchField", title="Search", x=400, y=80, w=300, h=24)


def test_text_typed_for_a_search_and_never_sent_is_still_in_its_box():
    typed = [ran(1, "el_type", dict(SEARCH), text="blue mugs")]
    held = [dict(SEARCH, value="blue mugs")]
    assert "still in its box" in dp.unsent_text("search for blue mugs", typed, held)
    assert dp.unsent_text("search for blue mugs", typed + [ran(1, "press", keys=["return"])], held) is None
    assert dp.unsent_text("type blue mugs into the note", typed, held) is None  # nothing to send
    assert dp.unsent_text("search for blue mugs", typed, [dict(SEARCH, value="")]) is None
    # A draft stays in its box on purpose; a task that also sends it does not.
    assert dp.unsent_text("Draft a reply to Alice's lunch email saying Friday works", typed, held) is None
    assert "still in its box" in dp.unsent_text("draft a reply and send it", typed, held)
    for task in ("Draft a tweet and post it", "search my drafts for Bob", "search for q4-draft.txt"):
        assert "still in its box" in dp.unsent_text(task, typed, held), task


def test_a_save_the_run_never_did():
    assert dp.unsaved("save the draft", [ran(1, "press", keys=["cmd", "b"])]) is not None
    assert dp.unsaved("save the draft", [ran(1, "press", keys=["cmd", "s"])]) is None
    assert dp.unsaved("save the draft", [ran(1, "el_press", dict(role="AXButton", title="Save"))]) is None
    assert dp.unsaved("save the draft", [ran(1, "click")]) is None  # a click may have saved
    assert dp.unsaved("make the text bold", [ran(1, "press", keys=["cmd", "b"])]) is None


def test_a_commit_button_the_run_raised_and_never_pressed():
    sheet = [dict(role="AXButton", title="Add", x=600, y=400, w=60, h=24)]
    lines = [ran(1, "el_press", dict(role="AXButton", title="New Event", x=40, y=40, w=80, h=24))]
    assert "came up" in dp.unpressed_commit(lines, sheet, [])
    assert dp.unpressed_commit(lines, sheet, sheet) is None  # it was there before the run
    assert dp.unpressed_commit(lines, [dict(sheet[0], title="Send")], []) is None  # never nudged to send
    assert dp.unpressed_commit(lines, sheet, None) is None


@pytest.mark.parametrize(
    "task, line",
    [("use Spotlight to open Notes", ran(1, "open", text="Notes")),
     ("fill the form with my name", ran(1, "type", text="Ada")),
     ("open the site and play the song", ran(1, "open", text="https://example.com")),
     ("run the installer", ran(1, "press", keys=["return"]))],
)  # fmt: skip
def test_a_step_word_that_names_nothing_acted_on_sends_nothing_back(task, line):
    # A step's words rarely name what a line acted on: no coverage check.
    assert dp.written_done_check(task, [line], None, None) is None


def test_a_show_task_that_only_drew_is_not_checked():
    # "mark the Save button": the run drew; "save" in the task asks for nothing.
    lines = [ran(1, "highlight", dict(role="AXButton", title="Save"))]
    assert dp.written_done_check("mark the Save button", lines, [], []) is None


def test_a_show_or_hide_chord_pressed_an_even_number_of_times_may_be_back_where_it_started():
    chord = ran(1, "press", keys=["cmd", "shift", "."])
    assert "pressed 4 times" in dp.even_chord("show hidden files in Finder", [chord] * 4)
    assert dp.even_chord("show hidden files in Finder", [chord] * 3) is None
    assert dp.even_chord("show hidden files in Finder", [chord]) is None
    assert dp.even_chord("copy the file", [chord] * 2) is None  # not a show/hide task
    other = ran(1, "press", keys=["cmd", "c"])
    assert dp.even_chord("show hidden files in Finder", [chord, chord, other]) is None


def test_a_go_back_task_on_the_page_it_started_on_is_not_done():
    page = [dict(role="AXTextField", title="smart search field", value="127.0.0.1/shop.html"),
            dict(role="AXWebArea", title="Shop")]  # fmt: skip
    assert "same one" in dp.same_page("go back to the previous page", page, page)
    moved = [dict(page[0], value="127.0.0.1/index.html"), dict(role="AXWebArea", title="Home")]
    assert dp.same_page("go back to the previous page", moved, page) is None
    assert dp.same_page("open the shop page", page, page) is None
    assert dp.same_page("go back to the previous page", page, None) is None


def test_a_calculator_result_that_is_not_the_sum_or_product():
    task = "open Calculator and add 2 and 2"
    assert "shows 5, not 4" in dp.arithmetic_mismatch(task, [dict(role="AXStaticText", value="5")])
    assert dp.arithmetic_mismatch(task, [dict(role="AXStaticText", value="4")]) is None
    assert dp.arithmetic_mismatch(task, [dict(role="AXButton", title="5")]) is None  # a key, not the display
    assert dp.arithmetic_mismatch(task, []) is None
    fr = "Ouvre la calculatrice et calcule 12 fois 3"
    assert dp.arithmetic_mismatch(fr, [dict(role="AXStaticText", value="36")]) is None
    assert dp.arithmetic_mismatch(fr, [dict(role="AXStaticText", value="15")]) is not None
    assert dp.arithmetic_mismatch("add 2 and 2", [dict(role="AXStaticText", value="5")]) is None  # no Calculator


def test_a_written_done_that_looks_unfinished_goes_back_to_the_planner_once():
    # A done that fails a check is sent back once with the reason. The second
    # done, with the run's lines and the newest table still giving the same
    # reason (nothing saved since), ends unverified.
    decider = FakeDecider({"risk": 0, "step_done": 0.95})
    lines = ["press cmd+b\n", 'done "Saved the draft"\n', 'done "Saved the draft"\n']
    brain, provider, backend, _ = make(lines, decider=decider, app_response_timeout_s=0.05)
    brain.cfg.dry_run = False
    brain.cfg.early_done_threshold = None
    _screen_moves_after_each_action(brain)
    events = []
    log = brain._log
    brain._log = lambda kind, **f: (events.append((kind, f)), log(kind, **f))
    result = asyncio.run(brain.run("save the draft"))
    sent = [f for k, f in events if k == "done_sent_back"]
    assert len(sent) == 1 and "no line of this run saved" in sent[0]["reason"]
    assert result.status == "unverified" and "no line of this run saved" in result.error, result
    assert "no line of this run saved" in provider.calls[-1]["messages"][1].content


def _play_run(after_send_back, first_why=None, at_send_back=None):
    """A play task's run: two written dones, the first sent back with
    `first_why` (default: the table's play-state reason), the second judged
    on `after_send_back` (the newest table). `at_send_back`: the table the
    first done went back on (default the ad); another reason reads it again
    for the player's state."""
    task = "play the first video in these results"
    decider = FakeDecider({"risk": 0, "step_done": 0.95})
    lines = ["press space\n", 'done "The first video is playing"\n', 'done "The first video is playing"\n']
    brain, provider, backend, _ = make(lines, decider=decider, app_response_timeout_s=0.05)
    brain.cfg.dry_run = False
    brain.cfg.early_done_threshold = None
    _screen_moves_after_each_action(brain)
    first = at_send_back or AD_TABLE
    tables = iter([first, after_send_back] if first_why is None else [first, first, after_send_back])

    async def check(answer="", play_only=False, *, early=False):
        rows = next(tables, after_send_back)  # later reads see the newest table
        if play_only or early:  # the second done: what the newest table gives
            return dp.play_state(task, rows)
        return first_why or dp.play_state(task, rows)

    brain._written_done_check = check
    return asyncio.run(brain.run(task))


# The player once the ad's send-back was used (a run's newest table): the
# ad's own Play/Pause button, a Sponsored mark next to it.
AD_TABLE = [
    dict(role="AXButton", title="Play (k)", x=120, y=538, w=40, h=30),
    dict(role="AXStaticText", value="Sponsored", x=139, y=537, w=60, h=14),
]


def test_a_second_done_over_the_same_ad_ends_unverified():
    result = _play_run(AD_TABLE)
    assert result.status == "unverified", result
    assert "an ad is playing" in result.error


def test_a_second_done_over_a_play_button_ends_unverified():
    result = _play_run([dict(role="AXButton", title="Play", x=474, y=348, w=60, h=60)])
    assert result.status == "unverified", result
    assert "says Play" in result.error


def test_a_second_done_once_the_video_plays_is_judged_as_always():
    result = _play_run([dict(role="AXButton", title="Pause (k)", x=120, y=538, w=40, h=30)])
    assert result.status == "done", result


PLAYING = [dict(role="AXButton", title="Pause (k)", x=120, y=538, w=40, h=30)]


def test_a_send_back_for_another_reason_with_the_video_playing_is_done():
    # A done sent back for something else, on a table with the video
    # playing, is judged as always the second time when it still plays.
    result = _play_run(PLAYING, first_why="a Send button came up and was not pressed", at_send_back=PLAYING)
    assert result.status == "done", result


def test_a_send_back_for_another_reason_still_reads_an_ad_at_the_second_done():
    # real-202 p3: sent back for the play/pause presses with the video
    # playing; the second done came over an ad and passed. The newest
    # table's play state counts whatever the first reason was.
    result = _play_run(AD_TABLE, first_why="a Send button came up and was not pressed", at_send_back=PLAYING)
    assert result.status != "done", result


def test_another_reason_first_over_an_ad_still_ends_the_second_done_unverified():
    # An unbacked answer is the first reason while the ad shows: the
    # player's state on that table counts, and the second done over the
    # same ad ends unverified.
    result = _play_run(AD_TABLE, first_why='the answer "lofi hip hop radio" is not on screen')
    assert result.status == "unverified", result
    assert "an ad is playing" in result.error


def test_each_task_in_a_session_gets_its_own_send_back():
    # The send-back is once per run, not once per brain: a second task on
    # the same brain gets it too.
    decider = FakeDecider({"risk": 0, "step_done": 0.95})
    lines = ["press cmd+b\n", 'done "Saved the draft"\n', 'done "Saved the draft"\n'] * 2
    brain, provider, backend, _ = make(lines, decider=decider, app_response_timeout_s=0.05)
    brain.cfg.dry_run = False
    brain.cfg.early_done_threshold = None
    _screen_moves_after_each_action(brain)
    events = []
    log = brain._log
    brain._log = lambda kind, **f: (events.append((kind, f)), log(kind, **f))
    first = asyncio.run(brain.run("save the draft"))
    second = asyncio.run(brain.run("save the draft"))
    assert first.status == "unverified" and second.status == "unverified", (first, second)
    assert len([f for k, f in events if k == "done_sent_back"]) == 2


ADDRESS = dict(role="AXTextField", title="Address and search bar", x=558, y=82, w=600, h=24)


def test_a_page_task_whose_address_never_changed_is_not_done():
    # Presses on Wikipedia's Main_Page that did not navigate, then an early
    # done at p 0.99 on "show me a random Wikipedia article".
    main = [dict(ADDRESS, value="en.wikipedia.org/wiki/Main_Page")]
    task = "show me a random Wikipedia article"
    assert "still en.wikipedia.org/wiki/Main_Page" in dp.address_unchanged(task, main, main)
    moved = [dict(ADDRESS, value="en.wikipedia.org/wiki/Iridoviridae")]
    assert dp.address_unchanged(task, moved, main) is None
    assert dp.address_unchanged("go to 127.0.0.1:8080/news.html", main, main) is not None
    assert dp.address_unchanged("open the latest release of the rust-lang/rust repo", main, main) is not None
    assert dp.address_unchanged("what does this page say about tides?", main, main) is None  # no page asked for
    assert dp.address_unchanged(task, [], []) is None  # not a browser
    lines = [
        ran(
            1,
            "el_press",
            dict(role="AXLink", title="Random article"),
        ),
        ran(2, "el_press", dict(role="AXLink", title="Random article")),
    ]
    for r, rows in zip(lines, (main, main)):
        r.table = table(*rows)
    assert "no other page" in dp.contradicts(task, lines, table(*main), acting_turn=2)


PLAYER = dict(role="AXButton", title="Pause (k)", x=78, y=576, w=40, h=30)


def test_a_play_task_whose_player_shows_an_ad_is_not_done():
    # A pre-roll ad: the button says Pause, a "Sponsored" mark sits next to it,
    # and the video itself has not started (probe: playing=false).
    ad = [PLAYER, dict(role="AXStaticText", value="Sponsored", x=96, y=525, w=60, h=14)]
    task = "find a video on how to tie a tie on YouTube and play it"
    assert "an ad is playing" in dp.ad_playing(task, ad)
    side = [PLAYER, dict(role="AXStaticText", value="Sponsored", x=923, y=267, w=60, h=14)]
    assert dp.ad_playing(task, side) is None  # a sidebar ad, far from the player
    assert dp.ad_playing("pause the video", ad) is None
    assert dp.ad_playing("add the title Neon Nights, then press Play", ad) is None  # a press, not a state
    assert dp.ad_playing(task, [PLAYER]) is None


def test_a_written_done_over_a_play_button_goes_back():
    # Safari had not started the video: the only player button offers Play,
    # and the planner wrote "already playing".
    task = "play the first video in these results"
    stopped = [dict(role="AXButton", title="Play", x=474, y=348, w=60, h=60)]
    assert "says Play" in dp.player_not_started(task, stopped)
    lines = [ran(1, "el_press", dict(role="AXLink", title="lofi hip hop radio"))]
    assert "says Play" in dp.written_done_check(task, lines, stopped, [])
    assert dp.player_not_started(task, [PLAYER]) is None  # playing
    assert dp.player_not_started(task, [*stopped, PLAYER]) is None  # one player playing
    assert dp.player_not_started("pause the video", stopped) is None
    assert dp.player_not_started("add the title Neon Nights, then press Play", stopped) is None
    assert dp.player_not_started(task, [dict(role="AXButton", title="Play all")]) is None


def test_a_press_on_the_player_button_that_leaves_it_the_other_way():
    playing, paused = dict(PLAYER), dict(PLAYER, title="Play (k)")
    # Pressed Pause on a video that played on its own: "play it" ends paused.
    assert "it is paused" in dp.player_toggle("play the video", [ran(1, "el_press", dict(playing))])
    assert dp.player_toggle("play the video", [ran(1, "el_press", dict(paused))]) is None
    # A second press undid the first.
    twice = [ran(1, "el_press", dict(playing)), ran(2, "el_press", dict(paused))]
    assert "it is playing" in dp.player_toggle("pause the video", twice)
    assert dp.player_toggle("pause the video", twice[:1]) is None
    # "then press Play": the press is what is asked, not a state after it.
    assert dp.player_toggle("add the title Neon Nights, then press Play", [ran(1, "el_press", dict(playing))]) is None
    # Two players: not one button to follow.
    other = dict(paused, x=600, y=300)
    assert dp.player_toggle("play the video", [ran(1, "el_press", dict(playing)), ran(2, "el_press", other)]) is None


def test_a_save_button_counts_only_when_the_task_saves():
    # Google Maps shows a "Save" (bookmark) button on a place: not a save the
    # run left undone when the task only looks up opening hours.
    maps = [dict(role="AXButton", title="Save", x=600, y=400, w=60, h=24)]
    lines = [ran(1, "el_press", dict(role="AXButton", title="British Museum", x=40, y=40, w=80, h=24))]
    assert dp.unpressed_commit(lines, maps, [], "in Google Maps, find the British Museum's opening hours") is None
    assert "came up" in dp.unpressed_commit(lines, maps, [], "save the draft")


def test_an_address_typed_and_never_submitted_is_not_done():
    # "open a browser and go to 127.0.0.1:8080/news.html": cmd+L and the
    # address typed, no Return, and the early done passed at p 1.00.
    task = "open a browser and go to 127.0.0.1:8080/news.html"
    typed = [
        ran(1, "open", text="Safari"),
        ran(1, "press", keys=["cmd", "l"]),
        ran(2, "type", text="127.0.0.1:8080/news.html"),
    ]
    assert "Return was never pressed" in dp.address_not_submitted(task, typed)
    assert dp.address_not_submitted(task, typed + [ran(2, "press", keys=["return"])]) is None
    assert dp.address_not_submitted(task, [*typed[:2], ran(2, "type", text="127.0.0.1:8080/news.html\n")]) is None
    assert dp.address_not_submitted(task, typed + [ran(3, "el_press", dict(role="AXLink", title="News"))]) is None
    assert dp.address_not_submitted("type 127.0.0.1 into the note", typed) is None  # not a go-to task
    assert "Return was never pressed" in dp.contradicts(task, typed, None, acting_turn=2)


def test_a_bare_search_task_must_end_on_the_engines_results_page():
    # Searched Google, then pressed a result and ended on worldometers.info.
    task = "search Google for the population of Canada"
    away = [dict(ADDRESS, value="worldometers.info/world-population/canada-population/")]
    assert "not the Google results page" in dp.off_results_page(task, away)
    results = [dict(ADDRESS, value="google.com/search?q=population+of+Canada")]
    assert dp.off_results_page(task, results) is None
    assert dp.off_results_page("search YouTube for lofi music and play the first video", away) is None  # more to do
    assert dp.off_results_page("open Google Maps", away) is None  # not a search
    assert dp.off_results_page(task, []) is None  # no browser address


def test_a_folder_name_typed_and_never_committed_is_not_done():
    # Finder keeps "untitled folder" until Return: the typed name sat in its
    # field and the early done passed at p 0.95.
    task = "Make a new folder called Taxes in Documents"
    name = dict(role="AXTextField", title="ShrinkToFit Text Field", x=652, y=234, w=90, h=18)
    lines = [ran(1, "press", keys=["cmd", "shift", "n"]), ran(2, "el_type", dict(name), text="Taxes")]
    assert "still being edited" in dp.name_not_committed(task, lines)
    assert dp.name_not_committed(task, lines + [ran(3, "press", keys=["return"])]) is None
    assert dp.name_not_committed(task, [lines[0], ran(2, "el_type", dict(name), text="Taxes\n")]) is None
    assert dp.name_not_committed("make a new note called Groceries", lines) is None  # a title needs no Return
    assert "still being edited" in dp.contradicts(task, lines, None, acting_turn=2)


def test_only_typing_into_the_address_counts_for_a_go_to_task():
    task = "set the volume to 30%, then open 127.0.0.1:8080/about.html"
    volume = dict(role="AXTextField", title="Volume", x=100, y=100, w=40, h=20)
    assert dp.address_not_submitted(task, [ran(1, "el_type", dict(volume), text="30")]) is None
    after_click = [ran(1, "press", keys=["cmd", "l"]), ran(1, "click"), ran(2, "type", text="30")]
    assert dp.address_not_submitted(task, after_click) is None  # the click moved focus off the address
    field = dict(ADDRESS)
    assert dp.address_not_submitted(task, [ran(1, "el_type", field, text="127.0.0.1:8080/about.html")]) is not None


def _front(app):
    return SimpleNamespace(app=app, elements={})


def test_an_open_of_the_app_a_switch_task_asks_for_in_front_is_done():
    # multi-002: three early dones refused as "only opened an app"
    # while Notes, the app the task asked for, was in front.
    lines = [ran(1, "press", keys=("cmd", "tab")), ran(2, "open", text="Notes")]
    task = "Switch to Notes with Command Tab"
    assert dp.contradicts(task, lines, _front("Notes"), acting_turn=2) is None


@pytest.mark.parametrize(
    "task, front",
    [
        ("Switch to Notes with Command Tab", "Safari"),  # another app in front
        ("Switch to Notes and write a shopping list", "Notes"),  # more to do than the switch
        ("open calculator and add 2 and 2", "Calculator"),  # not a switch task
    ],
)
def test_other_opens_are_still_refused(task, front):
    app = "Notes" if "Notes" in task else "Calculator"
    lines = [ran(1, "open", text=app)]
    assert dp.contradicts(task, lines, _front(front), acting_turn=1) == "the last turn only opened an app"


@pytest.mark.parametrize(
    "task, apps, want",
    [
        ("Switch to Notes with Command Tab", ["Notes"], True),
        ("bring Safari to the front", ["Safari"], True),
        ("go back to Mail", ["Mail"], True),
        ("Switch to dark mode", ["System Settings"], False),
        ("Switch to Notes and write a list", ["Notes"], False),
        ("Switch to Notes", [], False),
        ("go back in Safari", ["Safari"], False),  # navigation inside the app
        ("switch tabs in Chrome", ["Google Chrome"], False),
        ("switch to the next tab in Chrome", ["Google Chrome"], False),
        ("go to the previous page in Safari", ["Safari"], False),
        ("switch to the Notes window", ["Notes"], False),
        ("bring Safari to the front with cmd+tab", ["Safari"], True),
    ],
)
def test_app_switch_task(task, apps, want):
    assert dp.app_switch_task(task, apps) is want
