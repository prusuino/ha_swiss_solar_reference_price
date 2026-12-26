"""Config and options flow for the Swiss Solar Reference Price integration."""
from __future__ import annotations

from typing import Any

from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)
from homeassistant.util import dt as dt_util

try:  # Home Assistant 2026.10 and newer validate with probatio
    import probatio as vol
except ImportError:  # pragma: no cover - older Home Assistant
    import voluptuous as vol  # type: ignore[no-redef]

from .const import (
    CONF_ENTSOE_TOKEN,
    CONF_GOO_SURCHARGE_RP,
    CONF_MIN_PRICE_RP,
    CONF_REMUNERATION,
    DEFAULT_GOO_SURCHARGE_RP,
    DEFAULT_MIN_PRICE_RP,
    DOMAIN,
    PRICE_RP_MAX,
    PRICE_RP_MIN,
    REMUNERATION_QUARTERLY,
    REMUNERATION_SPOT,
)
from .entsoe import async_token_refused
from .localization import t

# Same range as the number entities: an out-of-range value is rejected by the
# dialog instead of being stored and then shown outside the entity's bounds.
_PRICE_RP = vol.All(vol.Coerce(float), vol.Range(min=PRICE_RP_MIN, max=PRICE_RP_MAX))


_REMUNERATION = SelectSelector(
    SelectSelectorConfig(
        options=[REMUNERATION_QUARTERLY, REMUNERATION_SPOT],
        mode=SelectSelectorMode.LIST,
        translation_key=CONF_REMUNERATION,
    )
)

_TOKEN = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))


def _schema(defaults: dict[str, Any]) -> vol.Schema:
    return vol.Schema(
        {
            vol.Required(
                CONF_REMUNERATION, default=defaults.get(CONF_REMUNERATION, REMUNERATION_QUARTERLY)
            ): _REMUNERATION,
            vol.Required(
                CONF_MIN_PRICE_RP, default=defaults[CONF_MIN_PRICE_RP]
            ): _PRICE_RP,
            vol.Required(
                CONF_GOO_SURCHARGE_RP, default=defaults[CONF_GOO_SURCHARGE_RP]
            ): _PRICE_RP,
            # A suggestion, not a default: an emptied field has to stay empty.
            vol.Optional(
                CONF_ENTSOE_TOKEN, description={"suggested_value": defaults.get(CONF_ENTSOE_TOKEN)}
            ): _TOKEN,
        }
    )


async def _async_check(hass: HomeAssistant, user_input: dict[str, Any]) -> tuple[dict[str, Any], dict[str, str]]:
    """The options to store, and the errors to show in the form. The token
    is optional; it is checked only where the spot rule uses it."""
    token = user_input.get(CONF_ENTSOE_TOKEN, "").strip()
    options = {key: value for key, value in user_input.items() if key != CONF_ENTSOE_TOKEN}
    if not token:
        return options, {}
    options[CONF_ENTSOE_TOKEN] = token
    if options[CONF_REMUNERATION] == REMUNERATION_SPOT and await async_token_refused(
        async_get_clientsession(hass), token, dt_util.now()
    ):
        return options, {CONF_ENTSOE_TOKEN: "token_refused"}
    return options, {}


class SolarReferencePriceConfigFlow(ConfigFlow, domain=DOMAIN):
    """Setup wizard (only one instance allowed)."""

    VERSION = 1

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if self._async_current_entries():
            return self.async_abort(reason="single_instance_allowed")

        defaults: dict[str, Any] = {
            CONF_MIN_PRICE_RP: DEFAULT_MIN_PRICE_RP,
            CONF_GOO_SURCHARGE_RP: DEFAULT_GOO_SURCHARGE_RP,
        }
        errors: dict[str, str] = {}
        if user_input is not None:
            options, errors = await _async_check(self.hass, user_input)
            if not errors:
                return self.async_create_entry(title=t("device_name", self.hass), data={}, options=options)
            defaults = options
        return self.async_show_form(step_id="user", data_schema=_schema(defaults), errors=errors)

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> "SolarReferencePriceOptionsFlow":
        return SolarReferencePriceOptionsFlow()


class SolarReferencePriceOptionsFlow(OptionsFlow):
    """Change the rule, the two prices and the ENTSO-E token after setup."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            options, errors = await _async_check(self.hass, user_input)
            if not errors:
                return self.async_create_entry(title="", data=options)
            return self.async_show_form(step_id="init", data_schema=_schema(options), errors=errors)

        current = self.config_entry.options
        defaults = {
            CONF_REMUNERATION: current.get(CONF_REMUNERATION, REMUNERATION_QUARTERLY),
            CONF_MIN_PRICE_RP: current.get(CONF_MIN_PRICE_RP, DEFAULT_MIN_PRICE_RP),
            CONF_GOO_SURCHARGE_RP: current.get(
                CONF_GOO_SURCHARGE_RP, DEFAULT_GOO_SURCHARGE_RP
            ),
            CONF_ENTSOE_TOKEN: current.get(CONF_ENTSOE_TOKEN),
        }
        return self.async_show_form(step_id="init", data_schema=_schema(defaults))
