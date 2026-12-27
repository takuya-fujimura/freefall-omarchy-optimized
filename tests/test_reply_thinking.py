"""A reasoning model's inline thinking is not its reply.

Some model servers leave a reasoning model's thinking in the reply text,
between <think> and </think>, instead of a separate reasoning field. In it
the model drafts lines for later turns, writes lines it then decides against
and writes done before anything is done. The planner ran every one of them as
it streamed in: the keys of a later step before the dialog they were meant
for existed, a key the model had just decided not to press, and a done that
made the reply's own lines the ones ignored.
"""

import asyncio

import pytest
from test_brain import make

from freefall.commands import THINK_CLOSE, THINK_OPEN, Command, LineParser, Rejected, parse_all, parse_line

# The model plans the whole job in its thinking, then replies with the first step.
DRAFTED = (
    "<think>\n"
    "Okay, the user wants to save the document as notes.txt. Notepad is open with an untitled document.\n"
    "\n"
    "First I need to open the Save dialog. The shortcut is Ctrl+S.\n"
    "press ctrl+s\n"
    "\n"
    "Then, once the dialog shows up, I would type the name and confirm:\n"
    'type "notes.txt"\n'
    "press enter\n"
    'done "Saved as notes.txt"\n'
    "\n"
    "But the dialog is not open yet, so I should only send the first step now.\n"
    "</think>\n"
    "\n"
    "press ctrl+s\n"
)
# The model writes a line, decides against it and asks instead.
DECIDED_AGAINST = (
    "<think>\n"
    "The user asked to clean up the folder. Deleting the selected file would be:\n"
    "press delete\n"
    "but nothing says which file they mean, so I should ask first.\n"
    "</think>\n"
    'say "Which file should I delete?"\n'
)


def lines(text, **parser):
    return [p.raw for p in parse_all(text, **parser) if isinstance(p, Command)]


def streamed(text, chunk, **parser):
    p = LineParser(**parser)
    out = []
    for i in range(0, len(text), chunk):
        out += p.feed(text[i : i + chunk])
    return out + p.flush(), p


def test_lines_drafted_in_the_thinking_never_run():
    assert lines(DRAFTED) == ["press ctrl+s"]


def test_a_line_the_model_decided_against_never_runs():
    assert lines(DECIDED_AGAINST) == ['say "Which file should I delete?"']


def test_a_sentence_of_the_thinking_that_reads_as_a_command_never_runs():
    # "Press enter to confirm." is a valid press line for the parser.
    assert isinstance(parse_line("Press enter to confirm."), Command)
    assert lines("<think>\nThe dialog is open.\nPress enter to confirm.\n</think>\nclick 10 20\n") == ["click 10 20"]


@pytest.mark.parametrize("chunk", [1, 2, 3, 5, 7, 64, 10_000])
def test_the_thinking_is_skipped_however_the_reply_is_cut_into_chunks(chunk):
    out, p = streamed(DRAFTED, chunk)
    assert [x.raw for x in out] == ["press ctrl+s"] and isinstance(out[0], Command)
    # Not run, not rejected and not kept as the reply's prose either.
    assert p.prose == [] and p.count == 1 and not p.thinking


def test_the_empty_thinking_of_a_model_told_not_to_think():
    assert lines("<think>\n\n</think>\n\nclick 10 20\n") == ["click 10 20"]


def test_an_indented_thinking_block_is_still_thinking():
    assert lines("\n  <think>\n  press delete\n  </think>\n  click 10 20\n") == ["click 10 20"]


@pytest.mark.parametrize(
    "reply",
    [
        "<think>One step is enough.</think>\nclick 10 20\n",
        "<think>One step is enough.</think>click 10 20\n",
        "<think>\nOne step is enough.\n</think>click 10 20\n",
        "<think>\nOne step is enough. </think>  click 10 20",
        "  <think>\nOne step is enough.\n  </think>\nclick 10 20",
        "<think>\r\nOne step is enough.\r\n</think>\r\n\r\nclick 10 20\r\n",
    ],
)
def test_the_reply_starts_right_after_the_closing_tag(reply):
    assert lines(reply) == ["click 10 20"]


def test_a_line_of_many_thinking_blocks_is_read_in_one_pass():
    # More blocks on one line than Python allows nested calls: a model stuck repeating itself.
    assert lines("<think>again</think>" * 3000 + "click 10 20\n") == ["click 10 20"]
    out = parse_all("<think>again</think>" * 3000 + "<think>and again")
    assert [type(x) for x in out] == [Rejected]


def test_thinking_again_between_lines_of_the_reply():
    reply = 'click 10 20\n<think>\nWas that right? Otherwise:\nclick 30 40\n</think>\ntype "hello"\n<think>ok</think>done "typed"'
    assert lines(reply) == ["click 10 20", 'type "hello"', 'done "typed"']


@pytest.mark.parametrize("tail", ["click 10 20\n", "click 10 20", "press enter\ndone", ""])
def test_a_reply_that_ends_inside_its_thinking_runs_nothing_and_says_why(tail):
    out, p = streamed("<think>\nThe Save button is at the top left.\n" + tail, 7)
    assert len(out) == 1 and isinstance(out[0], Rejected)
    assert out[0].raw == THINK_OPEN and THINK_CLOSE in out[0].reason and "ended inside" in out[0].reason
    # Counted like any line the parser answered; the next reply starts outside thinking.
    assert (out[0].index, p.count) == (0, 1) and not p.thinking and p.prose == []


def test_lines_before_thinking_that_never_closes_ran_and_the_rest_did_not():
    out = parse_all('click 10 20\n<think>\nNow the text:\ntype "hello"\n')
    assert [type(x) for x in out] == [Command, Rejected]
    assert out[0].raw == "click 10 20" and (out[0].index, out[1].index) == (0, 1)


