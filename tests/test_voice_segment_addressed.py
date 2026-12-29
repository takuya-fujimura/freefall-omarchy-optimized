"""The adaptive end keeps an utterance open across a 1.5 s pause, so a TV or
another person speaking soon after the user lands in it. Words after a pause
are judged as a continuation of the request they follow (both texts in one
question) and dropped when they are not the user continuing it."""

import asyncio
import sys
from types import SimpleNamespace

import pytest

from freefall.audio import VoicePipeline
from freefall.decide.base import Answer

RATE = 16_000
CHUNK = 1600  # 100 ms
USER = b"\x40\x1f" * CHUNK  # the user's voice
OTHER = b"\x00\x10" * CHUNK  # the TV or a second person
MORE = b"\x00\x18" * CHUNK  # the user again, after a pause
QUIET = bytes(2 * CHUNK)
COMMAND = "open my notes app please"
SHORT = "open Safari"
TV = "and now the weather for tomorrow"
NAMED = "named draft"
PREFIX = "Heard after a pause: "


def run(chunk_list, *, user=COMMAND, fire=False, addressed, continues=lambda request, added: 0.95, fail=()):
    """Feed the chunks; the fake decider answers addressed_to_agent with
    addressed(text) and continues_request with continues(request, added).
    fail: (question name, text or added words) pairs that time out."""
    asked = []

    async def go():
        intents, finals = [], []

        async def transcribe(pcm, rate):
            await asyncio.sleep(0)
            parts = [(USER, user), (OTHER, TV), (MORE, NAMED)]
            return " ".join(text for voice, text in parts if voice[:4] in pcm)

        async def decide(questions, *, text):
            names = [q.name for q in questions]
            if "continues_request" in names:
                request, added = text.removeprefix("Request: ").split("\n" + PREFIX)
                asked.append(("continues_request", request, added))
                if ("continues_request", added) in fail:
                    raise TimeoutError
                p = continues(request, added)
            else:
                asked.append(("addressed_to_agent", text))
                if ("addressed_to_agent", text) in fail:
                    raise TimeoutError
                p = addressed(text)
            return [Answer(q.name, q.kind, probability=p) for q in questions]

        async def chunks():
            for pcm in chunk_list:
                yield pcm, RATE
                await asyncio.sleep(0.002)  # let partials finish

        pipe = VoicePipeline(
            SimpleNamespace(transcribe=transcribe),
            SimpleNamespace(decide=decide),
            partial_every_s=0,
            min_words_for_intent=4 if fire else 100,
            on_intent=intents.append,
            on_final=finals.append,
        )
        await pipe.run(chunks())
        return pipe, intents, finals

    pipe, intents, finals = asyncio.run(asyncio.wait_for(go(), 10))
    return pipe, intents, finals, asked


def command_then(voice):
    return [USER] * 20 + [QUIET] * 15 + [voice] * 10 + [QUIET] * 40


def not_tv(request, added):
    return 0.05 if added == TV else 0.95


@pytest.mark.parametrize("fire", [True, False], ids=["partial-fired", "no-partial"])
def test_unrelated_speech_after_a_pause_is_dropped(fire):
    # The merged text reads as addressed too: only the continuation check drops it.
    pipe, intents, finals, asked = run(command_then(OTHER), fire=fire, addressed=lambda t: 0.95, continues=not_tv)
    assert finals == intents == [COMMAND]
    assert ("continues_request", COMMAND, TV) in asked
    assert [e.text for e in pipe.events if e.kind == "final"] == [COMMAND]
    assert not pipe.had_final_decision_failure


def test_the_users_own_words_after_a_pause_are_kept():
    # "named draft" alone does not read as addressed; as a continuation it does.
    pipe, intents, finals, asked = run(
        command_then(MORE), addressed=lambda t: 0.15 if t == NAMED else 0.95, continues=not_tv
    )
    assert finals == [f"{COMMAND} {NAMED}"]
    assert ("continues_request", COMMAND, NAMED) in asked


