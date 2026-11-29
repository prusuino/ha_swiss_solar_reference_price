"""A complete entry, from setup to unload: the two price sensors, the four
diagnostic sensors, the two number entities that change the options, and
what the entities show when the SFOE file cannot be read."""
from __future__ import annotations

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant, State
from homeassistant.helpers import device_registry as dr, entity_registry as er, issue_registry as ir
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.solar_reference_price.const import (
    CONF_GOO_SURCHARGE_RP,
    CONF_MIN_PRICE_RP,
    CSV_URL,
    DOMAIN,
    VERSION,
)

from .test_coordinator import CSV

HIGH_PRICE_CSV = "Year,Period,Price_pv_CHF_MWh,Price_CHF_MWh\n2026,Q3,91.0,120.0\n"


def _entry(hass: HomeAssistant, **options) -> MockConfigEntry:
    entry = MockConfigEntry(domain=DOMAIN, title="SFOE", data={}, options=options, entry_id="01JTESTENTRY000000000AB12")
    entry.add_to_hass(hass)
    return entry


async def _setup(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


def _state(hass: HomeAssistant, entity_id: str) -> State:
    state = hass.states.get(entity_id)
    assert state is not None, f"{entity_id} is missing"
    return state


async def test_sensors_of_a_loaded_entry(
    hass: HomeAssistant, enable_custom_integrations, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.get(CSV_URL, text=CSV)
    entry = _entry(hass)
    await _setup(hass, entry)
    assert entry.state is ConfigEntryState.LOADED

    price = _state(hass, "sensor.solar_reference_price_ab12")
    assert (price.state, price.attributes["unit_of_measurement"]) == ("4.83", "Rp/kWh")
    assert (price.attributes["quarter"], price.attributes["chf_kwh"]) == ("Q2 2026", 0.04825)
    assert [row["quarter"] for row in price.attributes["history"]] == ["Q4 2025", "Q1 2026", "Q2 2026"]

    # Below the minimum price the minimum counts: 6.0 + 2.0 Rp/kWh.
    feedin = _state(hass, "sensor.solar_reference_price_feedin_price_ab12")
    assert (feedin.state, feedin.attributes["unit_of_measurement"]) == ("0.08", "CHF/kWh")
    assert feedin.attributes["reference_price_chf_kwh"] == 0.04825
    assert (feedin.attributes["min_price_chf_kwh"], feedin.attributes["goo_surcharge_chf_kwh"]) == (0.06, 0.02)

    host = _state(hass, "sensor.solar_reference_price_diagnostics_host_ab12")
    assert (host.state, host.attributes["csv_url"]) == ("www.bfe-ogd.ch", CSV_URL)
    assert _state(hass, "sensor.solar_reference_price_diagnostics_path_ab12").state == "/ogd60_rmp_quartalspreise.csv"
    quarter = _state(hass, "sensor.solar_reference_price_diagnostics_quarter_ab12")
    assert (quarter.state, quarter.attributes["quarters_in_dataset"]) == ("Q2 2026", 3)
    checked = _state(hass, "sensor.solar_reference_price_diagnostics_last_checked_ab12")
    assert checked.attributes["device_class"] == "timestamp"
    assert checked.state.startswith(entry.runtime_data.data["last_checked"][:19])

    registry = er.async_get(hass)
    entities = er.async_entries_for_config_entry(registry, entry.entry_id)
    assert len(entities) == 8
    assert {e.entity_category for e in entities if "diagnostics" in e.entity_id} == {er.EntityCategory.DIAGNOSTIC}
    device = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)[0]
    assert (device.name, device.sw_version) == ("Swiss Solar Reference Price (SFOE)", VERSION)
    assert device.entry_type is dr.DeviceEntryType.SERVICE
    # One request for the whole entry: the eight entities share the coordinator.
    assert aioclient_mock.call_count == 1


async def test_reference_price_above_the_minimum(
    hass: HomeAssistant, enable_custom_integrations, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.get(CSV_URL, text=HIGH_PRICE_CSV)
    await _setup(hass, _entry(hass, **{CONF_MIN_PRICE_RP: 6.0, CONF_GOO_SURCHARGE_RP: 1.5}))
    assert _state(hass, "sensor.solar_reference_price_ab12").state == "9.1"
    assert _state(hass, "sensor.solar_reference_price_feedin_price_ab12").state == "0.106"  # 9.1 + 1.5 Rp/kWh


async def test_number_entities_change_the_options_without_a_download(
    hass: HomeAssistant, enable_custom_integrations, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.get(CSV_URL, text=CSV)
    entry = _entry(hass)
    await _setup(hass, entry)
    minimum = _state(hass, "number.solar_reference_price_min_price_ab12")
    surcharge = _state(hass, "number.solar_reference_price_goo_surcharge_ab12")
    assert (minimum.state, surcharge.state) == ("6.0", "2.0")  # the defaults
    assert (minimum.attributes["min"], minimum.attributes["max"], minimum.attributes["step"]) == (0.0, 50.0, 0.1)

    await hass.services.async_call(
        "number", "set_value", {"entity_id": "number.solar_reference_price_min_price_ab12", "value": 3}, blocking=True
    )
    await hass.async_block_till_done()
    assert entry.options == {CONF_MIN_PRICE_RP: 3.0}
    assert _state(hass, "number.solar_reference_price_min_price_ab12").state == "3.0"
    # The reference price is now above the minimum: 4.83 + 2.0 Rp/kWh.
    feedin = _state(hass, "sensor.solar_reference_price_feedin_price_ab12")
    assert (feedin.state, feedin.attributes["min_price_chf_kwh"]) == ("0.0683", 0.03)

    await hass.services.async_call(
        "number", "set_value", {"entity_id": "number.solar_reference_price_goo_surcharge_ab12", "value": 0.5}, blocking=True
    )
    await hass.async_block_till_done()
    assert entry.options == {CONF_MIN_PRICE_RP: 3.0, CONF_GOO_SURCHARGE_RP: 0.5}
    assert _state(hass, "sensor.solar_reference_price_feedin_price_ab12").state == "0.0533"

    # A change in the options dialog reaches the number entities as well.
    hass.config_entries.async_update_entry(entry, options={CONF_MIN_PRICE_RP: 7.0, CONF_GOO_SURCHARGE_RP: 2.0})
    await hass.async_block_till_done()
    assert _state(hass, "number.solar_reference_price_min_price_ab12").state == "7.0"
    assert _state(hass, "sensor.solar_reference_price_feedin_price_ab12").state == "0.09"
    assert entry.state is ConfigEntryState.LOADED
    assert aioclient_mock.call_count == 1  # options never fetch the CSV again


async def test_unavailable_while_the_source_fails_and_back(
    hass: HomeAssistant, enable_custom_integrations, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.get(CSV_URL, text=CSV)
    entry = _entry(hass)
    await _setup(hass, entry)
    coordinator = entry.runtime_data

    aioclient_mock.clear_requests()
    aioclient_mock.get(CSV_URL, status=503)
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert _state(hass, "sensor.solar_reference_price_ab12").state == "unavailable"
    assert _state(hass, "sensor.solar_reference_price_feedin_price_ab12").state == "unavailable"
    assert _state(hass, "sensor.solar_reference_price_diagnostics_quarter_ab12").state == "unavailable"
    # The option entities do not depend on the download.
    assert _state(hass, "number.solar_reference_price_min_price_ab12").state == "6.0"

    aioclient_mock.clear_requests()
    aioclient_mock.get(CSV_URL, text=HIGH_PRICE_CSV)
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert _state(hass, "sensor.solar_reference_price_ab12").state == "9.1"
    assert _state(hass, "sensor.solar_reference_price_diagnostics_quarter_ab12").state == "Q3 2026"


async def test_entities_without_data_are_unknown(
    hass: HomeAssistant, enable_custom_integrations, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.get(CSV_URL, text=CSV)
    entry = _entry(hass)
    await _setup(hass, entry)
    entry.runtime_data.async_set_updated_data(None)
    await hass.async_block_till_done()
    for entity_id in (
        "sensor.solar_reference_price_ab12",
        "sensor.solar_reference_price_feedin_price_ab12",
        "sensor.solar_reference_price_diagnostics_quarter_ab12",
        "sensor.solar_reference_price_diagnostics_last_checked_ab12",
    ):
        state = _state(hass, entity_id)
        assert state.state == "unknown", entity_id
        assert not {"quarter", "history", "reference_price_chf_kwh", "quarters_in_dataset"} & set(state.attributes)
    # What does not come from the download stays.
    assert _state(hass, "sensor.solar_reference_price_diagnostics_host_ab12").state == "www.bfe-ogd.ch"


async def test_setup_is_retried_while_the_source_is_down(
    hass: HomeAssistant, enable_custom_integrations, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.get(CSV_URL, status=503)
    entry = _entry(hass)
    await _setup(hass, entry)
    assert entry.state is ConfigEntryState.SETUP_RETRY
    assert hass.states.get("sensor.solar_reference_price_ab12") is None


async def test_unload_removes_the_entities_and_open_repair_notices(
    hass: HomeAssistant, enable_custom_integrations, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.get(CSV_URL, text=CSV)
    entry = _entry(hass)
    await _setup(hass, entry)
    aioclient_mock.clear_requests()
    aioclient_mock.get(CSV_URL, status=503)
    for _ in range(3):
        await entry.runtime_data.async_refresh()
    issues = ir.async_get(hass)
    assert issues.async_get_issue(DOMAIN, f"unreachable_{entry.entry_id}") is not None
    # A notice of another integration is none of this entry's business.
    ir.async_create_issue(
        hass, "other_domain", f"unreachable_{entry.entry_id}", is_fixable=False,
        severity=ir.IssueSeverity.WARNING, translation_key="unreachable",
    )

    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.NOT_LOADED
    assert _state(hass, "sensor.solar_reference_price_ab12").state == "unavailable"
    assert issues.async_get_issue(DOMAIN, f"unreachable_{entry.entry_id}") is None
    assert issues.async_get_issue("other_domain", f"unreachable_{entry.entry_id}") is not None

    # And it comes back as it was.
    aioclient_mock.clear_requests()
    aioclient_mock.get(CSV_URL, text=CSV)
    await _setup(hass, entry)
    assert entry.state is ConfigEntryState.LOADED
    assert _state(hass, "sensor.solar_reference_price_ab12").state == "4.83"


async def test_names_follow_the_language_of_home_assistant(
    hass: HomeAssistant, enable_custom_integrations, aioclient_mock: AiohttpClientMocker
) -> None:
    hass.config.language = "de-CH"
    aioclient_mock.get(CSV_URL, text=CSV)
    entry = _entry(hass)
    await _setup(hass, entry)
    registry = er.async_get(hass)
    names = {e.entity_id: e.original_name for e in er.async_entries_for_config_entry(registry, entry.entry_id)}
    assert names["sensor.solar_reference_price_ab12"] == "Referenzmarktpreis PV"
    assert names["number.solar_reference_price_min_price_ab12"] == "Mindestpreis"
    device = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)[0]
    assert device.name == "Referenzmarktpreis Solar Schweiz (BFE)"
