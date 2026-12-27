"""The optional second source of the spot prices: ENTSO-E is asked only with
a token, only while Energy-Charts cannot be read and only for the days still
missing, and the token never shows up anywhere. Every network call is faked."""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

import pytest
from aiohttp import ClientConnectionError
from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import issue_registry as ir
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.solar_reference_price.const import (
    CONF_ENTSOE_TOKEN,
    CONF_GOO_SURCHARGE_RP,
    CONF_MIN_PRICE_RP,
    CONF_REMUNERATION,
    CSV_URL,
    DOMAIN,
    ENTSOE_URL,
    RATE_URL,
    REMUNERATION_QUARTERLY,
    REMUNERATION_SPOT,
    SPOT_URL,
)
from custom_components.solar_reference_price.diagnostics import async_get_config_entry_diagnostics
from custom_components.solar_reference_price.entsoe import EntsoeError, parse_document

from .test_coordinator import CSV
from .test_spot import FEEDIN, SMARD, ZURICH, asked, prices, rate_feed, setup, spot_entry, travel, zurich  # noqa: F401

TOKEN = "11111111-2222-3333-4444-555555555555"
NOTHING = (
    '<Acknowledgement_MarketDocument xmlns="urn:iec62325.351:tc57wg16:451-1:acknowledgementdocument:7:0">'
    "<Reason><code>999</code><text>No matching data found</text></Reason></Acknowledgement_MarketDocument>"
)


def series(start: str, end: str, resolution: str, points: dict[int, float], auction: int | None = 1, currency="EUR") -> str:
    position = "classificationSequence_AttributeInstanceComponent.position"
    return (
        "<TimeSeries><curveType>A03</curveType>"
        + (f"<{position}>{auction}</{position}>" if auction else "")
        + f"<currency_Unit.name>{currency}</currency_Unit.name>"
        f"<Period><timeInterval><start>{start}</start><end>{end}</end></timeInterval><resolution>{resolution}</resolution>"
        + "".join(f"<Point><position>{k}</position><price.amount>{v}</price.amount></Point>" for k, v in points.items())
        + "</Period></TimeSeries>"
    )


def document(*parts: str) -> str:
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Publication_MarketDocument xmlns="urn:iec62325.351:tc57wg16:451-3:publicationdocument:7:3">'
        f"<type>A44</type>{''.join(parts)}</Publication_MarketDocument>"
    )


def day(date: str, base: float = 200.0) -> str:
    """A whole day by the quarter-hour: `base` EUR/MWh at midnight, one more every quarter."""
    start = datetime.fromisoformat(date).replace(tzinfo=ZURICH)
    form = "%Y-%m-%dT%H:%MZ"
    return series(
        start.astimezone(timezone.utc).strftime(form),
        (start + timedelta(days=1)).astimezone(timezone.utc).strftime(form),
        "PT15M", {n + 1: base + n for n in range(96)},
    )


def serve(mock: AiohttpClientMocker, spot=None, **entsoe) -> None:
    mock.clear_requests()
    mock.get(CSV_URL, text=CSV)
    mock.get(RATE_URL, text=rate_feed("2026-12-11", 0.9279))
    mock.get(SPOT_URL, json=spot) if spot is not None else mock.get(SPOT_URL, status=503)
    mock.get(SMARD, status=503)
    mock.get(ENTSOE_URL, **entsoe)


def seconds(text: str) -> int:
    return int(datetime.fromisoformat(text).timestamp())


def test_a_position_left_out_repeats_the_price_before_it() -> None:
    got = parse_document(document(series("2026-12-13T23:00Z", "2026-12-14T00:00Z", "PT15M", {1: 50, 3: -5.5})))
    first = seconds("2026-12-13T23:00+00:00")
    assert got == {first: 50.0, first + 900: 50.0, first + 1800: -5.5, first + 2700: -5.5}


def test_hours_become_quarter_hours_and_the_first_auction_counts() -> None:
    hour = ("2026-12-13T23:00Z", "2026-12-14T00:00Z")
    first = seconds("2026-12-13T23:00+00:00")
    assert parse_document(document(series(*hour, "PT60M", {1: 80}, auction=None))) == {first + n * 900: 80.0 for n in range(4)}
    got = parse_document(
        document(
            series(*hour, "PT15M", {1: 1, 2: 2, 3: 3, 4: 4}),
            series(*hour, "PT60M", {1: 80}),
            series(*hour, "PT15M", {1: 9}, auction=2),
            series(*hour, "PT15M", {1: 7}, currency="CHF"),
        )
    )
    assert list(got.values()) == [1.0, 2.0, 3.0, 4.0]


def test_a_first_position_left_out_has_no_price() -> None:
    got = parse_document(document(series("2026-12-13T23:00Z", "2026-12-14T00:00Z", "PT15M", {3: 5})))
    assert list(got.values()) == [5.0, 5.0]


