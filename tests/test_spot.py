"""The spot rule (Energy Ordinance Art. 12, from 2027): the feed-in price
follows the day-ahead price of the quarter-hour at the National Bank's EUR
rate, the sources are asked sparingly, and an entry on the quarterly rule
never asks them. Every network call is faked."""
from __future__ import annotations

import re
from datetime import date, datetime
from zoneinfo import ZoneInfo

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import issue_registry as ir
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.solar_reference_price.const import (
    CONF_GOO_SURCHARGE_RP,
    CONF_MIN_PRICE_RP,
    CONF_REMUNERATION,
    CSV_URL,
    DOMAIN,
    RATE_URL,
    REMUNERATION_SPOT,
    SPOT_URL,
    UPDATE_INTERVAL,
)
from custom_components.solar_reference_price.diagnostics import async_get_config_entry_diagnostics
from custom_components.solar_reference_price.spot import last_rate_day, parse_prices, parse_rates, rate_for

from .test_coordinator import CSV

ZURICH = ZoneInfo("Europe/Zurich")
SMARD = re.compile(r"https://www\.smard\.de/.*")
FEEDIN = "sensor.solar_reference_price_feedin_price_ab12"
REFERENCE = "sensor.solar_reference_price_ab12"
MONDAY = "2026-12-14 10:07:00+01:00"


def prices(*days: str, step: int = 900) -> dict:
    """The price interface's answer for whole days: 100 EUR/MWh at midnight, one more every quarter of an hour."""
    seconds, values = [], []
    for day in days:
        start = int(datetime.fromisoformat(day).replace(tzinfo=ZURICH).timestamp())
        for index in range(86400 // step):
            seconds.append(start + index * step)
            values.append(100.0 + index)
    return {"license_info": "CC BY 4.0", "unix_seconds": seconds, "price": values, "unit": "EUR / MWh"}


def rate_feed(day: str, rate: float) -> str:
    return (
        "<rss><channel><title>Current exchange rates</title>"
        f"<item><title>CH: {rate} CHF = 1 EUR {day} Daily rates (11:00)</title>"
        # the publication of the feed, not the day of the rate
        f"<description>1 EUR = {rate} CHF (Daily rates (11:00); 2027-06-30T13:04:02+02:00)</description></item>"
        f"<item><title>CH: 0.8 CHF = 1 USD {day} Daily rates (11:00)</title>"
        "<description>1 USD = 0.8 CHF (Daily rates (11:00); 2027-06-30T13:04:02+02:00)</description></item>"
        "</channel></rss>"
    )


def serve(mock: AiohttpClientMocker, spot=None, rate=None) -> None:
    """What the three sources answer from now on; None means the source refuses."""
    mock.clear_requests()
    mock.get(CSV_URL, text=CSV)
    mock.get(SPOT_URL, json=spot) if spot is not None else mock.get(SPOT_URL, status=503)
    mock.get(RATE_URL, text=rate) if rate is not None else mock.get(RATE_URL, status=503)
    mock.get(SMARD, status=503)  # the second source without an account; its own tests are in test_smard.py


def asked(mock: AiohttpClientMocker, url: str) -> int:
    return sum(1 for call in mock.mock_calls if str(call[1]).startswith(url))


@pytest.fixture
async def zurich(hass: HomeAssistant, freezer):
    await hass.config.async_set_time_zone("Europe/Zurich")
    freezer.move_to(MONDAY)
    return freezer


def spot_entry(hass: HomeAssistant, **options) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN, title="SFOE", data={}, entry_id="01JTESTENTRY000000000AB12",
        options={CONF_REMUNERATION: REMUNERATION_SPOT, CONF_MIN_PRICE_RP: 6.0, CONF_GOO_SURCHARGE_RP: 2.0, **options},
    )
    entry.add_to_hass(hass)
    return entry


async def setup(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


async def travel(hass: HomeAssistant, freezer, when: str) -> None:
    freezer.move_to(when)
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)


