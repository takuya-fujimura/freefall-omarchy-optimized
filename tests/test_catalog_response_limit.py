import httpx
import pytest

from freefall import catalog


class CountedStream(httpx.SyncByteStream):
    def __init__(self, chunks: list[bytes]):
        self.chunks = chunks
        self.chunks_read = 0
        self.closed = False

    def __iter__(self):
        for chunk in self.chunks:
            self.chunks_read += 1
            yield chunk

    def close(self) -> None:
        self.closed = True


def test_catalog_stops_reading_at_the_response_limit(monkeypatch):
    monkeypatch.setattr(catalog, "MAX_BYTES", 5)
    stream = CountedStream([b"1234", b"56", b"789"])
    transport = httpx.MockTransport(lambda _: httpx.Response(200, stream=stream))

    with pytest.raises(catalog.CatalogError, match="larger than"):
        catalog.fetch("https://example.com/models", transport)

    assert stream.chunks_read == 2
    assert stream.closed


def test_catalog_accepts_a_split_response_exactly_at_the_limit(monkeypatch):
    monkeypatch.setattr(catalog, "MAX_BYTES", 11)
    stream = CountedStream([b'{"data"', b":[]}"[0:0], b":[]}"])
    transport = httpx.MockTransport(lambda _: httpx.Response(200, stream=stream))

    assert catalog.fetch("https://example.com/models", transport) == {"data": []}
    assert stream.closed
