# Changelog

## 1.12.1 — 2027-01-01

- Fixed: when every source answered but none had a price for today, nothing was noted and the repair notice for unreachable spot prices was cleared. This now counts as a failed read; prices already held stay.
- **Licence.** The source code is now under the GNU General Public License v3.0 (GPL-3.0). Versions up to and including 1.12.0 stay under the MIT License they were published with.
- README: the spot rule also fits the dynamic feed-in tariff of BKW.

## 1.12.0 — 2026-12-30

- **New: correct the past quarter in the energy dashboard.** The SFOE publishes the price of a quarter about two weeks after its end; until then the dashboard adds up the compensation at the price of an earlier quarter. The new action *Correct the compensation of a quarter* (`solar_reference_price.correct_quarter`) works the quarter out again, hour by hour, with the published price. Without *Apply* it only shows what would change. *Undo a correction* (`solar_reference_price.undo_correction`) gives the quarter back its first figures. Everything goes through Home Assistant's own statistics functions, the database is not touched by hand. The need was described by @gadget in the Home Assistant forum.

## 1.11.2 — 2026-12-27

- **Fixed: a wrong EUR rate on the spot rule since 1.11.1** ([#3](https://github.com/prusuino/ha_swiss_solar_reference_price/issues/3), reported by @roberto-bonuccelli). The rate of about a week ago was used under the date of the latest one, so the feed-in price was off by the change of the rate since then, about 1 % on 27 December. The Swiss National Bank's feed holds the rates of several days, and the integration took the day of publication for the day of the rate.
- A wrong rate that was stored is replaced at the first start after the update. If the National Bank's feed cannot be read at that moment, it is asked again later.

## 1.11.1 — 2026-12-27

- **Tomorrow's prices appear earlier:** they are looked for from 11:30 instead of 13:00 ([#3](https://github.com/prusuino/ha_swiss_solar_reference_price/issues/3), suggested by @roberto-bonuccelli). The Swiss auction closes at 11:00, and SMARD adds the prices at about 11:50. The hourly check then finds them by about 13:00 at the latest, on a normal day.
- **Fixed: `raw_tomorrow` could stay empty although another source had the prices.** The next source was only asked while today's prices were missing. Now it is also asked when a source answers without tomorrow's.
- **Fixed: a day that a source delivered with gaps was never completed.** It is now read again until it is whole. Of today an incomplete curve is shown until then, of tomorrow only a complete one.
- **Fixed: a source you just chose was only used from the next day on.** Prices of a source that is no longer chosen are now replaced at once, as soon as one of the chosen sources answers.
- **Fixed: after Home Assistant had been off for some days, an old EUR rate could apply until the next working day.** The rates of the last days are now read together, also at the weekend.
- The rate of the day is asked for every hour in the afternoon instead of every three hours, so it applies sooner after its publication, and seldom on public holidays, when there is none.
- Prices by the hour from Energy-Charts are spread over the quarter-hours, as those from ENTSO-E were already.
- A source that does not answer is given up after 15 seconds instead of 25, so the next one steps in sooner. The diagnostics download names what went wrong at each source.

## 1.11.0 — 2026-12-27

- **New: SMARD as a price source without an account.** On the spot rule the day-ahead prices are read from SMARD, the electricity market platform of Germany's Federal Network Agency, while Energy-Charts cannot be read. It delivers the Swiss prices by the quarter-hour and needs no token.
- **New: choose your price sources and their order.** The setup and **Configure** dialogs have three new fields, *First*, *Second* and *Third price source*, each with Energy-Charts, SMARD, ENTSO-E or *None*. A source you do not choose is never contacted.
- **What changes for an existing installation on the spot rule:** SMARD is added as the second source, so `www.smard.de` is contacted while Energy-Charts cannot be read. If you entered an ENTSO-E token in 1.10.0, ENTSO-E stays in use as the third source. Change either in the **Configure** dialog.
- A day's prices are now always from one source: a day that is known is not changed by a later read.
- The token is only asked for and checked when ENTSO-E is one of the chosen sources.
- Not observed yet: at what time of the day SMARD publishes tomorrow's prices. If it is later than Energy-Charts, `raw_tomorrow` fills later while SMARD stands in.
- Nothing changes on the quarterly rule.

## 1.10.0 — 2026-12-27

- **New: an optional second source for the spot prices** ([#3](https://github.com/prusuino/ha_swiss_solar_reference_price/issues/3), suggested by @roberto-bonuccelli). With your own token, the day-ahead prices come from the ENTSO-E Transparency Platform while Energy-Charts cannot be read. Enter it as *ENTSO-E token* in the setup or **Configure** dialog. Only the days still missing are read from there; currency conversion, negative prices, the quarter-hour curve and all attributes stay as they are.
- The new attribute `price_source` of the feed-in price sensor tells where today's prices are from.
- Not tried with a real token yet: the reading follows the published format, but which resolution ENTSO-E has for Switzerland is still to be confirmed. Reports are welcome in [#3](https://github.com/prusuino/ha_swiss_solar_reference_price/issues/3).
- **Nothing changes without a token**, and nothing on the quarterly rule.

## 1.9.4 — 2026-12-24

- **The spot prices survive a restart** ([#3](https://github.com/prusuino/ha_swiss_solar_reference_price/issues/3), reported by @jjhomesun). The prices and EUR rates already read are now stored. If Energy-Charts is down when Home Assistant starts, the feed-in price and its curve go on with them, at the latest until the end of the last day they cover. A restart also no longer asks for prices that are already known.
- The EUR rate is read even while the prices cannot be.
- If Energy-Charts refuses the request with today's and tomorrow's date, it is asked once more without dates.
- Only installations on the spot rule are affected. While the source stays down for longer than the stored prices reach, the feed-in price still has no value.

## 1.9.3 — 2026-12-24

- **Quality scale: Platinum.** The whole code is typed and checked by mypy in strict mode on every push (the last open rule, `strict-typing`). Nothing changes in what the integration does: entities, ids, attributes and settings are as before.

## 1.9.2 — 2026-12-22

- **Fixed: on the spot rule the feed-in price became unavailable, with today's and tomorrow's curve, when the SFOE file could not be read.** The spot price does not depend on that file. The integration also starts without it now; only the reference price and the premium wait for it.
- After a failed read the SFOE file is asked for again after one hour instead of six. A lasting outage is therefore reported under Repairs earlier.

## 1.9.1 — 2026-12-15

- **README rewritten.** Short highlights at the top, the features as chapters of their own before the installation, then automations and troubleshooting. All links are full links, so they also work where the README is shown outside GitHub.
- Nothing changes in how the integration works.

## 1.9.0 — 2026-12-14

- **New: the spot rule that applies from 2027.** From 1 January 2027 the Energy Ordinance (Art. 12) prices fed-in electricity at the day-ahead spot price of the Swiss market area at the time of the feed-in, converted at the Swiss National Bank's daily EUR rate, where nothing else is agreed with the grid operator. The setup and **Configure** dialogs now ask how the feed-in price is worked out. With *Day-ahead spot price of the quarter-hour* the feed-in price sensor follows the spot price every 15 minutes, plus your guarantee-of-origin surcharge, and carries the curve for today and tomorrow (`raw_today`, `raw_tomorrow`), the rate used and what the minimum remuneration added in the latest published quarter. The prices come from Energy-Charts (Fraunhofer ISE, CC BY 4.0), the rate from the Swiss National Bank.
- **Nothing changes unless you choose it.** An existing installation stays on the quarterly calculation, which also remains the rule for plants without a smart meter until the end of 2027, and contacts no new source. The minimum remuneration of a running quarter is not part of the spot value, because it is only known once the quarter's reference market price is published; the README explains the details.

## 1.8.0 — 2026-12-01

- **Quality scale: Gold.** The entity names now come from Home Assistant's translation files (translation keys) instead of the integration's own lookup, the entity icons moved to `icons.json`, and the two messages for a failed refresh (SFOE source unreachable, CSV unreadable) are translated into German, English, French and Italian. The manifest declares the **gold** tier.
- **What you notice:** next to nothing. Friendly names still start with the device name and keep their wording in all four languages (*Swiss Solar Reference Price (SFOE) Feed-in Price*); entity ids, unique ids, values, units, attributes and history are unchanged, and a name you set yourself is kept. On a **new** installation the two diagnostic sensors with constant values, `sensor.solar_reference_price_diagnostics_host_<id>` and `sensor.solar_reference_price_diagnostics_path_<id>`, start disabled; existing installations keep them enabled.

## 1.7.0 — 2026-11-29

- **Quality scale Silver.** The test suite now covers the whole integration (a complete entry from setup to unload, both price sensors, the diagnostic sensors, the two number entities, the behavior while the SFOE file cannot be read, and the diagnostics download): 99 % of statements and branches, and the test workflow fails below 95 %. The entities declare `has_entity_name` and `PARALLEL_UPDATES`; the manifest declares the **silver** tier. Entity ids stay as they are. Entity names stay as they are on Home Assistant 2026.10 and newer; on an older version the device name is now put in front of the entity name.

## 1.6.2 — 2026-11-19

- The Home Assistant Marketplace lists the integration under *Energy → Energy prices* and *Energy → Solar & batteries*. The repository is marked as made for Switzerland. Nothing changes in how the integration works.

## 1.6.1 — 2026-11-10

- **New icon and logo.** The integration has a new icon and a new logo, now with a variant for the dark theme. They appear under Settings → Devices & services and in the Marketplace. The README gained a header image.

## 1.6.0 — 2026-11-09

- **Version on the service card.** The integration's version now appears on its service card under Settings → Devices & services, where the entities are listed.
- **Repair notices.** An unreachable or unreadable SFOE data file raises a notice under Settings → Repairs after three failed refreshes; it withdraws itself. No change to entities or configuration.

## 1.5.0 — 2026-11-09

- **Quality scale Bronze.** The integration keeps its coordinator in the config entry's runtime data, the README gained removal instructions and a quality-scale section, and the manifest declares the **bronze** tier. A test suite (CSV reader with quarter ordering and error cases, config flow with range check, single instance and options) runs on every push. No change to entities or configuration.

## 1.4.1 — 2026-11-06

- **Fixed: the diagnostics download could contain private values.** The entry's unique id went out unredacted: depending on the integration it holds the coordinates of the entry or, for a VKF entry of Swiss Hail Protection, the device serial. The text of the last error could also repeat a request URL. The unique id, the entry title and the entry's name and location fields are now redacted, and only the type of the last error is reported. If you have shared a diagnostics file from the previous version, consider it exposed.

## 1.4.0 — 2026-11-06

- **New: diagnostics download.** The entry menu under **Settings → Devices & services** offers *Download diagnostics*: the entry's configuration, what was last fetched and the current state of its entities, with coordinates, credentials and other personal values redacted and long lists cut. Attach it to an issue report.

## 1.3.0 — 2026-08-29

- Changing the minimum price or the guarantee-of-origin surcharge — through the two number entities or the integration's **Configure** dialog — now takes effect immediately: the feed-in price is recalculated on the spot, without reloading the integration and without downloading the SFOE CSV again. Previously every change reloaded all entities (briefly `unavailable`) and re-fetched the CSV.
- The setup and **Configure** dialogs now enforce the same 0–50 Rp/kWh range as the two number entities; an out-of-range value is rejected instead of being stored.
- The data update is now bound explicitly to the config entry, which avoids a deprecation warning newer Home Assistant versions log at startup.
- README: the entity table now lists the four diagnostic sensors with their entity ids and attributes. SECURITY.md names the exact endpoint the integration talks to.
- The entity ids suggested for newly created entities now end in a per-entry discriminator — the last four characters of the config entry id, in lower case: `sensor.solar_reference_price_<id>`, `sensor.solar_reference_price_feedin_price_<id>`, `number.solar_reference_price_min_price_<id>`, `number.solar_reference_price_goo_surcharge_<id>` and `sensor.solar_reference_price_diagnostics_{host,path,quarter,last_checked}_<id>` (for example `sensor.solar_reference_price_feedin_price_7f3a`). **Existing installs keep their current ids**: Home Assistant applies a suggested id only when an entity is first created, so entities that already exist are not renamed and no automation, template or dashboard needs to change. The new form applies to fresh setups (or when an entity is removed from the entity registry and recreated).
- Existing entity ids and unique ids are unchanged; there is nothing to do after updating.

## 1.2.0 — 2026-08-29

- The feed-in price sensor and the two adjustable price parameters now carry the integration prefix in their entity ids: `sensor.solar_reference_price_feedin_price`, `number.solar_reference_price_min_price` and `number.solar_reference_price_goo_surcharge` (previously `sensor.feedin_price`, `number.min_price` and `number.goo_surcharge`). The old ids were generic enough to collide with entities of other integrations. **Existing installs keep their current ids**: Home Assistant applies the id suggested by an integration only when an entity is first created, so entities that already exist are not renamed and no automation, template or dashboard needs to change. The new ids apply to fresh setups (or when an entity is removed from the entity registry and recreated).

## 1.1.1 — 2026-08-29

- Added an English translation file. Without it, English — the default language — fell back to raw translation keys in the setup and options dialogs.
- The minimum supported Home Assistant version is now declared correctly as 2024.12.0. The options dialog has always required it, but hacs.json still claimed 2024.1.0.
- The CHF/kWh conversion of the latest quarter now runs inside the same guard as the rest of the CSV parsing, so any future change to the SFOE file is reported as a data problem instead of an unhandled error.
- Device info now uses the current `DeviceInfo`/`DeviceEntryType` location from `homeassistant.helpers.device_registry`.

## 1.1.0 — 2026-07-19

- New diagnostic sensors (shown under the device's Diagnostics section), localized in all four languages:
  - Source (Host) — host the quarterly price CSV is fetched from, full URL as attribute
  - Path — path of the CSV file on the source host
  - Quarter/Year — the most recent quarter the published data covers, so a stale source becomes visible
  - Last Checked — timestamp of the last successful fetch and parse

## 1.0.0 — 2026-07-16

Initial public release.

- `sensor.solar_reference_price` — current quarterly PV reference market price (Rp/kWh), with `quarter`, `chf_kwh`, and `history` (last 8 quarters) attributes
- `sensor.feedin_price` — computed feed-in price: `max(reference market price, minimum price) + guarantee-of-origin surcharge`
- `number.min_price` / `number.goo_surcharge` — minimum price and guarantee-of-origin surcharge, directly adjustable (persisted as config entry options)
- Config flow with single-instance guard; options flow for changing the two price parameters later
- Multi-language support (German, English, French, Italian) for entity names, device info, and the config flow, based on the Home Assistant language setting
- Data fetched every 6 hours from the official SFOE Open Data CSV
