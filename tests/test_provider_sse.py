import asyncio

import httpx
import pytest

from freefall.providers import _http
from freefall.providers.anthropic import AnthropicProvider
from freefall.providers.base import Message, ProviderError
from freefall.providers.openai_compatible import OpenAICompatibleProvider


def collect(monkeypatch, body: str) -> list[str]:
    async def stream():
        transport = httpx.MockTransport(lambda _: httpx.Response(200, text=body))
        async with httpx.AsyncClient(transport=transport) as client:
            monkeypatch.setattr(_http, "client", lambda base_url: client)
            provider = OpenAICompatibleProvider("test", None, "https://example.invalid")
            return [s async for s in provider.stream([Message("user", "hello")])]

    return asyncio.run(stream())


def test_comments_alone_are_not_stream_data(monkeypatch):
    with pytest.raises(ProviderError, match="sent no stream events"):
        collect(monkeypatch, ": keepalive\n\n")


def test_stream_can_finish_without_text(monkeypatch):
    assert collect(monkeypatch, "data: [DONE]\n\n") == []
    assert collect(monkeypatch, ': keepalive\n\ndata: {"usage": {"prompt_tokens": 7}}\n\n') == []


def test_multiline_event_keeps_nested_data_and_ignores_comments(monkeypatch):
    body = (
        "event: message\r\n"
        'data: {"choices": [\r\n'
        ": keepalive\r\n"
        'data: {"delta": {"content": "hello"}}\r\n'
        "data:]}\r\n\r\n"
        "data: [DONE]\r\n\r\n"
        'data: {"choices": [{"delta": {"content": "ignored"}}]}\r\n\r\n'
    )
    assert collect(monkeypatch, body) == ["hello"]


def test_blank_line_discards_incomplete_event_and_eof_keeps_last_event(monkeypatch):
    body = 'data: {"choices":\n\ndata: {"choices":\ndata: [{"delta": {"content": "last"}}]}'
    assert collect(monkeypatch, body) == ["last"]


def test_single_line_events_without_blank_separators(monkeypatch):
    body = (
        'data: {"choices": [{"delta": {"content": "one"}}]}\n'
        'data: {"choices": [{"delta": {"content": "two"}}]}\n'
        "data: [DONE]\n"
    )
    assert collect(monkeypatch, body) == ["one", "two"]


def test_bad_line_does_not_hide_next_complete_object(monkeypatch):
    body = 'data: not-json\ndata: {"choices": [{"delta": {"content": "ok"}}]}\n\n'
    assert collect(monkeypatch, body) == ["ok"]


def test_multiline_event_split_inside_string_preserves_newlines_and_spaces(monkeypatch):
    body = 'data: {"choices": [{"delta": {"content": "first \ndata: \ndata:   third"}}]}\n\ndata: [DONE]\n\n'
    assert collect(monkeypatch, body) == ["first \n\n  third"]


def test_multiline_event_split_mid_key_keyword_or_number(monkeypatch):
    body = (
        'data: {"choi\n'
        'data: ces": [{"delta": {"content": "ok"}, "flag": tr\n'
        'data: ue, "score": -\n'
        "data: 0.5}]}\n\n"
        "data: [DONE]\n\n"
    )
    assert collect(monkeypatch, body) == ["ok"]


def test_consecutive_multiline_events_without_blank_separators(monkeypatch):
    body = (
        "data: {\n"
        'data:   "choices": [{"delta": {"content": "one"}}]\n'
        "data: }\n"
        "data: {\n"
        'data:   "choices": [{"delta": {"content": "two"}}]\n'
        "data: }\n"
        "data: [DONE]\n"
    )
    assert collect(monkeypatch, body) == ["one", "two"]


def test_unseparated_incomplete_fragment_does_not_swallow_next_object(monkeypatch):
    body = 'data: {"broken": 1\ndata: {"choices": [{"delta": {"content": "recovered"}}]}\n\n'
    assert collect(monkeypatch, body) == ["recovered"]


def test_multiline_terminal_event_completes_immediately_on_held_open_stream(monkeypatch):
    class HeldOpenStream(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b'data: {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "click 10 20\\n"}}\n\n'
            yield b"data: {\n"
            yield b'data:   "type": "message_stop"\n'
            yield b"data: }\n"
            await asyncio.sleep(5.0)

    async def run():
        transport = httpx.MockTransport(lambda _: httpx.Response(200, stream=HeldOpenStream()))
        async with httpx.AsyncClient(transport=transport) as client:
            monkeypatch.setattr(_http, "client", lambda base_url="": client)
            provider = AnthropicProvider("claude-haiku-5-5", "fake-key", "https://example.invalid")
            async with asyncio.timeout(0.5):
                return [s async for s in provider.stream([Message("user", "hi")])]

    assert asyncio.run(run()) == ["click 10 20\n"]