def test_the_answers_of_the_two_sources_are_read() -> None:
    assert parse_prices({"unix_seconds": [0, 900, 1800], "price": [10, None, 12.5]}) == {0: 10.0, 1800: 12.5}
    with pytest.raises(ValueError):
        parse_prices({"unix_seconds": [0, 900], "price": [10]})
    # prices by the hour are spread over the four quarters, a missing one is not filled
    hourly = parse_prices({"unix_seconds": [0, 3600, 7200], "price": [1, None, 3]})
    assert hourly == {0: 1.0, 900: 1.0, 1800: 1.0, 2700: 1.0, 7200: 3.0, 8100: 3.0, 9000: 3.0, 9900: 3.0}
    assert parse_prices({"unix_seconds": [], "price": []}) == {}
    # the feed holds the rates of the last days
    feed = rate_feed("2026-12-11", 0.9279) + rate_feed("2026-12-10", 0.93)
    assert parse_rates(feed) == {"2026-12-11": 0.9279, "2026-12-10": 0.93}
    with pytest.raises(ValueError):
        parse_rates("<rss><channel/></rss>")


@pytest.mark.parametrize(
    ("now", "day"),
    [
        ("2026-12-14 11:59", "2026-12-11"),  # Monday morning: Friday's
        ("2026-12-14 12:00", "2026-12-14"),
        ("2026-12-12 15:00", "2026-12-11"),  # Saturday
        ("2026-12-16 08:00", "2026-12-15"),
    ],
)
def test_the_day_whose_rate_should_be_out(now: str, day: str) -> None:
    assert last_rate_day(datetime.fromisoformat(now)) == date.fromisoformat(day)


def test_a_day_without_its_own_rate_takes_the_last_one_before() -> None:
    rates = {"2026-12-10": 0.93, "2026-12-11": 0.9279}
    assert rate_for(rates, date(2026, 12, 11)) == ("2026-12-11", 0.9279)
    assert rate_for(rates, date(2026, 12, 13)) == ("2026-12-11", 0.9279)  # Sunday: Friday's rate
    assert rate_for(rates, date(2026, 12, 9)) is None


async def test_the_feedin_price_follows_the_quarter_hour(
    hass: HomeAssistant, enable_custom_integrations, aioclient_mock: AiohttpClientMocker, zurich
) -> None:
    serve(aioclient_mock, spot=prices("2026-12-14"), rate=rate_feed("2026-12-11", 0.9279))
    await setup(hass, spot_entry(hass))

    state = hass.states.get(FEEDIN)
    # 10:00-10:15 is the 41st quarter: 140 EUR/MWh x 0.9279 = 12.9906 Rp/kWh, plus 2 Rp guarantee of origin
    assert state.state == "0.14991"
    attributes = state.attributes
    assert attributes["remuneration"] == "spot"
    assert (attributes["spot_price_eur_mwh"], attributes["spot_price_chf_kwh"]) == (140.0, 0.12991)
    assert (attributes["exchange_rate"], attributes["exchange_rate_date"]) == (0.9279, "2026-12-11")
    # the latest published quarter was 4.83 Rp, 1.17 Rp below the minimum of 6
    assert (attributes["premium_quarter"], attributes["premium_chf_kwh"]) == ("Q2 2026", 0.0117)
    assert len(attributes["raw_today"]) == 96 and attributes["raw_tomorrow"] == []
    assert attributes["raw_today"][40] == {
        "start": "2026-12-14T10:00:00+01:00", "end": "2026-12-14T10:15:00+01:00", "value": 0.14991,
    }
    assert attributes["prices_until"] == "2026-12-15T00:00:00+01:00"
    assert "Energy-Charts" in attributes["attribution"]
    assert hass.states.get(REFERENCE).state == "4.83"  # the quarterly sensor is unchanged

    await travel(hass, zurich, "2026-12-14 10:15:00+01:00")
    assert hass.states.get(FEEDIN).state == "0.15083"  # 141 EUR/MWh
    assert asked(aioclient_mock, SPOT_URL) == 1  # moved on without asking again


