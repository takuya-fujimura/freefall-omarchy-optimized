"""Recover a cancelled PCM16 mix without changing the usual channel average."""

import asyncio
import struct
import wave
from array import array
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from freefall.audio import VoicePipeline, read_wav, wav_chunks


def write(path, *tracks, rate=16000):
    data = array("h", (sample for frame in zip(*tracks, strict=True) for sample in frame))
    with wave.open(str(path), "wb") as w:
        w.setparams((len(tracks), 2, rate, 0, "NONE", "PCM"))
        w.writeframes(data.tobytes())
    return path


@pytest.mark.parametrize("language", ["en", "fr", "ar"])
def test_opposite_polarities_reach_transcription_like_the_original_sample(tmp_path, language):
    source = Path(__file__).parent / "fixtures" / "voice" / f"{language}_open_type.wav"
    pcm, rate = read_wav(source)
    samples = array("h", pcm)
    opposite = array("h", (-x for x in samples))
    path = write(tmp_path / "opposite.wav", samples, opposite, rate=rate)

    async def submitted(recording):
        engine = AsyncMock()
        engine.transcribe.return_value = "fixture"
        await VoicePipeline(engine, None, partial_every_s=60).run(wav_chunks(recording, realtime=False))
        return [call.args for call in engine.transcribe.await_args_list]

    expected = asyncio.run(submitted(source))
    assert expected
    assert asyncio.run(submitted(path)) == expected
    assert read_wav(path) == (pcm, rate)


def test_select_the_loudest_channel_once_for_the_entire_recording(tmp_path):
    # Left has the loudest single sample and is louder in the first block.
    # Right has greater energy overall. Alternating the selection would flip polarity.
    left = [4400] + [4000] * 479 + [3960] * 960
    right = [-3960] * 480 + [-4040] * 960
    path = write(tmp_path / "varying.wav", left, right)
    assert read_wav(path) == (array("h", right).tobytes(), 16000)


@pytest.mark.parametrize("rate", [8000, 11025, 22050, 44100, 48000, 96000])
def test_near_cancellation_keeps_silence_and_the_last_sample(tmp_path, rate):
    count = rate * 30 // 1000
    right = array("h", [0] * count + [-4000, 4000] * count + [-701])
    left = array("h", (-x + x // 100 for x in right))
    path = write(tmp_path / "almost cancelled.wav", left, right, rate=rate)
    assert read_wav(path) == (right.tobytes(), rate)


@pytest.mark.parametrize(
    "frame,expected",
    [
        ((3600, -3600), 3600),
        ((-3600, 3600), -3600),
        ((32767, -32768), -32768),
        ((1100, 1100, -2200), -2200),
        ((0, -4100, 4000), -4100),
        ((0, 0), 0),
        ((0, 4600), 2300),
        ((4600, 0), 2300),
        ((-3001, 1000), -1001),
        ((3000, 3000), 3000),
        ((-23, -14), -19),
        ((40, -40), 0),
        ((0, 100), 50),
        ((400, 0, 0, 0, 0, 0, 0, 0), 50),
        ((2400, -2284), 2400),  # mix of 58 is below the speech silence floor
        ((2400, -2282), 59),  # audible despite partial cancellation
        ((1000, -900), 1000),  # the unaveraged residual is exactly a tenth
        ((1000, -899), 50),  # normal floor rounding also gives 50
    ],
)
def test_channel_energy_polarity_and_silence_boundaries(tmp_path, frame, expected):
    path = write(tmp_path / "pair.wav", *([sample] * 480 for sample in frame))
    assert read_wav(path) == (struct.pack("<h", expected) * 480, 16000)


def test_audible_audio_in_one_window_preserves_the_entire_original_mix(tmp_path):
    left = [6000] * 480 + [0] * 4800 + [2600] * 480
    right = [-6000] * 480 + [0] * 4800 + [-2460] * 480
    path = write(tmp_path / "partly audible.wav", left, right)
    assert read_wav(path) == (bytes(2 * 5280) + struct.pack("<h", 70) * 480, 16000)


@pytest.mark.parametrize("channels", [1, 2, 5])
def test_empty_recording_stays_empty(tmp_path, channels):
    path = write(tmp_path / "empty.wav", *([[]] * channels))
    assert read_wav(path) == (b"", 16000)


def test_mono_stays_byte_exact(tmp_path):
    samples = array("h", [-32768, -100, 0, 100, 32767]) * 40
    path = write(tmp_path / "mono.wav", samples)
    assert read_wav(path) == (samples.tobytes(), 16000)


@pytest.mark.parametrize("defect", ["truncated", "partial"])
def test_a_broken_recording_never_reaches_transcription(tmp_path, defect):
    path = write(tmp_path / "cut.wav", [3200] * 1920, [-3200] * 1920)
    if defect == "truncated":
        path.write_bytes(path.read_bytes()[:-2])
    else:
        raw = bytearray(path.read_bytes())
        struct.pack_into("<I", raw, 40, len(raw) - 44 - 1)
        path.write_bytes(raw)
    engine = AsyncMock()
    with pytest.raises(ValueError, match="truncated PCM WAV"):
        asyncio.run(VoicePipeline(engine, None).run(wav_chunks(path, realtime=False)))
    engine.transcribe.assert_not_awaited()