@pytest.mark.parametrize(
    "text",
    ["no xml", "<html/>", document(series("2026-12-13T23:00Z", "2026-12-14T00:00Z", "P1D", {1: 5})), document(series("", "", "PT15M", {1: 5}))],
)
def test_an_unknown_answer_is_an_error_and_no_data_is_none(text: str) -> None:
    with pytest.raises(EntsoeError):
        parse_document(text)
    assert parse_document(NOTHING) == {}


async def test_entsoe_steps_in_while_energy_charts_is_down(
    hass: HomeAssistant, enable_custom_integrations, aioclient_mock: AiohttpClientMocker, zurich  # noqa: F811
) -> None:
    serve(aioclient_mock, text=document(day("2026-12-14")))
    entry = spot_entry(hass, **{CONF_ENTSOE_TOKEN: TOKEN})
    await setup(hass, entry)
    attributes = hass.states.get(FEEDIN).attributes
    assert (attributes["spot_price_eur_mwh"], attributes["price_source"]) == (240.0, "ENTSO-E")
    assert len(attributes["raw_today"]) == 96 and set(attributes["raw_today"][0]) == {"start", "end", "value"}
    assert attributes["attribution"] == "Day-ahead prices: ENTSO-E Transparency Platform. EUR rate: Swiss National Bank"
    query = next(call[1] for call in aioclient_mock.mock_calls if str(call[1]).startswith(ENTSOE_URL)).query
    assert (query["periodStart"], query["periodEnd"]) == ("202612132300", "202612152300")
    assert query["in_Domain"] == query["out_Domain"] == "10YCH-SWISSGRIDZ"
    assert ir.async_get(hass).async_get_issue(DOMAIN, f"spot_unreachable_{entry.entry_id}") is None

    # Energy-Charts is back for tomorrow: it is asked first, and ENTSO-E not at all
    serve(aioclient_mock, spot=prices("2026-12-15"), text=document(day("2026-12-15")))
    await travel(hass, zurich, "2026-12-14 13:09:00+01:00")
    attributes = hass.states.get(FEEDIN).attributes
    assert asked(aioclient_mock, ENTSOE_URL) == 0
    assert (attributes["price_source"], len(attributes["raw_tomorrow"])) == ("ENTSO-E", 96)
    assert "Energy-Charts" in attributes["attribution"] and "ENTSO-E" in attributes["attribution"]


async def test_a_day_already_known_keeps_its_source(
    hass: HomeAssistant, enable_custom_integrations, aioclient_mock: AiohttpClientMocker, zurich  # noqa: F811
) -> None:
    serve(aioclient_mock, spot=prices("2026-12-14"), text=NOTHING)
    entry = spot_entry(hass, **{CONF_ENTSOE_TOKEN: TOKEN})
    await setup(hass, entry)
    assert asked(aioclient_mock, ENTSOE_URL) == 0

    serve(aioclient_mock, text=document(day("2026-12-14"), day("2026-12-15")))
    await travel(hass, zurich, "2026-12-14 13:09:00+01:00")
    attributes = hass.states.get(FEEDIN).attributes
    assert (attributes["spot_price_eur_mwh"], attributes["price_source"]) == (152.0, "Energy-Charts")
    assert attributes["raw_tomorrow"][0]["value"] == round(200 * 0.9279 / 1000 + 0.02, 5)

    # the source of each day survives a restart
    zurich.move_to("2026-12-15 08:00:00+01:00")
    serve(aioclient_mock, text=NOTHING)
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get(FEEDIN).attributes["price_source"] == "ENTSO-E"


async def test_without_a_token_entsoe_is_never_asked(
    hass: HomeAssistant, enable_custom_integrations, aioclient_mock: AiohttpClientMocker, zurich  # noqa: F811
) -> None:
    serve(aioclient_mock, text=document(day("2026-12-14")))
    await setup(hass, spot_entry(hass))
    assert asked(aioclient_mock, ENTSOE_URL) == 0
    assert hass.states.get(FEEDIN).attributes["price_source"] is None


@pytest.mark.parametrize(
    "answer", [{"status": 503}, {"text": NOTHING}, {"text": "<html/>"}, {"exc": ClientConnectionError(f"…{TOKEN}…")}]
)
async def test_both_sources_down_is_reported_without_the_token(
    hass: HomeAssistant, enable_custom_integrations, aioclient_mock: AiohttpClientMocker, zurich, caplog, answer  # noqa: F811
) -> None:
    caplog.set_level(logging.DEBUG, logger="custom_components.solar_reference_price")
    serve(aioclient_mock, **answer)
    entry = spot_entry(hass, **{CONF_ENTSOE_TOKEN: TOKEN})
    await setup(hass, entry)
    for _ in range(2):
        await entry.runtime_data.spot.async_refresh()
    registry = ir.async_get(hass)
    assert registry.async_get_issue(DOMAIN, f"spot_unreachable_{entry.entry_id}") is not None
    assert registry.async_get_issue(DOMAIN, f"entsoe_token_refused_{entry.entry_id}") is None
    own = [r.getMessage() for r in caplog.records if r.name.startswith("custom_components.solar_reference_price")]
    assert own and not any(TOKEN in line for line in own)