async def test_tomorrow_and_the_rate_of_the_day_are_fetched_from_noon_on(
    hass: HomeAssistant, enable_custom_integrations, aioclient_mock: AiohttpClientMocker, zurich
) -> None:
    serve(aioclient_mock, spot=prices("2026-12-14"), rate=rate_feed("2026-12-11", 0.9279))
    await setup(hass, spot_entry(hass))

    await travel(hass, zurich, "2026-12-14 11:29:00+01:00")
    assert (asked(aioclient_mock, SPOT_URL), asked(aioclient_mock, RATE_URL)) == (1, 1)  # nothing new to expect yet

    serve(aioclient_mock, spot=prices("2026-12-14", "2026-12-15"), rate=rate_feed("2026-12-14", 0.93))
    await travel(hass, zurich, "2026-12-14 13:09:00+01:00")
    attributes = hass.states.get(FEEDIN).attributes
    assert len(attributes["raw_tomorrow"]) == 96
    assert attributes["exchange_rate_date"] == "2026-12-14"
    assert hass.states.get(FEEDIN).state == "0.16136"  # 13:00 is the 53rd quarter: 152 EUR/MWh x 0.93 + 2 Rp
    # tomorrow has no rate of its own yet: today's is used
    assert attributes["raw_tomorrow"][0]["value"] == 0.113
    assert (asked(aioclient_mock, SPOT_URL), asked(aioclient_mock, RATE_URL)) == (1, 1)

    await travel(hass, zurich, "2026-12-14 15:10:00+01:00")
    assert (asked(aioclient_mock, SPOT_URL), asked(aioclient_mock, RATE_URL)) == (1, 1)  # complete: no more requests today

    # the next day starts with what is already known; yesterday is dropped with the next read
    await travel(hass, zurich, "2026-12-15 00:15:00+01:00")
    assert hass.states.get(FEEDIN).attributes["spot_price_eur_mwh"] == 101.0
    assert len(hass.states.get(FEEDIN).attributes["raw_today"]) == 96


async def test_without_the_spot_prices_the_entry_loads_and_has_no_feedin_price(
    hass: HomeAssistant, enable_custom_integrations, aioclient_mock: AiohttpClientMocker, zurich
) -> None:
    serve(aioclient_mock)
    entry = spot_entry(hass)
    await setup(hass, entry)
    assert entry.state is ConfigEntryState.LOADED
    assert hass.states.get(FEEDIN).state == STATE_UNKNOWN
    assert hass.states.get(FEEDIN).attributes["raw_today"] == []
    assert hass.states.get(REFERENCE).state == "4.83"

    registry = ir.async_get(hass)
    assert registry.async_get_issue(DOMAIN, f"spot_unreachable_{entry.entry_id}") is None
    await entry.runtime_data.spot.async_refresh()
    await entry.runtime_data.spot.async_refresh()
    assert registry.async_get_issue(DOMAIN, f"spot_unreachable_{entry.entry_id}") is not None
    assert registry.async_get_issue(DOMAIN, f"rate_unreachable_{entry.entry_id}") is not None  # asked for on its own

    serve(aioclient_mock, spot=prices("2026-12-14"), rate=rate_feed("2026-12-11", 0.9279))
    await entry.runtime_data.spot.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get(FEEDIN).state == "0.14991"
    assert registry.async_get_issue(DOMAIN, f"spot_unreachable_{entry.entry_id}") is None


def without_the_sfoe_file(mock: AiohttpClientMocker) -> None:
    mock.clear_requests()
    mock.get(CSV_URL, status=503)
    mock.get(SPOT_URL, json=prices("2026-12-14"))
    mock.get(RATE_URL, text=rate_feed("2026-12-11", 0.9279))


async def test_a_failed_read_of_the_sfoe_file_leaves_the_spot_price(
    hass: HomeAssistant, enable_custom_integrations, aioclient_mock: AiohttpClientMocker, zurich
) -> None:
    serve(aioclient_mock, spot=prices("2026-12-14"), rate=rate_feed("2026-12-11", 0.9279))
    entry = spot_entry(hass)
    await setup(hass, entry)
    before = hass.states.get(FEEDIN).attributes

    without_the_sfoe_file(aioclient_mock)
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get(REFERENCE).state == STATE_UNAVAILABLE
    state = hass.states.get(FEEDIN)
    assert state.state == "0.14991"
    assert state.attributes == before  # the curves, and the premium of the quarter read before
    assert len(state.attributes["raw_today"]) == 96


