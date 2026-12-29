"""Hands-free end of speech on real pauses, and the early run next to a fan.

People reading or thinking aloud pause between phrases for longer than the
VAD's 500 ms hangover; on recorded speech a fixed hangover ended 8 of 16
requests before their end (README: Voice that stays on your Mac). The adaptive hangover grows with
what was already said. The early transcription (audio/early.py) used to stay
deaf next to a fan that was louder than its voice floor from the first window.
"""

from __future__ import annotations

import asyncio
import math
import random

import pytest

from freefall.audio.early import EarlyTranscriber
from freefall.audio.endpoint import looks_finished
from freefall.audio.vad import EnergyVAD
from freefall.audio.voice import VoicePipeline

RATE = 16000
STEP = RATE * 2 * 20 // 1000


def tone(seconds: float, dbfs: float = -20.0, hz: int = 220) -> bytes:
    amp = 32768 * 10 ** (dbfs / 20) * math.sqrt(2)
    return b"".join(
        int(amp * math.sin(2 * math.pi * hz * i / RATE)).to_bytes(2, "little", signed=True)
        for i in range(int(seconds * RATE))
    )


def quiet(seconds: float) -> bytes:
    return b"\0\0" * int(seconds * RATE)


def ends(vad: EnergyVAD, pcm: bytes) -> list[float]:
    out = []
    for i in range(0, len(pcm), STEP):
        out += [ev.t for ev in vad.feed(pcm[i : i + STEP], emit_speech=False) if ev.kind == "end"]
    return out


def test_the_default_vad_still_ends_after_500_ms():
    assert ends(EnergyVAD(), quiet(0.2) + tone(3.0) + quiet(0.6) + tone(1.0) + quiet(1.0)) != []
    first = ends(EnergyVAD(), quiet(0.2) + tone(3.0) + quiet(0.6) + tone(1.0) + quiet(1.0))[0]
    assert first < 3.9  # cut at the pause


def test_a_long_request_keeps_listening_through_a_phrase_pause():
    vad = EnergyVAD(hangover_per_s_ms=800, max_hangover_ms=2500)
    got = ends(vad, quiet(0.2) + tone(3.0) + quiet(1.2) + tone(1.0) + quiet(3.0))
    assert len(got) == 1 and got[0] > 5.4  # one utterance, ended after the second phrase


def test_a_short_command_ends_soon_and_nothing_waits_past_the_cap():
    vad = EnergyVAD(hangover_per_s_ms=800, max_hangover_ms=2500)
    (end,) = ends(vad, quiet(0.2) + tone(0.6) + quiet(2.0))
    assert end - 0.8 < 1.1  # 500 ms + 800 ms/s x 0.6 s, plus a chunk
    vad = EnergyVAD(hangover_per_s_ms=800, max_hangover_ms=2500)
    (end,) = ends(vad, quiet(0.2) + tone(8.0) + quiet(4.0))
    assert 2.4 <= end - 8.2 <= 2.6


@pytest.mark.parametrize(
    "verdict, short_end",
    [(True, True), (False, False), (None, False)],
)
def test_the_end_check_ends_a_short_finished_request_or_waits(verdict, short_end):
    asked = []

    def check(utterance: bytes):
        asked.append(len(utterance))
        return verdict

    vad = EnergyVAD(hangover_per_s_ms=800, max_hangover_ms=2500, end_check=check)
    (end,) = ends(vad, quiet(0.2) + tone(1.0) + quiet(3.0))
    assert asked
    if short_end:
        assert end - 1.2 < 0.6  # at the 500 ms hangover
    elif verdict is False:
        assert end - 1.2 >= 2.4  # unfinished: the longest wait
    else:
        assert 1.2 < end - 1.2 < 1.4  # not known: the adaptive wait


@pytest.mark.parametrize(
    "text, lang, finished",
    [
        ("Scroll down.", "en", True),
        ("open the find bar", "en", True),
        ("Search for Jev,", "en", False),
        ("Open Notes and", "en", False),
        ("type hello into the", "en", False),
        ("Ouvre les notes et", "fr", False),
        ("Pouvez-vous me suivre ?", "fr", True),
        ("Je vais à l'", "fr", False),
        ("Wait...", "en", False),
        ("", "en", False),
        ("[BLANK_AUDIO]", "en", False),
    ],
)
def test_looks_finished(text, lang, finished):
    assert looks_finished(text, lang) is finished


# ------------------------------------------------------------ early next to a fan
class Instant:
    name = "instant"

    def __init__(self):
        self.calls = []

    async def transcribe(self, pcm, rate):
        self.calls.append(len(pcm))
        return "open the find bar"


