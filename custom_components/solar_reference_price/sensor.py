"""Sensors for the Swiss Solar Reference Price integration."""
from __future__ import annotations

from urllib.parse import urlsplit

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from datetime import datetime, timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.event import async_track_time_change
from homeassistant.helpers.entity import EntityCategory
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.typing import StateType
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from .const import (
    CONF_GOO_SURCHARGE_RP,
    CONF_MIN_PRICE_RP,
    CSV_URL,
    DEFAULT_GOO_SURCHARGE_RP,
    DEFAULT_MIN_PRICE_RP,
    DOMAIN,
    REMUNERATION_SPOT,
)
from .coordinator import SolarReferencePriceCoordinator
from .device import device_info as _device_info, entry_suffix

# Read-only entities fed by one coordinator: nothing to limit.
PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator: SolarReferencePriceCoordinator = entry.runtime_data
    async_add_entities(
        [
            ReferenceMarketPriceSensor(hass, coordinator, entry),
            FeedInPriceSensor(hass, coordinator, entry),
            DiagnosticHostSensor(hass, coordinator, entry),
            DiagnosticPathSensor(hass, coordinator, entry),
            DiagnosticQuarterSensor(hass, coordinator, entry),
            DiagnosticLastCheckedSensor(hass, coordinator, entry),
        ]
    )


class ReferenceMarketPriceSensor(CoordinatorEntity[SolarReferencePriceCoordinator], SensorEntity):
    """Current PV reference market price (Rp/kWh), published quarterly by the SFOE."""

    _attr_has_entity_name = True
    _attr_native_unit_of_measurement = "Rp/kWh"
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_translation_key = "reference_price"

    def __init__(
        self, hass: HomeAssistant, coordinator: SolarReferencePriceCoordinator, entry: ConfigEntry
    ) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{entry.entry_id}_reference_price"
        self._attr_device_info = _device_info(hass, entry)
        # Fixed object ids (here and below), independent of the translated
        # name, with the entry's discriminator appended so they stay tied
        # to their config entry.
        self.entity_id = f"sensor.solar_reference_price_{entry_suffix(entry)}"

    @property
    def native_value(self) -> StateType:
        data = self.coordinator.data
        return data["rp_kwh"] if data else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        data = self.coordinator.data
        if not data:
            return {}
        return {
            "quarter": data["quarter"],
            "chf_kwh": data["chf_kwh"],
            "history": data["history"],
        }


class FeedInPriceSensor(CoordinatorEntity[SolarReferencePriceCoordinator], SensorEntity):
    """Computed feed-in price.

    On the quarterly rule: max(reference market price, minimum price) +
    GoO surcharge. On the spot rule (Energy Ordinance Art. 12, from 2027):
    the day-ahead spot price of the present quarter-hour + GoO surcharge.
    The premium that lifts a quarter to the minimum remuneration is only
    known once the quarter's reference market price is published, so it is
    not part of the value; `premium_chf_kwh` shows what it was for the
    latest published quarter.
    """

    # The curves are large and change every day; the current value is what
    # the recorder keeps.
    _unrecorded_attributes = frozenset({"raw_today", "raw_tomorrow"})

    _attr_has_entity_name = True
    _attr_native_unit_of_measurement = "CHF/kWh"
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_translation_key = "feedin_price"

    def __init__(
        self, hass: HomeAssistant, coordinator: SolarReferencePriceCoordinator, entry: ConfigEntry
    ) -> None:
        super().__init__(coordinator)
        self._entry = entry
        self._attr_unique_id = f"{entry.entry_id}_feedin_price"
        self._attr_device_info = _device_info(hass, entry)
        self.entity_id = f"sensor.solar_reference_price_feedin_price_{entry_suffix(entry)}"
        self._spot = coordinator.spot if coordinator.remuneration == REMUNERATION_SPOT else None

    @property
    def attribution(self) -> str | None:
        return self._spot.attribution if self._spot is not None else None

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        if self._spot is None:
            return
        # A new price every quarter of an hour, and whenever prices or the rate were read.
        self.async_on_remove(self._spot.async_add_listener(self._async_spot_changed))
        self.async_on_remove(
            async_track_time_change(self.hass, self._async_spot_changed, minute=[0, 15, 30, 45], second=0)
        )

    @callback
    def _async_spot_changed(self, _now: datetime | None = None) -> None:
        self.async_write_ha_state()

    @property
    def available(self) -> bool:
        # On the spot rule the price does not come from the SFOE file: a
        # failed read of it only leaves the premium attributes as they were.
        return self._spot is not None or super().available

    def _min_price_rp(self) -> float:
        result: float = self._entry.options.get(CONF_MIN_PRICE_RP, DEFAULT_MIN_PRICE_RP)
        return result

    def _goo_surcharge_rp(self) -> float:
        result: float = self._entry.options.get(CONF_GOO_SURCHARGE_RP, DEFAULT_GOO_SURCHARGE_RP)
        return result

    @property
    def native_value(self) -> StateType:
        if self._spot is not None:
            spot = self._spot.chf_kwh_at(dt_util.now())
            return round(spot["chf_kwh"] + self._goo_surcharge_rp() / 100, 5) if spot else None
        data = self.coordinator.data
        if not data:
            return None
        price_rp = max(data["rp_kwh"], self._min_price_rp()) + self._goo_surcharge_rp()
        result: StateType = round(price_rp / 100, 4)
        return result

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        data = self.coordinator.data
        if not data and self._spot is None:
            return {}
        attributes = {
            "reference_price_chf_kwh": data["chf_kwh"] if data else None,
            "min_price_chf_kwh": round(self._min_price_rp() / 100, 4),
            "goo_surcharge_chf_kwh": round(self._goo_surcharge_rp() / 100, 4),
        }
        if self._spot is None:
            return attributes
        now = dt_util.now()
        surcharge = self._goo_surcharge_rp() / 100
        spot = self._spot.chf_kwh_at(now)
        today = self._spot.curve(now.date(), surcharge)
        tomorrow = self._spot.curve(now.date() + timedelta(days=1), surcharge)
        return {
            "remuneration": REMUNERATION_SPOT,
            **attributes,
            "spot_price_chf_kwh": round(spot["chf_kwh"], 5) if spot else None,
            "spot_price_eur_mwh": spot["eur_mwh"] if spot else None,
            "exchange_rate": spot["rate"] if spot else None,
            "exchange_rate_date": spot["rate_date"] if spot else None,
            "price_source": self._spot.source_of(now.date()),
            # What the minimum remuneration added per kWh in the latest
            # published quarter; the present quarter's is not known yet.
            "premium_quarter": data["quarter"] if data else None,
            "premium_chf_kwh": round(max(self._min_price_rp() - data["rp_kwh"], 0) / 100, 4) if data else None,
            "prices_until": (tomorrow or today)[-1]["end"] if (tomorrow or today) else None,
            "raw_today": today,
            "raw_tomorrow": tomorrow,
        }


