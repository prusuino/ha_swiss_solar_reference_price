"""Corrects the feed-in compensation of a past quarter in the statistics.

The SFOE publishes the reference market price of a quarter about two weeks
after its end. Until then the feed-in price is that of an earlier quarter,
and with it the energy dashboard has already added up the compensation.
This module works the quarter out again, hour by hour: the energy fed in,
as the statistics hold it, times the price that was published in the end.

Everything goes through the recorder's own functions, the database is never
touched directly. The statistics hold a running total, so two steps belong
together: the hours of the quarter get their new totals, and every total
after the quarter moves by the difference. The compensation of each hour as
it was before the first correction is stored first, so a correction can be
taken back, and what was written is read back and compared.
"""
from __future__ import annotations

import asyncio
import logging
import re
from copy import copy
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any
from zoneinfo import ZoneInfo

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import DOMAIN

if TYPE_CHECKING:
    from homeassistant.components.recorder.models import StatisticData

_LOGGER = logging.getLogger(__name__)

_ZURICH = ZoneInfo("Europe/Zurich")
_HOUR = timedelta(hours=1)
_AFTER = timedelta(days=3)  # read past the quarter's end: the first hour there tells whether both steps arrived
_CURRENCY = "CHF"
SAME_CHF = 0.005  # a smaller difference is none
_CHECKS = 30  # times the written totals are looked for, a second apart

type Quarter = tuple[int, int]  # year, 1…4


def correction_store(hass: HomeAssistant, entry_id: str) -> Store[dict[str, Any]]:
    """What the corrected hours held before."""
    return Store(hass, 1, f"{DOMAIN}.corrections.{entry_id}")


def parse_quarter(text: str) -> Quarter:
    """`Q3 2026`, as the sensor's attribute names it, or `2026 Q3`."""
    if (found := re.fullmatch(r"\s*Q([1-4])[\s/-]*(\d{4})\s*", text, re.IGNORECASE)) is not None:
        return int(found[2]), int(found[1])
    if (found := re.fullmatch(r"\s*(\d{4})[\s/-]*Q([1-4])\s*", text, re.IGNORECASE)) is not None:
        return int(found[1]), int(found[2])
    raise _invalid("quarter_invalid", quarter=text)


def quarter_name(quarter: Quarter) -> str:
    return f"Q{quarter[1]} {quarter[0]}"


def quarter_span(quarter: Quarter) -> tuple[datetime, datetime]:
    """Start and end of a quarter by the Swiss clock, in UTC."""
    year, number = quarter
    begin = datetime(year, 3 * number - 2, 1, tzinfo=_ZURICH)
    end = datetime(year + 1, 1, 1, tzinfo=_ZURICH) if number == 4 else datetime(year, 3 * number + 1, 1, tzinfo=_ZURICH)
    return begin.astimezone(UTC), end.astimezone(UTC)


def _invalid(key: str, **placeholders: str) -> ServiceValidationError:
    return ServiceValidationError(translation_domain=DOMAIN, translation_key=key, translation_placeholders=placeholders or None)


@dataclass(frozen=True)
class FeedIn:
    """A grid export of the energy dashboard that is priced with this integration's sensor."""

    energy: str  # statistic id of the energy fed in
    compensation: str  # statistic id of what the dashboard adds up for it


async def async_feed_ins(hass: HomeAssistant, entry_id: str) -> list[FeedIn]:
    """The exports whose price is the feed-in price sensor of this entry."""
    if "energy" not in hass.config.components or "recorder" not in hass.config.components:
        raise _invalid("no_feed_in")
    from homeassistant.components.energy.data import async_get_manager

    price = er.async_get(hass).async_get_entity_id("sensor", DOMAIN, f"{entry_id}_feedin_price")
    data: Any = (await async_get_manager(hass)).data or {}
    sensors: dict[str, str] = hass.data.get("energy", {}).get("cost_sensors", {})
    found = []
    for source in data.get("energy_sources", []):
        if source.get("type") != "grid":
            continue
        # until early 2026 a grid source held its exports as a list, under other names
        exports = [(flow.get("stat_energy_to"), flow.get("entity_energy_price")) for flow in source.get("flow_to") or []]
        exports.append((source.get("stat_energy_to"), source.get("entity_energy_price_export")))
        for energy, priced_by in exports:
            if energy and price is not None and priced_by == price and energy in sensors:
                found.append(FeedIn(energy, sensors[energy]))
    if not found:
        raise _invalid("no_feed_in")
    return found