def test_a_failed_continuation_check_keeps_the_words():
    pipe, intents, finals, asked = run(
        command_then(OTHER), addressed=lambda t: 0.95, continues=not_tv, fail={("continues_request", TV)}
    )
    assert finals == [f"{COMMAND} {TV}"]
    assert pipe.had_final_decision_failure


def test_speech_before_the_request_is_judged_alone():
    # The TV first, then the user: nothing kept yet, so each is judged alone.
    pipe, intents, finals, asked = run(
        [OTHER] * 20 + [QUIET] * 15 + [USER] * 10 + [QUIET] * 40, addressed=lambda t: 0.05 if t == TV else 0.95
    )
    assert finals == [COMMAND]
    assert ("addressed_to_agent", COMMAND) in asked  # nothing kept before it: judged alone


def test_a_single_segment_is_judged_whole_as_before():
    pipe, intents, finals, asked = run([USER] * 20 + [QUIET] * 40, addressed=lambda t: 0.95)
    assert asked == [("addressed_to_agent", COMMAND)]
    assert finals == [COMMAND]


def test_a_partial_across_a_pause_never_fires():
    # "open Safari" is under min_words_for_intent; the TV's words after the
    # pause push the partial over it, and the merged text reads as addressed.
    pipe, intents, finals, asked = run(
        [USER] * 15 + [QUIET] * 15 + [OTHER] * 10 + [QUIET] * 40,  # 1.5 s spoken: a 1.7 s wait
        user=SHORT,
        fire=True,
        addressed=lambda t: 0.95 if t in (SHORT, f"{SHORT} {TV}") else 0.05,
        continues=not_tv,
    )
    assert intents == finals == [SHORT]
    assert not [e for e in pipe.events if e.kind == "intent"]


def test_an_earlier_decision_failure_does_not_mark_a_later_utterance():
    # First utterance: the continuation check fails on the TV (kept, flag set).
    # Second: "named draft" twice across a pause, judged not addressed: it is
    # ignored as not addressed, not as a failure (p None).
    pipe, intents, finals, asked = run(
        command_then(OTHER) + [MORE] * 20 + [QUIET] * 15 + [MORE] * 10 + [QUIET] * 40,
        addressed=lambda t: 0.05 if t == NAMED else 0.95,
        continues=not_tv,
        fail={("continues_request", TV)},
    )
    assert finals == [f"{COMMAND} {TV}"]
    assert pipe.had_final_decision_failure  # the session still reports the first
    assert [e.probability for e in pipe.events if e.kind == "ignored"] == [0.05]


def test_background_speech_is_judged_whole_first():
    # A read book: "What are you doing here?" alone reads as addressed, the
    # whole ("... He asked.") does not. Ignored as a whole, as without pauses.
    pipe, intents, finals, asked = run(command_then(OTHER), addressed=lambda t: 0.95 if t == COMMAND else 0.01)
    assert finals == intents == []
    assert asked == [("addressed_to_agent", f"{COMMAND} {TV}")]


@pytest.mark.parametrize(
    "words",
    [
        "No, the second one.",
        "Wait, the other one",
        "Non, l'autre.",
        "actually the blue one",
        "then press Search.",
        "puis valide.",
    ],
)
def test_a_correction_after_a_pause_is_kept_at_a_lower_floor(words, monkeypatch):
    # 0.15 drops any other continuation (under 0.3); a correction or next step keeps from 0.1.
    monkeypatch.setattr(sys.modules[__name__], "NAMED", words)  # the user's words after the pause
    pipe, intents, finals, asked = run(
        command_then(MORE), addressed=lambda t: 0.95 if t.startswith(COMMAND) else 0.05, continues=lambda r, a: 0.15
    )
    assert finals == [f"{COMMAND} {words}"]
    assert ("continues_request", COMMAND, words) in asked


