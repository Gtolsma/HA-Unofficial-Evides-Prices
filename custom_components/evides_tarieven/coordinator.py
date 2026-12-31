"""DataUpdateCoordinator for Evides Tarieven.

Scrapes the public Evides tariff page (https://www.evides.nl/service/tarieven)
for the yearly drinking-water tariffs (vastrecht, variabel tarief per m3 and
belasting op leidingwater per m3).

The page has no stable CSS classes/ids to rely on, so parsing is done by
matching Dutch label text in the table rows rather than by selector. This is
inherently fragile against a redesign of the Evides website; if Evides
changes the wording of the row labels this integration will stop finding
values, raise a repair issue and mark the affected sensors unavailable rather
than silently returning wrong numbers.

From December on the page lists next year's tariffs next to the current ones.
Each table is therefore tied to the year in its heading, and next year's
tariffs are only used once that year has actually started.

Plain network errors are treated differently: the tariffs only change once a
year, so the last successfully scraped values (also persisted to disk, so they
survive a restart) are kept instead of making every sensor unavailable while
evides.nl is briefly unreachable.
"""
from __future__ import annotations

from datetime import datetime
import logging
import re
from typing import Any

import aiohttp
from bs4 import BeautifulSoup, Tag

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .const import (
    ATTR_BRON_URL,
    ATTR_JAAR,
    ATTR_JAAR_BRON,
    ATTR_JAREN,
    ATTR_LAATST_GECONTROLEERD,
    DOMAIN,
    EVENT_TARIEF_GEWIJZIGD,
    ISSUE_PAGINA_GEWIJZIGD,
    JAAR_BRON_EERDER_JAAR,
    JAAR_BRON_GESCHAT,
    JAAR_BRON_PAGINA,
    KEY_BELASTING_LEIDINGWATER,
    KEY_VARIABEL_TARIEF,
    KEY_VASTRECHT,
    REQUEST_TIMEOUT_SECONDS,
    SCRAPED_KEYS,
    TARIEVEN_URL,
)

_LOGGER = logging.getLogger(__name__)

STORAGE_VERSION = 1

# Row-label matchers -> data key. Matched case-insensitively against the
# text of the *first* cell of each table row. Order matters: more specific
# patterns first.
_LABEL_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"vastrecht", re.IGNORECASE), KEY_VASTRECHT),
    (re.compile(r"variabel\s+tarief", re.IGNORECASE), KEY_VARIABEL_TARIEF),
    (
        re.compile(r"belasting\s+op\s+leidingwater|\bbol\b", re.IGNORECASE),
        KEY_BELASTING_LEIDINGWATER,
    ),
]

# Human-readable labels used in the repair issue for missing rows.
_KEY_LABELS = {
    KEY_VASTRECHT: "Vastrecht",
    KEY_VARIABEL_TARIEF: "Variabel tarief",
    KEY_BELASTING_LEIDINGWATER: "Belasting op Leidingwater (BoL)",
}

_PRICE_RE = re.compile(r"€\s*([\d.,]+)")
# "Drinkwatertarieven 2026": the heading above each year's table.
_YEAR_HEADING_RE = re.compile(r"drinkwater\s*tarieven\s+(20\d{2})", re.IGNORECASE)
_HEADING_TAGS = ("h1", "h2", "h3", "h4", "h5", "h6")


class OnlyFutureTariffsError(Exception):
    """The page only lists tariffs for years that have not started yet."""

    def __init__(self, jaren: dict[str, dict[str, float]]) -> None:
        super().__init__(
            f"The Evides page only lists future tariffs: {', '.join(sorted(jaren))}"
        )
        self.jaren = jaren


def _parse_euro(text: str) -> float | None:
    """Parse a Dutch-formatted euro amount like '€ 1.674,24' or '€ 0,476*'."""
    match = _PRICE_RE.search(text)
    if not match:
        return None
    raw = match.group(1).rstrip(".,")
    # NL formatting: '.' is a thousands separator, ',' is the decimal comma.
    raw = raw.replace(".", "").replace(",", ".")
    try:
        return float(raw)
    except ValueError:
        return None


