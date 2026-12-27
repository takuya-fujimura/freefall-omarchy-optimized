"""A speech setting the brain cannot use is named, not reported as a failed
transcription.

Push to talk used to build the recognizer inside listen(), so a setting that
can never work (an unknown `--stt` vendor, a local Whisper URL that is not
loopback) raised a plain ValueError, fell into the generic handler, and the
app showed "Transcription failed. Try typing." for every recording. The reason
only reached brain.log, and the overlay's whole job is to carry the fix
(public #544).

A URL of http://localhost:8080/v1 is the common case: "localhost" is the
natural thing to type, and loopback here means the literal 127.0.0.0/8 or ::1
(a name could be pointed elsewhere in /etc/hosts), so the brain refuses it.
"""

import asyncio

import pytest

from freefall.audio.stt import LocalURLError, loopback_url, make_stt, safe_url
from freefall.config import Config
from freefall.server import session as session_mod
from freefall.server.session import HEADER, OVERLAY_CHARS, Session

VOICED = b"\x00\x10\x00\xf0" * 8000  # speech-like PCM16 at 24 kHz, not silence


class WS:
    """Records what the brain sends; no socket."""

    def __init__(self):
        self.events = []

    async def send(self, raw):
        import json

        self.events.append(json.loads(raw))

    def errors(self):
        return [e["data"] for e in self.events if e["type"] == "error"]


async def record_and_release(s: Session) -> None:
    """PCM chunks then input.audio.end, through the session's own receive()."""
    await s.receive(HEADER.pack(2, 0.1, 1) + VOICED)
    await s.receive('{"type": "input.audio.end", "data": {}}')


def session_with(monkeypatch, **cfg):
    ws = WS()
    s = Session(Config(provider="fake", decider="fake", **cfg), ws)
    return s, ws


def listen_once(monkeypatch, cfg, pcm=VOICED):
    """Run listen() once and return (the one error event, session)."""

    async def run():
        s = Session(cfg)
        s.emit = _collector(s)
        await s.listen(pcm)
        return s

    return asyncio.run(run())


def _collector(s: Session):
    events = []

    async def emit(kind, **data):
        events.append((kind, data))

    s.sent_events = events
    return emit


# ---------------------------------------------------------------- the setting is named
@pytest.mark.parametrize(
    "url",
    [
        "http://localhost:8080/v1",  # a name: refused even though it resolves to loopback
        "http://192.168.1.9:8080/v1",  # another host on the network
        "https://" + "user:pw" + "@127.0.0.1:8080/v1",  # credentials in the URL
        "ftp://127.0.0.1:8080/v1",  # not http(s)
    ],
    ids=["localhost", "lan-host", "userinfo", "scheme"],
)
def test_a_local_speech_url_that_is_not_loopback_is_named(url):
    with pytest.raises(LocalURLError) as refused:
        loopback_url(url)
    s = listen_once(None, Config(stt="whisper-local", base_urls={"whisper-local": url}))
    assert s.sent_events == [
        ("error", {"code": "audio", "message": "Local speech URL must be 127.0.0.1.", "speech_fallback": True})
    ]
    # The whole reason is kept for brain.log (it names no credential here).
    assert s.last_error == str(refused.value)


def test_an_unknown_speech_vendor_is_named():
    s = listen_once(None, Config(stt="opnai:whisper-1"))
    assert s.sent_events == [
        ("error", {"code": "audio", "message": "Speech setting invalid. See Settings.", "speech_fallback": True})
    ]
    assert "unknown STT" in s.last_error and "opnai:whisper-1" in s.last_error


@pytest.mark.parametrize(
    "cfg",
    [
        Config(stt="whisper-local", base_urls={"whisper-local": "http://localhost:8080/v1"}),
        Config(stt="opnai:whisper-1"),
    ],
    ids=["local-url", "unknown-vendor"],
)
def test_a_refused_setting_still_lets_the_app_try_on_device_speech(cfg):
    # This brain could not transcribe, so the app is told it may transcribe its
    # own copy on device (Apple's on-device speech on macOS), as before the
    # setting was named.
    s = listen_once(None, cfg)
    ((kind, data),) = s.sent_events
    assert kind == "error" and data["code"] == "audio"
    assert data.get("speech_fallback") is True


def test_every_setting_message_fits_the_overlay():
    # app/Sources/FreefallCore/CompanionNotice.swift truncates past this; the
    # longer reason belongs in brain.log, not in the overlay.
    assert OVERLAY_CHARS == 40
    for line in (session_mod.LOCAL_URL_SHORT, session_mod.SETTING_SHORT):
        assert len(line) <= OVERLAY_CHARS, line


