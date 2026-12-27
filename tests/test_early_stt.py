"""Early transcription (audio/early.py): transcribe in the pause before push
to talk is released, and use it only when nothing was said after the pause."""

import asyncio
import json
import math

import pytest

from freefall.audio.early import EarlyTranscriber, early_enabled
from freefall.audio.voice import VoicePipeline
from freefall.config import Config
from test_server import HEADER, client, send, until

RATE = 24000


def voiced(ms, rate=RATE):
    # A square wave at about -18 dBFS: speech to any energy check.
    return b"\x00\x10\x00\xf0" * (rate * ms // 1000 // 2)


def quiet(ms, rate=RATE):
    return b"\x00\x00" * (rate * ms // 1000)


def tone(ms, dbfs, rate=RATE, hz=200):
    # A sine whose RMS is `dbfs` (200 Hz: whole periods in every 30 ms window).
    amp = 32768 * 10 ** (dbfs / 20) * math.sqrt(2)
    n = rate * ms // 1000
    return b"".join(
        int(amp * math.sin(2 * math.pi * hz * i / rate)).to_bytes(2, "little", signed=True) for i in range(n)
    )


class CountingSTT:
    name = "fake:counting"

    def __init__(self, text="search for jev", delay=0.0, fail=False):
        self.text, self.delay, self.fail = text, delay, fail
        self.calls: list[int] = []

    async def transcribe(self, pcm, rate):
        self.calls.append(len(pcm))
        await asyncio.sleep(self.delay)
        if self.fail:
            raise RuntimeError("STT HTTP 500")
        return self.text


def feed_all(early, *chunks):
    audio = bytearray()
    for c in chunks:
        # 20 ms pieces, the way a microphone delivers them.
        for i in range(0, len(c), RATE * 2 // 50):
            piece = c[i : i + RATE * 2 // 50]
            audio.extend(piece)
            early.feed(piece, audio)
    return bytes(audio)


def test_pause_then_release_uses_the_early_transcript():
    async def run():
        stt = CountingSTT()
        early = EarlyTranscriber(stt, RATE)
        speech = voiced(600)
        feed_all(early, speech, quiet(400))
        assert early.stats.started == 1
        assert await early.take() == "search for jev"
        # Transcribed once, as soon as the pause was long enough: the speech
        # and the 250 ms of quiet that showed the pause, not the rest.
        assert len(stt.calls) == 1
        assert len(speech) < stt.calls[0] < len(speech) + len(quiet(400))
        assert early.stats.used == 1

    asyncio.run(run())


def test_speaking_again_after_the_pause_discards_the_early_transcript():
    async def run():
        stt = CountingSTT()
        early = EarlyTranscriber(stt, RATE)
        feed_all(early, voiced(600), quiet(300), voiced(400))
        assert early.stats.started == 1 and early.stats.discarded == 1
        assert await early.take() is None

    asyncio.run(run())


@pytest.mark.parametrize("levels", [(-40,) * 6, (-45, -44, -43, -42, -41, -40)], ids=["steady", "rising"])
def test_a_soft_last_word_over_a_fan_drops_the_early_transcript(levels):
    """The reviewer's probe on #280: a fan at -48 dBFS, the request at -30, a
    pause, then its end reaching -40 at once or gradually. -40 is under the
    voice threshold the fan's floor sets (-36), but more than 6 dB above the
    fan, so the early transcript of everything before it must not be used."""

    async def run():
        stt = CountingSTT()
        early = EarlyTranscriber(stt, RATE)
        fan = lambda ms: tone(ms, -48, hz=120)  # noqa: E731
        last_word = b"".join(tone(100, db) for db in levels)
        audio = feed_all(early, fan(1000), tone(800, -30), fan(500), last_word, fan(400))
        assert len(audio) == 158_400
        assert early.stats.started >= 1 and early.stats.discarded >= 1
        assert await early.take() is None  # the caller transcribes all 158,400 bytes

    asyncio.run(run())


def test_the_fan_alone_after_the_pause_keeps_the_early_transcript():
    """The same room without the soft last word: the fan is quiet enough."""

    async def run():
        stt = CountingSTT()
        early = EarlyTranscriber(stt, RATE)
        fan = lambda ms: tone(ms, -48, hz=120)  # noqa: E731
        feed_all(early, fan(1000), tone(800, -30), fan(900))
        assert await early.take() == "search for jev"
        assert len(stt.calls) == 1

    asyncio.run(run())


def test_a_soft_last_word_in_a_quiet_room_drops_the_early_transcript():
    async def run():
        early = EarlyTranscriber(CountingSTT(), RATE)
        feed_all(early, quiet(300), tone(800, -30), quiet(400), tone(500, -50), quiet(300))
        assert await early.take() is None

    asyncio.run(run())


def test_a_second_pause_starts_a_new_early_run():
    async def run():
        stt = CountingSTT()
        early = EarlyTranscriber(stt, RATE)
        feed_all(early, voiced(500), quiet(300))
        await asyncio.sleep(0.01)  # the first run finishes
        feed_all(early, voiced(400), quiet(300))
        assert early.stats.started == 2
        assert await early.take() == "search for jev"

    asyncio.run(run())


def test_silence_alone_never_starts_a_transcription():
    async def run():
        stt = CountingSTT()
        early = EarlyTranscriber(stt, RATE)
        feed_all(early, quiet(2000))
        assert await early.take() is None
        assert stt.calls == []

    asyncio.run(run())


def test_a_failed_early_run_falls_back_to_the_full_transcription():
    async def run():
        early = EarlyTranscriber(CountingSTT(fail=True), RATE)
        feed_all(early, voiced(500), quiet(300))
        assert await early.take() is None

    asyncio.run(run())


def test_no_event_loop_means_no_early_run():
    early = EarlyTranscriber(CountingSTT(), RATE)
    feed_all(early, voiced(500), quiet(300))
    assert early.stats.started == 0


@pytest.mark.parametrize(
    "stt,mode,expected",
    [
        ("openai:gpt-4o-mini-transcribe", "auto", False),
        ("whisper-local", "auto", True),
        ("whisper:small", "auto", True),
        ("openai:gpt-4o-mini-transcribe", "on", True),
        ("whisper-local", "off", False),
    ],
)
def test_auto_is_on_only_when_speech_stays_on_this_computer(stt, mode, expected):
    assert early_enabled(Config(stt=stt, stt_early=mode)) is expected


def test_an_unknown_setting_is_an_error():
    with pytest.raises(ValueError):
        early_enabled(Config(stt_early="sometimes"))


def test_an_unknown_setting_is_a_config_error_naming_the_choices(monkeypatch):
    from freefall.config import ConfigError, load_config

    monkeypatch.setenv("FREEFALL_STT_EARLY", "sometimes")
    with pytest.raises(ConfigError, match="stt_early must be auto, on or off"):
        load_config(overrides={})
    monkeypatch.setenv("FREEFALL_STT_EARLY", " ON ")
    assert load_config(overrides={}).stt_early == "on"


def test_push_to_talk_is_transcribed_once_when_the_release_comes_after_a_pause(monkeypatch):
    stt = CountingSTT(delay=0.05)
    monkeypatch.setattr("freefall.server.session.make_stt", lambda *a, **kw: stt)

    async def run():
        async with client() as (ws, s):
            s.cfg.stt_early = "on"
            seq = 1
            for chunk in (voiced(600), quiet(400)):
                for i in range(0, len(chunk), 960):
                    await ws.send(HEADER.pack(2, 0, seq) + chunk[i : i + 960])
                    seq += 1
            await asyncio.sleep(0.1)  # the early run finishes before the keys are released
            await send(ws, "input.audio.end")
            await until(ws, "task.updated", title="search for jev")

    asyncio.run(run())
    assert len(stt.calls) == 1, stt.calls


def test_push_to_talk_that_continues_after_a_pause_is_transcribed_in_full(monkeypatch):
    stt = CountingSTT()
    monkeypatch.setattr("freefall.server.session.make_stt", lambda *a, **kw: stt)

    async def run():
        async with client() as (ws, s):
            s.cfg.stt_early = "on"
            seq = 1
            total = 0
            for chunk in (voiced(500), quiet(300), voiced(400)):
                total += len(chunk)
                for i in range(0, len(chunk), 960):
                    await ws.send(HEADER.pack(2, 0, seq) + chunk[i : i + 960])
                    seq += 1
            await send(ws, "input.audio.end")
            await until(ws, "task.updated", title="search for jev")
            return total

    total = asyncio.run(run())
    # The early run, then the whole recording.
    assert len(stt.calls) == 2 and stt.calls[-1] == total, stt.calls


def test_early_transcription_is_off_for_cloud_speech_by_default(monkeypatch):
    stt = CountingSTT()
    monkeypatch.setattr("freefall.server.session.make_stt", lambda *a, **kw: stt)

    async def run():
        async with client() as (ws, s):
            assert s.cfg.stt_early == "auto"  # stt is fake:search, not local
            seq = 1
            for chunk in (voiced(500), quiet(400)):
                for i in range(0, len(chunk), 960):
                    await ws.send(HEADER.pack(2, 0, seq) + chunk[i : i + 960])
                    seq += 1
            await send(ws, "input.audio.end")
            await until(ws, "task.updated", title="search for jev")

    asyncio.run(run())
    assert len(stt.calls) == 1 and stt.calls[0] == len(voiced(500)) + len(quiet(400))


def test_voice_pipeline_transcribes_the_final_during_the_hangover():
    async def run():
        stt = CountingSTT(delay=0.0)
        finals = []
        pipe = VoicePipeline(stt, None, partial_every_s=60, on_final=finals.append, early=True)

        async def chunks():
            for c in (quiet(200, 16000), voiced(700, 16000), quiet(900, 16000)):
                for i in range(0, len(c), 640):
                    yield c[i : i + 640], 16000
                    await asyncio.sleep(0)

        await pipe.run(chunks())
        return stt, finals

    stt, finals = asyncio.run(run())
    assert finals == ["search for jev"]
    # One run, started in the pause before the VAD's 500 ms hangover closed
    # the utterance; the final did not transcribe again.
    assert len(stt.calls) == 1, stt.calls


def test_nothing_is_planned_or_run_before_push_to_talk_is_released(monkeypatch):
    """The early transcript is ready while the talk keys are still held, but
    it only waits: no task, no plan, no command and no confirmation reaches
    the client until input.audio.end, and none if the recording is dropped."""
    stt = CountingSTT(text="click the send button")
    monkeypatch.setattr("freefall.server.session.make_stt", lambda *a, **kw: stt)

    async def run():
        async with client() as (ws, s):
            s.cfg.stt_early = "on"
            seq = 1
            for chunk in (voiced(600), quiet(400)):
                for i in range(0, len(chunk), 960):
                    await ws.send(HEADER.pack(2, 0, seq) + chunk[i : i + 960])
                    seq += 1
            await asyncio.sleep(0.2)  # the early transcript is long done
            seen = []
            while True:
                try:
                    seen.append(json.loads(await asyncio.wait_for(ws.recv(), 0.2))["type"])
                except TimeoutError:
                    break
            acting = {"task.updated", "computer.commands", "confirm.request", "computer.label.updated"}
            assert not acting & set(seen), seen
            assert len(stt.calls) == 1 and s.early is not None and s.early._task.done()
            assert s.job is None and s.transcription is None and not s.tasks.list()
            # Released: now, and only now, the request starts.
            await send(ws, "input.audio.end")
            await until(ws, "task.updated", title="click the send button")
            assert len(stt.calls) == 1

    asyncio.run(run())


def test_a_dropped_recording_never_uses_its_early_transcript(monkeypatch):
    stt = CountingSTT(text="delete everything")
    monkeypatch.setattr("freefall.server.session.make_stt", lambda *a, **kw: stt)

    async def run():
        async with client() as (ws, s):
            s.cfg.stt_early = "on"
            seq = 1
            for chunk in (voiced(600), quiet(400)):
                for i in range(0, len(chunk), 960):
                    await ws.send(HEADER.pack(2, 0, seq) + chunk[i : i + 960])
                    seq += 1
            await asyncio.sleep(0.1)
            await s.stop()  # Esc while the keys are held: the recording is dropped
            assert s.early is None and not s.audio
            await send(ws, "input.audio.end")
            assert (await until(ws, "error"))["code"] == "audio_empty"
            assert not s.tasks.list()

    asyncio.run(run())


# The recording can end on a fraction of a 30 ms window feed() never judged.
# take() must judge that rest, or a final short word said after the snapshot is
# transcribed from a stale result that misses it, while sound that the snapshot
# already ends on (inside its own partial window) must not count as new speech.


def test_a_short_final_word_after_the_pause_rejects_the_stale_early_transcript():
    """600 ms of speech, a 300 ms pause: the early run starts on exactly those
    43200 bytes. Then 10 ms of quiet and a 15 ms final word arrive -- 25 ms,
    never a whole window -- so take() must drop the stale transcript and the
    whole 44400 bytes are transcribed, unpadded."""

    async def run():
        started = asyncio.Event()

        class StartedSTT(CountingSTT):
            async def transcribe(self, pcm, rate):
                self.calls.append(len(pcm))
                started.set()
                await asyncio.sleep(self.delay)
                return self.text

        stt = StartedSTT(delay=0.05)
        early = EarlyTranscriber(stt, RATE)
        audio = bytearray()
        for chunk in (voiced(600), quiet(300)):
            audio.extend(chunk)
            early.feed(chunk, audio)
        await asyncio.wait_for(started.wait(), timeout=1)
        assert stt.calls == [43200]
        for chunk in (quiet(10), voiced(15)):
            audio.extend(chunk)
            early.feed(chunk, audio)
        task = early._task
        assert await early.take() is None  # the final word is not in the snapshot
        assert task.cancelled()  # the stale run was dropped, not used
        assert early.stats.used == 0 and early.stats.discarded == 1
        await stt.transcribe(bytes(audio), RATE)  # the caller retries in full
        assert stt.calls == [43200, 44400]  # exactly, no padding to a window

    asyncio.run(run())


def test_a_below_floor_tail_keeps_the_early_transcript_whole_or_split():
    """The room's own low blip in the last window must not drop the early
    transcript, whatever size of pieces it arrives in: the same 30 ms of audio
    give the same decision as one whole window."""
    tail = b"\x68\x00\x98\xff" * 120 + quiet(20)  # 10 ms of +/-104 (about -50 dBFS), 20 ms of silence

    async def run(pieces):
        stt = CountingSTT()
        early = EarlyTranscriber(stt, RATE)
        audio = bytearray()
        for chunk in (voiced(600), quiet(300)):
            audio.extend(chunk)
            early.feed(chunk, audio)
        for chunk in pieces:
            audio.extend(chunk)
            early.feed(chunk, audio)
        assert await early.take() == "search for jev"  # below the floor is quiet
        assert stt.calls == [43200]  # one run, reused

    asyncio.run(run([tail]))
    asyncio.run(run([tail[:480], tail[480:]]))  # the same tail as 10 ms, then 20 ms


def test_a_quiet_residual_after_the_snapshot_reuses_the_early_transcript():
    """Quiet that arrives after the snapshot, even too little to fill a
    window, keeps the early transcript: it is reused, not run again."""

    async def run():
        stt = CountingSTT()
        early = EarlyTranscriber(stt, RATE)
        audio = bytearray()
        for chunk in (voiced(600), quiet(300), quiet(10)):
            audio.extend(chunk)
            early.feed(chunk, audio)
        assert await early.take() == "search for jev"
        assert stt.calls == [43200]  # the quiet tail cost nothing
        assert early.stats.used == 1

    asyncio.run(run())


def test_sound_in_the_snapshots_own_partial_window_is_not_new_speech():
    """The pause can end inside a chunk: one feed both starts the run and
    carries a final 15 ms of speech in the incomplete window. Those bytes are
    already in the snapshot, so they must not be judged again as new speech."""

    async def run():
        stt = CountingSTT()
        early = EarlyTranscriber(stt, RATE)
        audio = bytearray()
        for chunk in (voiced(600), quiet(310) + voiced(15)):
            audio.extend(chunk)
            early.feed(chunk, audio)
        chunk = quiet(10)
        audio.extend(chunk)
        early.feed(chunk, audio)
        assert await early.take() == "search for jev"  # nothing was said after the snapshot
        assert early.stats.discarded == 0
        assert stt.calls == [44400]  # the early run was the only transcription

    asyncio.run(run())


def test_a_blank_early_transcript_falls_back_to_the_whole_recording():
    """A blank early transcript is not an answer: the whole recording is
    transcribed instead, exactly, with no padding."""

    async def run():
        stt = CountingSTT(text="  ")
        early = EarlyTranscriber(stt, RATE)
        audio = bytearray()
        for chunk in (voiced(600), quiet(300), quiet(10)):
            audio.extend(chunk)
            early.feed(chunk, audio)
        assert await early.take() is None
        await stt.transcribe(bytes(audio), RATE)  # the caller transcribes everything
        assert stt.calls == [43200, 43680]  # exactly, no padding to a window

    asyncio.run(run())
