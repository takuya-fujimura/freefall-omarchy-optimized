"""public #2045: the brain says when only the voice leaves this computer.

A planner on this Mac with cloud speech-to-text and a cloud planner gave the
app the same company name, so both read "Screen → OpenAI". session.created now
carries screen_local. It is true only when no frame or app text can leave
outside Live; anything unclear is false. No model, network or screen here."""

import asyncio
import json
from pathlib import Path

import pytest

from freefall.config import Config
from freefall.safety.egress import check, screen_stays_local
from freefall.server.session import Session

STT = "openai:gpt-4o-mini-transcribe"


@pytest.fixture(autouse=True)
def no_server_addresses(monkeypatch):
    for vendor in ("OLLAMA", "LMSTUDIO", "VLLM", "NEMOTRON", "OPENAI_COMPATIBLE", "DEXTER"):
        for prefix in ("FREEFALL", "FREEFALL"):
            for name in (f"{prefix}_{vendor}_BASE_URL", f"{prefix}_{vendor}_URL"):
                monkeypatch.delenv(name, raising=False)


def cfg(**kw) -> Config:
    return Config(**{"provider": "ollama:qwen2.5vl:7b", "decider": "local", "stt": STT, **kw})


@pytest.mark.parametrize(
    "changes, want",
    [
        ({}, True),  # cloud speech-to-text is the voice, not the screen
        ({"stt": "whisper-local"}, True),
        ({"decider": "structured:ollama:qwen2.5vl:7b"}, True),
        ({"allowed_providers": ["lmstudio"], "allowed_deciders": ["heuristic"]}, True),
        ({"pointer": "off"}, True),
        ({"pointer": "dexter:ws://127.0.0.1:8770/ws"}, True),
        ({"provider": "openai:gpt-6-luna"}, False),
        ({"provider": "chatgpt:default"}, False),
        ({"decider": "openai:gpt-6-luna"}, False),  # the safety check gets the newest frame
        ({"decider": "structured:openai:gpt-6-luna"}, False),
        ({"allowed_providers": ["openrouter"]}, False),  # an MCP caller may pick it
        ({"allowed_deciders": ["*"]}, False),
        ({"base_urls": {"ollama": "http://gpu-box.lan:11434/v1"}}, False),
        # Ollama's cloud models: the server here sends the frames on.
        ({"provider": "ollama:gemma4:cloud"}, False),
        ({"provider": "ollama:qwen3-vl:235b-cloud"}, False),
        ({"provider": "ollama:Qwen3-VL:235B-Cloud"}, False),
        ({"decider": "structured:ollama:gemma4:cloud"}, False),
        ({"allowed_providers": ["ollama:gemma4:cloud"]}, False),
        (
            {
                "provider": "openai-compatible:gemma4:cloud",
                "base_urls": {"openai-compatible": "http://127.0.0.1:11434/v1"},
            },
            False,
        ),
        ({"provider": "ollama:cloud-vl:7b"}, True),  # only the tag's end says so
        ({"pointer": "dexter:wss://pointer.example.com/ws"}, False),
        ({"pointer": "dexter"}, False),  # no address set: unclear
        ({"pointer": "someone-new"}, False),
        ({"pointer": "dexter", "dexter_url": "ws://127.0.0.1:8770/ws"}, True),
        ({"pointer": "dexter", "dexter_url": "wss://pointer.example.com/ws"}, False),
        ({"pointer": "dexter:ws://pointer.lan:8770/ws", "dexter_allow_cleartext": True}, False),
        ({"allowed_providers": ["ollama", "openai:gpt-6-luna"]}, False),  # one remote is enough
        ({"allowed_deciders": ["structured:openrouter"]}, False),
        ({"provider": "lmstudio:qwen", "base_urls": {"lmstudio": "http://192.168.1.9:1234/v1"}}, False),
    ],
)
def test_screen_stays_local(changes, want):
    assert screen_stays_local(cfg(**changes)) is want


@pytest.mark.parametrize(
    "kind, spec",
    [
        ("provider", "ollama:gemma4:cloud"),
        ("provider", "ollama:qwen3-vl:235b-cloud"),
        ("provider", "ollama:gpt-oss:120b-cloud"),
        ("decider", "ollama:gemma4:cloud"),
        ("decider", "ollama:qwen3-vl:235b-cloud"),
        ("decider", "ollama:gpt-oss:120b-cloud"),
        ("decider", "structured:ollama:gemma4:cloud"),
    ],
)
def test_a_caller_cannot_pick_an_ollama_cloud_model(kind, spec):
    """run_task may not send frames to Ollama's servers unless the user chose it."""
    with pytest.raises(ValueError, match="not allowed"):
        check(kind, spec, cfg())
    allowed = "allowed_deciders" if kind == "decider" else "allowed_providers"
    assert check(kind, spec, cfg(**{allowed: [spec]})) == spec