def fan(seconds: float, dbfs: float, seed: int = 3) -> list[float]:
    rnd = random.Random(seed)
    out, x = [], 0.0
    for _ in range(int(seconds * RATE)):
        x = 0.98 * x + rnd.gauss(0, 1)
        out.append(x)
    rms = math.sqrt(sum(v * v for v in out) / len(out))
    amp = 32768 * 10 ** (dbfs / 20)
    return [amp * v / rms for v in out]


def mixed(speech: bytes, noise: list[float]) -> bytes:
    s = [int.from_bytes(speech[i : i + 2], "little", signed=True) for i in range(0, len(speech), 2)]
    return b"".join(
        max(-32768, min(32767, int(a + b))).to_bytes(2, "little", signed=True) for a, b in zip(s, noise, strict=True)
    )


def run_early(pcm: bytes, room_lead_ms: int = 300) -> tuple[int, str | None]:
    async def go():
        early = EarlyTranscriber(Instant(), RATE, room_lead_ms=room_lead_ms)
        audio = bytearray()
        for i in range(0, len(pcm), STEP):
            audio.extend(pcm[i : i + STEP])
            early.feed(pcm[i : i + STEP], audio)
            await asyncio.sleep(0)
        return early.stats.started, await early.take()

    return asyncio.run(go())


def test_the_early_run_starts_next_to_a_fan_heard_before_the_words():
    speech = quiet(0.4) + tone(1.2, -22) + quiet(0.9)
    started, text = run_early(mixed(speech, fan(2.5, -38)))
    assert started >= 1 and text == "open the find bar"


def test_a_word_after_the_pause_still_drops_it_next_to_a_fan():
    speech = quiet(0.4) + tone(1.0, -22) + quiet(1.0) + tone(0.3, -26) + quiet(0.1)
    started, text = run_early(mixed(speech, fan(2.8, -38)))
    assert started >= 1 and text is None


def test_a_request_with_no_lead_learns_no_room():
    # Speech from the first window: the steady lead is the voice, never the room.
    early = EarlyTranscriber(Instant(), RATE, room_lead_ms=300)
    pcm = tone(1.0, -22) + tone(0.5, -10) + quiet(0.5)
    for i in range(0, len(pcm), STEP):
        early.feed(pcm[i : i + STEP], pcm[: i + STEP])
    assert early._room_db is None


def test_a_quiet_room_is_left_to_the_old_floor():
    early = EarlyTranscriber(Instant(), RATE, room_lead_ms=300)
    pcm = mixed(quiet(0.5) + tone(1.0, -22) + quiet(0.5), fan(2.0, -60))
    for i in range(0, len(pcm), STEP):
        early.feed(pcm[i : i + STEP], pcm[: i + STEP])
    assert early._room_db is None  # under min_db: the floor learns it from quiet windows


def test_room_learning_is_off_by_default_as_on_main():
    # Push to talk and run --voice both build the early run with the default.
    speech = quiet(0.4) + tone(1.2, -22) + quiet(0.9)
    started, text = run_early(mixed(speech, fan(2.5, -38)), room_lead_ms=0)
    assert EarlyTranscriber(Instant(), RATE).room_lead_ms == 0
    assert VoicePipeline(Instant(), None).early_room_lead_ms == 0
    assert started == 0 and text is None  # the fan hides the pause, as on main


@pytest.mark.parametrize("mode, per_s", [("adaptive", 800.0), ("fixed", 0.0)])
def test_voice_hangover_flag_picks_the_end(mode, per_s):
    from freefall.cli import _config_from_args, _hangover_per_s_ms, build_parser

    args = build_parser().parse_args(["run", "--voice", "--voice-hangover", mode])
    cfg = _config_from_args(args)
    assert cfg.voice_hangover == mode
    assert _hangover_per_s_ms(cfg) == per_s
    # A 0.6 s pause after 3 s of speech: the old end cuts there, adaptive waits.
    cut = ends(EnergyVAD(rate=RATE, hangover_per_s_ms=per_s), quiet(0.2) + tone(3.0) + quiet(0.6) + tone(1.0))
    assert bool(cut) is (mode == "fixed")


def test_voice_hangover_config_is_checked(monkeypatch):
    from freefall.config import ConfigError, load_config

    assert load_config(overrides={}).voice_hangover == "adaptive"
    monkeypatch.setenv("FREEFALL_VOICE_HANGOVER", " Fixed ")
    assert load_config(overrides={}).voice_hangover == "fixed"
    monkeypatch.setenv("FREEFALL_VOICE_HANGOVER", "long")
    with pytest.raises(ConfigError, match="voice_hangover must be adaptive or fixed"):
        load_config(overrides={})
