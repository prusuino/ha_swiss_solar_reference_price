"""The actions: correct the compensation of a past quarter, and take that back."""
from __future__ import annotations

from typing import TYPE_CHECKING, Any, cast

import voluptuous as vol

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse, SupportsResponse, callback
from homeassistant.exceptions import ServiceValidationError, Unauthorized
from homeassistant.helpers import config_validation as cv

from .const import (
    CONF_GOO_SURCHARGE_RP,
    CONF_MIN_PRICE_RP,
    DEFAULT_GOO_SURCHARGE_RP,
    DEFAULT_MIN_PRICE_RP,
    DOMAIN,
    PRICE_RP_MAX,
    PRICE_RP_MIN,
    REMUNERATION_SPOT,
    SPOT_RULE_YEAR,
)
from .correction import parse_quarter, quarter_name

if TYPE_CHECKING:
    from . import SolarReferencePriceConfigEntry

SERVICE_CORRECT = "correct_quarter"
SERVICE_UNDO = "undo_correction"
ATTR_QUARTER = "quarter"
ATTR_APPLY = "apply"

_PRICE = vol.All(vol.Coerce(float), vol.Range(min=PRICE_RP_MIN, max=PRICE_RP_MAX))
_CORRECT_SCHEMA: Any = vol.Schema(
    {
        vol.Optional(ATTR_QUARTER): cv.string,
        vol.Optional(ATTR_APPLY, default=False): cv.boolean,
        vol.Optional(CONF_MIN_PRICE_RP): _PRICE,
        vol.Optional(CONF_GOO_SURCHARGE_RP): _PRICE,
    }
)
_UNDO_SCHEMA: Any = vol.Schema({vol.Required(ATTR_QUARTER): cv.string})


def _error(key: str, **placeholders: str) -> ServiceValidationError:
    return ServiceValidationError(translation_domain=DOMAIN, translation_key=key, translation_placeholders=placeholders or None)


async def _async_entry(call: ServiceCall) -> SolarReferencePriceConfigEntry:
    """The loaded entry; only an administrator may rewrite statistics."""
    if call.context.user_id is not None:
        user = await call.hass.auth.async_get_user(call.context.user_id)
        if user is None or not user.is_admin:
            raise Unauthorized(context=call.context)
    for entry in call.hass.config_entries.async_entries(DOMAIN):
        if entry.state is ConfigEntryState.LOADED:
            return cast("SolarReferencePriceConfigEntry", entry)
    raise _error("not_loaded")


async def _async_correct(call: ServiceCall) -> ServiceResponse:
    entry = await _async_entry(call)
    coordinator = entry.runtime_data
    prices = coordinator.quarter_prices
    if not prices:
        raise _error("no_prices")
    quarter = parse_quarter(call.data[ATTR_QUARTER]) if ATTR_QUARTER in call.data else max(prices)
    if quarter not in prices:
        raise _error("not_published", quarter=quarter_name(quarter), latest=quarter_name(max(prices)))
    if coordinator.remuneration == REMUNERATION_SPOT and quarter[0] >= SPOT_RULE_YEAR:
        raise _error("spot_quarter", quarter=quarter_name(quarter))
    minimum = call.data.get(CONF_MIN_PRICE_RP, entry.options.get(CONF_MIN_PRICE_RP, DEFAULT_MIN_PRICE_RP))
    surcharge = call.data.get(CONF_GOO_SURCHARGE_RP, entry.options.get(CONF_GOO_SURCHARGE_RP, DEFAULT_GOO_SURCHARGE_RP))
    # worked out like the feed-in price sensor on the quarterly rule
    price = round((max(prices[quarter], minimum) + surcharge) / 100, 4)
    corrections: list[Any] = await coordinator.correction.async_correct(quarter, price, call.data[ATTR_APPLY])
    return {
        "quarter": quarter_name(quarter),
        "reference_price_rp_kwh": prices[quarter],
        "feedin_price_chf_kwh": price,
        "preview": not call.data[ATTR_APPLY],
        "corrections": corrections,
    }


async def _async_undo(call: ServiceCall) -> ServiceResponse:
    entry = await _async_entry(call)
    quarter = parse_quarter(call.data[ATTR_QUARTER])
    corrections: list[Any] = await entry.runtime_data.correction.async_undo(quarter)
    return {"quarter": quarter_name(quarter), "corrections": corrections}


@callback
def async_register(hass: HomeAssistant) -> None:
    hass.services.async_register(DOMAIN, SERVICE_CORRECT, _async_correct, _CORRECT_SCHEMA, SupportsResponse.OPTIONAL)
    hass.services.async_register(DOMAIN, SERVICE_UNDO, _async_undo, _UNDO_SCHEMA, SupportsResponse.OPTIONAL)
