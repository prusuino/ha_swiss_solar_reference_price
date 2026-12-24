"""The day-ahead spot price of the Swiss market area, for the remuneration
of fed-in electricity from 2027.

From 1 January 2027 the Energy Ordinance (EnV, Art. 12 para. 1) defines the
market price that a grid operator pays, where nothing else is agreed, as
the price on the spot market in day-ahead trading for the Swiss market
area, converted at the daily exchange rate of the Swiss National Bank; on
weekends and public holidays the rate of the last working day applies.

Two sources are read for it, both without an account:

- the day-ahead prices by the quarter-hour in EUR/MWh from Energy-Charts
  (Fraunhofer ISE, licence CC BY 4.0),
- the EUR rate from the Swiss National Bank's feed of daily rates (Zurich,
  11 a.m.).

Both are asked sparingly: the prices once for today and, from the early
afternoon, until tomorrow's are published; the rate a few times a day
until the one of the day is there.
"""
from __future__ import annotations

import logging
import re
from datetime import date, datetime, timedelta
from typing import Any

from aiohttp import ClientTimeout

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .const import DOMAIN, RATE_URL, SPOT_URL
from .issues import IssueReporter

_LOGGER = logging.getLogger(__name__)

QUARTER = timedelta(minutes=15)

# Tomorrow's prices come out of the auction around 13:00; asking earlier
# would only return today's again.
TOMORROW_FROM_HOUR = 13
# The rate of the day is fixed at 11:00 and published shortly after noon.
RATE_FROM_HOUR = 12
RATE_RETRY = timedelta(hours=3)

_RATE = re.compile(r"1 EUR = (\d+(?:\.\d+)?) CHF[^<]*?(\d{4}-\d{2}-\d{2})T")


def parse_prices(payload: dict[str, Any]) -> dict[int, float]:
    """The answer of the price interface as {start of the stretch in unix
    seconds: EUR/MWh}. Stretches without a price are left out."""
    seconds, prices = payload["unix_seconds"], payload["price"]
    if not isinstance(seconds, list) or not isinstance(prices, list) or len(seconds) != len(prices):
        raise ValueError("unix_seconds and price do not match")
    return {int(second): float(price) for second, price in zip(seconds, prices) if price is not None}


def parse_rate(feed: str) -> tuple[str, float]:
    """The EUR rate of the National Bank's feed: (day as YYYY-MM-DD, CHF for 1 EUR)."""
    match = _RATE.search(feed)
    if not match:
        raise ValueError("no EUR rate in the feed")
    return match.group(2), float(match.group(1))


def step_of(prices: dict[int, float]) -> int:
    """The length of a stretch in seconds: the smallest distance between two
    starts (a quarter of an hour today, an hour in older data)."""
    starts = sorted(prices)
    gaps = [b - a for a, b in zip(starts, starts[1:]) if b > a]
    return min(gaps) if gaps else int(QUARTER.total_seconds())


def rate_for(rates: dict[str, float], day: date) -> tuple[str, float] | None:
    """The rate that applies to a day: its own, or the latest one before it
    (weekends, public holidays, and a day whose rate is not published yet)."""
    earlier = [key for key in rates if key <= day.isoformat()]
    if not earlier:
        return None
    key = max(earlier)
    return key, rates[key]


class SpotPriceCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Keeps the day-ahead prices of today and tomorrow and the EUR rate."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        super().__init__(
            hass, _LOGGER, config_entry=entry, name=f"{DOMAIN}_spot", update_interval=timedelta(hours=1)
        )
        self.issues = IssueReporter(hass, entry.entry_id)
        self._prices: dict[int, float] = {}
        self._rates: dict[str, float] = {}
        self._rate_asked: datetime | None = None

    def _covers(self, day: date) -> bool:
        start = dt_util.start_of_local_day(datetime.combine(day, datetime.min.time()))
        return int(start.timestamp()) in self._prices

    def _prices_due(self, now: datetime) -> bool:
        today = now.date()
        if not self._covers(today):
            return True
        return now.hour >= TOMORROW_FROM_HOUR and not self._covers(today + timedelta(days=1))

    def _rate_due(self, now: datetime) -> bool:
        if not self._rates:
            return True
        if now.date().isoformat() in self._rates or now.hour < RATE_FROM_HOUR or now.weekday() >= 5:
            return False
        return self._rate_asked is None or now - self._rate_asked >= RATE_RETRY

    async def _async_get(self, url: str, params: dict[str, Any] | None = None) -> Any:
        session = async_get_clientsession(self.hass)
        async with session.get(url, params=params, timeout=ClientTimeout(total=25)) as resp:
            resp.raise_for_status()
            return await (resp.json(content_type=None) if params is not None else resp.text())

    async def _async_update_data(self) -> dict[str, Any]:
        now = dt_util.now()
        if self._prices_due(now):
            today = now.date()
            try:
                payload = await self._async_get(
                    SPOT_URL,
                    {"bzn": "CH", "start": today.isoformat(), "end": (today + timedelta(days=1)).isoformat()},
                )
                fresh = parse_prices(payload)
            except Exception as err:
                self.issues.failure("spot_unreachable", {"host": "api.energy-charts.info"})
                if not self._prices:
                    raise UpdateFailed(
                        f"Day-ahead prices could not be read: {err}",
                        translation_domain=DOMAIN,
                        translation_key="spot_unreachable",
                        translation_placeholders={"error": str(err)},
                    ) from err
                _LOGGER.debug("Day-ahead prices could not be read, keeping the ones already known: %s", err)
            else:
                self.issues.clear("spot_unreachable")
                # Yesterday's prices are no longer needed.
                keep_from = int(dt_util.start_of_local_day(now).timestamp())
                self._prices = {start: price for start, price in {**self._prices, **fresh}.items() if start >= keep_from}

        if self._rate_due(now):
            self._rate_asked = now
            try:
                day, rate = parse_rate(await self._async_get(RATE_URL))
            except Exception as err:
                self.issues.failure("rate_unreachable", {"host": "www.snb.ch"})
                _LOGGER.debug("The EUR rate could not be read: %s", err)
            else:
                self.issues.clear("rate_unreachable")
                self._rates[day] = rate
                for old in sorted(self._rates)[:-7]:
                    del self._rates[old]

        return {
            "prices": dict(sorted(self._prices.items())),
            "step": step_of(self._prices),
            "rates": dict(self._rates),
            "last_checked": dt_util.utcnow().isoformat(),
        }

    def chf_kwh_at(self, moment: datetime) -> dict[str, Any] | None:
        """The price of the stretch `moment` falls into: `chf_kwh`,
        `eur_mwh`, the `rate` used and the day it is from (`rate_date`).
        None where no price or no rate is known."""
        data = self.data
        if not data or not data["prices"]:
            return None
        step = data["step"]
        start = int(moment.timestamp()) // step * step
        eur_mwh = data["prices"].get(start)
        rate = rate_for(data["rates"], dt_util.as_local(moment).date())
        if eur_mwh is None or rate is None:
            return None
        return {
            "chf_kwh": eur_mwh * rate[1] / 1000,
            "eur_mwh": eur_mwh,
            "rate": rate[1],
            "rate_date": rate[0],
            "start": dt_util.as_local(dt_util.utc_from_timestamp(start)),
            "end": dt_util.as_local(dt_util.utc_from_timestamp(start + step)),
        }

    def curve(self, day: date, surcharge_chf_kwh: float) -> list[dict[str, Any]]:
        """The prices of a day, surcharge included: one entry per stretch
        with `start`, `end` (local ISO times) and `value` in CHF/kWh."""
        data = self.data
        if not data:
            return []
        first = dt_util.start_of_local_day(datetime.combine(day, datetime.min.time()))
        last = dt_util.start_of_local_day(datetime.combine(day + timedelta(days=1), datetime.min.time()))
        out = []
        for start in data["prices"]:
            if not first.timestamp() <= start < last.timestamp():
                continue
            price = self.chf_kwh_at(dt_util.utc_from_timestamp(start))
            if price is None:
                continue
            out.append(
                {
                    "start": price["start"].isoformat(),
                    "end": price["end"].isoformat(),
                    "value": round(price["chf_kwh"] + surcharge_chf_kwh, 5),
                }
            )
        return out
