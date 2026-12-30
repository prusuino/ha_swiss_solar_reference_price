# Swiss Solar Reference Price (SFOE)

[![marketplace_badge](https://img.shields.io/badge/Marketplace-Default-41BDF5.svg)](https://hacs.xyz/docs/marketplace/)
[![License: GPL v3](https://img.shields.io/badge/License-GPLv3-blue.svg)](https://github.com/prusuino/ha_swiss_solar_reference_price/blob/main/LICENSE)
[![Release](https://img.shields.io/github/v/release/prusuino/ha_swiss_solar_reference_price)](https://github.com/prusuino/ha_swiss_solar_reference_price/releases)
[![Validate](https://github.com/prusuino/ha_swiss_solar_reference_price/actions/workflows/validate.yml/badge.svg)](https://github.com/prusuino/ha_swiss_solar_reference_price/actions/workflows/validate.yml)
[![Tests](https://github.com/prusuino/ha_swiss_solar_reference_price/actions/workflows/tests.yml/badge.svg)](https://github.com/prusuino/ha_swiss_solar_reference_price/actions/workflows/tests.yml)
[![Home Assistant](https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fraw.githubusercontent.com%2Fprusuino%2Fha_swiss_solar_reference_price%2Fmain%2Fhacs.json&query=%24.homeassistant&label=Home%20Assistant&suffix=%2B&color=41BDF5)](https://www.home-assistant.io/)
[![Quality scale](https://img.shields.io/badge/Quality%20Scale-Platinum-e5e4e2.svg)](https://developers.home-assistant.io/docs/core/integration-quality-scale/)
[![Downloads](https://img.shields.io/github/downloads/prusuino/ha_swiss_solar_reference_price/total?label=Downloads&color=brightgreen)](https://github.com/prusuino/ha_swiss_solar_reference_price/releases)
<a href="https://www.buymeacoffee.com/prusuino"><img src="https://cdn.buymeacoffee.com/buttons/v2/default-yellow.png" alt="Buy Me a Coffee" height="20"></a>

![Swiss Solar Reference Price](readme_header.png)

A Home Assistant custom integration that tracks the Swiss **reference market price for solar power** (*Referenz-Marktpreis*, per Art. 15 EnFV), published quarterly by the Swiss Federal Office of Energy (SFOE), and computes a feed-in price from it.

## Highlights

- **Your feed-in price, computed**: the higher of reference and minimum price plus the guarantee-of-origin surcharge, in CHF/kWh
- **Ready for the spot rule from 2027**: the day-ahead spot price of the quarter-hour, with the price curve for today and tomorrow, from up to three sources of your choice
- **The official quarterly price**: the SFOE reference market price for photovoltaics in Rp/kWh, with the quarter it belongs to
- **Two numbers to match your grid operator**: minimum price and guarantee-of-origin surcharge, changeable at any time
- **Looks after itself**: the source is checked every 6 hours (hourly after a failed read), with diagnostic sensors and a repair notice
- **Stable entity ids**: the same in every Home Assistant language
- **Corrects the past quarter**: once the price is published, the compensation in the energy dashboard is worked out again, with a preview and a way back

![Example dashboard with the reference market price, the computed feed-in price, the two adjustable numbers and the quarterly history](docs/dashboard.png)

[![Open in Marketplace](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=prusuino&repository=ha_swiss_solar_reference_price&category=integration)

The feed-in price is ready for the energy dashboard and for cost calculations. Setup is one short dialog, and a diagnostics download is included.

## Background

Under the Swiss Energy Support Ordinance (EnFV), grid operators may base solar feed-in remuneration on a quarterly **reference market price** published by the [SFOE](https://www.bfe.admin.ch/). This integration fetches that price automatically from the SFOE's official Open Data CSV and turns it into Home Assistant entities you can use in dashboards, energy-cost calculations, or automations — instead of manually looking up and updating the value every quarter.

## What it provides

| Entity | Type | Description |
|---|---|---|
| `sensor.solar_reference_price_<id>` | Sensor | Current quarterly PV reference market price, in **Rp/kWh** (Swiss Rappen). Attributes: `quarter` (e.g. `"Q2 2026"`), `chf_kwh` (same value in CHF/kWh), `history` (list of the last 8 quarters) |
| `sensor.solar_reference_price_feedin_price_<id>` | Sensor | Computed feed-in price in **CHF/kWh**: `max(reference market price, minimum price) + guarantee-of-origin surcharge`, or on the [spot rule from 2027](https://github.com/prusuino/ha_swiss_solar_reference_price#the-spot-rule-from-2027) the day-ahead spot price of the quarter-hour plus the surcharge |
| `number.solar_reference_price_min_price_<id>` | Number | Minimum price floor (Rp/kWh) — directly adjustable |
| `number.solar_reference_price_goo_surcharge_<id>` | Number | Guarantee-of-origin surcharge (Rp/kWh) — directly adjustable |
| `sensor.solar_reference_price_diagnostics_host_<id>` | Sensor (diagnostic) | Host the CSV is fetched from (`www.bfe-ogd.ch`). Attribute: `csv_url` (the full URL). *Disabled by default* |
| `sensor.solar_reference_price_diagnostics_path_<id>` | Sensor (diagnostic) | Path of the CSV file on that host (`/ogd60_rmp_quartalspreise.csv`). *Disabled by default* |
| `sensor.solar_reference_price_diagnostics_quarter_<id>` | Sensor (diagnostic) | Most recent quarter the published data covers (e.g. `"Q2 2026"`), so a stale source becomes visible. Attribute: `quarters_in_dataset` (number of quarters in the CSV) |
| `sensor.solar_reference_price_diagnostics_last_checked_<id>` | Sensor (diagnostic) | Timestamp (`timestamp` device class) of the last successful fetch and parse of the CSV |

The four diagnostic sensors carry the *diagnostic* entity category: Home Assistant lists them in the device's **Diagnostics** section and leaves them out of auto-generated dashboards. The host and the path never change, so a new installation starts with these two sensors disabled; enable them on the device page under **Settings → Devices & services** if you want them. An installation that already has them keeps them enabled.

The integration suggests these object ids itself when an entity is first created, so they do not depend on your Home Assistant language — only the displayed names are localized. `<id>` stands for the last four characters of the config entry's id, in lower case (for example `sensor.solar_reference_price_feedin_price_7f3a`); it keeps each id tied to the config entry it belongs to. Installs set up with version 1.2.0 or earlier keep the ids they already have — the unsuffixed form (`sensor.solar_reference_price`, `sensor.solar_reference_price_feedin_price`, …) or, from version 1.1.1 and earlier, `sensor.feedin_price`, `number.min_price` and `number.goo_surcharge`: Home Assistant applies a suggested id only on first creation. Rename them in the entity settings if you want a different form.

Data is fetched from `https://www.bfe-ogd.ch/ogd60_rmp_quartalspreise.csv` (the SFOE's official Open Government Data source) every 6 hours, and again after an hour when a read has failed. The SFOE publishes new figures roughly 2 weeks after each quarter ends, so 6-hourly polling is more than sufficient — it exists to promptly reflect the new quarter's price once published, not to catch faster changes.

## The spot rule from 2027

From 1 January 2027 the Energy Ordinance (Art. 12) no longer takes the quarterly reference market price as the price of fed-in electricity. Where you have no other agreement with your grid operator, the price is the **day-ahead spot price of the Swiss market area at the time of the feed-in**, converted at the Swiss National Bank's daily EUR rate. Existing plants without a smart meter stay on the quarterly rule until the meter is installed, at the latest until the end of 2027.

The setup and **Configure** dialogs therefore ask *How the feed-in price is worked out*:

- **Quarterly reference market price** — the calculation as before, and the default. An existing installation stays on it until you change it.
- **Day-ahead spot price of the quarter-hour** — the feed-in price sensor shows the spot price of the present quarter of an hour plus your guarantee-of-origin surcharge, and changes every 15 minutes. It can be negative.

On the spot rule the feed-in price sensor has these additional attributes:

| Attribute | Meaning |
|---|---|
| `spot_price_chf_kwh`, `spot_price_eur_mwh` | The spot price of the present quarter-hour, converted and as published |
| `exchange_rate`, `exchange_rate_date` | The EUR rate used and the day it is from (weekends and public holidays: the last working day) |
| `raw_today`, `raw_tomorrow` | The price curve, one entry per quarter-hour with `start`, `end` and `value` (surcharge included). Tomorrow's prices appear between about 11:30 and 13:00; until then `raw_tomorrow` is empty |
| `prices_until` | How far the published prices reach |
| `price_source` | Where today's prices are from: `Energy-Charts`, `SMARD` or `ENTSO-E` (see [Price sources](https://github.com/prusuino/ha_swiss_solar_reference_price#price-sources)) |
| `premium_quarter`, `premium_chf_kwh` | What the minimum remuneration added per kWh in the latest published quarter (see below) |

What to know about it:

- **The minimum remuneration is not in the value.** For plants below 150 kW the ordinance (Art. 12a) keeps a minimum, 6 Rp/kWh for photovoltaics below 30 kW. It is settled per quarter: if the quarter's reference market price ends up below the minimum, the difference is paid on top. That difference is only known once the SFOE has published the quarter, so the sensor shows the spot price without it; `premium_chf_kwh` tells you what it was for the latest published quarter, worked out from the minimum price you entered.
- **Only without another agreement.** A grid operator that pays its own feed-in tariff is not covered by this rule; stay on the quarterly calculation or use your operator's figures then.
- **BKW's dynamic feed-in tariff is covered.** The prices BKW publishes for it are the day-ahead spot price of the quarter-hour in CHF, without a surcharge or deduction (compared on six days in December 2026). Choose the spot price and enter what you get for the guarantee of origin, or 0. BKW converts with the EUR rate of the last working day before the feed-in instead of that of the day itself, so the values can differ slightly, by about 0.2 % on 30 December 2026.
- **Tomorrow's rate.** A day's prices are converted with that day's EUR rate. Until it is published (between noon and about 14:00 on working days) the last known rate is used, so tomorrow's curve and this morning's values can still move in the fourth decimal.
- **Sources.** The day-ahead prices come from the [price sources](https://github.com/prusuino/ha_swiss_solar_reference_price#price-sources) you chose, by default Energy-Charts and, while it cannot be read, SMARD. The EUR rate comes from the Swiss National Bank's feed of daily rates. They are read sparingly: the prices of today once, those of tomorrow every hour from 11:30 until they are out, the rate every hour from noon until the one of the day is there. Your grid operator settles with its own exchange data, so small differences are possible. What was read is stored: while the prices cannot be read, the ones already known keep applying, also after a restart; after that the feed-in price has no value. An installation on the quarterly rule contacts none of these sources.

### Price sources

On the spot rule the day-ahead prices can come from three sources. The setup and **Configure** dialogs ask which of them you want and in which order (*First*, *Second* and *Third price source*; *None* leaves a place empty):

| Source | Account | By default |
|---|---|---|
| [Energy-Charts](https://www.energy-charts.info) (Fraunhofer ISE, licence CC BY 4.0) | none | first source |
| [SMARD](https://www.smard.de) (Bundesnetzagentur, Germany's Federal Network Agency; credited as "Bundesnetzagentur \| SMARD.de") | none | second source |
| [ENTSO-E Transparency Platform](https://transparency.entsoe.eu) | your own token | not used |

The first source is asked. The next one is asked only while the one before it cannot be read or lacks today's or, from 11:30, tomorrow's prices, and only for the days still missing. A complete day is not changed, so a day's curve never mixes sources. A source you did not choose is never contacted, and prices of a source you removed are replaced as soon as one of the chosen ones answers.

Energy-Charts itself takes the Swiss prices from SMARD, so both deliver the same values. SMARD helps when the interface of Energy-Charts is down; ENTSO-E is the independent source. The attribute `price_source` shows where today's prices are from.

For ENTSO-E you need a token of your own:

1. Create a free account on the platform and request access to its web API as described there. Once you have it, generate the token in your account settings.
2. Choose ENTSO-E as one of the price sources and enter the token as **ENTSO-E token**. A token that the platform refuses is rejected right there.

Prices that ENTSO-E publishes by the hour are spread over the four quarter-hours, so the curve keeps its resolution. The token is stored in your Home Assistant, sent to ENTSO-E only and left out of the diagnostics download. If it is refused later on, a notice appears under **Settings → Repairs**.

## Example: using `sensor.solar_reference_price_feedin_price_<id>` in a cost calculation

Replace `<id>` with the suffix of your own entity (see above).

```yaml
template:
  - sensor:
      - name: "Feed-in revenue rate"
        unit_of_measurement: "CHF/h"
        state: >
          {% set feed_in_w = states('sensor.grid_export_power') | float(0) %}
          {% set price = states('sensor.solar_reference_price_feedin_price_<id>') | float(0) %}
          {{ ((max(feed_in_w, 0) / 1000) * price) | round(6) }}
```

## Correcting a past quarter

The SFOE publishes the price of a quarter about two weeks after its end. Until then the feed-in price is that of an earlier quarter, and the energy dashboard has already added up your compensation with it. Two actions put that right (**Developer tools → Actions**):

| Action | What it does |
|---|---|
| `solar_reference_price.correct_quarter` | Works the quarter out again, hour by hour: the energy you fed in times the price published for that quarter. **Without `apply: true` it only shows what would change.** |
| `solar_reference_price.undo_correction` | Gives a corrected quarter back the figures it held before its first correction. |

First look, then write:

```yaml
action: solar_reference_price.correct_quarter
data:
  quarter: Q3 2026 # leave it out for the latest published quarter
  apply: false
```

The answer names the price used, the energy, the compensation before and after, and the difference in CHF. When it looks right, run it again with `apply: true`.

| Field | Meaning |
|---|---|
| `quarter` | The quarter, such as `Q3 2026`. Empty: the latest published one |
| `apply` | Write the correction. Off by default |
| `min_price_rp`, `goo_surcharge_rp` | Only if another minimum price or surcharge applied in that quarter. Empty: the ones that are set |

What to know about it:

- **The energy dashboard has to use the feed-in price sensor of this integration** as the price of the energy returned to the grid (*Use an entity with current price*). That tells the integration which statistics belong to it; no others are touched.
- **It works with what the dashboard counted.** Hours for which no compensation was recorded, for example before the price was set in the dashboard, are not added; `energy_without_compensation_kwh` tells how much energy that is.
- **Only the statistics change**, and with them the energy dashboard. The state of the compensation sensor, a running total since it was last reset, stays as it is.
- **It can be repeated.** Running it twice changes nothing the second time, and it repairs a correction that broke off, for example because of a power cut.
- **On the spot rule** quarters from 2027 on need no correction, every hour has its own price. The quarters until the end of 2026 can still be corrected.
- Only administrators can run the two actions. Make a backup before the first correction, as before any change to your history.

To have it done by itself as soon as a new quarter is published:

```yaml
alias: Correct the feed-in compensation of the past quarter
triggers:
  - trigger: state
    entity_id: sensor.solar_reference_price_diagnostics_quarter_<id>
    not_from: ["unknown", "unavailable"]
    not_to: ["unknown", "unavailable"]
actions:
  - action: solar_reference_price.correct_quarter
    data:
      apply: true
    response_variable: result
  - action: persistent_notification.create
    data:
      title: Feed-in compensation {{ result.quarter }}
      message: "Difference: {{ result.corrections | sum(attribute='difference_chf') | round(2) }} CHF"
```

## Automations

The feed-in price is a plain number, so the automation editor can use it directly. Replace `<id>` with the suffix of your own entity (see [What it provides](https://github.com/prusuino/ha_swiss_solar_reference_price#what-it-provides)).

**Use the power yourself while the feed-in price is negative** (numeric state trigger):

```yaml
trigger:
  - trigger: numeric_state
    entity_id: sensor.solar_reference_price_feedin_price_<id>
    below: 0
```

The price can only be negative on the [spot rule from 2027](https://github.com/prusuino/ha_swiss_solar_reference_price#the-spot-rule-from-2027).

**Tell me when a new quarter is published** (state trigger):

```yaml
trigger:
  - trigger: state
    entity_id: sensor.solar_reference_price_diagnostics_quarter_<id>
    not_from:
      - unavailable
      - unknown
    not_to:
      - unavailable
      - unknown
```

The sensor holds the most recent quarter the published data covers, so its state changes once a quarter.

## Language

Entity names, the device name/manufacturer/model, and the config flow adapt automatically to your Home Assistant language setting — German, English, French, and Italian are supported, with English as the fallback for any other language.

## Installation

### Home Assistant Marketplace (recommended)

1. Open **Settings → Marketplace** (Home Assistant 2026.11 or newer; on older versions open **HACS**), search for **"Swiss Solar Reference Price"** and download it — or use the button, which opens the integration directly in your Marketplace:

   [![Open in Marketplace](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=prusuino&repository=ha_swiss_solar_reference_price&category=integration)

2. Restart Home Assistant.

The integration is listed in the Marketplace default catalog (formerly the HACS default store), so no custom repository is needed.

### Manual

1. Copy the `custom_components/solar_reference_price` folder into your Home Assistant `config/custom_components/` directory.
2. Restart Home Assistant.

## Setup

1. Go to **Settings → Devices & Services → Add Integration**.
2. Search for **"Swiss Solar Reference Price (SFOE)"**.
3. Choose how the feed-in price is worked out (quarterly reference market price, or the [spot rule from 2027](https://github.com/prusuino/ha_swiss_solar_reference_price#the-spot-rule-from-2027)) and enter your **minimum price** and **guarantee-of-origin surcharge** (both in Rp/kWh, 0–50) — defaults are 6 and 2 Rp/kWh, matching common grid-operator practice, but adjust to whatever your own grid operator applies. The three **price sources** and the **ENTSO-E token** only matter on the spot rule (see [Price sources](https://github.com/prusuino/ha_swiss_solar_reference_price#price-sources)).
4. Done — the entities above appear immediately, and the two price parameters can be changed later either via the integration's **Configure** dialog or directly through the `number.solar_reference_price_min_price_<id>` / `number.solar_reference_price_goo_surcharge_<id>` entities (e.g. from a dashboard). Either way the feed-in price is recalculated immediately, without reloading the integration or downloading the CSV again.

## Removal

1. **Settings → Devices & services → Swiss Solar Reference Price (SFOE)**, open the entry's menu (⋮) and choose **Delete**. The entities, their history and the device go with the entry, as do the two price parameters, the choice of price sources and the ENTSO-E token stored in its options.
2. Remove the integration itself in the **Marketplace** (or HACS), then restart Home Assistant. With a manual installation, delete `custom_components/solar_reference_price` instead.

## Troubleshooting

- **All entities are "unavailable".** The SFOE file could not be reached or no longer has the expected format; the entities then show nothing rather than a stale value. On the spot rule the feed-in price does not depend on that file and goes on. After three failed refreshes in a row a notice appears under **Settings → Repairs**, and it disappears with the next successful refresh (see [Notes](https://github.com/prusuino/ha_swiss_solar_reference_price#notes)).
- **The price is still the one of the last quarter.** The SFOE publishes new figures roughly 2 weeks after each quarter ends. `sensor.solar_reference_price_diagnostics_quarter_<id>` shows the most recent quarter the published data covers.
- **The feed-in price is not what my grid operator pays.** Set the minimum price and the guarantee-of-origin surcharge to your operator's figures, in the **Configure** dialog or with the two number entities (see [Setup](https://github.com/prusuino/ha_swiss_solar_reference_price#setup)). On the spot rule small differences to the operator's settlement are possible, and an operator that pays its own feed-in tariff is not covered by it.
- **The feed-in price is negative.** On the spot rule it can be: the sensor then shows the day-ahead spot price of the present quarter of an hour plus your surcharge (see [The spot rule from 2027](https://github.com/prusuino/ha_swiss_solar_reference_price#the-spot-rule-from-2027)).
- **The minimum price changes nothing on the spot rule.** The minimum remuneration is settled per quarter and is not in the value; the attribute `premium_chf_kwh` shows what it added in the latest published quarter.
- **`raw_tomorrow` is empty.** Tomorrow's prices appear between about 11:30 and 13:00; until then there is nothing to show.
- **The feed-in price has no value on the spot rule.** The day-ahead prices could not be read and the ones already known have run out. The attribute `prices_until` tells how far the published prices reach. This happens only while none of your [price sources](https://github.com/prusuino/ha_swiss_solar_reference_price#price-sources) can be read.
- **The host and path sensors are missing.** A new installation starts with these two diagnostic sensors disabled; enable them on the device page under **Settings → Devices & services**.
- **My entity ids look different from the ones here.** Installs set up with version 1.2.0 or earlier keep the ids they already have (see [What it provides](https://github.com/prusuino/ha_swiss_solar_reference_price#what-it-provides)).
- **Something else.** Attach the entry's **Download diagnostics** file to an [issue](https://github.com/prusuino/ha_swiss_solar_reference_price/issues).

## Quality scale

The integration declares **Platinum** on the [Home Assistant integration quality scale](https://developers.home-assistant.io/docs/core/integration-quality-scale/). Bronze: a config flow with tests, unique ids for every entity, brand images, installation and removal instructions, no duplicate entries, runtime data on the config entry. Silver on top of it: the entities go unavailable and say so in the log while the SFOE file cannot be read, the entry unloads cleanly, parallel updates are declared, and a test suite covers more than 95 % of the code on every push (the test workflow fails below that). Gold on top of that: one service device for the entry, a diagnostics download, repair notices, entity names, icons and error messages from the translation files in German, English, French and Italian, the two constant diagnostic sensors disabled by default, and documentation of the data updates, use cases, examples, known limitations and troubleshooting. Platinum on top of that: no Python dependencies and Home Assistant's own web session for every request, and the whole code is typed and checked by mypy in strict mode on every push. The tier is self-assessed, as it is for every custom integration; the per-rule status is in `custom_components/solar_reference_price/quality_scale.yaml`.

## Notes

- **Repairs.** When the SFOE data file could not be downloaded or read for three refreshes in a row, a notice appears under **Settings → Repairs**; it disappears on its own with the next successful refresh.
- Only one instance of this integration can be configured (there is only one Swiss reference market price).
- If the SFOE data source is unreachable or the CSV format changes, `sensor.solar_reference_price_<id>`, `sensor.solar_reference_price_feedin_price_<id>` and the diagnostic sensors become `unavailable` rather than reporting a stale or incorrect value. On the spot rule the feed-in price keeps following the spot prices, `raw_today` and `raw_tomorrow` included; only `reference_price_chf_kwh`, `premium_quarter` and `premium_chf_kwh` wait for the file (they keep the last figures read, and are empty after a restart).
- This integration is unofficial and not affiliated with the SFOE. It only reads their published Open Data.
- **Download diagnostics** (entry menu under **Settings → Devices & services**) gives the entry's configuration, what the integration last fetched and the current state of its entities, with coordinates, credentials and the entry's title and unique id redacted. Entity ids and names stay readable and can contain a place or stop name, so look through the file before attaching it to a public issue.

## Disclaimer

This integration is provided **as-is, without any warranty**. Prices are computed from third-party published data and may be inaccurate, delayed, or unavailable. Do not rely on it as your sole source for financial or contractual decisions. The author(s) accept **no responsibility or liability** for any damage, financial loss, incorrect readings, or other issues arising from using this integration, whether it stops working, behaves unexpectedly, or never worked correctly for your setup in the first place.

## License

Copyright (C) 2026 prusuino

Source code: GNU General Public License v3.0 (GPL-3.0) — see [LICENSE](https://github.com/prusuino/ha_swiss_solar_reference_price/blob/main/LICENSE). You may use, change and share it; if you pass it on, changed or built into something else, that has to be under the same licence and with its source code. It comes without any warranty.

## Related integrations

More Home Assistant integrations from the same author:

- [Swiss Waters](https://github.com/prusuino/ha_swiss_waters) — live water temperature, water level, discharge and flood danger levels of Swiss rivers and lakes
- [Swiss Charging Stations](https://github.com/prusuino/ha_swiss_charging_stations) — real-time availability and prices of public EV charging stations in Switzerland
- [Austrian Charging Stations](https://github.com/prusuino/ha_austrian_charging_stations) — real-time availability of public EV charging stations in Austria
- [Swiss Transport](https://github.com/prusuino/ha_swiss_transport) — live public-transport departure boards and saved connections
- [Swiss Parking](https://github.com/prusuino/ha_swiss_parking) — live free parking spaces in Swiss cities
- [Swiss Electricity Price](https://github.com/prusuino/ha_swiss_electricity_price) — electricity tariffs of any Swiss grid operator (ElCom)
- [Swiss Earthquakes](https://github.com/prusuino/ha_swiss_earthquakes) — recent Swiss earthquakes on the built-in map
- [Swiss Public Alerts](https://github.com/prusuino/ha_swiss_public_alerts) — official Swiss public alerts (Alertswiss) with home-location matching
- [Swiss Avalanche Bulletin](https://github.com/prusuino/ha_swiss_avalanche_bulletin) — the official SLF avalanche bulletin for your location
- [Innoxel Master 3](https://github.com/prusuino/ha_innoxel_master3) — local control of the Innoxel Master 3 home-automation system
- [Swiss Hail Protection](https://github.com/prusuino/ha_swiss_hail_protection) — Swiss hail warnings for your blinds: the official VKF hail-protection signal or the MeteoSwiss hail radar around your location
- [Swiss Lottery](https://github.com/prusuino/ha_swiss_lottery) — the latest Swiss Lotto, EuroMillions and EuroDreams draws from Swisslos, your tickets checked against every draw, with a dashboard card
- [Swiss Meteo](https://github.com/prusuino/ha_swiss_meteo) — MeteoSwiss open data: local forecast, live station values, official warnings, pollen, station history and dashboard cards
- [Swiss Solar Forecast](https://github.com/prusuino/ha_swiss_solar_forecast) — PV production forecast from the MeteoSwiss local forecast and the Sonnendach solar cadastre
- [Marstek Venus Surplus Control](https://github.com/prusuino/ha_venus_surplus_control) — runs a Marstek Venus battery from PV surplus, also next to an inverter battery
- [Swiss Shared Mobility](https://github.com/prusuino/ha_swiss_shared_mobility) — shared bikes, e-scooters and cars available near you in Switzerland
- [RD30 Digital Interface](https://github.com/prusuino/ha_rd30) — 30 contact inputs of an AK MODUL-BUS RD30 over a serial device server
- [Swiss Webcams](https://github.com/prusuino/ha_swiss_webcams) — the weather cameras of MeteoSwiss and any webcam of your own, with a card for panoramas

## Support

If this integration is useful to you, you can support its development:

<a href="https://www.buymeacoffee.com/prusuino"><img src="https://cdn.buymeacoffee.com/buttons/v2/default-yellow.png" alt="Buy Me A Coffee" height="41"></a>