def test_a_keep_word_line_the_check_scores_near_0_is_dropped(monkeypatch):
    # A TV after "Open my mail": "then send it to everyone" starts with a keep
    # word but is still judged, and dropped.
    monkeypatch.setattr(sys.modules[__name__], "NAMED", "then send it to everyone")
    pipe, intents, finals, asked = run(command_then(MORE), addressed=lambda t: 0.95, continues=lambda r, a: 0.02)
    assert finals == intents == [COMMAND]


def test_a_keep_word_line_whose_check_fails_is_kept(monkeypatch):
    monkeypatch.setattr(sys.modules[__name__], "NAMED", "then press Search.")
    pipe, intents, finals, asked = run(
        command_then(MORE), addressed=lambda t: 0.95, fail={("continues_request", "then press Search.")}
    )
    assert finals == [f"{COMMAND} then press Search."]
    assert pipe.had_final_decision_failure


def test_a_stop_cancels_every_pending_check():
    started, cancelled = [], []

    async def decide(questions, *, text):
        started.append(text)
        try:
            await asyncio.Future()
        except asyncio.CancelledError:
            cancelled.append(text)
            raise

    async def go():
        async def transcribe(pcm, rate):
            return " ".join(t for v, t in [(USER, COMMAND), (MORE, NAMED)] if v[:4] in pcm)

        async def chunks():
            for pcm in command_then(MORE):
                yield pcm, RATE

        pipe = VoicePipeline(
            SimpleNamespace(transcribe=transcribe), SimpleNamespace(decide=decide), partial_every_s=100
        )
        task = asyncio.create_task(pipe.run(chunks()))
        while len(started) < 5:  # the whole text, 2 alone, 2 continuation samples
            await asyncio.sleep(0)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        await asyncio.sleep(0)

    asyncio.run(asyncio.wait_for(go(), 10))
    assert len(started) == 5
    assert sorted(cancelled) == sorted(started)


def test_the_checks_after_a_pause_run_at_once():
    # The whole text, the first segment alone, the second alone and as a
    # continuation (2 samples): 5 calls in flight together, or this never
    # finishes.
    inflight = []
    gate = asyncio.Event()

    async def decide(questions, *, text):
        inflight.append(text)
        if len(inflight) >= 5:
            gate.set()
        await gate.wait()
        return [Answer(q.name, q.kind, probability=0.95) for q in questions]

    async def go():
        finals = []

        async def transcribe(pcm, rate):
            return " ".join(t for v, t in [(USER, COMMAND), (MORE, NAMED)] if v[:4] in pcm)

        async def chunks():
            for pcm in command_then(MORE):
                yield pcm, RATE

        pipe = VoicePipeline(
            SimpleNamespace(transcribe=transcribe),
            SimpleNamespace(decide=decide),
            partial_every_s=100,
            on_final=finals.append,
        )
        await pipe.run(chunks())
        return finals

    assert asyncio.run(asyncio.wait_for(go(), 10)) == [f"{COMMAND} {NAMED}"]
    assert len(inflight) == 5


def test_one_low_continuation_sample_does_not_drop_the_users_words():
    samples = iter([0.05, 0.95])
    pipe, intents, finals, asked = run(
        command_then(MORE), addressed=lambda t: 0.95, continues=lambda request, added: next(samples)
    )
    assert finals == [f"{COMMAND} {NAMED}"]
    assert [a for a in asked if a[0] == "continues_request"] == [("continues_request", COMMAND, NAMED)] * 2


def test_the_final_reports_the_words_joined_after_a_pause():
    # The brain asks before an act only these words named (loop.add_utterance).
    pipe, intents, finals, asked = run(command_then(MORE), addressed=lambda t: 0.95)
    assert finals == [f"{COMMAND} {NAMED}"] and pipe.joined == (COMMAND, NAMED)
    pipe, intents, finals, asked = run([USER] * 20 + [QUIET] * 40, addressed=lambda t: 0.95)
    assert finals == [COMMAND] and pipe.joined is None
