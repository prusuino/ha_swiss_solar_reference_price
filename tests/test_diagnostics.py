"""The diagnostics download: what it carries, what it redacts and how it
keeps long values short."""
from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone

from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.solar_reference_price.const import CONF_MIN_PRICE_RP, CSV_URL, DOMAIN
from custom_components.solar_reference_price.diagnostics import (
    MAX_ITEMS,
    MAX_TEXT,
    REDACTED,
    _compact,
    _coordinator_info,
    async_get_config_entry_diagnostics,
)

from .test_coordinator import CSV


async def test_download_of_a_loaded_entry(
    hass: HomeAssistant, enable_custom_integrations, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.get(CSV_URL, text=CSV)
    entry = MockConfigEntry(
        domain=DOMAIN, title="My house", unique_id="only-one", data={"name": "My house", "location": ""},
        options={CONF_MIN_PRICE_RP: 7.0}, entry_id="01JTESTENTRY000000000AB12",
    )
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    result = await async_get_config_entry_diagnostics(hass, entry)
    json.dumps(result)  # the download is a JSON file
    assert result["entry"]["title"] == REDACTED
    assert result["entry"]["unique_id"] == REDACTED
    assert result["entry"]["data"] == {"name": REDACTED, "location": ""}
    assert result["entry"]["options"] == {CONF_MIN_PRICE_RP: 7.0}
    assert "My house" not in json.dumps(result)

    coordinator = result["coordinators"]["coordinator"]
    assert (coordinator["last_update_success"], coordinator["last_exception"]) == (True, None)
    assert coordinator["update_interval_seconds"] == 6 * 3600
    assert (coordinator["data"]["quarter"], coordinator["data"]["rp_kwh"]) == ("Q2 2026", 4.83)

    entities = {e["entity_id"]: e for e in result["entities"]}
    assert len(entities) == 8
    price = entities["sensor.solar_reference_price_ab12"]
    assert (price["state"], price["attributes"]["quarter"]) == ("4.83", "Q2 2026")
    assert price["unique_id"] == f"{entry.entry_id}_reference_price"


async def test_download_of_an_entry_that_is_not_loaded(hass: HomeAssistant, enable_custom_integrations) -> None:
    entry = MockConfigEntry(domain=DOMAIN, title="SFOE", data={}, options={})
    entry.add_to_hass(hass)
    result = await async_get_config_entry_diagnostics(hass, entry)
    assert result["entry"]["unique_id"] is None
    assert (result["coordinators"], result["entities"]) == ({}, [])


def test_of_the_last_error_only_the_type_is_kept() -> None:
    class _Coordinator:
        last_update_success = False
        last_exception = OSError("https://example.invalid/file.csv?key=secret")
        update_interval = None
        data = None

    info = _coordinator_info(_Coordinator())
    assert info == {"last_update_success": False, "last_exception": "OSError", "update_interval_seconds": None, "data": None}


def test_values_are_made_json_safe_and_short() -> None:
    @dataclass
    class _Point:
        latitude: float
        label: str

    assert _compact(_Point(46.9, "x")) == {"latitude": REDACTED, "label": "x"}
    assert _compact({"Lat": 46.9, "lon": None, "address": "", "Longitude": 7.4}) == {
        "Lat": REDACTED, "lon": None, "address": "", "Longitude": REDACTED,
    }
    assert _compact(datetime(2026, 4, 1, 12, tzinfo=timezone.utc)) == "2026-04-01T12:00:00+00:00"
    assert _compact(date(2026, 4, 1)) == "2026-04-01"
    assert _compact(timedelta(minutes=2)) == 120.0
    assert _compact((1, 2.5, True, None)) == [1, 2.5, True, None]
    assert _compact(b"raw") == "b'raw'"  # anything else by its text

    text = _compact("x" * (MAX_TEXT + 50))
    assert (len(text), text[-1]) == (MAX_TEXT + 1, "…")

    many = _compact(list(range(MAX_ITEMS + 5)))
    assert (len(many), many[-1]) == (MAX_ITEMS + 1, f"… 5 more ({MAX_ITEMS + 5} total)")
    keys = _compact({f"k{n}": n for n in range(MAX_ITEMS + 2)})
    assert (len(keys), keys["…"]) == (MAX_ITEMS + 1, f"2 more keys ({MAX_ITEMS + 2} total)")

    nested: dict = {}
    level = nested
    for _ in range(12):
        level["deeper"] = {}
        level = level["deeper"]
    assert "…" in json.dumps(_compact(nested), ensure_ascii=False)
