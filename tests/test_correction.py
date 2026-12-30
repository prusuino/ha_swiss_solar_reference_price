"""The correction of a past quarter, against a real recorder: what the
preview says, what is written, that the time after the quarter stays as it
was, and that everything can be taken back."""
from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import pytest
from homeassistant.components.recorder import Recorder, get_instance, migration
from homeassistant.components.recorder.models import StatisticMeanType
from homeassistant.components.recorder.statistics import async_import_statistics, statistics_during_period
from homeassistant.core import Context, HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError, Unauthorized
from homeassistant.helpers import recorder as recorder_helper
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockUser
from pytest_homeassistant_custom_component.components.recorder.common import async_wait_recording_done
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from sqlalchemy.orm import Session

from custom_components.solar_reference_price import correction
from custom_components.solar_reference_price.const import CSV_URL, DOMAIN
from custom_components.solar_reference_price.correction import new_totals, parse_quarter, quarter_span

from .test_entities import _entry, _setup

# The test plugin copies functions of these modules together with their annotations, which name classes that are
# only imported while types are checked.
migration.Recorder = getattr(migration, "Recorder", Recorder)
recorder_helper.Session = getattr(recorder_helper, "Session", Session)

logging.getLogger("sqlalchemy.engine").setLevel(logging.WARNING)  # every statement of the recorder otherwise

PRICES = "Year,Period,Price_pv_CHF_MWh,Price_CHF_MWh\n2026,Q1,102.66,116.0\n2026,Q2,38.96,87.0\n2026,Q3,85.40,131.0\n"
ENERGY = "sensor.meter_export"
MONEY = "sensor.meter_export_compensation"
FEED_IN = "sensor.solar_reference_price_feedin_price_ab12"
BEGIN, END = quarter_span((2026, 3))
NOW = datetime(2026, 10, 20, 12, tzinfo=UTC)
HOUR = timedelta(hours=1)
OLD, NEW = 0.08, 0.1054  # what was counted (the quarter before, at the minimum) and what the SFOE published


@pytest.fixture
def mock_recorder_before_hass(async_test_recorder) -> None:
    """The recorder has to be there before Home Assistant."""


@pytest.fixture(autouse=True)
def _no_waiting():
    async def soon(_seconds: float) -> None:
        return None

    with patch.object(correction, "_CHECKS", 3), patch.object(correction, "asyncio", wraps=correction.asyncio) as patched:
        patched.sleep = soon
        yield


def _meta(statistic: str, unit: str, unit_class: str | None) -> dict:
    return {
        "statistic_id": statistic, "source": "recorder", "name": None, "unit_of_measurement": unit,
        "unit_class": unit_class, "has_sum": True, "mean_type": StatisticMeanType.NONE,
    }


def _hours(first: datetime, last: datetime) -> list[datetime]:
    return [first + index * HOUR for index in range(int((last - first) / HOUR))]


async def _fill(hass: HomeAssistant, money_from: datetime = BEGIN - 5 * HOUR, unit: str = "CHF") -> None:
    """2 kWh every hour from before the quarter until after it, counted at the old price."""
    total = 100.0
    energy, money = [], []
    paid = 50.0
    for start in _hours(BEGIN - 5 * HOUR, END + 30 * HOUR):
        total += 2.0
        energy.append({"start": start, "state": total, "sum": total})
        if start >= money_from:
            paid += 2.0 * OLD
            money.append({"start": start, "state": paid, "sum": paid})
    async_import_statistics(hass, _meta(ENERGY, "kWh", "energy"), energy)
    async_import_statistics(hass, _meta(MONEY, unit, None), money)
    await async_wait_recording_done(hass)


async def _changes(hass: HomeAssistant) -> dict[datetime, float]:
    found = await get_instance(hass).async_add_executor_job(
        statistics_during_period, hass, BEGIN - 4 * HOUR, None, {MONEY}, "hour", None, {"change"}
    )
    return {datetime.fromtimestamp(row["start"], UTC): row["change"] for row in found[MONEY]}


async def _dashboard(hass: HomeAssistant, price: str | None = FEED_IN, old_form: bool = False) -> None:
    from homeassistant.components.energy.data import async_get_manager

    assert await async_setup_component(hass, "energy", {})
    hass.data["energy"]["cost_sensors"][ENERGY] = MONEY
    source = {"type": "grid", "stat_energy_to": ENERGY, "entity_energy_price_export": price}
    if old_form:
        source = {"type": "grid", "flow_from": [], "flow_to": [{"stat_energy_to": ENERGY, "entity_energy_price": price}]}
    (await async_get_manager(hass)).data = {"energy_sources": [{"type": "solar"}, source], "device_consumption": []}


