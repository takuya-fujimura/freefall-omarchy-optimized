"""Capability lists in vendor responses, before cache serialization."""

import httpx
import pytest

from freefall import catalog
from freefall.config import Config


def row(vendor, inputs, params, outputs):
    entry = {"id": "a", "supported_parameters": params}
    if vendor == "openrouter":
        entry["architecture"] = {"input_modalities": inputs, "output_modalities": outputs}
    else:
        entry["modalities"] = {"input": inputs, "output": outputs}
    return entry


@pytest.mark.parametrize("vendor", ["openrouter", "vercel"])
@pytest.mark.parametrize(
    "inputs,params,outputs,enabled",
    [
        (["image"], ["tools"], ["text"], True),
        (["text"], ["temperature"], ["text"], False),
        (["image"], ["tools"], [], True),
        (["text"], [], [], False),
        ({"image": False}, {"tools": False}, None, False),
        ("no-image", "tools-disabled", None, False),
        (1, True, None, False),
        (["image", 1], [False, "tools"], [None, "text"], True),
    ],
)
def test_capabilities(vendor, inputs, params, outputs, enabled):
    data = [row(vendor, inputs, params, outputs), {"id": "b"}]
    assert catalog.parse(vendor, {"data": data}) == [
        catalog.Model("a", "a", enabled, enabled),
        catalog.Model("b", "b", False, False),
    ]


@pytest.mark.parametrize(
    "tags,enabled",
    [({"vision": False, "tool-use": False}, False), ("no-vision-tool-use", False), (["vision", 1, "tool-use"], True)],
)
def test_vercel_tags(tags, enabled):
    assert catalog.parse("vercel", {"data": [{"id": "a", "tags": tags}]}) == [catalog.Model("a", "a", enabled, enabled)]


@pytest.mark.parametrize("vendor", ["openrouter", "vercel"])
@pytest.mark.parametrize("outputs", [{"text": False}, "no-text", False, 0, ["image"]])
def test_invalid_output_skips_only_that_row(vendor, outputs):
    data = [row(vendor, ["image"], ["tools"], outputs), {"id": "b"}]
    assert catalog.parse(vendor, {"data": data}) == [catalog.Model("b", "b", False, False)]


@pytest.mark.parametrize("vendor", ["openrouter", "vercel"])
def test_malformed_output_does_not_count_as_a_valid_response(vendor):
    with pytest.raises(catalog.CatalogError, match="malformed"):
        catalog.parse(vendor, {"data": [row(vendor, ["image"], ["tools"], "no-text")]})


@pytest.mark.parametrize("vendor", ["openrouter", "vercel"])
def test_filtered_catalog_from_network_and_cache(tmp_path, vendor):
    cfg = Config(data_dir=str(tmp_path))
    good = row(vendor, ["image"], ["tools"], ["text"])
    bad = row(vendor, "no-image", {"tools": False}, ["text"])
    bad["id"] = "bad"
    transport = httpx.MockTransport(lambda _: httpx.Response(200, json={"data": [good, bad]}))
    for source in ("network", "cache"):
        result = catalog.load(vendor, cfg, transport=transport)
        assert result.source == source
        assert [m.id for m in result.filtered(vision=True, tools=True)] == ["a"]


# Each capability on its own: only a list holding the exact name turns it on
# (public #3448). Main read a scalar by substring and a dict by its keys.
OFF_VALUES = {
    "scalar": "{name}",
    "longer scalar": "no-{name}",
    "dict": {"{name}": True},
    "list with a non-string": [["{name}"], {"{name}": True}, 1, None, True],
    "empty list": [],
}


def _fill(value, name):
    if isinstance(value, str):
        return value.format(name=name)
    if isinstance(value, dict):
        return {k.format(name=name): v for k, v in value.items()}
    if isinstance(value, list):
        return [_fill(v, name) for v in value]
    return value


def _vision_and_tools(vendor, *, inputs=None, params=None, tags=None):
    entry = {"id": "a"}
    if params is not None:
        entry["supported_parameters"] = params
    if vendor == "openrouter":
        entry["architecture"] = {"input_modalities": inputs, "output_modalities": ["text"]}
    else:
        entry["modalities"] = {"input": inputs, "output": ["text"]}
        if tags is not None:
            entry["tags"] = tags
    (model,) = catalog.parse(vendor, {"data": [entry]})
    return model.vision, model.tools


@pytest.mark.parametrize("vendor", ["openrouter", "vercel"])
@pytest.mark.parametrize("shape", list(OFF_VALUES))
def test_vision_stays_off_unless_a_list_names_image(vendor, shape):
    assert _vision_and_tools(vendor, inputs=_fill(OFF_VALUES[shape], "image"), params=["tools"]) == (False, True)
    assert _vision_and_tools(vendor, inputs=["text", "image"], params=["tools"]) == (True, True)


@pytest.mark.parametrize("vendor", ["openrouter", "vercel"])
@pytest.mark.parametrize("shape", list(OFF_VALUES))
def test_tools_stay_off_unless_a_list_names_tools(vendor, shape):
    assert _vision_and_tools(vendor, inputs=["image"], params=_fill(OFF_VALUES[shape], "tools")) == (True, False)


@pytest.mark.parametrize("shape", list(OFF_VALUES))
def test_vercel_tags_stay_off_unless_a_list_names_them(shape):
    for tag, want in (("vision", (False, True)), ("tool-use", (True, False))):
        inputs = ["image"] if tag == "tool-use" else None
        params = ["tools"] if tag == "vision" else None
        got = _vision_and_tools("vercel", inputs=inputs, params=params, tags=_fill(OFF_VALUES[shape], tag))
        assert got == want, (tag, got)
    assert _vision_and_tools("vercel", tags=["vision", "tool-use"]) == (True, True)
