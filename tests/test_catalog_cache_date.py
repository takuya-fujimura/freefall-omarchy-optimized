"""A broken cache date cannot prevent a model-list refresh."""

import json

import httpx
import pytest

from freefall import catalog
from freefall.config import Config


@pytest.mark.parametrize("timestamp", [float("nan"), float("inf"), 1e25])
def test_bad_cache_date_is_ignored_when_catalog_fetch_fails(timestamp, tmp_path):
    config = Config(data_dir=str(tmp_path))
    path = catalog.cache_path(config, "openrouter")
    path.parent.mkdir()
    path.write_text(json.dumps({"fetched_at": timestamp, "models": []}), encoding="utf-8")
    transport = httpx.MockTransport(lambda _request: httpx.Response(503))
    with pytest.raises(catalog.CatalogError, match="there is no cached copy"):
        catalog.load("openrouter", config, transport=transport)