async def test_the_spot_rule_starts_without_the_sfoe_file(
    hass: HomeAssistant, enable_custom_integrations, aioclient_mock: AiohttpClientMocker, zurich
) -> None:
    without_the_sfoe_file(aioclient_mock)
    entry = spot_entry(hass)
    await setup(hass, entry)
    assert entry.state is ConfigEntryState.LOADED
    assert hass.states.get(REFERENCE).state == STATE_UNAVAILABLE
    state = hass.states.get(FEEDIN)
    assert state.state == "0.14991" and len(state.attributes["raw_today"]) == 96
    for key in ("reference_price_chf_kwh", "premium_quarter", "premium_chf_kwh"):
        assert state.attributes[key] is None

    # the file is asked for again after an hour, not after six
    serve(aioclient_mock, spot=prices("2026-12-14"), rate=rate_feed("2026-12-11", 0.9279))
    await travel(hass, zurich, "2026-12-14 11:08:00+01:00")
    assert hass.states.get(REFERENCE).state == "4.83"
    assert hass.states.get(FEEDIN).attributes["premium_quarter"] == "Q2 2026"
    assert entry.runtime_data.update_interval == UPDATE_INTERVAL


async def test_the_spot_rule_without_any_source_is_tried_again(
    hass: HomeAssistant, enable_custom_integrations, aioclient_mock: AiohttpClientMocker, zurich
) -> None:
    aioclient_mock.get(CSV_URL, status=503)
    aioclient_mock.get(SPOT_URL, status=503)
    aioclient_mock.get(RATE_URL, status=503)
    entry = spot_entry(hass)
    await setup(hass, entry)
    assert entry.state is ConfigEntryState.SETUP_RETRY


async def test_prices_already_read_keep_applying_while_the_source_is_down(
    hass: HomeAssistant, enable_custom_integrations, aioclient_mock: AiohttpClientMocker, zurich
) -> None:
    serve(aioclient_mock, spot=prices("2026-12-14"), rate=rate_feed("2026-12-11", 0.9279))
    await setup(hass, spot_entry(hass))
    serve(aioclient_mock)
    await travel(hass, zurich, "2026-12-14 13:09:00+01:00")
    assert hass.states.get(FEEDIN).state == "0.16104"  # 152 EUR/MWh at Friday's rate
    assert hass.states.get(FEEDIN).attributes["raw_tomorrow"] == []


async def test_the_prices_and_the_rate_survive_a_restart(
    hass: HomeAssistant, enable_custom_integrations, aioclient_mock: AiohttpClientMocker, zurich, hass_storage
) -> None:
    serve(aioclient_mock, spot=prices("2026-12-14", "2026-12-15"), rate=rate_feed("2026-12-14", 0.93))
    entry = spot_entry(hass)
    zurich.move_to("2026-12-14 14:00:00+01:00")
    await setup(hass, entry)
    before = hass.states.get(FEEDIN)

    # both sources are down at the restart: nothing is missing, and nothing is asked for
    serve(aioclient_mock)
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    after = hass.states.get(FEEDIN)
    assert (after.state, after.attributes) == (before.state, before.attributes)
    assert len(after.attributes["raw_tomorrow"]) == 96
    assert (asked(aioclient_mock, SPOT_URL), asked(aioclient_mock, RATE_URL)) == (0, 0)

    # the next day the restart still finds that day's prices, and drops yesterday's
    zurich.move_to("2026-12-15 08:00:00+01:00")
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get(FEEDIN).attributes["spot_price_eur_mwh"] == 132.0
    assert len(entry.runtime_data.spot.data["prices"]) == 96

    # once they have run out there is no price; an old one is never shown
    zurich.move_to("2026-12-16 08:00:00+01:00")
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get(FEEDIN).state == STATE_UNKNOWN
    assert hass.states.get(FEEDIN).attributes["raw_today"] == []

    key = f"{DOMAIN}.spot_{entry.entry_id}"
    assert key in hass_storage
    await hass.config_entries.async_remove(entry.entry_id)
    assert key not in hass_storage


async def test_a_damaged_store_is_ignored(
    hass: HomeAssistant, enable_custom_integrations, aioclient_mock: AiohttpClientMocker, zurich, hass_storage
) -> None:
    entry = spot_entry(hass)
    key = f"{DOMAIN}.spot_{entry.entry_id}"
    hass_storage[key] = {"version": 1, "key": key, "data": {"prices": {"x": "y"}, "rates": {}}}
    serve(aioclient_mock, spot=prices("2026-12-14"), rate=rate_feed("2026-12-11", 0.9279))
    await setup(hass, entry)
    assert hass.states.get(FEEDIN).state == "0.14991"