def test_the_setting_is_not_rebuilt_for_every_recording(monkeypatch):
    """A setting that cannot work is refused once, not once per recording."""
    built = []
    real = make_stt

    def counting(spec, cfg):
        built.append(spec)
        return real(spec, cfg)

    monkeypatch.setattr(session_mod, "make_stt", counting)
    s, ws = session_with(
        monkeypatch, stt="whisper-local", stt_early="on", base_urls={"whisper-local": "http://localhost:8080/v1"}
    )

    async def run():
        # Several chunks, then a release; then a second recording.
        for _ in range(4):
            s.media(HEADER.pack(2, 0.1, 1) + VOICED)
        await record_and_release(s)
        await s.transcription  # the first recording is reported before the next
        for _ in range(4):
            s.media(HEADER.pack(2, 0.1, 1) + VOICED)
        await s.receive('{"type": "input.audio.end", "data": {}}')
        await s.transcription
        await s.close()

    asyncio.run(run())
    assert built == ["whisper-local"], built  # built once, refused once
    assert [e["message"] for e in ws.errors()] == ["Local speech URL must be 127.0.0.1."] * 2


def test_a_broken_setting_starts_no_task_and_keeps_no_audio(monkeypatch):
    s, ws = session_with(monkeypatch, stt="opnai:whisper-1", stt_early="on")

    async def run():
        await record_and_release(s)
        await s.transcription
        assert s.audio == b""  # nothing left for the next utterance
        assert s.tasks.list() == []  # no task from a recording nobody transcribed
        await s.close()

    asyncio.run(run())
    assert [e["message"] for e in ws.errors()] == ["Speech setting invalid. See Settings."]
    assert "unknown STT" in s.last_error


def test_a_working_setting_still_transcribes(monkeypatch):
    """The refusal is only for settings that cannot work."""

    class STT:
        name = "fake:working"

        async def transcribe(self, pcm, rate):
            return "open the browser"

    monkeypatch.setattr(session_mod, "make_stt", lambda *_a, **_k: STT())
    s, ws = session_with(monkeypatch, stt="fake:working")

    async def run():
        await record_and_release(s)
        await s.transcription
        assert not getattr(s, "speech_error", None)
        await s.close()

    asyncio.run(run())
    assert ws.errors() == []


def test_the_cli_keeps_the_precise_reason():
    """make_stt itself is unchanged: the CLI prints its reason."""
    cfg = Config(stt="whisper-local", base_urls={"whisper-local": "http://localhost:8080/v1"})
    with pytest.raises(LocalURLError, match="must listen on 127.0.0.1"):
        make_stt(cfg.stt, cfg)
    with pytest.raises(ValueError, match="unknown STT"):
        make_stt("opnai:whisper-1", Config())


# ------------------------------------------------- never a key or a credentialed URL
SECRETS = ("alice", "hunter2-pw", "tok-abc123", "frag-xyz9")
# User info for the URLs below, joined at runtime so no credentialed URL is committed.
USERINFO = "alice:hunter2-pw" + "@"


@pytest.mark.parametrize(
    "stt, vendor, url",
    [
        # Refused on the scheme, whose message quotes the URL itself.
        ("whisper-local", "whisper-local", "ftp://" + USERINFO + "127.0.0.1:8080/v1?token=tok-abc123#frag-xyz9"),
        # Refused on the host, with a token in the query.
        ("whisper-local", "whisper-local", "http://" + USERINFO + "localhost:8080/v1?api_key=tok-abc123"),
        # No scheme at all: the raw value is never echoed.
        ("whisper-local", "whisper-local", USERINFO + "127.0.0.1:8080/v1?token=tok-abc123"),
        # A hosted vendor's base URL with credentials (config.check_base_url).
        ("openai-compatible:whisper-1", "openai-compatible", "https://" + USERINFO + "stt.example/v1?k=tok-abc123"),
    ],
    ids=["scheme", "host", "no-scheme", "hosted"],
)
def test_a_refused_url_never_shows_its_credentials(monkeypatch, capsys, stt, vendor, url):
    """Lead's rule: name the setting, never a key or a URL's user name,
    password, query or fragment: not in the overlay, last_error or brain.log."""
    s = listen_once(None, Config(stt=stt, base_urls={vendor: url}))
    ((kind, data),) = s.sent_events
    assert kind == "error" and data["code"] == "audio"
    assert data["message"] in (session_mod.LOCAL_URL_SHORT, session_mod.SETTING_SHORT)
    assert len(data["message"]) <= OVERLAY_CHARS
    log = capsys.readouterr().err
    assert "push to talk: " in log
    for text in (data["message"], s.last_error, log):
        for secret in SECRETS:
            assert secret not in text, (secret, text)


def test_a_key_in_a_refused_url_is_redacted(monkeypatch, capsys):
    key = "sk-" + "test0123456789" * 3  # built here so no key-shaped literal is committed
    monkeypatch.setenv("OPENAI_API_KEY", key)
    url = f"ftp://127.0.0.1:8080/v1/{key}"
    s = listen_once(None, Config(stt="whisper-local", base_urls={"whisper-local": url}))
    log = capsys.readouterr().err
    assert s.sent_events == [
        ("error", {"code": "audio", "message": "Local speech URL must be 127.0.0.1.", "speech_fallback": True})
    ]
    assert key not in s.last_error and key not in log
    assert "127.0.0.1:8080" in s.last_error  # the setting is still named in brain.log


