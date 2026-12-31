"""Fixtures for Evides Tarieven tests."""
from __future__ import annotations

from pathlib import Path

import pytest

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    """Load custom_components/ in every test."""
    yield


@pytest.fixture(autouse=True)
async def fixed_time(hass, freezer):
    """Run every test in 2026, in the Dutch time zone."""
    await hass.config.async_set_time_zone("Europe/Amsterdam")
    freezer.move_to("2026-12-31 12:00:00+01:00")


@pytest.fixture
def twee_jaren_html() -> str:
    """The page in December: next year's table is listed above the current one."""
    return (FIXTURES / "tarieven_2026_2027.html").read_text(encoding="utf-8")


@pytest.fixture
def tarieven_html() -> str:
    """Trimmed copy of the real Evides tarieven page."""
    return (FIXTURES / "tarieven_2026.html").read_text(encoding="utf-8")