async def test_the_rate_is_read_while_the_prices_cannot_be(
    hass: HomeAssistant, enable_custom_integrations, aioclient_mock: AiohttpClientMocker, zurich, hass_storage
) -> None:
    serve(aioclient_mock, rate=rate_feed("2026-12-11", 0.9279))
    entry = spot_entry(hass)
    await setup(hass, entry)
    assert hass.states.get(FEEDIN).state == STATE_UNKNOWN
    assert hass_storage[f"{DOMAIN}.spot_{entry.entry_id}"]["data"]["rates"] == {"2026-12-11": 0.9279}


async def test_a_refused_request_with_dates_is_tried_without(
    hass: HomeAssistant, enable_custom_integrations, aioclient_mock: AiohttpClientMocker, zurich
) -> None:
    aioclient_mock.get(CSV_URL, text=CSV)
    aioclient_mock.get(RATE_URL, text=rate_feed("2026-12-11", 0.9279))
    aioclient_mock.get(SPOT_URL, params={"bzn": "CH", "start": "2026-12-14", "end": "2026-12-15"}, status=503)
    aioclient_mock.get(SPOT_URL, params={"bzn": "CH"}, json=prices("2026-12-14"))
    await setup(hass, spot_entry(hass))
    assert hass.states.get(FEEDIN).state == "0.14991"
    assert asked(aioclient_mock, SPOT_URL) == 2


async def test_an_entry_on_the_quarterly_rule_never_asks_for_spot_prices(
    hass: HomeAssistant, enable_custom_integrations, aioclient_mock: AiohttpClientMocker, zurich
) -> None:
    serve(aioclient_mock, spot=prices("2026-12-14"), rate=rate_feed("2026-12-11", 0.9279))
    entry = MockConfigEntry(domain=DOMAIN, title="SFOE", data={}, options={}, entry_id="01JTESTENTRY000000000AB12")
    entry.add_to_hass(hass)
    await setup(hass, entry)
    state = hass.states.get(FEEDIN)
    assert state.state == "0.08"
    assert "remuneration" not in state.attributes and "attribution" not in state.attributes
    assert (asked(aioclient_mock, SPOT_URL), asked(aioclient_mock, RATE_URL)) == (0, 0)

    # choosing the spot rule in the Configure dialog reloads the entry with the spot prices
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_REMUNERATION: REMUNERATION_SPOT, CONF_MIN_PRICE_RP: 6, CONF_GOO_SURCHARGE_RP: 2}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert hass.states.get(FEEDIN).state == "0.14991"

    # a changed surcharge is applied at once, without a reload and without a request
    spot_before = entry.runtime_data.spot
    hass.config_entries.async_update_entry(entry, options={**entry.options, CONF_GOO_SURCHARGE_RP: 3.0})
    await hass.async_block_till_done()
    assert hass.states.get(FEEDIN).state == "0.15991"
    assert entry.runtime_data.spot is spot_before and asked(aioclient_mock, SPOT_URL) == 1


async def test_the_diagnostics_hold_the_spot_prices(
    hass: HomeAssistant, enable_custom_integrations, aioclient_mock: AiohttpClientMocker, zurich
) -> None:
    serve(aioclient_mock, spot=prices("2026-12-14"), rate=rate_feed("2026-12-11", 0.9279))
    entry = spot_entry(hass)
    await setup(hass, entry)
    result = await async_get_config_entry_diagnostics(hass, entry)
    spot = result["coordinators"]["spot"]
    assert spot["last_update_success"] is True
    assert spot["data"]["rates"] == {"2026-12-11": 0.9279} and spot["data"]["source_errors"] == {}


