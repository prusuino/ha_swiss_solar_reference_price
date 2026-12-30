"""DataUpdateCoordinator for the Swiss (SFOE) solar reference market price."""
from __future__ import annotations

import csv
import io
import logging
from typing import TYPE_CHECKING, Any

from aiohttp import ClientTimeout

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .const import CSV_URL, DOMAIN, RETRY_INTERVAL, UPDATE_INTERVAL

from .correction import Quarter, QuarterCorrection, parse_quarter
from .issues import IssueReporter

if TYPE_CHECKING:
    from .spot import SpotPriceCoordinator

_LOGGER = logging.getLogger(__name__)


class SolarReferencePriceCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Fetches the quarterly reference market prices published by the SFOE."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=UPDATE_INTERVAL,
        )
        self.issues = IssueReporter(hass, entry.entry_id)
        # Set by the entry setup: the remuneration rule the entry was loaded
        # with, and the spot prices where that rule needs them.
        self.remuneration: str | None = None
        self.spot: SpotPriceCoordinator | None = None
        # Every published quarter (year, number) -> Rp/kWh, for the correction of a past one.
        self.quarter_prices: dict[Quarter, float] = {}
        self.correction = QuarterCorrection(hass, entry.entry_id)

    async def _async_update_data(self) -> dict[str, Any]:
        # After a failed read the next one comes sooner than the usual six hours.
        self.update_interval = RETRY_INTERVAL
        data = await self._async_read()
        self.update_interval = UPDATE_INTERVAL
        return data

    async def _async_read(self) -> dict[str, Any]:
        session = async_get_clientsession(self.hass)
        try:
            async with session.get(CSV_URL, timeout=ClientTimeout(total=25)) as resp:
                resp.raise_for_status()
                text = await resp.text()
        except Exception as err:
            self.issues.failure("unreachable", {"host": "www.bfe-ogd.ch"})
            raise UpdateFailed(
                f"SFOE reference market price source unreachable: {err}",
                translation_domain=DOMAIN,
                translation_key="source_unreachable",
                translation_placeholders={"error": str(err)},
            ) from err
        self.issues.clear("unreachable")

        try:
            rows = list(csv.DictReader(io.StringIO(text)))
            if not rows:
                raise ValueError("Empty CSV response")
            rows.sort(key=lambda r: (int(r["Year"]), r["Period"]))
            history = [
                {
                    "quarter": f"{r['Period']} {r['Year']}",
                    "rp_kwh": round(float(r["Price_pv_CHF_MWh"]) / 10, 2),
                }
                for r in rows
            ]
            quarter_prices = {
                parse_quarter(f"{r['Period']} {r['Year']}"): round(float(r["Price_pv_CHF_MWh"]) / 10, 2) for r in rows
            }
            latest = rows[-1]
            # Converted inside the guard as well: a row that passed the
            # comprehension above cannot fail here, but keeping every access
            # to the CSV within the same try means a future column change is
            # reported as a data problem, not as an unhandled error.
            chf_kwh = round(float(latest["Price_pv_CHF_MWh"]) / 1000, 5)
        except Exception as err:
            self.issues.failure("unreadable", {"host": "www.bfe-ogd.ch"})
            raise UpdateFailed(
                f"Failed to parse the SFOE CSV: {err}",
                translation_domain=DOMAIN,
                translation_key="csv_unreadable",
                translation_placeholders={"error": str(err)},
            ) from err
        self.issues.clear("unreadable")
        self.quarter_prices = quarter_prices

        return {
            "quarter": history[-1]["quarter"],
            "rp_kwh": history[-1]["rp_kwh"],
            "chf_kwh": chf_kwh,
            "history": history[-8:],
            "quarters_total": len(history),
            "last_checked": dt_util.utcnow().isoformat(),
        }
