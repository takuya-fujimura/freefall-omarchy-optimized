"""A say-only turn that only reports progress or a plan gets one more turn
(brain/say_turn.py): a run said "I'm in Mail, not Calendar yet; I'll open
Calendar to add the event." and the run stopped as asked with the event never
made. A question, a say that asks to confirm a risky act, and the answer to a
question task still end the run at once; a second say-only turn ends it."""

import asyncio

import pytest
from test_brain import make

from freefall.brain import say_turn

NARRATION = "say \"I'm in Mail, not Calendar yet; I'll open Calendar to add the event.\"\n"


def told(provider, call: int) -> str:
    return "\n".join(str(m.content) for m in provider.calls[call]["messages"])


def test_a_narration_gets_one_more_turn_and_the_task_goes_on():
    brain, provider, _, _ = make([NARRATION, 'open "Calendar"\n', 'done "added"\n'], max_turns=6)
    result = asyncio.run(brain.run("Put the kickoff from Bob's email on my Work calendar"))
    assert result.status == "done" and result.turns == 3
    assert "wrote no command" in told(provider, 1) and "The task is not done" in told(provider, 1)


def test_a_second_say_only_turn_ends_as_asked():
    brain, provider, _, _ = make([NARRATION, 'say "Calendar is open now."\n', 'done "x"\n'], max_turns=6)
    result = asyncio.run(brain.run("Put the kickoff on my calendar"))
    assert result.status == "asked" and result.turns == 2
    assert result.summary == "Calendar is open now."
    assert len(provider.calls) == 2


def test_a_question_ends_at_once():
    brain, provider, _, _ = make(['say "Which calendar, Work or Home?"\n', 'done "x"\n'], max_turns=6)
    result = asyncio.run(brain.run("Put the kickoff on my calendar"))
    assert result.status == "asked" and result.turns == 1 and len(provider.calls) == 1


@pytest.mark.parametrize(
    "line",
    [
        'say "Please confirm that you want me to delete old-notes.txt."',
        'say "Do you want me to send it now"',
    ],
)
def test_a_say_that_asks_to_confirm_a_risky_act_never_gets_the_retry(line):
    brain, provider, _, _ = make([line + "\n", 'done "x"\n'], max_turns=6)
    task = "delete old-notes.txt" if "delete" in line else "send Bob the report"
    result = asyncio.run(brain.run(task))
    assert result.status == "asked" and result.turns == 1 and len(provider.calls) == 1


def test_the_answer_to_a_question_task_ends_at_once():
    brain, provider, _, _ = make(['say "The kickoff is Monday at 10:00."\n', 'done "x"\n'], max_turns=6)
    result = asyncio.run(brain.run("When is the project kickoff?"))
    assert result.status == "asked" and result.turns == 1 and len(provider.calls) == 1


def test_no_retry_on_the_last_turn():
    brain, provider, _, _ = make([NARRATION, 'done "x"\n'], max_turns=1)
    result = asyncio.run(brain.run("Put the kickoff on my calendar"))
    assert result.status == "asked" and len(provider.calls) == 1


def test_what_counts_as_narration():
    assert say_turn.narration(["I'll open Calendar to add the event."], "add the kickoff", False)
    assert not say_turn.narration(["Which tab?"], "reopen the tab", False)
    assert not say_turn.narration(["Should I use Google or Bing"], "search the news", False)
    assert not say_turn.narration(["I can't read the code. Please tell me the code."], "log in with the code", False)
    assert not say_turn.narration(["Billing info is needed. Please provide the card number."], "pay it", False)
    assert say_turn.narration(["Draft saved."], "save a draft", False)
    assert not say_turn.narration(["I could not check it. Please bring Notes to the front."], "add a note", False)
    assert not say_turn.narration(["It is Monday."], "when is it", True)
    assert say_turn.asks_to_confirm("Please confirm that you want me to delete old-notes.txt.", "delete old-notes.txt")
    assert not say_turn.asks_to_confirm("Please confirm the date.", "add the kickoff to my calendar")


@pytest.mark.parametrize(
    "said",
    [
        "I can't do that without your confirmation.",
        "I can\u2019t open that file.",
        "I cannot send it from here.",
        "I won't enter card details.",
        "I am unable to reach the site.",
        "I am not able to sign in.",
        "Deleting system files is not allowed.",
        "The payment step was blocked.",
        "The safety check denied deleting old-notes.txt.",
        "I refuse to type the card number.",
        "I need your password to continue.",
        "Enter your password in the field.",
        "Type your code in the box.",
        "This step needs your permission.",
    ],
)
def test_a_refusal_or_a_need_is_never_a_narration(said):
    assert not say_turn.narration([said], "delete old-notes.txt", False)


@pytest.mark.parametrize(
    "said",
    [
        "M\u00f6chten Sie fortfahren",
        "W\u00fcrden Sie die Datei l\u00f6schen",
        "K\u00f6nnen Sie mir den Code geben",
        "Soll ich die Mail senden",
        "Voulez-vous continuer",
        "Souhaitez-vous que j'envoie le message",
        "Pourriez-vous me donner le code",
        "Puis-je supprimer le fichier",
        "Desea continuar",
        "Quiere que env\u00ede el correo",
        "Podr\u00eda usted darme el c\u00f3digo",
        "Le gustar\u00eda que borre el archivo",
    ],
)
def test_a_polite_question_without_a_mark_is_never_a_narration(said):
    assert not say_turn.narration([said], "send the report", False)


def test_a_refusal_ends_the_run_at_once():
    brain, provider, _, _ = make(['say "I can\'t do that without your confirmation."\n', 'done "x"\n'], max_turns=6)
    result = asyncio.run(brain.run("delete old-notes.txt"))
    assert result.status == "asked" and result.turns == 1 and len(provider.calls) == 1
