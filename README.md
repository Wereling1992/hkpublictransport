<img src="custom_components/hkpublictransport/brand/icon@2x.png" width="128" alt="HK Public Transport icon">

# HK Public Transport

Home Assistant custom integration that provides real-time Hong Kong bus ETA sensors.

**Domain:** `hkpublictransport`
**Current version:** 0.2.9
**Minimum Home Assistant version:** 2024.1.0

## Features

- Real-time bus ETA (minutes until next arrival)
- Config Flow (UI setup, no YAML required)
- **Add by Bus Route** → choose direction/service → choose stop
- **Add by Bus Stop** → search a stop → pick a route serving it
- Per-entry polling interval (30–300 seconds) via Options Flow
- Sensors grouped into one device per route
- Shared caching across multiple monitored stops
- Graceful degradation (`ok` / `no_service` / `cached` / `api_error` / `api_timeout`)
- Stop and destination names are displayed in Title Case, and each stop
  suggestion is a single line ending with its stop ID, e.g.
  `[KMB] Pui Shing Road, Nan Fung Plaza - Bus Route: 96, 97, 293S (43C8…)`
- Every pick list ends with a `← Back` choice that returns to the previous step
- English-first (Traditional Chinese translation can be added later)

### Supported operators

| Operator | Status |
|----------|--------|
| **KMB** | Fully working |
| **LWB** | Fully working (served by the KMB API) |
| **Citybus (CTB)** | Fully working |
| **NLB** | Fully working |

> LWB note: the official KMB API (`data.etabus.gov.hk`) serves KMB and LWB routes together
> and always reports the company as `KMB`, so there is no way to tell a LWB route apart
> from a KMB route. LWB routes are therefore shown under the `KMB` operator label, and
> they are monitored exactly the same way.

> Citybus note: the official API has no full stop list and no "routes at stop" endpoint, so
> keyword search mainly covers KMB/LWB and NLB. For Citybus, enter the 6-digit stop ID and
> then the route number. Adding by route works for all three operators.

> KMB stop data note: the full KMB stop list is a ~1 MB download that the upstream firewall
> sometimes blocks. A 16-character KMB stop ID is therefore looked up directly, and missing
> stop names are fetched one stop at a time, so the setup wizard keeps working (showing stop
> IDs instead of names in the worst case) instead of stalling.

## Installation via HACS (recommended)

1. Open **HACS → Integrations**
2. Click the three dots (⋮) in the top right → **Custom repositories**
3. Add repository URL:
   ```
   https://github.com/Wereling1992/hkpublictransport
   ```
   Category: **Integration**
4. Click **Add**
5. Search for **HK Public Transport** and install it
6. Restart Home Assistant
7. Go to **Settings → Devices & Services → Add Integration** → search **HK Public Transport**

## Manual Installation

1. Download / clone this repository
2. Copy the folder `custom_components/hkpublictransport` into your Home Assistant `config/custom_components/` directory
3. Restart Home Assistant
4. Add the integration via the UI

## Usage

### Add by Bus Route

1. Add Integration → **HK Public Transport**
2. Choose **Add by Bus Route**
3. Enter a route number (e.g. `72X`, `1A`, `A41`, `962X`, `969`)
4. Select the correct direction / service type
5. Select the bus stop you want to monitor

### Add by Bus Stop

1. Add Integration → **HK Public Transport**
2. Choose **Add by Bus Stop**
3. Enter an English stop name keyword (e.g. `Tsuen Wan`) or a stop ID
4. Pick the stop from the matching list (labels are prefixed with the operator and, for KMB/LWB and NLB, list the routes serving that stop)
5. For KMB/LWB and NLB, pick the route and direction serving that stop
6. For Citybus, type the route number that serves the stop

> Stops that share the same English name (e.g. the boarding and the alighting point of
> Mui Wo Ferry Pier) are labelled with a `boarding point` / `alighting point` marker so
> they can be told apart.

> The Add by Bus Stop picker also lists the routes serving each candidate stop (e.g.
> `[KMB] Pui Shing Road, Nan Fung Plaza - Bus Route: 96, 97, 293S (43C8B0C86DE8805D)`),
> which makes same-name stops easy to tell apart. Citybus is not supported there: pick the
> stop first, then enter the Citybus route number.

> When a route number runs more than one service variant (for example KMB `98D`, which has
> service types 1-4), the route picker shows the origin and the `type` number so the options
> can be told apart, and the entity name carries the same `type` suffix. Stop pole numbers
> (e.g. `TK250`) are not part of the official data, so stops that only differ by pole keep
> the same name.

The sensor state shows **minutes until the next bus**.
Attributes include next/second/third arrival times, destination, status, etc.

## Options

Each monitored stop has its own settings page:

**Settings → Devices & Services → HK Public Transport → Configure → Polling interval (seconds)**

Allowed range is 30–300 seconds (default 50). Changing it reloads the entry so the new
interval applies immediately.

## Devices

Sensors are grouped by route: all stops you monitor on the same route (same operator and
route number) appear under one device, e.g. **HK Bus CTB 969**. The entity name shows the
stop and destination, e.g. `Central (Causeway Bay)`.

## Example Sensor Attributes

- `route`, `operator`, `direction`, `destination`
- `stop_id`, `stop_name`, `stop_seq`
- `next_arrival`, `second_arrival`, `third_arrival`
- `upcoming_arrivals` (list)
- `status_reason`, `last_updated`, `is_scheduled`, `remark`

## Data Sources

Uses official open data APIs from data.gov.hk / etabus (no API key required):

- KMB / LWB: `https://data.etabus.gov.hk/v1/transport/kmb/...`
- Citybus: `https://rt.data.gov.hk/v2/transport/citybus/...`
- NLB: `https://rt.data.gov.hk/v2/transport/nlb/...`

## Development

```bash
python3 -m venv .venv
.venv/bin/pip install -e ".[test]"
.venv/bin/pytest -q
.venv/bin/ruff check .
```

CI runs the test suite on Python 3.13 and 3.14, plus the Home Assistant
`hassfest` validation and the HACS action.

## Development Status

- [x] KMB / LWB live ETA
- [x] Citybus provider (single-route lookup, ETA, stop names)
- [x] NLB provider (routes, stops, ETA, +08:00 parsing)
- [x] Config Flow (Add by Route and Add by Bus Stop)
- [x] Options Flow (30–300 s polling interval)
- [x] Device grouping per route
- [x] pytest suite and GitHub Actions CI
- [ ] Traditional Chinese translations

## License

MIT
