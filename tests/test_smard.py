"""SMARD as a source of the spot prices without an account, and the choice
of the sources: which of them are used, and in which order. Every network
call is faked."""
from __future__ import annotations

from datetime import datetime, timedelta

from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.solar_reference_price.const import (
    CONF_ENTSOE_TOKEN,
    CONF_SOURCES,
    CSV_URL,
    DOMAIN,
    ENTSOE_URL,
    RATE_URL,
    SMARD_URL,
    SPOT_URL,
)
from custom_components.solar_reference_price.smard import parse_week
from custom_components.solar_reference_price.spot import chosen_sources

from .test_coordinator import CSV
from .test_spot import FEEDIN, ZURICH, asked, prices, rate_feed, setup, spot_entry, travel, zurich  # noqa: F401

INDEX = f"{SMARD_URL}/index_quarterhour.json"


def midnight(day: str) -> datetime:
    return datetime.fromisoformat(day).replace(tzinfo=ZURICH)


def week_of(day: str) -> int:
    """The name of the week's file a day is in: its Monday at midnight, in milliseconds."""
    start = midnight(day)
    return int((start - timedelta(days=start.weekday())).timestamp()) * 1000


def serve(mock: AiohttpClientMocker, *days: str, spot=None, listed: tuple[str, ...] | None = None) -> None:
    """SMARD has the given days, 300 EUR/MWh at midnight and one more every
    quarter of an hour; the rest of each week is not published yet."""
    mock.clear_requests()
    mock.get(CSV_URL, text=CSV)
    mock.get(RATE_URL, text=rate_feed("2026-12-11", 0.9279))
    mock.get(SPOT_URL, json=spot) if spot is not None else mock.get(SPOT_URL, status=503)
    mock.get(ENTSOE_URL, status=503)
    weeks: dict[int, list] = {week_of(day): [] for day in listed or days}
    for week in weeks:
        for index in range(7 * 96):
            moment = week // 1000 + index * 900
            local = datetime.fromtimestamp(moment, ZURICH)
            day = local.date().isoformat()
            price = 300.0 + (local.hour * 4 + local.minute // 15) if day in days else None
            weeks[week].append([moment * 1000, price])
    mock.get(INDEX, json={"timestamps": [week_of("2026-11-30"), *sorted(weeks)]})
    for week, series in weeks.items():
        mock.get(f"{SMARD_URL}/259_DE_quarterhour_{week}.json", json={"meta_data": {}, "series": series})


def test_a_week_is_cut_to_the_time_asked_for() -> None:
    start = midnight("2026-12-14")
    first = int(start.timestamp())
    payload = {"series": [[(first - 900) * 1000, 1.0], [first * 1000, 2.5], [(first + 900) * 1000, None], [(first + 86400) * 1000, 4]]}
    assert parse_week(payload, start, start + timedelta(days=1)) == {first: 2.5}


def test_an_entry_from_before_the_choice_has_the_sources_without_an_account() -> None:
    assert chosen_sources({}) == ["energy_charts", "smard"]
    assert chosen_sources({CONF_ENTSOE_TOKEN: "x"}) == ["energy_charts", "smard", "entsoe"]
    assert chosen_sources({CONF_SOURCES: ["smard", "gone"], CONF_ENTSOE_TOKEN: "x"}) == ["smard"]
    assert chosen_sources({CONF_SOURCES: []}) == ["energy_charts", "smard"]


async def test_smard_steps_in_while_energy_charts_is_down(
    hass: HomeAssistant, enable_custom_integrations, aioclient_mock: AiohttpClientMocker, zurich  # noqa: F811
) -> None:
    serve(aioclient_mock, "2026-12-14")
    entry = spot_entry(hass)
    await setup(hass, entry)
    attributes = hass.states.get(FEEDIN).attributes
    assert (attributes["spot_price_eur_mwh"], attributes["price_source"]) == (340.0, "SMARD")
    assert len(attributes["raw_today"]) == 96 and attributes["raw_tomorrow"] == []
    assert attributes["attribution"] == "Day-ahead prices: Bundesnetzagentur | SMARD.de. EUR rate: Swiss National Bank"
    assert asked(aioclient_mock, SMARD_URL) == 2  # the index and one week
    assert ir.async_get(hass).async_get_issue(DOMAIN, f"spot_unreachable_{entry.entry_id}") is None

    # tomorrow comes from whichever source answers first; today keeps its source
    serve(aioclient_mock, "2026-12-14", "2026-12-15", spot=prices("2026-12-14", "2026-12-15"))
    await travel(hass, zurich, "2026-12-14 13:09:00+01:00")
    attributes = hass.states.get(FEEDIN).attributes
    assert (attributes["spot_price_eur_mwh"], attributes["price_source"]) == (352.0, "SMARD")
    assert attributes["raw_tomorrow"][0]["value"] == round(100 * 0.9279 / 1000 + 0.02, 5)  # Energy-Charts
    assert asked(aioclient_mock, SMARD_URL) == 0


async def test_the_order_of_the_sources_is_the_one_chosen(
    hass: HomeAssistant, enable_custom_integrations, aioclient_mock: AiohttpClientMocker, zurich  # noqa: F811
) -> None:
    serve(aioclient_mock, "2026-12-14", spot=prices("2026-12-14"))
    entry = spot_entry(hass, **{CONF_SOURCES: ["smard", "energy_charts"]})
    await setup(hass, entry)
    assert hass.states.get(FEEDIN).attributes["price_source"] == "SMARD"
    assert asked(aioclient_mock, SPOT_URL) == 0

    # another choice is tried at once: here Energy-Charts alone, for the day that is still missing
    zurich.move_to("2026-12-15 08:00:00+01:00")
    serve(aioclient_mock, "2026-12-15", spot=prices("2026-12-15"))
    hass.config_entries.async_update_entry(entry, options={**entry.options, CONF_SOURCES: ["energy_charts"]})
    await hass.async_block_till_done()
    assert hass.states.get(FEEDIN).attributes["price_source"] == "Energy-Charts"
    assert asked(aioclient_mock, SMARD_URL) == 0


async def test_a_source_that_is_not_chosen_is_never_asked(
    hass: HomeAssistant, enable_custom_integrations, aioclient_mock: AiohttpClientMocker, zurich  # noqa: F811
) -> None:
    serve(aioclient_mock, "2026-12-14")
    entry = spot_entry(hass, **{CONF_SOURCES: ["energy_charts"]})
    await setup(hass, entry)
    assert hass.states.get(FEEDIN).attributes["price_source"] is None
    assert asked(aioclient_mock, SMARD_URL) == 0
    for _ in range(2):
        await entry.runtime_data.spot.async_refresh()
    issue = ir.async_get(hass).async_get_issue(DOMAIN, f"spot_unreachable_{entry.entry_id}")
    assert issue.translation_placeholders == {"host": "api.energy-charts.info"}


async def test_an_answer_without_today_passes_on_to_the_next_source(
    hass: HomeAssistant, enable_custom_integrations, aioclient_mock: AiohttpClientMocker, zurich  # noqa: F811
) -> None:
    # SMARD answers, but has the week without today's prices yet
    serve(aioclient_mock, listed=("2026-12-14",), spot=prices("2026-12-14"))
    entry = spot_entry(hass, **{CONF_SOURCES: ["smard", "energy_charts"]})
    await setup(hass, entry)
    assert hass.states.get(FEEDIN).attributes["price_source"] == "Energy-Charts"
    assert ir.async_get(hass).async_get_issue(DOMAIN, f"spot_unreachable_{entry.entry_id}") is None


async def test_two_days_in_two_weeks_are_read_from_two_files(
    hass: HomeAssistant, enable_custom_integrations, aioclient_mock: AiohttpClientMocker, zurich  # noqa: F811
) -> None:
    zurich.move_to("2026-12-13 14:00:00+01:00")  # a Sunday: tomorrow is in the next week's file
    serve(aioclient_mock, "2026-12-13", "2026-12-14")
    await setup(hass, spot_entry(hass))
    attributes = hass.states.get(FEEDIN).attributes
    assert (len(attributes["raw_today"]), len(attributes["raw_tomorrow"])) == (96, 96)
    assert attributes["spot_price_eur_mwh"] == 356.0
    assert asked(aioclient_mock, SMARD_URL) == 3


async def test_a_first_source_without_tomorrow_passes_on_to_the_next(
    hass: HomeAssistant, enable_custom_integrations, aioclient_mock: AiohttpClientMocker, zurich  # noqa: F811
) -> None:
    """Energy-Charts answers, but with today only: tomorrow comes from SMARD."""
    serve(aioclient_mock, "2026-12-14", "2026-12-15", spot=prices("2026-12-14"))
    entry = spot_entry(hass)
    await setup(hass, entry)
    assert asked(aioclient_mock, SMARD_URL) == 0  # in the morning tomorrow is not missed
    await travel(hass, zurich, "2026-12-14 11:31:00+01:00")
    attributes = hass.states.get(FEEDIN).attributes
    assert attributes["price_source"] == "Energy-Charts"
    assert len(attributes["raw_tomorrow"]) == 96
    assert attributes["raw_tomorrow"][0]["value"] == round(300 * 0.9279 / 1000 + 0.02, 5)
    assert entry.runtime_data.spot.data["sources"] == {"2026-12-14": "Energy-Charts", "2026-12-15": "SMARD"}


async def test_an_incomplete_day_is_read_again(
    hass: HomeAssistant, enable_custom_integrations, aioclient_mock: AiohttpClientMocker, zurich  # noqa: F811
) -> None:
    whole = prices("2026-12-14")
    half = {**whole, "unix_seconds": whole["unix_seconds"][:48], "price": whole["price"][:48]}
    serve(aioclient_mock, spot=half)
    entry = spot_entry(hass, **{CONF_SOURCES: ["energy_charts"]})
    await setup(hass, entry)
    assert len(hass.states.get(FEEDIN).attributes["raw_today"]) == 48  # better than nothing

    # a complete one replaces it, whichever source has it; half a tomorrow is not shown
    both = prices("2026-12-14", "2026-12-15")
    serve(aioclient_mock, spot={**both, "unix_seconds": both["unix_seconds"][:144], "price": both["price"][:144]})
    await travel(hass, zurich, "2026-12-14 11:31:00+01:00")
    attributes = hass.states.get(FEEDIN).attributes
    assert (len(attributes["raw_today"]), len(attributes["raw_tomorrow"])) == (96, 0)
    assert ir.async_get(hass).async_get_issue(DOMAIN, f"spot_unreachable_{entry.entry_id}") is None


async def test_the_prices_of_a_source_no_longer_chosen_are_replaced_at_once(
    hass: HomeAssistant, enable_custom_integrations, aioclient_mock: AiohttpClientMocker, zurich  # noqa: F811
) -> None:
    serve(aioclient_mock, "2026-12-14", spot=prices("2026-12-14"))
    entry = spot_entry(hass, **{CONF_SOURCES: ["energy_charts"]})
    await setup(hass, entry)
    hass.config_entries.async_update_entry(entry, options={**entry.options, CONF_SOURCES: ["smard"]})
    await hass.async_block_till_done()
    attributes = hass.states.get(FEEDIN).attributes
    assert (attributes["spot_price_eur_mwh"], attributes["price_source"]) == (340.0, "SMARD")

    # while the new one cannot be read, the prices known stay
    hass.config_entries.async_update_entry(entry, options={**entry.options, CONF_SOURCES: ["entsoe"], CONF_ENTSOE_TOKEN: "x"})
    await hass.async_block_till_done()
    assert hass.states.get(FEEDIN).attributes["price_source"] == "SMARD"
    assert entry.runtime_data.spot.data["source_errors"] == {"ENTSO-E": "EntsoeError"}


async def test_a_missing_file_of_the_next_week_leaves_today(
    hass: HomeAssistant, enable_custom_integrations, aioclient_mock: AiohttpClientMocker, zurich  # noqa: F811
) -> None:
    zurich.move_to("2026-12-13 14:00:00+01:00")
    aioclient_mock.get(f"{SMARD_URL}/259_DE_quarterhour_{week_of('2026-12-14')}.json", status=404)
    serve_after = aioclient_mock._mocks[:]
    serve(aioclient_mock, "2026-12-13", "2026-12-14")
    aioclient_mock._mocks[:0] = serve_after  # the first match answers
    entry = spot_entry(hass, **{CONF_SOURCES: ["smard"]})
    await setup(hass, entry)
    attributes = hass.states.get(FEEDIN).attributes
    assert (len(attributes["raw_today"]), len(attributes["raw_tomorrow"])) == (96, 0)
    assert entry.runtime_data.spot.data["source_errors"] == {}