async def test_the_rates_missed_while_home_assistant_was_off_are_caught_up(
    hass: HomeAssistant, enable_custom_integrations, aioclient_mock: AiohttpClientMocker, zurich, hass_storage
) -> None:
    """Off from Wednesday to Saturday: Friday's rate applies at the weekend, not the stored one."""
    zurich.move_to("2026-12-12 10:00:00+01:00")
    entry = spot_entry(hass)
    key = f"{DOMAIN}.spot_{entry.entry_id}"
    hass_storage[key] = {"version": 1, "key": key, "data": {"prices": {}, "rates": {"2026-12-09": 0.5}, "sources": {}}}
    feed = rate_feed("2026-12-11", 0.9279) + rate_feed("2026-12-10", 0.93)
    serve(aioclient_mock, spot=prices("2026-12-12"), rate=feed)
    await setup(hass, entry)
    assert hass.states.get(FEEDIN).attributes["exchange_rate_date"] == "2026-12-11"
    assert set(entry.runtime_data.spot.data["rates"]) == {"2026-12-09", "2026-12-10", "2026-12-11"}


async def test_the_rate_is_asked_for_seldom_when_there_is_none_for_the_day(
    hass: HomeAssistant, enable_custom_integrations, aioclient_mock: AiohttpClientMocker, zurich
) -> None:
    """A public holiday: hourly in the afternoon, seldom in the evening."""
    serve(aioclient_mock, spot=prices("2026-12-14", "2026-12-15"), rate=rate_feed("2026-12-11", 0.9279))
    await setup(hass, spot_entry(hass))
    for hour in range(12, 24):
        await travel(hass, zurich, f"2026-12-14 {hour}:09:00+01:00")
    assert asked(aioclient_mock, RATE_URL) == 1 + 6 + 1  # at the start, 12 to 17, and 23 o'clock


@pytest.mark.parametrize(("day", "quarters"), [("2026-10-25", 100), ("2027-03-28", 92)])
async def test_a_day_on_which_the_clock_changes_is_complete(
    hass: HomeAssistant, enable_custom_integrations, aioclient_mock: AiohttpClientMocker, zurich, day: str, quarters: int
) -> None:
    zurich.move_to(f"{day} 07:00:00+01:00")
    answer = prices(day)
    first = answer["unix_seconds"][0]
    answer = {"unix_seconds": [first + index * 900 for index in range(quarters)], "price": [50.0] * quarters}
    serve(aioclient_mock, spot=answer, rate=rate_feed("2026-10-23", 0.93))
    await setup(hass, spot_entry(hass))
    assert len(hass.states.get(FEEDIN).attributes["raw_today"]) == quarters
    await travel(hass, zurich, f"{day} 08:01:00+01:00")
    assert asked(aioclient_mock, SPOT_URL) == 1  # complete: not asked again


# Two items of the National Bank's feed exactly as it was on 27 December 2026,
# shortened behind the date: both carry the same moment of publication.
SNB_FEED = """<item>
      <title>CH: 0.9243 CHF = 1 EUR 2026-12-24 Daily rates (11:00)</title>
      <link>https://www.snb.ch/en/srv/current_interest_exchange_rates#t01</link>
      <description>1 EUR = 0.9243 CHF (Daily rates (11:00); 2026-12-24T13:38:05+01:00)</description>
      <pubDate>Thu, 24 Dec 2026 12:38:05 GMT</pubDate>
      <dc:date>2026-12-24T12:38:05Z</dc:date>
    </item>
    <item>
      <title>CH: 0.9338 CHF = 1 EUR 2026-12-16 Daily rates (11:00)</title>
      <link>https://www.snb.ch/en/srv/current_interest_exchange_rates#t01</link>
      <description>1 EUR = 0.9338 CHF (Daily rates (11:00); 2026-12-24T13:38:05+01:00)</description>
      <pubDate>Thu, 24 Dec 2026 12:38:05 GMT</pubDate>
      <dc:date>2026-12-24T12:38:05Z</dc:date>
    </item>"""


def test_the_real_feed_gives_each_rate_its_own_day() -> None:
    assert parse_rates(SNB_FEED) == {"2026-12-24": 0.9243, "2026-12-16": 0.9338}


