"""Use the configured language for each utterance, including on a warm model."""

import asyncio
import json
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from freefall import cli
from freefall.audio import local_speech
from freefall.audio.stt import make_stt
from freefall.config import Config

CANARY = "canary:180m-flash"
PCM = bytes(6400)


@pytest.fixture
def runtime(monkeypatch):
    # No macOS language list: FREEFALL_SPEECH_LANGUAGE alone sets the default.
    monkeypatch.setitem(sys.modules, "Foundation", MagicMock())
    # A long enough wave for the recognizer, without the optional ONNX dependencies.
    numpy = MagicMock()
    wave = numpy.frombuffer.return_value.astype.return_value.__truediv__.return_value
    wave.__len__.return_value = len(PCM) // 2
    asr = MagicMock()
    asr.load_model.return_value.recognize.return_value = "test"
    monkeypatch.setitem(sys.modules, "numpy", numpy)
    monkeypatch.setitem(sys.modules, "onnx_asr", asr)
    monkeypatch.setitem(sys.modules, "onnxruntime", MagicMock())
    monkeypatch.setattr(local_speech, "_model", None)
    monkeypatch.setattr(local_speech, "problem", lambda _: None)
    monkeypatch.setenv("FREEFALL_SPEECH_LANGUAGE", "en")
    return asr


def recognize(spec, code):
    stt = make_stt(spec, Config(stt_language=code))
    return asyncio.run(stt.transcribe(PCM, local_speech.RATE))


@pytest.mark.parametrize(
    "code,expected", [("fr-FR", "fr"), ("ES", "es"), ("de_DE", "de"), ("auto", "en"), ("ja", "en")]
)
def test_canary_uses_supported_language_or_system_default(runtime, code, expected):
    assert recognize(CANARY, code) == "test"
    assert runtime.load_model.return_value.recognize.call_args.kwargs["language"] == expected


@pytest.mark.parametrize(
    "hint,requested,preference,actual",
    [
        ("zh-CN", "Chinese", "en", "English (en)"),
        ("ja", "Japanese", "es-MX", "Spanish (es)"),
        ("it", "Italian", "fr_FR", "French (fr)"),
        ("zh-Hant", "Chinese", "de_DE.UTF-8", "German (de)"),
    ],
)
def test_doctor_reports_the_language_canary_actually_uses(runtime, monkeypatch, hint, requested, preference, actual):
    monkeypatch.setenv("FREEFALL_SPEECH_LANGUAGE", preference)
    cfg = Config(provider="fake:demo", decider="local", stt=CANARY, stt_language=hint)
    line, fix = cli.voice_check(cfg)
    assert requested in line and actual in line
    assert fix and "--stt-language" in fix and "--stt whisper:small" in fix
    assert (cfg.stt, cfg.stt_language) == (CANARY, hint)
    runtime.load_model.assert_not_called()
    recognize(CANARY, hint)
    used = runtime.load_model.return_value.recognize.call_args.kwargs["language"]
    assert f"({used})" in line


def test_warm_model_keeps_its_language_when_preferences_change(runtime, monkeypatch):
    local_speech._run(CANARY, None)  # loaded with English as its default
    monkeypatch.setenv("FREEFALL_SPEECH_LANGUAGE", "fr")
    line, _ = cli.voice_check(Config(stt=CANARY, stt_language="zh"))
    assert "English (en)" in line
    recognize(CANARY, "zh")
    assert runtime.load_model.call_count == 1
    assert runtime.load_model.return_value.recognize.call_args.kwargs["language"] == "en"
    line, fix = cli.voice_check(Config(stt=CANARY))
    assert fix is None and "English (en)" in line