async def _ready(hass: HomeAssistant, freezer, aioclient_mock: AiohttpClientMocker, **options):
    freezer.move_to(NOW)
    aioclient_mock.get(CSV_URL, text=PRICES)
    entry = _entry(hass, **options)
    await _setup(hass, entry)
    return entry


async def _call(hass: HomeAssistant, service: str = "correct_quarter", **data):
    return await hass.services.async_call(DOMAIN, service, data, blocking=True, return_response=True)


def test_the_quarters() -> None:
    assert parse_quarter("Q3 2026") == parse_quarter(" 2026 q3 ") == parse_quarter("Q3/2026") == (2026, 3)
    for wrong in ("", "Q5 2026", "2026", "Q3 26"):
        with pytest.raises(ServiceValidationError):
            parse_quarter(wrong)
    # by the Swiss clock, summer and winter time included
    assert quarter_span((2026, 4)) == (datetime(2026, 9, 30, 22, tzinfo=UTC), datetime(2026, 12, 31, 23, tzinfo=UTC))
    assert quarter_span((2026, 1))[1] == quarter_span((2026, 2))[0] == datetime(2026, 3, 31, 22, tzinfo=UTC)


def test_the_new_totals() -> None:
    first, second = BEGIN, BEGIN + HOUR
    rows = [
        {"start": first, "change": 1.0, "sum": 11.0, "state": 11.0, "last_reset": BEGIN.timestamp()},
        {"start": second, "change": 2.0, "sum": 13.0, "state": 13.0},
    ]
    totals, moved = new_totals(rows, {first: 4.0})
    assert [row["sum"] for row in totals] == [14.0, 16.0] and moved == 3.0
    assert [row["state"] for row in totals] == [11.0, 13.0]
    assert totals[0]["last_reset"] == BEGIN and totals[1]["last_reset"] is None


@pytest.mark.parametrize("old_form", [False, True])
async def test_preview_correction_and_undo(
    recorder_mock, hass: HomeAssistant, enable_custom_integrations, freezer, aioclient_mock, hass_storage, old_form: bool
) -> None:
    entry = await _ready(hass, freezer, aioclient_mock)
    await _dashboard(hass, old_form=old_form)
    await _fill(hass)
    before = await _changes(hass)
    count = len(_hours(BEGIN, END))

    told = await _call(hass)  # the latest quarter, and nothing but a look
    assert (told["quarter"], told["reference_price_rp_kwh"], told["feedin_price_chf_kwh"], told["preview"]) == ("Q3 2026", 8.54, NEW, True)
    [one] = told["corrections"]
    assert one["energy_kwh"] == 2 * count and one["energy_without_compensation_kwh"] == 0
    assert one["before_chf"] == round(2 * count * OLD, 2) and one["after_chf"] == round(2 * count * NEW, 2)
    assert one["applied"] is False and await _changes(hass) == before

    told = await _call(hass, quarter="Q3 2026", apply=True)
    assert told["corrections"][0]["applied"] is True and told["preview"] is False
    await async_wait_recording_done(hass)
    after = await _changes(hass)
    assert after.keys() == before.keys()
    for start, value in after.items():
        assert value == pytest.approx(2 * (NEW if BEGIN <= start < END else OLD), abs=1e-6)

    # once more: nothing left to change; another surcharge: from the same first figures
    assert (await _call(hass, apply=True))["corrections"][0]["applied"] is False
    assert (await _call(hass, apply=True, goo_surcharge_rp=0, min_price_rp=9))["feedin_price_chf_kwh"] == 0.09
    await async_wait_recording_done(hass)
    assert (await _changes(hass))[BEGIN] == pytest.approx(0.18)

    told = await _call(hass, "undo_correction", quarter="Q3 2026")
    assert told["corrections"][0]["after_chf"] == round(2 * count * OLD, 2)
    await async_wait_recording_done(hass)
    for start, value in (await _changes(hass)).items():
        assert value == pytest.approx(before[start], abs=1e-6)
    with pytest.raises(ServiceValidationError) as told_off:
        await _call(hass, "undo_correction", quarter="Q3 2026")
    assert told_off.value.translation_key == "nothing_to_undo"
    await hass.config_entries.async_remove(entry.entry_id)
    assert f"{DOMAIN}.corrections.{entry.entry_id}" not in hass_storage


