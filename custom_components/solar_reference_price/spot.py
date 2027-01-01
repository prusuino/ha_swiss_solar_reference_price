"""The day-ahead spot price of the Swiss market area, for the remuneration
of fed-in electricity from 2027.

From 1 January 2027 the Energy Ordinance (EnV, Art. 12 para. 1) defines the
market price that a grid operator pays, where nothing else is agreed, as
the price on the spot market in day-ahead trading for the Swiss market
area, converted at the daily exchange rate of the Swiss National Bank; on
weekends and public holidays the rate of the last working day applies.

Two things are read for it:

- the day-ahead prices by the quarter-hour in EUR/MWh,
- the EUR rate from the Swiss National Bank's feed of daily rates (Zurich,
  11 a.m.).

The prices have three possible sources: Energy-Charts (Fraunhofer ISE,
licence CC BY 4.0) and SMARD (Bundesnetzagentur, smard.py), both without an
account, and the ENTSO-E Transparency Platform with the user's own token
(entsoe.py). The user chooses which of them are used and in which order.
The first one is asked; the next one only while the one before it cannot be
read or lacks a day that should be out, and only for the days still missing.

The sources are asked sparingly: the prices once for today and, from 11:30,
until tomorrow's are published; the rate from noon until the one of the
day is there. What was read is stored, so a restart
neither loses it nor asks for it again.
"""
from __future__ import annotations

import logging
import re
from datetime import date, datetime, time, timedelta
from collections.abc import Mapping
from typing import Any

from aiohttp import ClientResponseError, ClientTimeout

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .const import (
    CONF_ENTSOE_TOKEN,
    CONF_SOURCES,
    DOMAIN,
    KEY_ENERGY_CHARTS,
    KEY_ENTSOE,
    KEY_SMARD,
    RATE_URL,
    SOURCE_CREDITS,
    SOURCE_ENERGY_CHARTS,
    SOURCE_ENTSOE,
    SOURCE_HOSTS,
    SOURCE_NAMES,
    SOURCE_SMARD,
    SPOT_URL,
)
from .entsoe import EntsoeError, EntsoeTokenError
from .entsoe import async_read_prices as async_read_entsoe
from .smard import async_read_prices as async_read_smard
from .issues import IssueReporter

_LOGGER = logging.getLogger(__name__)

QUARTER = 900
TIMEOUT = ClientTimeout(total=15)

# The Swiss day-ahead auction closes at 11:00, before the coupled European
# ones, and its prices are out by 11:15; SMARD has them at 11:50.
TOMORROW_FROM = time(11, 30)
# The rate of the day is fixed at 11:00 and published between noon and
# about 14:00. It is asked for every hour through the afternoon, and seldom
# after that: on a public holiday there is none.
RATE_FROM_HOUR = 12
RATE_UNTIL_HOUR = 18
# A little less than the hour between two updates, which is not exact.
RATE_RETRY = timedelta(minutes=55)
RATE_RETRY_SELDOM = timedelta(hours=6)
RATES_KEPT = 10

# The title of an item names the day of the rate. The date in its description
# is when the feed was published, the same one for the rates of all days.
_RATE = re.compile(r"<title>[^<]*?(\d+(?:\.\d+)?) CHF = 1 EUR (\d{4}-\d{2}-\d{2})\b")
# The format of the stored rates. Version 1.11.1 could store an older rate
# under the latest day; what it stored is read again.
RATES_FORMAT = 2


def parse_prices(payload: dict[str, Any]) -> dict[int, float]:
    """The answer of the price interface as {start of the quarter-hour in
    unix seconds: EUR/MWh}. Stretches without a price are left out, longer
    ones than a quarter of an hour are spread over their quarters."""
    seconds, prices = payload["unix_seconds"], payload["price"]
    if not isinstance(seconds, list) or not isinstance(prices, list) or len(seconds) != len(prices):
        raise ValueError("unix_seconds and price do not match")
    starts = sorted(int(second) for second in seconds)
    step = max(min((b - a for a, b in zip(starts, starts[1:]) if b > a), default=QUARTER), QUARTER)
    return {
        int(second) + offset: float(price)
        for second, price in zip(seconds, prices)
        if price is not None
        for offset in range(0, step, QUARTER)
    }


def parse_rates(feed: str) -> dict[str, float]:
    """The EUR rates of the National Bank's feed, which holds those of the
    last days: {day as YYYY-MM-DD: CHF for 1 EUR}."""
    rates = {day: float(rate) for rate, day in _RATE.findall(feed)}
    if not rates:
        raise ValueError("no EUR rate in the feed")
    return rates


