# Security Policy

## Supported Versions

Only the latest release is supported. Please update to the latest version before reporting an issue.

## Reporting a Vulnerability

This integration only performs HTTPS GETs of public data, without an account unless you add one: the CSV at `www.bfe-ogd.ch` (SFOE Open Government Data) and, only when the spot rule is chosen, the day-ahead prices at `api.energy-charts.info` (Fraunhofer ISE) and the exchange-rate feed at `www.snb.ch` (Swiss National Bank), and, where chosen as a price source (by default as the second one), the day-ahead prices at `www.smard.de` (Bundesnetzagentur). The only credential it can hold is the optional ENTSO-E token: it is stored in the options of the config entry, sent only to `web-api.tp.entsoe.eu` (as a parameter of the HTTPS request, as that interface requires), masked in the dialogs, redacted in the diagnostics download and never written to the log by this integration. It handles no personal data, sends nothing besides those requests (the market area and two dates, plus the token to ENTSO-E) to any endpoint, and has no write access to any external system. If you still believe you have found a security issue (e.g. in how data is parsed or how entities are exposed), please report it privately via [GitHub Security Advisories](../../security/advisories/new) rather than opening a public issue.

For anything that is not security-sensitive (bugs, feature requests), please use the regular [Issues](../../issues) tab instead.