@pytest.mark.parametrize("hint", ["auto", "zh-CN"])
def test_running_speech_helper_does_not_expose_the_language_it_loaded(runtime, monkeypatch, hint):
    # A helper exposes its model name, but the decoder options live in the child.
    helper = SimpleNamespace(spec=CANARY)
    monkeypatch.setattr(local_speech, "_model", helper)
    monkeypatch.setenv("FREEFALL_SPEECH_LANGUAGE", "fr")
    cfg = Config(stt=CANARY, stt_language=hint)
    line, fix = cli.voice_check(cfg)
    notes = " ".join(cli.serve_notes(cfg))
    for message in (line, notes):
        assert "speech helper" in message and "exact language unavailable" in message
        assert "French (fr)" not in message
    if hint == "zh-CN":
        assert "Chinese" in line and fix and "--stt-language" in notes
    else:
        assert fix is None and "--stt-language" not in notes
    assert local_speech._model is helper and cfg.stt_language == hint
    runtime.load_model.assert_not_called()


def test_auto_uses_the_current_preference_after_a_failed_load(runtime, monkeypatch):
    runtime.load_model.side_effect = RuntimeError("fixture load failed")
    with pytest.raises(RuntimeError, match="fixture load failed"):
        local_speech._run(CANARY, None)
    runtime.load_model.side_effect = None
    monkeypatch.setenv("FREEFALL_SPEECH_LANGUAGE", "fr_CA.UTF-8")
    line, fix = cli.voice_check(Config(stt=CANARY))
    assert fix is None and "French (fr)" in line
    assert runtime.load_model.call_count == 1  # doctor did not try to reload it
    recognize(CANARY, "auto")
    assert runtime.load_model.return_value.recognize.call_args.kwargs["language"] == "fr"


@pytest.mark.parametrize("hint", ["", "auto", "detect", "en_US", "fr-FR", "ES", "de"])
def test_automatic_and_supported_languages_need_no_fix(runtime, monkeypatch, hint):
    def check(spec):
        assert spec == CANARY, "no need to inspect other models"

    monkeypatch.setattr(local_speech, "problem", check)
    cfg = Config(provider="fake:demo", decider="local", stt=CANARY, stt_language=hint)
    line, fix = cli.voice_check(cfg)
    notes = " ".join(cli.serve_notes(cfg))
    assert fix is None and "audio stays on this device: ready" in line
    assert "--stt" not in notes
    if hint in ("", "auto", "detect"):
        for message in (line, notes):
            assert "English (en)" in message and "auto" in message.lower()
    runtime.load_model.assert_not_called()


@pytest.mark.parametrize("other", ["whisper:turbo", None])
def test_fallback_suggests_an_available_local_model_without_installing_it(runtime, monkeypatch, other):
    monkeypatch.setattr(local_speech, "problem", lambda spec: None if spec in (CANARY, other) else "missing")
    monkeypatch.setattr(local_speech, "install", lambda *a: pytest.fail("unexpected installation"))
    cfg = Config(provider="fake:demo", decider="local", stt=CANARY, stt_language="zh")
    line, fix = cli.voice_check(cfg)
    notes = " ".join(cli.serve_notes(cfg))
    assert line and fix and "English (en)" in notes and "Chinese" in notes
    for message in (fix, notes):
        if other:
            assert f"--stt {other}" in message and "install" not in message
        else:
            assert "freefall speech-model install whisper:small" in message
        assert "http" not in message
    assert cfg.stt == CANARY and cfg.stt_language == "zh"
    runtime.load_model.assert_not_called()


@pytest.mark.parametrize("reason", [local_speech.NO_RUNTIME, local_speech.UNSUPPORTED])
def test_doctor_preserves_the_missing_runtime_reason(runtime, monkeypatch, reason):
    monkeypatch.setattr(local_speech, "problem", lambda spec: reason)
    cfg = Config(provider="fake:demo", decider="local", stt=CANARY, stt_language="it")
    line, fix = cli.voice_check(cfg)
    assert "not ready" in line and "Italian" in line
    assert reason in fix and "--stt-language" in fix
    assert "speech-model install" not in fix + " ".join(cli.serve_notes(cfg))
    line, fix = cli.voice_check(Config(stt=CANARY))
    assert "audio stays on this device: not ready" in line and fix == reason
    runtime.load_model.assert_not_called()


