"""Swiss Solar Reference Price (SFOE) integration."""
from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.typing import ConfigType

from .const import CONF_ENTSOE_TOKEN, CONF_REMUNERATION, DOMAIN, REMUNERATION_QUARTERLY, REMUNERATION_SPOT
from .coordinator import SolarReferencePriceCoordinator
from .spot import SpotPriceCoordinator, chosen_sources, spot_store
from .correction import correction_store
from .issues import async_clear_entry_issues
from .services import async_register

type SolarReferencePriceConfigEntry = ConfigEntry[SolarReferencePriceCoordinator]

PLATFORMS = ["sensor", "number"]
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    async_register(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: SolarReferencePriceConfigEntry) -> bool:
    coordinator = SolarReferencePriceCoordinator(hass, entry)

    # The spot prices are a second, independent source: an entry on the
    # quarterly rule never asks for them, and one on the spot rule loads as
    # long as one of the two answers. Without the spot prices the feed-in
    # price has no value; without the SFOE file only what comes from it is
    # unavailable.
    coordinator.remuneration = entry.options.get(CONF_REMUNERATION, REMUNERATION_QUARTERLY)
    coordinator.spot = None
    if coordinator.remuneration == REMUNERATION_SPOT:
        coordinator.spot = SpotPriceCoordinator(hass, entry)
        await coordinator.spot.async_restore()
        await coordinator.spot.async_refresh()
    if coordinator.spot is not None and coordinator.spot.last_update_success:
        await coordinator.async_refresh()
    else:
        await coordinator.async_config_entry_first_refresh()

    entry.runtime_data = coordinator
    entry.async_on_unload(entry.add_update_listener(_async_update_listener))

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def _async_update_listener(hass: HomeAssistant, entry: SolarReferencePriceConfigEntry) -> None:
    """Apply changed options without reloading the entry.

    The two price parameters live in entry.options and the feed-in sensor
    reads them on every state write, so notifying the coordinator's
    listeners is all it takes. The CSV data is not affected by an option
    change, so nothing is downloaded again either. Only a change of the
    remuneration rule needs a reload: it adds or drops the spot prices. So
    do a new ENTSO-E token and another choice of price sources on the spot
    rule, to be tried at once.
    """
    coordinator = entry.runtime_data
    if entry.options.get(CONF_REMUNERATION, REMUNERATION_QUARTERLY) != coordinator.remuneration:
        hass.config_entries.async_schedule_reload(entry.entry_id)
        return
    if coordinator.spot is not None and (
        entry.options.get(CONF_ENTSOE_TOKEN) != coordinator.spot.entsoe_token
        or chosen_sources(entry.options) != coordinator.spot.source_keys
    ):
        hass.config_entries.async_schedule_reload(entry.entry_id)
        return
    coordinator.async_update_listeners()


async def async_unload_entry(hass: HomeAssistant, entry: SolarReferencePriceConfigEntry) -> bool:
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        async_clear_entry_issues(hass, entry.entry_id)
    return unloaded


async def async_remove_entry(hass: HomeAssistant, entry: SolarReferencePriceConfigEntry) -> None:
    """Delete what the entry stored (the spot prices and rates, and what corrected quarters held before)."""
    await spot_store(hass, entry.entry_id).async_remove()
    await correction_store(hass, entry.entry_id).async_remove()