async def test_a_refused_token_is_reported_and_a_new_one_tried_at_once(
    hass: HomeAssistant, enable_custom_integrations, aioclient_mock: AiohttpClientMocker, zurich  # noqa: F811
) -> None:
    serve(aioclient_mock, status=401)
    entry = spot_entry(hass, **{CONF_ENTSOE_TOKEN: TOKEN})
    await setup(hass, entry)
    registry = ir.async_get(hass)
    issue = f"entsoe_token_refused_{entry.entry_id}"
    assert registry.async_get_issue(DOMAIN, issue) is not None

    diagnostics = await async_get_config_entry_diagnostics(hass, entry)
    assert diagnostics["entry"]["options"][CONF_ENTSOE_TOKEN] == "**REDACTED**" and TOKEN not in str(diagnostics)

    serve(aioclient_mock, text=document(day("2026-12-14")))
    hass.config_entries.async_update_entry(entry, options={**entry.options, CONF_ENTSOE_TOKEN: "new"})
    await hass.async_block_till_done()
    assert hass.states.get(FEEDIN).attributes["price_source"] == "ENTSO-E"
    assert registry.async_get_issue(DOMAIN, issue) is None


async def test_the_dialogs_check_the_token(
    hass: HomeAssistant, enable_custom_integrations, aioclient_mock: AiohttpClientMocker, zurich  # noqa: F811
) -> None:
    answers = {CONF_REMUNERATION: REMUNERATION_SPOT, CONF_MIN_PRICE_RP: 6, CONF_GOO_SURCHARGE_RP: 2}
    third = {"source_3": "entsoe"}
    serve(aioclient_mock, spot=prices("2026-12-14"), status=401)
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    flow = result["flow_id"]

    async def errors(answer: dict) -> dict:
        result = await hass.config_entries.flow.async_configure(flow, {**answers, **answer})
        assert result["type"] is FlowResultType.FORM
        return result["errors"]

    assert await errors({**third, CONF_ENTSOE_TOKEN: TOKEN}) == {CONF_ENTSOE_TOKEN: "token_refused"}
    assert await errors(third) == {CONF_ENTSOE_TOKEN: "token_missing"}
    assert await errors({"source_3": "none", CONF_ENTSOE_TOKEN: TOKEN}) == {CONF_ENTSOE_TOKEN: "token_unused"}

    # an outage of ENTSO-E is no reason to refuse a token
    serve(aioclient_mock, spot=prices("2026-12-14"), status=503)
    result = await hass.config_entries.flow.async_configure(flow, {**answers, **third, CONF_ENTSOE_TOKEN: f" {TOKEN} "})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["options"][CONF_ENTSOE_TOKEN] == TOKEN
    assert result["options"]["price_sources"] == ["energy_charts", "smard", "entsoe"]
    await hass.async_block_till_done()
    entry = result["result"]

    # the Configure dialog shows what is stored, and checks in the same way
    serve(aioclient_mock, spot=prices("2026-12-14"), status=401)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    shown = {str(key): key.default() for key in result["data_schema"].schema if str(key).startswith("source_")}
    assert shown == {"source_1": "energy_charts", "source_2": "smard", "source_3": "entsoe"}
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {**answers, **third, CONF_ENTSOE_TOKEN: "wrong"}
    )
    assert result["errors"] == {CONF_ENTSOE_TOKEN: "token_refused"}
    # without ENTSO-E among the sources and with an emptied field the token is gone
    result = await hass.config_entries.options.async_configure(result["flow_id"], {**answers, "source_3": "none"})
    assert result["type"] is FlowResultType.CREATE_ENTRY and CONF_ENTSOE_TOKEN not in entry.options
    assert entry.options["price_sources"] == ["energy_charts", "smard"]
    await hass.async_block_till_done()

    # on the quarterly rule nothing of it is used, so nothing is checked either
    serve(aioclient_mock, status=401)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {**answers, CONF_REMUNERATION: REMUNERATION_QUARTERLY, CONF_ENTSOE_TOKEN: TOKEN}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert asked(aioclient_mock, ENTSOE_URL) == 0


async def test_a_working_token_is_accepted(
    hass: HomeAssistant, enable_custom_integrations, aioclient_mock: AiohttpClientMocker, zurich  # noqa: F811
) -> None:
    serve(aioclient_mock, spot=prices("2026-12-14"), text=document(day("2026-12-14")))
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {
            CONF_REMUNERATION: REMUNERATION_SPOT, CONF_MIN_PRICE_RP: 6, CONF_GOO_SURCHARGE_RP: 2,
            "source_1": "entsoe", "source_2": "entsoe", "source_3": "energy_charts", CONF_ENTSOE_TOKEN: TOKEN,
        },
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["options"]["price_sources"] == ["entsoe", "energy_charts"]  # a repeated source counts once
    await hass.async_block_till_done()
    # ENTSO-E is the first source here: Energy-Charts is not asked at all
    feedin = next(state for state in hass.states.async_all("sensor") if "feedin_price" in state.entity_id)
    assert feedin.attributes["price_source"] == "ENTSO-E"
    assert asked(aioclient_mock, SPOT_URL) == 0