def last_rate_day(now: datetime) -> date:
    """The latest day whose rate should be published by now, public
    holidays left aside: today from noon on, or the working day before."""
    day = now.date() if now.hour >= RATE_FROM_HOUR else now.date() - timedelta(days=1)
    while day.weekday() >= 5:
        day -= timedelta(days=1)
    return day


def rate_for(rates: dict[str, float], day: date) -> tuple[str, float] | None:
    """The rate that applies to a day: its own, or the latest one before it
    (weekends, public holidays, and a day whose rate is not published yet)."""
    earlier = [key for key in rates if key <= day.isoformat()]
    if not earlier:
        return None
    key = max(earlier)
    return key, rates[key]


def chosen_sources(options: Mapping[str, Any]) -> list[str]:
    """The keys of the price sources an entry uses, in their order. An entry
    from before the choice existed has the two sources without an account,
    and ENTSO-E after them if it has a token."""
    stored = [key for key in options.get(CONF_SOURCES) or [] if key in SOURCE_NAMES]
    if stored:
        return stored
    return [KEY_ENERGY_CHARTS, KEY_SMARD, *([KEY_ENTSOE] if options.get(CONF_ENTSOE_TOKEN) else [])]


def spot_store(hass: HomeAssistant, entry_id: str) -> Store[dict[str, Any]]:
    """Where an entry keeps the prices and rates over a restart."""
    return Store(hass, 1, f"{DOMAIN}.spot_{entry_id}")


class SpotPriceCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Keeps the day-ahead prices of today and tomorrow and the EUR rate."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        super().__init__(
            hass, _LOGGER, config_entry=entry, name=f"{DOMAIN}_spot", update_interval=timedelta(hours=1)
        )
        self.issues = IssueReporter(hass, entry.entry_id)
        self._store = spot_store(hass, entry.entry_id)
        self._prices: dict[int, float] = {}
        self._rates: dict[str, float] = {}
        self._rate_asked: datetime | None = None
        self._rates_checked = True
        # Which source the prices of a day are from (day as YYYY-MM-DD).
        self._sources: dict[str, str] = {}
        # What went wrong at the last read, by source, for the diagnostics.
        self._source_errors: dict[str, str] = {}
        self.entsoe_token: str | None = entry.options.get(CONF_ENTSOE_TOKEN)
        self.source_keys = chosen_sources(entry.options)

    @staticmethod
    def _quarters(day: str) -> range:
        """The starts of a day's quarter-hours; 92 or 100 where the clock changes."""
        first = datetime.combine(date.fromisoformat(day), time.min)
        return range(
            int(dt_util.start_of_local_day(first).timestamp()),
            int(dt_util.start_of_local_day(first + timedelta(days=1)).timestamp()),
            QUARTER,
        )

    def _settled(self) -> set[str]:
        """The days that need no other read: complete, and from a source
        that is still chosen."""
        chosen = {SOURCE_NAMES[key] for key in self.source_keys}
        return {
            day
            for day, source in self._sources.items()
            if source in chosen and all(start in self._prices for start in self._quarters(day))
        }

    @staticmethod
    def _wanted(now: datetime) -> set[str]:
        """The days whose prices should be out: today, and tomorrow from 11:30."""
        days = {now.date().isoformat()}
        if now.time() >= TOMORROW_FROM:
            days.add((now.date() + timedelta(days=1)).isoformat())
        return days

    def _rate_due(self, now: datetime) -> bool:
        if not self._rates:
            return True  # without any rate there is no price
        if not self._rates_checked:
            return self._rate_asked is None or now - self._rate_asked >= RATE_RETRY
        if max(self._rates) >= last_rate_day(now).isoformat():
            return False
        if self._rate_asked is None:
            return True
        today_expected = now.weekday() < 5 and RATE_FROM_HOUR <= now.hour < RATE_UNTIL_HOUR
        return now - self._rate_asked >= (RATE_RETRY if today_expected else RATE_RETRY_SELDOM)

    async def _async_get(self, url: str, params: dict[str, Any] | None = None) -> Any:
        session = async_get_clientsession(self.hass)
        async with session.get(url, params=params, timeout=TIMEOUT) as resp:
            resp.raise_for_status()
            return await (resp.json(content_type=None) if params is not None else resp.text())

    async def async_restore(self) -> None:
        """Take over what was read before the restart, as far as it still applies."""
        try:
            stored = await self._store.async_load()
            if not stored:
                return
            prices = {int(start): float(price) for start, price in stored["prices"].items()}
            rates = {date.fromisoformat(day).isoformat(): float(rate) for day, rate in stored["rates"].items()}
            sources = {str(day): str(source) for day, source in stored.get("sources", {}).items()}
        except Exception as err:
            _LOGGER.warning("Stored spot prices not usable, reading them again: %s", err)
            return
        self._prices = self._current(prices)
        self._rates = rates
        self._rates_checked = stored.get("rates_format") == RATES_FORMAT
        self._sources = self._current_sources(sources)

    @staticmethod
    def _current(prices: dict[int, float]) -> dict[int, float]:
        """The prices from today on; yesterday's are no longer needed."""
        keep_from = int(dt_util.start_of_local_day().timestamp())
        return {start: price for start, price in prices.items() if start >= keep_from}

    def _current_sources(self, sources: dict[str, str]) -> dict[str, str]:
        """The source of each day there are prices for; what version 1.9.4
        stored without one is from Energy-Charts."""
        days = sorted({self._day_of(start) for start in self._prices})
        return {day: sources.get(day, SOURCE_ENERGY_CHARTS) for day in days}

    @staticmethod
    def _day_of(start: int) -> str:
        return dt_util.as_local(dt_util.utc_from_timestamp(start)).date().isoformat()

    def _by_day(self, prices: dict[int, float]) -> dict[str, dict[int, float]]:
        days: dict[str, dict[int, float]] = {}
        for start, price in prices.items():
            days.setdefault(self._day_of(start), {})[start] = price
        return days

    async def _async_read_from(self, source: str, today: date) -> dict[int, float]:
        """The prices of today and tomorrow as one source has them."""
        if source == SOURCE_ENERGY_CHARTS:
            return await self._async_read_prices(today)
        first = dt_util.start_of_local_day(datetime.combine(today, datetime.min.time()))
        last = dt_util.start_of_local_day(datetime.combine(today + timedelta(days=2), datetime.min.time()))
        session = async_get_clientsession(self.hass)
        if source == SOURCE_SMARD:
            return await async_read_smard(session, first, last)
        try:
            return await async_read_entsoe(session, self.entsoe_token or "", first, last)
        except EntsoeError:
            raise
        except Exception as err:
            # Its text could repeat the address, and with it the token.
            raise EntsoeError(type(err).__name__) from None

    def _sources_to_ask(self) -> list[str]:
        """The chosen sources in their order; ENTSO-E only with a token."""
        names = [SOURCE_NAMES[key] for key in self.source_keys]
        return [name for name in names if name != SOURCE_ENTSOE or self.entsoe_token]

    async def _async_read_due(self, today: str, wanted: set[str]) -> Exception | None:
        """Ask the sources in their order until the wanted days are there,
        and take over what they have. A settled day stays as it is, so its
        curve never changes source. Of today an incomplete curve is taken
        as well where no source has more; an incomplete tomorrow waits.
        Returns the first error where it matters: none of the sources
        answered, or there is no price at all for today."""
        settled = self._settled()
        fresh: dict[str, tuple[str, dict[int, float]]] = {}
        partial: tuple[str, dict[int, float]] | None = None
        errors: list[Exception] = []
        self._source_errors = {}
        answered = False
        for source in self._sources_to_ask():
            try:
                prices = await self._async_read_from(source, date.fromisoformat(today))
            except Exception as err:
                if isinstance(err, EntsoeTokenError):
                    self.issues.raise_now("entsoe_token_refused", {"host": "transparency.entsoe.eu"})
                _LOGGER.debug("Day-ahead prices could not be read from %s: %s", source, err)
                status = f" {err.status}" if isinstance(err, ClientResponseError) else ""
                self._source_errors[source] = f"{type(err).__name__}{status}"
                errors.append(err)
                continue
            if source == SOURCE_ENTSOE:
                self.issues.clear("entsoe_token_refused")
            answered = True
            for day, values in self._by_day(prices).items():
                if day in settled or day in fresh:
                    continue
                if all(start in values for start in self._quarters(day)):
                    fresh[day] = (source, values)
                elif day == today and (partial is None or len(values) > len(partial[1])):
                    partial = (source, values)
            if wanted <= settled | fresh.keys():
                break

        known = self._by_day(self._prices).get(today, {})
        if partial is not None and today not in fresh and len(partial[1]) > len(known):
            fresh[today] = partial
        for day, (source, values) in fresh.items():
            self._prices = {start: price for start, price in self._prices.items() if self._day_of(start) != day}
            self._prices.update(values)
            self._sources[day] = source
        self._prices = self._current(self._prices)
        self._sources = self._current_sources(self._sources)
        return errors[0] if errors and (not answered or today not in self._sources) else None

    async def _async_read_prices(self, today: date) -> dict[int, float]:
        """The prices of today and tomorrow. Where the source refuses the
        request with the two dates, it is asked once more without them: it
        then answers with the present day."""
        try:
            payload = await self._async_get(
                SPOT_URL,
                {"bzn": "CH", "start": today.isoformat(), "end": (today + timedelta(days=1)).isoformat()},
            )
        except ClientResponseError as err:
            try:
                payload = await self._async_get(SPOT_URL, {"bzn": "CH"})
            except Exception:
                raise err from None
        return parse_prices(payload)

    async def _async_update_data(self) -> dict[str, Any]:
        now = dt_util.now()
        changed = False

        # The rate first: it does not depend on whether the prices can be read.
        if self._rate_due(now):
            self._rate_asked = now
            try:
                rates = parse_rates(await self._async_get(RATE_URL))
            except Exception as err:
                self.issues.failure("rate_unreachable", {"host": "www.snb.ch"})
                _LOGGER.debug("The EUR rate could not be read: %s", err)
            else:
                self.issues.clear("rate_unreachable")
                merged = {**self._rates, **rates}
                rates = {day: merged[day] for day in sorted(merged)[-RATES_KEPT:]}
                changed = rates != self._rates or not self._rates_checked
                self._rates, self._rates_checked = rates, True

        failed: Exception | None = None
        wanted = self._wanted(now)
        if not wanted <= self._settled():
            before = (self._prices, dict(self._sources))
            today = now.date().isoformat()
            failed = await self._async_read_due(today, wanted)
            # Sources that all answer, but with no price for today (an empty
            # list, nothing but gaps): no error, and no price either.
            empty = failed is None and today not in self._sources and bool(self._sources_to_ask())
            if failed is not None or empty:
                hosts = ", ".join(SOURCE_HOSTS[source] for source in self._sources_to_ask())
                self.issues.failure("spot_unreachable", {"host": hosts})
                if empty:
                    _LOGGER.debug("Every source answered, but none has a price for today (%s); keeping the ones already known", hosts)
                else:
                    _LOGGER.debug("Day-ahead prices could not be read from any source, keeping the ones already known")
            else:
                self.issues.clear("spot_unreachable")
            changed = changed or before != (self._prices, self._sources)

        if changed:
            await self._store.async_save(
                {
                    "prices": self._prices,
                    "rates": self._rates,
                    "rates_format": RATES_FORMAT if self._rates_checked else None,
                    "sources": self._sources,
                }
            )
        if failed is not None and not self._prices:
            raise UpdateFailed(
                f"Day-ahead prices could not be read: {failed}",
                translation_domain=DOMAIN,
                translation_key="spot_unreachable",
                translation_placeholders={"error": str(failed)},
            ) from failed

        return {
            "prices": dict(sorted(self._prices.items())),
            "rates": dict(self._rates),
            "sources": dict(self._sources),
            "source_errors": dict(self._source_errors),
            "last_checked": dt_util.utcnow().isoformat(),
        }

    def source_of(self, day: date) -> str | None:
        """The source of a day's prices, None where there are none."""
        return self._sources.get(day.isoformat())

    @property
    def attribution(self) -> str:
        """Whom the prices and the rate shown are from."""
        used = [credit for source, credit in SOURCE_CREDITS.items() if source in self._sources.values()]
        prices = "; ".join(used or [SOURCE_CREDITS[SOURCE_ENERGY_CHARTS]])
        return f"Day-ahead prices: {prices}. EUR rate: Swiss National Bank"

    def chf_kwh_at(self, moment: datetime) -> dict[str, Any] | None:
        """The price of the stretch `moment` falls into: `chf_kwh`,
        `eur_mwh`, the `rate` used and the day it is from (`rate_date`).
        None where no price or no rate is known."""
        data = self.data
        if not data or not data["prices"]:
            return None
        start = int(moment.timestamp()) // QUARTER * QUARTER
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
            "end": dt_util.as_local(dt_util.utc_from_timestamp(start + QUARTER)),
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