def _parse_table(table: Tag) -> dict[str, float]:
    """Return the known tariffs found in a single table."""
    results: dict[str, float] = {}
    for row in table.find_all("tr"):
        cells = row.find_all(["td", "th"])
        if len(cells) < 2:
            continue
        label_text = cells[0].get_text(" ", strip=True)
        for pattern, key in _LABEL_PATTERNS:
            if key in results or not pattern.search(label_text):
                continue
            # Price is usually the last cell (the "incl. btw" column).
            for cell in reversed(cells[1:]):
                price = _parse_euro(cell.get_text(" ", strip=True))
                if price is not None:
                    results[key] = price
                    break
            break
    return results


def _table_year(table: Tag) -> int | None:
    """Return the tariff year named in the closest heading above a table."""
    heading = table.find_previous(_is_year_heading)
    if heading is None:
        return None
    match = _YEAR_HEADING_RE.search(heading.get_text(" ", strip=True))
    return int(match.group(1)) if match else None


def _is_year_heading(tag: Tag) -> bool:
    return tag.name in _HEADING_TAGS and bool(
        _YEAR_HEADING_RE.search(tag.get_text(" ", strip=True))
    )


def select_year(
    jaren: dict[str, dict[str, float]], current_year: int
) -> tuple[int, dict[str, float]] | None:
    """Pick the tariffs that apply in current_year.

    Falls back to the most recent earlier year, but never to a future one:
    those prices are not in effect yet.
    """
    years = [int(year) for year in jaren if int(year) <= current_year]
    if not years:
        return None
    year = max(years)
    return year, jaren[str(year)]


def _build_data(
    jaren: dict[str, dict[str, float]], current_year: int
) -> dict[str, Any] | None:
    """Build the coordinator data for current_year, None if nothing applies."""
    selected = select_year(jaren, current_year)
    if selected is None:
        return None
    year, values = selected
    return {
        "values": values,
        ATTR_JAAR: year,
        ATTR_JAAR_BRON: JAAR_BRON_PAGINA
        if year == current_year
        else JAAR_BRON_EERDER_JAAR,
        ATTR_JAREN: jaren,
    }


def parse_tarieven(html: str, current_year: int | None = None) -> dict[str, Any]:
    """Parse the Evides tarieven page HTML into a data dict.

    Around the turn of the year the page lists two years at once, so every
    table is matched to the year in the heading above it and the tariffs of
    current_year (default: this year, in Home Assistant's time zone) are used.

    Raises ValueError if the expected tariffs could not be found, which signals
    the caller that the page layout likely changed, and OnlyFutureTariffsError
    if the page only lists years that have not started yet.
    """
    if current_year is None:
        current_year = dt_util.now().year
    soup = BeautifulSoup(html, "html.parser")

    jaren: dict[str, dict[str, float]] = {}
    without_year: list[dict[str, float]] = []

    for table in soup.find_all("table"):
        values = _parse_table(table)
        if not values:
            continue
        year = _table_year(table)
        if year is None:
            without_year.append(values)
            continue
        known = jaren.setdefault(str(year), {})
        for key, value in values.items():
            known.setdefault(key, value)

    if jaren:
        data = _build_data(jaren, current_year)
        if data is None:
            raise OnlyFutureTariffsError(jaren)
        return data

    if not without_year:
        raise ValueError("No known tariff found on the Evides tariff page")
    if len(without_year) > 1:
        # Guessing here could silently report next year's prices.
        raise ValueError("Several tariff tables found, but none with a year")

    return {
        "values": without_year[0],
        ATTR_JAAR: current_year,
        ATTR_JAAR_BRON: JAAR_BRON_GESCHAT,
        ATTR_JAREN: {str(current_year): without_year[0]},
    }


def cache_store(hass: HomeAssistant, entry: ConfigEntry) -> Store[dict[str, Any]]:
    """Return the store holding the last successfully scraped tariffs."""
    return Store(hass, STORAGE_VERSION, f"{DOMAIN}.{entry.entry_id}")


def _reselect(
    stored: dict[str, Any] | None, current_year: int
) -> dict[str, Any] | None:
    """Re-pick the right year from earlier data.

    Lets the switch on January 1st happen even if evides.nl is unreachable.
    """
    if stored is None:
        return None
    if stored[ATTR_JAAR] == current_year:
        return stored
    jaren = stored.get(ATTR_JAREN) or {str(stored[ATTR_JAAR]): stored["values"]}
    data = _build_data(jaren, current_year)
    return None if data is None else {**stored, **data}


class EvidesTariefCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Coordinator that periodically scrapes the Evides tarieven page."""

    config_entry: ConfigEntry

    def __init__(
        self, hass: HomeAssistant, entry: ConfigEntry, update_interval
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=update_interval,
        )
        self._store = cache_store(hass, entry)
        self._cache: dict[str, Any] | None = None

    async def async_load_cache(self) -> None:
        """Load the last successfully scraped tariffs from disk."""
        self._cache = await self._store.async_load()

    async def async_check_new_year(self, now: datetime) -> None:
        """Switch tariffs right after midnight on January 1st.

        Without this the switch would wait for the next scheduled check, which
        can be up to 30 days away.
        """
        if self.data is None or self.data[ATTR_JAAR] != dt_util.now().year:
            await self.async_refresh()

    async def _async_update_data(self) -> dict[str, Any]:
        current_year = dt_util.now().year
        stored = self.data or self._cache
        # What the sensors should show if the page can't be used right now.
        # None if only tariffs of a future year are known (version 1.2.0 could
        # store those).
        previous = _reselect(stored, current_year)

        session = async_get_clientsession(self.hass)
        try:
            async with session.get(
                TARIEVEN_URL,
                timeout=aiohttp.ClientTimeout(total=REQUEST_TIMEOUT_SECONDS),
            ) as response:
                response.raise_for_status()
                html = await response.text()
        except (aiohttp.ClientError, TimeoutError) as err:
            if previous is not None:
                _LOGGER.warning(
                    "Could not fetch the Evides tariff page (%s); keeping the "
                    "last known tariffs from %s",
                    err,
                    previous.get(ATTR_LAATST_GECONTROLEERD),
                )
                self._async_fire_change_event(stored, previous)
                return previous
            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="fetch_failed",
                translation_placeholders={"error": str(err) or type(err).__name__},
            ) from err

        try:
            parsed = await self.hass.async_add_executor_job(
                parse_tarieven, html, current_year
            )
        except OnlyFutureTariffsError as err:
            if previous is not None:
                _LOGGER.warning("%s; keeping the tariffs of %s", err, previous[ATTR_JAAR])
                return previous
            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="only_future_tariffs",
                translation_placeholders={"years": ", ".join(sorted(err.jaren))},
            ) from err
        except ValueError as err:
            self._async_create_page_issue(list(SCRAPED_KEYS))
            raise UpdateFailed(
                translation_domain=DOMAIN, translation_key="page_changed"
            ) from err

        missing = [key for key in SCRAPED_KEYS if key not in parsed["values"]]
        if missing:
            _LOGGER.warning(
                "Not all tariffs were found on the Evides page, missing: %s",
                ", ".join(missing),
            )
            self._async_create_page_issue(missing)
        else:
            ir.async_delete_issue(self.hass, DOMAIN, ISSUE_PAGINA_GEWIJZIGD)

        parsed[ATTR_BRON_URL] = TARIEVEN_URL
        parsed[ATTR_LAATST_GECONTROLEERD] = dt_util.utcnow().isoformat()

        if previous is not None:
            self._async_fire_change_event(stored, parsed)

        self._cache = parsed
        await self._store.async_save(parsed)
        return parsed

    def _async_create_page_issue(self, missing: list[str]) -> None:
        ir.async_create_issue(
            self.hass,
            DOMAIN,
            ISSUE_PAGINA_GEWIJZIGD,
            is_fixable=False,
            severity=ir.IssueSeverity.ERROR,
            translation_key=ISSUE_PAGINA_GEWIJZIGD,
            translation_placeholders={
                "ontbrekend": ", ".join(_KEY_LABELS[key] for key in missing),
                "url": TARIEVEN_URL,
            },
            learn_more_url="https://github.com/Gtolsma/HA-Unofficial-Evides-Prices/issues",
        )

    def _async_fire_change_event(
        self, previous: dict[str, Any], current: dict[str, Any]
    ) -> None:
        """Fire an event when one or more tariffs changed since the last check."""
        oud = previous.get("values", {})
        nieuw = current["values"]
        gewijzigd = [
            key for key in nieuw if key in oud and oud[key] != nieuw[key]
        ]
        if not gewijzigd:
            return
        _LOGGER.info("Evides tariffs changed: %s", ", ".join(gewijzigd))
        self.hass.bus.async_fire(
            EVENT_TARIEF_GEWIJZIGD,
            {
                "gewijzigd": gewijzigd,
                "oud": {key: oud[key] for key in gewijzigd},
                "nieuw": {key: nieuw[key] for key in gewijzigd},
                ATTR_JAAR: current[ATTR_JAAR],
            },
        )