@dataclass
class Hours:
    """The statistics of one export over a quarter."""

    feed_in: FeedIn
    metadata: Any  # of the compensation, as the recorder holds it
    rows: list[dict[str, Any]]  # the compensation of the quarter: start, change, sum, state, last_reset
    energy: dict[datetime, float]  # hour -> kWh
    after: tuple[datetime, float] | None  # the first hour past the quarter and its compensation

    @property
    def before_chf(self) -> float:
        return sum(row["change"] for row in self.rows)


def _read(hass: HomeAssistant, feed_in: FeedIn, begin: datetime, end: datetime) -> Hours:
    """Read one export's hours; runs in the recorder's executor."""
    from homeassistant.components.recorder.statistics import get_metadata, statistics_during_period

    known = get_metadata(hass, statistic_ids={feed_in.compensation})
    metadata = known[feed_in.compensation][1] if feed_in.compensation in known else None
    energy = statistics_during_period(hass, begin, end, {feed_in.energy}, "hour", {"energy": "kWh"}, {"change"})
    money = statistics_during_period(
        hass, begin, end + _AFTER, {feed_in.compensation}, "hour", None, {"change", "sum", "state", "last_reset"}
    )
    rows: list[dict[str, Any]] = []
    after = None
    for found in money.get(feed_in.compensation, []):
        row: dict[str, Any] = dict(found)
        if row.get("sum") is None:
            continue
        row["start"] = dt_util.utc_from_timestamp(row["start"])
        row["change"] = float(row.get("change") or 0.0)
        if row["start"] < end:
            rows.append(row)
        elif after is None:
            after = (row["start"], row["change"])
    return Hours(
        feed_in,
        metadata,
        rows,
        {dt_util.utc_from_timestamp(row["start"]): float(row.get("change") or 0.0) for row in energy.get(feed_in.energy, [])},
        after,
    )


async def async_read(hass: HomeAssistant, feed_in: FeedIn, quarter: Quarter) -> Hours:
    from homeassistant.components.recorder import get_instance

    begin, end = quarter_span(quarter)
    hours = await get_instance(hass).async_add_executor_job(_read, hass, feed_in, begin, end)
    if hours.metadata is None or not hours.rows:
        raise _invalid("no_statistics", quarter=quarter_name(quarter), statistic=feed_in.compensation)
    if hours.metadata["unit_of_measurement"] != _CURRENCY:
        raise _invalid("wrong_currency", currency=str(hours.metadata["unit_of_measurement"]))
    return hours


def new_totals(rows: list[dict[str, Any]], target: dict[datetime, float]) -> tuple[list[StatisticData], float]:
    """The rows with the totals that make each hour count its target, and
    by how much the last one moved. An hour without a target keeps what it
    counted."""
    moved = 0.0
    out: list[Any] = []
    for row in rows:
        moved += target.get(row["start"], row["change"]) - row["change"]
        last_reset = row.get("last_reset")
        out.append(
            {
                "start": row["start"],
                "state": row.get("state"),
                "sum": row["sum"] + moved,
                "last_reset": None if last_reset is None else dt_util.utc_from_timestamp(last_reset),
            }
        )
    return out, moved


def _arrived(old: Hours, now: Hours, target: dict[datetime, float], after: float | None) -> bool:
    """Whether the quarter counts what it should and the time after it what it did before."""
    wanted = sum(target.get(row["start"], row["change"]) for row in old.rows)
    if len(now.rows) != len(old.rows) or abs(now.before_chf - wanted) > SAME_CHF:
        return False
    if old.after is None or after is None:
        return True
    return now.after is not None and now.after[0] == old.after[0] and abs(now.after[1] - after) <= SAME_CHF


async def _async_write(hass: HomeAssistant, hours: Hours, quarter: Quarter, target: dict[datetime, float], after: float | None) -> None:
    """Write the quarter; `after` is what the first hour past it has to count."""
    from homeassistant.components.recorder import get_instance
    from homeassistant.components.recorder.statistics import async_import_statistics

    totals, moved = new_totals(hours.rows, target)
    if after is not None and hours.after is not None:
        moved += after - hours.after[1]  # nothing, unless an earlier attempt broke off between the two steps
    # The recorder works its queue off in order: nothing comes between the two.
    async_import_statistics(hass, copy(hours.metadata), totals)
    get_instance(hass).async_adjust_statistics(hours.feed_in.compensation, quarter_span(quarter)[1], moved, _CURRENCY)
    for _ in range(_CHECKS):
        await asyncio.sleep(1)
        if _arrived(hours, await async_read(hass, hours.feed_in, quarter), target, after):
            return
    raise HomeAssistantError(
        translation_domain=DOMAIN,
        translation_key="not_arrived",
        translation_placeholders={"quarter": quarter_name(quarter), "statistic": hours.feed_in.compensation},
    )


