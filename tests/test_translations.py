"""Every language must cover the same texts."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

BASE = Path(__file__).parents[1] / "custom_components" / "evides_tarieven"


def _load(name: str) -> dict:
    return json.loads((BASE / name).read_text(encoding="utf-8"))


def _keys(data: dict, prefix: str = "") -> set[str]:
    keys: set[str] = set()
    for key, value in data.items():
        path = f"{prefix}.{key}"
        keys |= _keys(value, path) if isinstance(value, dict) else {path}
    return keys


@pytest.mark.parametrize("language", ["en", "en-GB", "nl"])
def test_complete(language: str) -> None:
    assert _keys(_load(f"translations/{language}.json")) == _keys(_load("strings.json"))


def test_english_sensor_names_match() -> None:
    """Home Assistant builds entity IDs from these names."""
    us, gb = (_load(f"translations/{lang}.json")["entity"]["sensor"] for lang in ("en", "en-GB"))
    assert {k: v["name"] for k, v in us.items()} == {k: v["name"] for k, v in gb.items()}