def test_a_fixed_setting_is_used_at_once(monkeypatch):
    """The refusal is remembered for that setting only."""
    cfg = Config(stt="whisper-local", base_urls={"whisper-local": "http://localhost:8080/v1"})

    class STT:
        async def transcribe(self, pcm, rate):
            return ""

    async def run():
        s = Session(cfg)
        s.emit = _collector(s)
        await s.listen(VOICED)
        cfg.base_urls["whisper-local"] = "http://127.0.0.1:8080/v1"
        monkeypatch.setattr(session_mod, "make_stt", lambda *_a, **_k: STT())
        await s.listen(VOICED)
        return s

    s = asyncio.run(run())
    assert [d["message"] for _, d in s.sent_events] == ["Local speech URL must be 127.0.0.1.", "No speech heard"]


@pytest.mark.parametrize(
    "url, shown",
    [
        ("https://" + "u:p" + "@127.0.0.1:8080/v1?token=t#f", "https://127.0.0.1:8080/v1"),
        ("http://[::1]:9000/v1/", "http://[::1]:9000/v1"),
        ("not a url", "(URL hidden)"),
    ],
)
def test_safe_url(url, shown):
    assert safe_url(url) == shown


CREDENTIALED = "ftp://" + USERINFO + "127.0.0.1:8080/v1?token=tok-abc123#frag-xyz9"


def test_serve_startup_note_never_shows_credentials():
    """`serve` notes a refused local speech URL in brain.log at start."""
    from freefall.cli import serve_notes

    notes = "\n".join(serve_notes(Config(stt="whisper-local", base_urls={"whisper-local": CREDENTIALED})))
    assert "speech-to-text whisper-local is refused" in notes and "ftp://127.0.0.1:8080/v1" in notes
    for secret in SECRETS:
        assert secret not in notes


def test_run_voice_never_shows_credentials():
    """`freefall run --voice` exits with the reason, without the credentials."""
    from types import SimpleNamespace

    from freefall.cli import _voice_start

    cfg = Config(stt="whisper-local", base_urls={"whisper-local": CREDENTIALED})
    with pytest.raises(SystemExit) as stopped:
        asyncio.run(_voice_start(SimpleNamespace(voice=True, voice_file=None), cfg, None, None, print))
    message = str(stopped.value)
    assert (
        message.startswith("speech-to-text: local speech-to-text URL must be") and "ftp://127.0.0.1:8080/v1" in message
    )
    for secret in SECRETS:
        assert secret not in message


# Accepted by loopback_url (only a user name or password is refused there),
# so the query and fragment reach every message that names the URL.
QUERIED = "http://127.0.0.1:1/v1?token=tok-abc123#frag-xyz9"


def test_serve_success_note_drops_the_query_and_fragment():
    from freefall.cli import serve_notes
    from freefall.platforms import THIS_COMPUTER

    notes = "\n".join(serve_notes(Config(stt="whisper-local", base_urls={"whisper-local": QUERIED})))
    assert f"speech-to-text whisper-local at http://127.0.0.1:1/v1: audio stays on {THIS_COMPUTER}" in notes
    for secret in SECRETS:
        assert secret not in notes


@pytest.mark.parametrize("url", [CREDENTIALED, QUERIED], ids=["refused", "not-running"])
def test_probe_local_never_shows_credentials(url):
    from freefall.audio.stt import probe_local

    status = asyncio.run(probe_local(url))
    assert status.startswith(("REFUSED", "not running")), status
    assert "127.0.0.1:1" in status or "127.0.0.1:8080" in status  # the setting is still named
    for secret in SECRETS:
        assert secret not in status, (secret, status)


@pytest.mark.parametrize("url", [CREDENTIALED, QUERIED], ids=["refused", "not-running"])
def test_doctor_voice_check_never_shows_credentials(url):
    """`freefall doctor` names the local speech URL without its credentials."""
    from freefall.cli import voice_check

    line, fix = voice_check(Config(stt="whisper-local", base_urls={"whisper-local": url}))
    assert fix is not None
    for text in (line, fix):
        for secret in SECRETS:
            assert secret not in text, (secret, text)


def test_doctor_voice_check_hides_credentials_in_a_hosted_url():
    from freefall.cli import voice_check

    url = "https://stt.example/v1?k=tok-abc123#frag-xyz9"
    line, _ = voice_check(Config(stt="openai-compatible:whisper-1", base_urls={"openai-compatible": url}))
    assert "https://stt.example/v1" in line
    for secret in SECRETS:
        assert secret not in line, (secret, line)