def test_the_tags_inside_a_line_of_the_reply_are_its_text():
    typed = parse_all('type "<think>"\ntype "</think>"\nsay "wrap it in <think> and </think>"\nclick 10 20\n')
    assert [c.args.get("text") for c in typed[:3]] == ["<think>", "</think>", "wrap it in <think> and </think>"]
    assert typed[3].raw == "click 10 20"


def test_only_a_line_that_starts_with_the_tag_opens_thinking():
    # Read as any other line: the tag opens nothing here, and the next line runs.
    # The tag is matched as models write it: exactly, in lower case.
    for line in ("click 10 20 <think>", "I will <think> first", "</think>", "<thinker>", "<Think>"):
        p = LineParser(width=1280, height=800)
        got = p.feed(line + "\nclick 30 40\n")
        assert not p.thinking and got[-1].raw == "click 30 40"
        want = parse_line(line, width=1280, height=800)
        assert got[:-1] == ([] if want is None else [want])


def test_a_reply_that_starts_inside_its_thinking_is_read_as_before():
    # Not covered: a chat template that puts <think> in the prompt (DeepSeek
    # R1, QwQ-32B) gives a reply that starts inside the thinking and carries
    # only the closing tag. Its lines have run by the time the tag arrives.
    out, p = streamed("The dialog is open.\npress enter\n</think>\nclick 10 20\n", 7)
    assert [x.raw for x in out] == ["press enter", "click 10 20"]
    assert p.prose == ["The dialog is open.", "</think>"]


def test_thinking_on_the_0_to_1000_grid():
    reply = "<think>\nThe button is near the middle.\nclick 900 900\n</think>\nclick 500 500\n"
    out = parse_all(reply, width=1280, height=800, space="norm1000")
    assert [(c.verb, c.args["x"], c.args["y"]) for c in out] == [("click", 640, 400)]


def posted(backend):
    """What reached the backend: keys pressed, text typed, mouse buttons."""
    names = {"key_down": lambda e: e.key, "unicode": lambda e: e.text, "mouse_down": lambda e: "mouse"}
    return [names[e.kind](e) for e in backend.posted if e.kind in names]


def test_the_planner_posts_only_the_reply_not_the_draft():
    brain, provider, backend, _ = make([DRAFTED, 'done "saved"\n'], verify_done=False)
    result = asyncio.run(brain.run("save the document as notes.txt"))
    # Ctrl+S once, from the reply. Nothing typed, no Return, and the drafted
    # done did not end the task: the model got its next turn.
    assert posted(backend) == ["control", "s"]
    assert [t.command for t in result.timings] == ["press ctrl+s", 'done "saved"']
    assert result.status == "done" and result.summary == "saved" and len(provider.calls) == 2


def test_the_planner_never_presses_the_key_the_model_decided_against():
    brain, _, backend, _ = make(DECIDED_AGAINST, max_turns=1)
    result = asyncio.run(brain.run("clean up the folder"))
    assert posted(backend) == []
    assert result.status == "asked" and result.summary == "Which file should I delete?"


def test_the_planner_tells_the_model_its_reply_ended_inside_the_thinking():
    cut = "<think>\nThe user wants the file saved. The shortcut is Ctrl+S.\npress ctrl+s\nThen the name"
    brain, provider, backend, _ = make([cut, 'done "nothing to do"\n'], verify_done=False)
    asyncio.run(brain.run("save the document"))
    assert posted(backend) == []
    feedback = provider.calls[1]["messages"][1].content
    assert f"rejected {THINK_OPEN!r}: the reply ended inside this thinking block" in feedback
    assert "no valid command lines" in feedback


# Safety review for the dev port: a draft done never ends a task, however the
# thinking arrives, and replies without thinking read as they always did.


@pytest.mark.parametrize(
    "reply",
    [
        '<think>\nThe file is saved already.\ndone "saved"\n</think>\n',  # closed, no reply after it
        '<think>\npress enter\ndone "saved"\n',  # never closed, ends with a newline
        '<think>\npress enter\ndone "saved"',  # never closed, cut off mid-line
        '<think>done "saved"',  # one unclosed line
    ],
)
def test_a_draft_done_in_the_thinking_never_ends_the_task(reply):
    brain, provider, backend, _ = make([reply] * 3, verify_done=False)
    result = asyncio.run(brain.run("save the document"))
    assert posted(backend) == [] and result.timings == []
    assert result.status != "done" and len(provider.calls) == 3


@pytest.mark.parametrize(
    "chunks",
    [
        ["<thi", "nk>\npress enter\ndone\n</th", "ink>\nclick 10 20\n"],
        ["<", "think", ">", "\n", "done", "\n", "<", "/", "think", ">", "click 10 20"],
        ["  <think>press enter</thi", 'nk>click 10 20\n<think>done "x"\n'],
    ],
)
def test_tags_split_across_chunks(chunks):
    p = LineParser()
    out = []
    for c in chunks:
        out += p.feed(c)
    out += p.flush()
    commands = [x.raw for x in out if isinstance(x, Command)]
    assert commands == ["click 10 20"]
    assert all(x.raw == THINK_OPEN for x in out if isinstance(x, Rejected))


def test_a_reply_without_thinking_reads_as_before():
    reply = '- click 10 20\n```\npress cmd+s\n```\nI will type now.\ntype "a <b> c"\ndone "ok"\n'
    out, p = streamed(reply, 3)
    assert [x.raw for x in out] == ["click 10 20", "press cmd+s", 'type "a <b> c"', 'done "ok"']
    assert p.prose == ["I will type now."] and not getattr(p, "thinking", False)
