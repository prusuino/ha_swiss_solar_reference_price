"""The day-ahead prices of the Swiss market area from SMARD, the electricity
market platform of Germany's Federal Network Agency (Bundesnetzagentur): a
source for the spot rule that needs no account.

SMARD publishes each series as one file per week, listed in an index, and
adds tomorrow's prices at about 11:50. The
data are to be credited as "Bundesnetzagentur | SMARD.de".
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from aiohttp import ClientSession, ClientTimeout

from .const import SMARD_URL

# The series "day-ahead price, Switzerland" in EUR/MWh.
SERIES = 259
WEEK_MS = 7 * 86400 * 1000


def parse_week(payload: dict[str, Any], start: datetime, end: datetime) -> dict[int, float]:
    """A week's file as {start of the quarter-hour in unix seconds: EUR/MWh},
    cut to `start`..`end`. Quarter-hours not published yet have no price."""
    first, last = start.timestamp(), end.timestamp()
    return {
        int(moment) // 1000: float(price)
        for moment, price in payload["series"]
        if price is not None and first <= int(moment) // 1000 < last
    }


async def _async_get(session: ClientSession, name: str) -> Any:
    async with session.get(f"{SMARD_URL}/{name}", timeout=ClientTimeout(total=15)) as resp:
        resp.raise_for_status()
        return await resp.json(content_type=None)


async def async_read_prices(session: ClientSession, start: datetime, end: datetime) -> dict[int, float]:
    """The Swiss day-ahead prices from `start` to `end`: the index, then the
    one or two weeks the time asked for falls into. On a Sunday tomorrow is
    in the next week's file: while that one cannot be read, today still counts."""
    index = await _async_get(session, "index_quarterhour.json")
    first_ms, last_ms = start.timestamp() * 1000, end.timestamp() * 1000
    weeks = [int(week) for week in index["timestamps"] if first_ms - WEEK_MS < int(week) < last_ms]
    prices: dict[int, float] = {}
    for week in sorted(weeks):
        try:
            prices.update(parse_week(await _async_get(session, f"{SERIES}_DE_quarterhour_{week}.json"), start, end))
        except Exception:
            if not prices:
                raise
    return prices