class QuarterCorrection:
    """Corrects quarters of one entry and takes corrections back."""

    def __init__(self, hass: HomeAssistant, entry_id: str) -> None:
        self._hass = hass
        self._entry_id = entry_id
        self._store = correction_store(hass, entry_id)
        self._lock = asyncio.Lock()  # one at a time: each works on the totals the one before left

    async def async_correct(self, quarter: Quarter, price_chf_kwh: float, apply: bool) -> list[dict[str, Any]]:
        """Work the quarter out with this price; write it only with `apply`."""
        async with self._lock:
            # All exports are read before the first is written: what cannot be read stops the whole.
            found = [await async_read(self._hass, feed_in, quarter) for feed_in in await async_feed_ins(self._hass, self._entry_id)]
            out = []
            for hours in found:
                target = {row["start"]: hours.energy.get(row["start"], 0.0) * price_chf_kwh for row in hours.rows}
                moved = sum(target.values()) - hours.before_chf
                # The same total can hide hours at another price: they are compared one by one.
                differs = any(abs(target[row["start"]] - row["change"]) > SAME_CHF / 50 for row in hours.rows)
                write = apply and (differs or await self._async_pending(quarter, hours))
                if write:
                    after = await self._async_remember(quarter, hours, price_chf_kwh)
                    await _async_write(self._hass, hours, quarter, target, after)
                    await self._async_done(quarter, hours)
                counted = [hours.energy.get(row["start"], 0.0) for row in hours.rows]
                out.append(
                    {
                        "energy_statistic": hours.feed_in.energy,
                        "compensation_statistic": hours.feed_in.compensation,
                        "energy_kwh": round(sum(counted), 3),
                        # fed in while nothing was added up for it, such as before the price was set in the dashboard
                        "energy_without_compensation_kwh": round(abs(sum(hours.energy.values()) - sum(counted)), 3),
                        "before_chf": round(hours.before_chf, 2),
                        "after_chf": round(sum(target.values()), 2),
                        "difference_chf": round(moved, 2),
                        "applied": write,
                    }
                )
            return out

    async def async_undo(self, quarter: Quarter) -> list[dict[str, Any]]:
        """Give the quarter back what it held before its first correction."""
        async with self._lock:
            stored = await self._store.async_load() or {}
            name = quarter_name(quarter)
            if not stored.get(name):
                raise _invalid("nothing_to_undo", quarter=name)
            out = []
            for compensation, kept in list(stored[name].items()):
                hours = await async_read(self._hass, FeedIn(kept["energy"], compensation), quarter)
                target = {dt_util.utc_from_timestamp(int(start)): value for start, value in kept["hours"].items()}
                before = hours.before_chf
                await _async_write(self._hass, hours, quarter, target, await self._async_remember(quarter, hours))
                after = sum(target.get(row["start"], row["change"]) for row in hours.rows)
                stored = await self._store.async_load() or {}
                del stored[name][compensation]
                await self._store.async_save({key: value for key, value in stored.items() if value})
                out.append(
                    {
                        "compensation_statistic": compensation,
                        "before_chf": round(before, 2),
                        "after_chf": round(after, 2),
                        "difference_chf": round(after - before, 2),
                    }
                )
            return out

    async def _async_pending(self, quarter: Quarter, hours: Hours) -> bool:
        """Whether an earlier attempt broke off."""
        stored = await self._store.async_load() or {}
        return "pending" in stored.get(quarter_name(quarter), {}).get(hours.feed_in.compensation, {})

    async def _async_done(self, quarter: Quarter, hours: Hours) -> None:
        stored = await self._store.async_load() or {}
        stored[quarter_name(quarter)][hours.feed_in.compensation].pop("pending", None)
        await self._store.async_save(stored)

    async def _async_remember(self, quarter: Quarter, hours: Hours, price: float | None = None) -> float | None:
        """Store what the hours hold, unless an earlier correction already
        did, and until the writing is done what the first hour past the
        quarter holds. Returns the latter: from the attempt before, if that
        one broke off."""
        stored = await self._store.async_load() or {}
        kept = stored.setdefault(quarter_name(quarter), {}).setdefault(
            hours.feed_in.compensation, {"energy": hours.feed_in.energy, "hours": {}}
        )
        for row in hours.rows:
            kept["hours"].setdefault(str(int(row["start"].timestamp())), row["change"])
        if price is not None:
            kept.update(price_chf_kwh=price, corrected_at=dt_util.utcnow().isoformat())
        after: float | None = kept.setdefault("pending", None if hours.after is None else hours.after[1])
        await self._store.async_save(stored)
        return after