async def test_a_price_set_in_the_middle_of_the_quarter(
    recorder_mock, hass: HomeAssistant, enable_custom_integrations, freezer, aioclient_mock
) -> None:
    """What was fed in before the dashboard counted money is named, not made up."""
    await _ready(hass, freezer, aioclient_mock)
    await _dashboard(hass)
    await _fill(hass, money_from=END - 10 * HOUR)
    [one] = (await _call(hass, apply=True))["corrections"]
    assert one["energy_kwh"] == 20 and one["energy_without_compensation_kwh"] == 2 * len(_hours(BEGIN, END)) - 20
    await async_wait_recording_done(hass)
    after = await _changes(hass)
    assert len(after) == 40 and after[END - HOUR] == pytest.approx(2 * NEW) and after[END] == pytest.approx(2 * OLD)


async def test_what_cannot_be_corrected(recorder_mock, hass: HomeAssistant, enable_custom_integrations, freezer, aioclient_mock) -> None:
    entry = await _ready(hass, freezer, aioclient_mock)

    async def refused(**data) -> str | None:
        with pytest.raises(ServiceValidationError) as error:
            await _call(hass, **data)
        return error.value.translation_key

    assert await refused() == "no_feed_in"  # no energy dashboard
    await _dashboard(hass, price="sensor.another_price")
    assert await refused() == "no_feed_in"
    await _dashboard(hass)
    assert await refused() == "no_statistics"
    assert await refused(quarter="Q4 2026") == "not_published"
    assert await refused(quarter="third") == "quarter_invalid"
    await _fill(hass, unit="EUR")
    assert await refused() == "wrong_currency"
    entry.runtime_data.remuneration = "spot"
    entry.runtime_data.quarter_prices[(2027, 1)] = 5.0
    assert await refused(quarter="Q1 2027") == "spot_quarter"
    assert await refused(quarter="Q3 2026") == "wrong_currency"  # quarters before the spot rule still can be
    entry.runtime_data.quarter_prices = {}
    assert await refused() == "no_prices"
    await hass.config_entries.async_unload(entry.entry_id)
    assert await refused() == "not_loaded"


async def test_only_an_administrator(recorder_mock, hass: HomeAssistant, enable_custom_integrations, freezer, aioclient_mock) -> None:
    await _ready(hass, freezer, aioclient_mock)
    await _dashboard(hass)
    await _fill(hass)
    for user, allowed in ((MockUser(is_owner=False), False), (MockUser(is_owner=True), True)):
        user.add_to_hass(hass)
        call = hass.services.async_call(DOMAIN, "correct_quarter", {}, blocking=True, return_response=True, context=Context(user_id=user.id))
        if allowed:
            assert (await call)["preview"] is True
        else:
            with pytest.raises(Unauthorized):
                await call


async def test_statistics_that_do_not_move_are_reported(
    recorder_mock, hass: HomeAssistant, enable_custom_integrations, freezer, aioclient_mock
) -> None:
    await _ready(hass, freezer, aioclient_mock)
    await _dashboard(hass)
    await _fill(hass)
    before = await _changes(hass)
    with patch("homeassistant.components.recorder.statistics.async_import_statistics"), pytest.raises(HomeAssistantError) as error:
        await _call(hass, apply=True)
    assert error.value.translation_key == "not_arrived"
    # Only the second step arrived. The next attempt puts the time after the quarter right as well.
    await async_wait_recording_done(hass)
    assert (await _changes(hass))[END] > 100
    assert (await _call(hass, apply=True))["corrections"][0]["applied"] is True
    await async_wait_recording_done(hass)
    after = await _changes(hass)
    assert after[END] == pytest.approx(before[END], abs=1e-6) and after[BEGIN] == pytest.approx(2 * NEW)

    # the same while taking it back, this time with the first step only
    with patch.object(get_instance(hass), "async_adjust_statistics"), pytest.raises(HomeAssistantError):
        await _call(hass, "undo_correction", quarter="Q3 2026")
    await async_wait_recording_done(hass)
    assert (await _changes(hass))[END] > 100
    await _call(hass, "undo_correction", quarter="Q3 2026")
    await async_wait_recording_done(hass)
    for start, value in (await _changes(hass)).items():
        assert value == pytest.approx(before[start], abs=1e-6)