@pytest.mark.parametrize("spec", ["whisper:small", "whisper:turbo", "parakeet:v3", "fake:fixture"])
def test_models_without_a_fixed_language_list_get_no_canary_warning(runtime, spec):
    cfg = Config(provider="fake:demo", decider="local", stt=spec, stt_language="ja-JP")
    _, fix = cli.voice_check(cfg)
    assert fix is None and "--stt" not in " ".join(cli.serve_notes(cfg))
    runtime.load_model.assert_not_called()


@pytest.mark.parametrize("source", [["--voice"], ["--voice-file", "fixture.wav"]])
def test_voice_run_warns_before_starting_without_switching_models(runtime, monkeypatch, capsys, source):
    async def start(args, cfg):
        warning = capsys.readouterr().err
        assert "Chinese" in warning and "English (en)" in warning
        assert (cfg.stt, cfg.stt_language) == (CANARY, "zh")
        return 0

    monkeypatch.setattr(cli, "_run_async", start)
    assert cli.main(["run", "--provider", "fake:demo", "--stt", CANARY, "--stt-language", "zh-CN", *source]) == 0
    runtime.load_model.assert_not_called()


def test_preloaded_model_does_not_keep_another_requests_language(runtime):
    local_speech._run(CANARY, None)
    for code in ("fr", "es", "", "fr"):
        recognize(CANARY, code)
    assert runtime.load_model.call_count == 1
    calls = runtime.load_model.return_value.recognize.call_args_list
    assert [call.kwargs["language"] for call in calls] == ["fr", "es", "en", "fr"]


def test_parakeet_keeps_its_own_language_detection(runtime):
    recognize("parakeet:v3", "fr")
    assert "language" not in runtime.load_model.return_value.recognize.call_args.kwargs


# Settings > Voice > Language (BrainLaunch.Voice.languages); "" is Detect automatically.
SETTINGS = ["", "en", "es", "fr", "de", "pt", "ar", "hi", "zh", "ja", "ko", "ru"]


def whisper_tokens(tmp_path, monkeypatch, *extra):
    # The shape of added_tokens.json in the pinned exports: one token per
    # language, then task, timestamp and other special tokens.
    names = [c for c in SETTINGS if c] + ["mr", "haw", *extra]
    tokens = {f"<|{c}|>": 50259 + i for i, c in enumerate(names)}
    tokens |= {"<|startoftranscript|>": 50258, "<|transcribe|>": 50360, "<|notimestamps|>": 50364, "<|0.00|>": 50365}
    (tmp_path / "added_tokens.json").write_text(json.dumps(tokens), encoding="utf-8")
    monkeypatch.setattr(local_speech, "model_dir", lambda _: tmp_path)


@pytest.mark.parametrize("spec", ["whisper:small", "whisper:turbo"])
@pytest.mark.parametrize("code", [*SETTINGS, "auto", "pt-BR"])
def test_whisper_gets_each_settings_language_and_auto_detects(runtime, tmp_path, monkeypatch, spec, code):
    whisper_tokens(tmp_path, monkeypatch)
    assert recognize(spec, code) == "test"
    sent = runtime.load_model.return_value.recognize.call_args.kwargs.get("language")
    assert sent == ({"": None, "auto": None, "pt-BR": "pt"}.get(code, code))


@pytest.mark.parametrize("spec,cantonese", [("whisper:small", None), ("whisper:turbo", "yue")])
def test_whisper_uses_its_own_language_tokens_per_utterance(runtime, monkeypatch, tmp_path, spec, cantonese):
    whisper_tokens(tmp_path, monkeypatch, *([cantonese] if cantonese else []))
    local_speech._run(spec, None)
    for code in ("fr-FR", "auto", "mr-IN", "zz", "haw", "yue-HK", ""):
        recognize(spec, code)
    assert runtime.load_model.call_count == 1
    calls = runtime.load_model.return_value.recognize.call_args_list
    # A code the model has no token for ("zz", "yue" on Small) detects, as auto does.
    assert [call.kwargs.get("language") for call in calls] == ["fr", None, "mr", None, "haw", cantonese, None]
