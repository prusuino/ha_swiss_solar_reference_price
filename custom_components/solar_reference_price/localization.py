"""Runtime string localization (device info, entry title).

Home Assistant's translation system (strings.json / translations/*.json)
covers the config/options flow text, the entity names (translation keys in
sensor.py / number.py), the repair notices and the error messages. It has
no mechanism for the device name, manufacturer and model of a service
device, nor for the title of a new entry, so those are localized here with
this minimal lookup, keyed by hass.config.language. Falls back to English
for any language there are no strings for.
"""
from __future__ import annotations

from typing import Any

from homeassistant.core import HomeAssistant

SUPPORTED_LANGUAGES = ("de", "en", "fr", "it")

STRINGS: dict[str, dict[str, str]] = {
    "device_name": {
        "de": "Referenzmarktpreis Solar Schweiz (BFE)",
        "en": "Swiss Solar Reference Price (SFOE)",
        "fr": "Prix de référence du marché solaire suisse (OFEN)",
        "it": "Prezzo di riferimento di mercato solare svizzero (UFE)",
    },
    "manufacturer": {
        "de": "BFE (Bundesamt für Energie)",
        "en": "SFOE (Swiss Federal Office of Energy)",
        "fr": "OFEN (Office fédéral de l'énergie)",
        "it": "UFE (Ufficio federale dell'energia)",
    },
    "model": {
        "de": "Referenz-Marktpreise, Art. 15 EnFV",
        "en": "Reference Market Prices, Art. 15 EnFV (Energy Support Ordinance)",
        "fr": "Prix de référence du marché, art. 15 EnFV (ordonnance sur l'encouragement énergétique)",
        "it": "Prezzi di riferimento di mercato, art. 15 EnFV (ordinanza sulla promozione energetica)",
    },
}


def get_language(hass: HomeAssistant) -> str:
    lang = (hass.config.language or "en").lower().split("-")[0]
    return lang if lang in SUPPORTED_LANGUAGES else "en"


def t(key: str, hass: HomeAssistant, **kwargs: Any) -> str:
    """Look up a localized string by key, formatted with kwargs."""
    lang = get_language(hass)
    template = STRINGS.get(key, {}).get(lang) or STRINGS.get(key, {}).get("en") or key
    return template.format(**kwargs) if kwargs else template
