"""The day-ahead prices of the Swiss market area from the ENTSO-E
Transparency Platform: an optional second source for the spot rule, asked
only while Energy-Charts cannot be read and only with the user's own token.

The interface takes the token as a part of the address, and the text of a
client error repeats the address. No such error therefore leaves this
module: it raises its own, which name the kind of failure only.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from xml.etree import ElementTree

from aiohttp import ClientError, ClientSession, ClientTimeout

from .const import ENTSOE_URL

SWITZERLAND = "10YCH-SWISSGRIDZ"
DAY_AHEAD_PRICES = "A44"
QUARTER = 900

_RESOLUTIONS = {"PT15M": 900, "PT30M": 1800, "PT60M": 3600, "PT1H": 3600}


class EntsoeError(Exception):
    """The prices could not be read."""


class EntsoeTokenError(EntsoeError):
    """The token was refused."""


def _local(tag: str) -> str:
    """The name of an element without its namespace, which carries a version."""
    return tag.rpartition("}")[2]


def _text(element: ElementTree.Element, name: str) -> str | None:
    for child in element:
        if _local(child.tag) == name:
            return (child.text or "").strip()
    return None


def _moment(text: str) -> int:
    return int(datetime.strptime(text, "%Y-%m-%dT%H:%MZ").replace(tzinfo=timezone.utc).timestamp())


def _period(period: ElementTree.Element) -> tuple[int, dict[int, float]]:
    """The resolution of a period in seconds, and its prices by the
    quarter-hour. A position that is left out repeats the price before it
    (curve type A03)."""
    interval = next(child for child in period if _local(child.tag) == "timeInterval")
    start, end = _moment(_text(interval, "start") or ""), _moment(_text(interval, "end") or "")
    step = _RESOLUTIONS[_text(period, "resolution") or ""]
    points = {
        int(_text(point, "position") or ""): float(_text(point, "price.amount") or "")
        for point in period
        if _local(point.tag) == "Point"
    }
    prices: dict[int, float] = {}
    price: float | None = None
    for index in range((end - start) // step):
        price = points.get(index + 1, price)
        if price is None:
            continue
        for quarter in range(step // QUARTER):
            prices[start + index * step + quarter * QUARTER] = price
    return step, prices


def parse_document(text: str) -> dict[int, float]:
    """The answer as {start of the quarter-hour in unix seconds: EUR/MWh};
    empty where the platform has no prices for the time asked for.

    A day can come in more than one series: the first auction counts, and of
    that the finest resolution."""
    try:
        root = ElementTree.fromstring(text)
        if _local(root.tag) == "Acknowledgement_MarketDocument":
            return {}  # "No matching data found"
        if _local(root.tag) != "Publication_MarketDocument":
            raise ValueError("not a price document")
        found: list[tuple[int, int, dict[int, float]]] = []
        for series in root:
            if _local(series.tag) != "TimeSeries" or _text(series, "currency_Unit.name") != "EUR":
                continue
            auction = int(_text(series, "classificationSequence_AttributeInstanceComponent.position") or 1)
            for period in series:
                if _local(period.tag) == "Period":
                    step, prices = _period(period)
                    found.append((auction, step, prices))
    except (ElementTree.ParseError, KeyError, StopIteration, ValueError) as err:
        raise EntsoeError("the answer has an unknown format") from err
    merged: dict[int, float] = {}
    for _, _, prices in sorted(found, key=lambda item: item[:2], reverse=True):
        merged.update(prices)
    return merged


async def async_read_prices(session: ClientSession, token: str, start: datetime, end: datetime) -> dict[int, float]:
    """The Swiss day-ahead prices from `start` to `end`."""
    params = {
        "securityToken": token,
        "documentType": DAY_AHEAD_PRICES,
        "in_Domain": SWITZERLAND,
        "out_Domain": SWITZERLAND,
        "periodStart": start.astimezone(timezone.utc).strftime("%Y%m%d%H%M"),
        "periodEnd": end.astimezone(timezone.utc).strftime("%Y%m%d%H%M"),
    }
    try:
        async with session.get(ENTSOE_URL, params=params, timeout=ClientTimeout(total=25)) as resp:
            status, text = resp.status, await resp.text()
    except (ClientError, TimeoutError, UnicodeDecodeError) as err:
        raise EntsoeError(f"no answer ({type(err).__name__})") from None
    if status == 401:
        raise EntsoeTokenError("the token was refused")
    if status != 200:
        raise EntsoeError(f"status {status}")
    return {
        moment: price
        for moment, price in parse_document(text).items()
        if start.timestamp() <= moment < end.timestamp()
    }


async def async_token_refused(session: ClientSession, token: str, now: datetime) -> bool:
    """Whether the platform refuses the token. An outage is no refusal: the
    token is then taken as it is, and tried when it is needed."""
    try:
        await async_read_prices(session, token, now, now + timedelta(days=1))
    except EntsoeTokenError:
        return True
    except EntsoeError:
        return False
    return False