async def test_a_wrong_rate_stored_by_1_11_1_is_replaced_at_the_start(
    hass: HomeAssistant, enable_custom_integrations, aioclient_mock: AiohttpClientMocker, zurich, hass_storage
) -> None:
    zurich.move_to("2026-12-24 15:00:00+01:00")  # the rate of the day is there: no other reason to ask
    entry = spot_entry(hass)
    key = f"{DOMAIN}.spot_{entry.entry_id}"
    stored = {str(start): 100.0 for start in prices("2026-12-24", "2026-12-25")["unix_seconds"]}
    hass_storage[key] = {"version": 1, "key": key, "data": {
        "prices": stored, "rates": {"2026-12-24": 0.9338}, "sources": {"2026-12-24": "Energy-Charts", "2026-12-25": "Energy-Charts"},
    }}
    # the feed is down at first: the rate stays, and is asked for again
    serve(aioclient_mock)
    await setup(hass, entry)
    assert hass.states.get(FEEDIN).attributes["exchange_rate"] == 0.9338
    serve(aioclient_mock, rate=SNB_FEED)
    await travel(hass, zurich, "2026-12-24 16:01:00+01:00")
    attributes = hass.states.get(FEEDIN).attributes
    assert (attributes["exchange_rate"], attributes["exchange_rate_date"]) == (0.9243, "2026-12-24")
    assert hass.states.get(FEEDIN).state == "0.11243"
    assert asked(aioclient_mock, SPOT_URL) == 0

    # put right once, it is not asked for at every start
    serve(aioclient_mock)
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert asked(aioclient_mock, RATE_URL) == 0
    assert hass.states.get(FEEDIN).attributes["exchange_rate"] == 0.9243



def serve_without_prices(mock: AiohttpClientMocker) -> None:
    """Both sources answer properly, but neither has a price: the first with
    nothing but gaps for today, the second with an index that lists no week."""
    mock.clear_requests()
    mock.get(CSV_URL, text=CSV)
    day = prices("2026-12-14")
    mock.get(SPOT_URL, json={**day, "price": [None] * len(day["price"])})
    mock.get(RATE_URL, text=rate_feed("2026-12-11", 0.9279))
    mock.get(SMARD, json={"timestamps": []})


async def test_sources_that_answer_without_a_price_for_today_count_as_a_failure(
    hass: HomeAssistant, enable_custom_integrations, aioclient_mock: AiohttpClientMocker, zurich, caplog
) -> None:
    caplog.set_level("DEBUG", logger="custom_components.solar_reference_price")
    serve_without_prices(aioclient_mock)
    entry = spot_entry(hass)
    await setup(hass, entry)
    # no error anywhere, so the entry loads and the price is simply not known
    assert entry.state is ConfigEntryState.LOADED
    assert hass.states.get(FEEDIN).state == STATE_UNKNOWN
    assert entry.runtime_data.spot.data["source_errors"] == {}
    assert "none has a price for today" in caplog.text

    registry = ir.async_get(hass)
    assert registry.async_get_issue(DOMAIN, f"spot_unreachable_{entry.entry_id}") is None  # one read is no notice yet
    await entry.runtime_data.spot.async_refresh()
    await entry.runtime_data.spot.async_refresh()
    assert entry.runtime_data.spot.last_update_success
    assert registry.async_get_issue(DOMAIN, f"spot_unreachable_{entry.entry_id}") is not None

    serve(aioclient_mock, spot=prices("2026-12-14"), rate=rate_feed("2026-12-11", 0.9279))
    await entry.runtime_data.spot.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get(FEEDIN).state == "0.14991"
    assert registry.async_get_issue(DOMAIN, f"spot_unreachable_{entry.entry_id}") is None


async def test_sources_without_tomorrow_leave_today_alone_and_raise_nothing(
    hass: HomeAssistant, enable_custom_integrations, aioclient_mock: AiohttpClientMocker, zurich
) -> None:
    serve(aioclient_mock, spot=prices("2026-12-14"), rate=rate_feed("2026-12-11", 0.9279))
    entry = spot_entry(hass)
    await setup(hass, entry)
    today = hass.states.get(FEEDIN).attributes["raw_today"]
    assert len(today) == 96

    # from noon on tomorrow is asked for; the sources answer, with nothing in it
    serve_without_prices(aioclient_mock)
    await travel(hass, zurich, "2026-12-14 13:09:00+01:00")
    for _ in range(3):
        await entry.runtime_data.spot.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get(FEEDIN).state == "0.16104"
    assert hass.states.get(FEEDIN).attributes["raw_today"] == today
    assert hass.states.get(FEEDIN).attributes["raw_tomorrow"] == []
    assert ir.async_get(hass).async_get_issue(DOMAIN, f"spot_unreachable_{entry.entry_id}") is None