class _DiagnosticSensorBase(CoordinatorEntity[SolarReferencePriceCoordinator], SensorEntity):
    """Shared setup for the diagnostic sensors below — each shows exactly one
    piece of source info as its own visible entity (rather than bundled as
    hidden attributes on a single sensor), so they show up as separate rows
    under the device's Diagnostics section. The name and the icon come from
    the translation key diagnostics_<id_suffix>."""

    _attr_has_entity_name = True
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(
        self, hass: HomeAssistant, coordinator: SolarReferencePriceCoordinator,
        entry: ConfigEntry, id_suffix: str,
    ) -> None:
        super().__init__(coordinator)
        self._attr_translation_key = f"diagnostics_{id_suffix}"
        self._attr_unique_id = f"{entry.entry_id}_diagnostics_{id_suffix}"
        self._attr_device_info = _device_info(hass, entry)
        self.entity_id = (
            f"sensor.solar_reference_price_diagnostics_{id_suffix}_{entry_suffix(entry)}"
        )


class DiagnosticHostSensor(_DiagnosticSensorBase):
    """The host the quarterly price CSV is fetched from. The full URL is
    available as an attribute for copy-pasting. A constant, so new
    installations start with it disabled."""

    _attr_entity_registry_enabled_default = False

    def __init__(self, hass: HomeAssistant, coordinator: Any, entry: ConfigEntry):
        super().__init__(hass, coordinator, entry, "host")

    @property
    def native_value(self) -> StateType:
        return urlsplit(CSV_URL).netloc

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"csv_url": CSV_URL}


class DiagnosticPathSensor(_DiagnosticSensorBase):
    """Path of the CSV file on the source host (the file sits at the root,
    so this includes the file name). A constant as well: disabled on new
    installations."""

    _attr_entity_registry_enabled_default = False

    def __init__(self, hass: HomeAssistant, coordinator: Any, entry: ConfigEntry):
        super().__init__(hass, coordinator, entry, "path")

    @property
    def native_value(self) -> StateType:
        return urlsplit(CSV_URL).path


class DiagnosticQuarterSensor(_DiagnosticSensorBase):
    """The most recent quarter the published data covers (e.g. "Q2 2026") —
    the data's own validity period, so a stale source becomes visible."""

    def __init__(self, hass: HomeAssistant, coordinator: Any, entry: ConfigEntry):
        super().__init__(hass, coordinator, entry, "quarter")

    @property
    def native_value(self) -> StateType:
        return (self.coordinator.data or {}).get("quarter")

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        quarters_total = (self.coordinator.data or {}).get("quarters_total")
        return {"quarters_in_dataset": quarters_total} if quarters_total else {}


class DiagnosticLastCheckedSensor(_DiagnosticSensorBase):
    """When the CSV was last successfully fetched and parsed."""

    _attr_device_class = SensorDeviceClass.TIMESTAMP

    def __init__(self, hass: HomeAssistant, coordinator: Any, entry: ConfigEntry):
        super().__init__(hass, coordinator, entry, "last_checked")

    @property
    def native_value(self) -> datetime | None:
        last_checked = (self.coordinator.data or {}).get("last_checked")
        return dt_util.parse_datetime(last_checked) if last_checked else None
