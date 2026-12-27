"""Malformed model rows must not replace an otherwise usable catalog."""

import json

import httpx
import pytest

from freefall import catalog
from freefall.cli import main
from freefall.config import Config


@pytest.fixture(params=["openrouter", "vercel"])
def vendor(request):
    return request.param


def response(rows):
    return httpx.MockTransport(lambda _: httpx.Response(200, json={"data": rows}))


@pytest.mark.parametrize("value", ["wrong", ["wrong"]])
def test_refresh_keeps_good_neighbors(tmp_path, monkeypatch, capsys, vendor, value):
    field = "architecture" if vendor == "openrouter" else "modalities"
    transport = response([{"id": "z"}, {"id": "broken", field: value}, {"id": "a"}])
    fetch = catalog.fetch
    monkeypatch.setattr(catalog, "fetch", lambda url, _: fetch(url, transport))
    monkeypatch.setenv("FREEFALL_DATA_DIR", str(tmp_path))
    config = tmp_path / "config.toml"
    config.write_text("")
    assert main(["models", "--provider", vendor, "--json", "--refresh", "--config", str(config)]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["source"] == "network"
    assert [model["id"] for model in result["models"]] == ["a", "z"]


def test_all_malformed_without_cache_is_a_plain_error(tmp_path, vendor):
    cfg = Config(data_dir=str(tmp_path))
    field = "context_length" if vendor == "openrouter" else "context_window"
    bad = response([{"id": "broken", field: "N/A"}])
    with pytest.raises(catalog.CatalogError, match="malformed.*no cached copy"):
        catalog.load(vendor, cfg, transport=bad)
    assert not catalog.cache_path(cfg, vendor).exists()


def test_all_malformed_refresh_preserves_saved_list_and_date(tmp_path, vendor):
    cfg = Config(data_dir=str(tmp_path))
    path = catalog.cache_path(cfg, vendor)
    field = "context_length" if vendor == "openrouter" else "context_window"
    bad = response([{"id": "broken", field: "N/A"}])
    saved = catalog.load(vendor, cfg, transport=response([{"id": "saved", field: "128"}]), now=lambda: 1000)
    original = path.read_bytes()
    stale = catalog.load(vendor, cfg, refresh=True, transport=bad)
    assert stale.source.startswith("stale cache") and "malformed" in stale.source
    assert stale.fetched_at == 1000
    assert stale.models == saved.models and stale.models[0].context == 128
    assert path.read_bytes() == original


def test_missing_and_invalid_rows_do_not_count_as_a_successful_parse(vendor):
    with pytest.raises(catalog.CatalogError, match="malformed"):
        catalog.parse(vendor, {"data": [None, {}, {"id": ""}, {"id": " "}, {"id": ["wrong"]}]})


def test_bad_context_values_are_skipped_but_missing_and_zero_are_allowed(vendor):
    field = "context_length" if vendor == "openrouter" else "context_window"
    rows = [{"id": "bad", field: value} for value in ([], {}, False, -1, 2.5, "N/A")]
    rows.extend([{"id": "a"}, {"id": "b", field: None}, {"id": "c", field: 0}])
    assert [(m.id, m.context) for m in catalog.parse(vendor, {"data": rows})] == [("a", 0), ("b", 0), ("c", 0)]


def _unsupported(vendor):
    if vendor == "openrouter":
        return {"id": "images", "architecture": {"output_modalities": ["image"]}}
    return {"id": "video", "type": "video"}


@pytest.mark.parametrize("empty", [True, False])
def test_empty_or_unsupported_refresh_keeps_the_saved_list(tmp_path, vendor, empty):
    cfg = Config(data_dir=str(tmp_path))
    path = catalog.cache_path(cfg, vendor)
    saved = catalog.load(vendor, cfg, transport=response([{"id": "old"}]), now=lambda: 1000)
    original = path.read_bytes()
    rows = [] if empty else [_unsupported(vendor)]
    stale = catalog.load(vendor, cfg, refresh=True, transport=response(rows), now=lambda: 2000)
    assert stale.source.startswith("stale cache") and "no text models" in stale.source
    assert stale.models == saved.models and stale.fetched_at == 1000
    assert path.read_bytes() == original
    # The old date is kept, so the next load tries the network again instead of serving an empty list.
    again = catalog.load(vendor, cfg, transport=response([{"id": "new"}]), now=lambda: 1000 + catalog.TTL_S + 1)
    assert [m.id for m in again.models] == ["new"] and again.source == "network"


@pytest.mark.parametrize("empty", [True, False])
def test_empty_or_unsupported_catalog_without_cache_is_an_empty_list(tmp_path, vendor, empty):
    cfg = Config(data_dir=str(tmp_path))
    rows = [] if empty else [_unsupported(vendor)]
    fresh = catalog.load(vendor, cfg, transport=response(rows))
    assert fresh.models == [] and fresh.source == "network"
