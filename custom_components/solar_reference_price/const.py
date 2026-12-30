import json
from pathlib import Path
"""Constants for the Swiss Solar Reference Price integration."""
from datetime import timedelta

DOMAIN = "solar_reference_price"
CSV_URL = "https://www.bfe-ogd.ch/ogd60_rmp_quartalspreise.csv"
UPDATE_INTERVAL = timedelta(hours=6)
# After a failed read of the SFOE file.
RETRY_INTERVAL = timedelta(hours=1)

CONF_MIN_PRICE_RP = "min_price_rp"
CONF_GOO_SURCHARGE_RP = "goo_surcharge_rp"

# How the feed-in price is worked out: from the quarterly reference market
# price (the rule until the end of 2026, and until the end of 2027 for
# plants without a smart meter), or from the day-ahead spot price of the
# moment (Energy Ordinance, Art. 12, in force from 1 January 2027).
CONF_REMUNERATION = "remuneration"
REMUNERATION_QUARTERLY = "quarterly"
REMUNERATION_SPOT = "spot"
SPOT_RULE_YEAR = 2027  # from here on the spot rule prices every hour at once: nothing to correct

SPOT_URL = "https://api.energy-charts.info/price"
RATE_URL = "https://www.snb.ch/public/rss/en/exchangeRates"
# An optional source for the spot prices, with the user's own token.
CONF_ENTSOE_TOKEN = "entsoe_token"
ENTSOE_URL = "https://web-api.tp.entsoe.eu/api"

SMARD_URL = "https://www.smard.de/app/chart_data/259/DE"

# The sources of the spot prices, as the attribute `price_source` names them.
SOURCE_ENERGY_CHARTS = "Energy-Charts"
SOURCE_SMARD = "SMARD"
SOURCE_ENTSOE = "ENTSO-E"
SOURCE_CREDITS = {
    SOURCE_ENERGY_CHARTS: "Energy-Charts.info (Fraunhofer ISE) from Bundesnetzagentur | SMARD.de, CC BY 4.0",
    SOURCE_SMARD: "Bundesnetzagentur | SMARD.de",
    SOURCE_ENTSOE: "ENTSO-E Transparency Platform",
}
SOURCE_HOSTS = {
    SOURCE_ENERGY_CHARTS: "api.energy-charts.info",
    SOURCE_SMARD: "www.smard.de",
    SOURCE_ENTSOE: "web-api.tp.entsoe.eu",
}

# Which sources are used, and in which order: stored as a list of these keys.
# The dialogs ask for it with three fields, the first to the third source.
CONF_SOURCES = "price_sources"
SOURCE_FIELDS = ("source_1", "source_2", "source_3")
KEY_ENERGY_CHARTS = "energy_charts"
KEY_SMARD = "smard"
KEY_ENTSOE = "entsoe"
KEY_NONE = "none"
SOURCE_NAMES = {
    KEY_ENERGY_CHARTS: SOURCE_ENERGY_CHARTS,
    KEY_SMARD: SOURCE_SMARD,
    KEY_ENTSOE: SOURCE_ENTSOE,
}

DEFAULT_MIN_PRICE_RP = 6.0
DEFAULT_GOO_SURCHARGE_RP = 2.0

# Bounds shared by the setup/options dialog and the two number entities, so
# both ways of setting a price parameter accept exactly the same values.
PRICE_RP_MIN = 0.0
PRICE_RP_MAX = 50.0
PRICE_RP_STEP = 0.1

# The integration's own version, shown on the service card. Read from the
# manifest so that a release never needs to touch two places.
VERSION: str = json.loads((Path(__file__).parent / "manifest.json").read_text(encoding="utf-8"))["version"]