CLOUD_TAGS = ["ollama:gemma4:cloud", "ollama:qwen3-vl:235b-cloud", "ollama:gpt-oss:120b-cloud"]


@pytest.mark.parametrize(
    "kind, bare, form",
    [
        ("provider", "ollama", "ollama:{}"),
        ("provider", "openai-compatible", "openai-compatible:{}"),
        ("decider", "ollama", "ollama:{}"),
        ("decider", "openai-compatible", "openai-compatible:{}"),
        ("decider", "structured", "structured:ollama:{}"),
    ],
)
@pytest.mark.parametrize("tag", [t.removeprefix("ollama:") for t in CLOUD_TAGS])
def test_a_bare_vendor_entry_does_not_allow_an_ollama_cloud_model(kind, bare, form, tag):
    """A vendor alone in the allowlist is about a server the user runs; it
    never lets a caller pick a model that server sends on. The user's exact
    entry still does."""
    allowed = "allowed_deciders" if kind == "decider" else "allowed_providers"
    spec = form.format(tag)
    with pytest.raises(ValueError, match="not allowed"):
        check(kind, spec, cfg(**{allowed: [bare]}))
    assert check(kind, spec, cfg(**{allowed: [bare, spec]})) == spec


@pytest.mark.parametrize("kind", ["provider", "decider"])
def test_the_probe_from_pr_572(kind):
    """planner ollama:qwen2.5vl:7b, decider local, allowed_providers=["ollama"]
    (or allowed_deciders=["ollama"]): the screen stays local and no cloud tag
    passes; a non-cloud Ollama model still does."""
    allowed = "allowed_deciders" if kind == "decider" else "allowed_providers"
    c = cfg(**{allowed: ["ollama"]})
    assert screen_stays_local(c) is True
    for spec in CLOUD_TAGS:
        with pytest.raises(ValueError, match="not allowed"):
            check(kind, spec, c)
    assert check(kind, "ollama:llama3", c) == "ollama:llama3"


def test_a_server_address_from_the_shell_counts(monkeypatch):
    """The app cannot see this variable of a brain started by hand; the brain can."""
    monkeypatch.setenv("FREEFALL_OLLAMA_BASE_URL", "http://gpu-box.lan:11434/v1")
    assert screen_stays_local(cfg()) is False


def test_an_unexpected_error_reads_as_remote(monkeypatch):
    """A pointer or spec the check cannot read says "may leave", and
    session.created is still sent."""
    import freefall.point as point

    def boom(spec, cfg):
        raise RuntimeError("unreadable")

    monkeypatch.setattr(point, "pointer_url", boom)
    assert screen_stays_local(cfg(pointer="dexter:ws://127.0.0.1:8770/ws")) is False


def test_it_only_reports():
    """The answer changes no setting a gate reads (egress.check, keep_local)."""
    from dataclasses import asdict

    c = cfg(allowed_providers=["openrouter"], pointer="dexter")
    before = asdict(c)
    screen_stays_local(c)
    assert asdict(c) == before


@pytest.mark.parametrize("decider, want", [("local", True), ("openai:gpt-6-luna", False)])
def test_session_created_reports_it_and_fits_the_protocol(decider, want):
    from jsonschema import Draft202012Validator

    spec = Path(__file__).resolve().parents[1] / "protocol" / "freefall-protocol.v1.json"
    validator = Draft202012Validator(json.loads(spec.read_text(encoding="utf-8")))
    sent = []

    class WS:
        async def send(self, msg):
            sent.append(json.loads(msg))

    async def create():
        await Session(cfg(provider="fake:demo", decider=decider), ws=WS()).create(
            {"mode": "dry-run", "modes": ["dry-run"]}
        )

    asyncio.run(create())
    event = next(e for e in sent if e["type"] == "session.created")
    assert event["data"]["screen_local"] is want
    assert event["data"]["voice_local"] is False
    assert not list(validator.iter_errors(event))


@pytest.mark.parametrize(
    "env, changes",
    [
        # Only the brain's shell has the address: the app and the Rust clients
        # cannot see it, so they go by screen_local (they label nothing "this
        # computer" without it).
        ({"FREEFALL_OLLAMA_BASE_URL": "https://ollama.example.com"}, {}),
        ({}, {"base_urls": {"ollama": "https://ollama.example.com/v1"}}),
        ({}, {"decider": "structured:vllm:qwen", "base_urls": {"vllm": "https://gpu.example.com/v1"}}),
        ({}, {"provider": "ollama:gemma4:cloud"}),
    ],
)
def test_session_created_says_a_remote_destination_is_not_local(monkeypatch, env, changes):
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    sent = []

    class WS:
        async def send(self, msg):
            sent.append(json.loads(msg))

    async def create():
        await Session(cfg(**changes), ws=WS()).create({"mode": "dry-run", "modes": ["dry-run"]})

    asyncio.run(create())
    event = next(e for e in sent if e["type"] == "session.created")
    assert event["data"]["screen_local"] is False
