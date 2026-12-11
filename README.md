<img src="custom_components/hkpublictransport/brand/icon@2x.png" width="128" alt="HK Public Transport icon">

# HK Public Transport

Home Assistant custom integration that provides **real-time Hong Kong bus ETA sensors** for KMB / LWB, Citybus and NLB, using their official open data APIs (no API key required).

[![HACS Custom](https://img.shields.io/badge/HACS-Custom-41BDF5.svg)](https://github.com/hacs/integration)
[![GitHub Release](https://img.shields.io/github/v/release/Wereling1992/hkpublictransport)](https://github.com/Wereling1992/hkpublictransport/releases)
[![License](https://img.shields.io/github/license/Wereling1992/hkpublictransport.svg)](LICENSE)

- **Data sources:** official KMB/LWB, Citybus and NLB APIs via data.gov.hk / etabus
- **Minimum Home Assistant version:** 2024.1

Documentation is also available in [繁體中文](README.zh-HK.md).

## Features

- **Real-time ETA**: the sensor state is the minutes until the next bus; attributes carry the next three arrivals and more.
- **Two ways to add**: by bus route number, or by searching a stop by name or stop ID.
- **One device per route**: all stops you monitor on the same route are grouped under a single device (e.g. *HK Bus CTB 969*).
- **Per-stop polling interval**: 30–300 seconds per entry (default 50), changeable in the UI at any time.
- **Stop picker with context**: stop search results show the operator and the routes serving each stop, so same-name stops are easy to tell apart.
- **Handles API hiccups**: if an operator API fails, the sensor keeps showing the last good data for a few minutes before going unavailable.

## Supported Operators

| Operator | API |
|---|---|
| **KMB / LWB** | data.etabus.gov.hk |
| **Citybus (CTB)** | rt.data.gov.hk |
| **NLB** | rt.data.gov.hk |

Notes:

- **LWB** routes are served by the official KMB API, which always reports the company as `KMB`. LWB routes therefore appear under the `KMB` label, but are monitored exactly the same way.
- **Citybus** has no stop-search or "routes at stop" endpoint. To add a Citybus stop, search its 6-digit stop ID, then enter the route number. Adding by route works for all operators.
- In the worst case (upstream data temporarily blocked), stop names may appear as stop IDs in the pickers; monitoring keeps working.

## Installation

### HACS (Recommended)

1. Open **HACS** → **Integrations**
2. Click the three dots (⋮) → **Custom repositories**
3. Add the following repository and select category **Integration**:
   ```
   https://github.com/Wereling1992/hkpublictransport
   ```
4. Search for **HK Public Transport** and download it
5. Restart Home Assistant
6. Go to **Settings → Devices & Services → Add Integration** and search for **HK Public Transport**

### Manual Installation

1. Download the latest [Release](https://github.com/Wereling1992/hkpublictransport/releases)
2. Copy the `custom_components/hkpublictransport` folder into your Home Assistant `config/custom_components/` directory
3. Restart Home Assistant
4. Add the integration via the UI

## Configuration

### Add by Bus Route

1. Add Integration → **HK Public Transport**
2. Choose **Add by Bus Route**
3. Enter a route number (e.g. `72X`, `1A`, `A41`, `962X`, `969`)
4. Select the correct direction / service type
5. Select the stop you want to monitor

### Add by Bus Stop

1. Add Integration → **HK Public Transport**
2. Choose **Add by Bus Stop**
3. Enter an English stop name keyword (e.g. `Tsuen Wan`) or a stop ID
4. Pick the stop from the matching list (labels show the operator and, for KMB/LWB and NLB, the routes serving that stop)
5. For KMB/LWB and NLB, pick the route and direction serving that stop
6. For Citybus, type the route number that serves the stop

Stops that share the same English name (e.g. the boarding and alighting points of a ferry pier) are marked as `boarding point` / `alighting point`. When a route runs more than one service variant (e.g. KMB `98D`), the picker shows the origin and type number so the options can be told apart, and the entity name gets a `· type N` suffix.

Every picker has a `← Back` choice that returns to the previous step.

## Options

Each monitored stop has its own settings page:

**Settings → Devices & Services → HK Public Transport → Configure → Polling interval (seconds)**

Allowed range is 30–300 seconds (default 50). Changing it reloads the entry so the new interval applies immediately.

## Sensor

- **State**: minutes until the next bus
- **Entity name**: stop and destination, e.g. `Central (Causeway Bay)`
- **Device**: one per operator + route, e.g. *HK Bus CTB 969*

## Attributes

| Attribute | Meaning |
|---|---|
| `route` | Route number |
| `operator` | Operator code: `KMB`, `CTB`, or `NLB` |
| `direction` | Route direction (`O` outbound / `I` inbound for KMB/LWB and Citybus; NLB uses its internal route ID) |
| `service_type` | KMB service variant number |
| `destination` | Destination of the selected direction |
| `stop_id` | Operator stop ID |
| `stop_name` | Stop name as published by the operator |
| `stop_seq` | Position of the stop along the route (1-based) |
| `next_arrival` / `second_arrival` / `third_arrival` | ISO 8601 times of the next three arrivals |
| `upcoming_arrivals` | List of up to five upcoming arrivals (`eta`, `minutes_away`, `destination`, `is_scheduled`, `remark`) |
| `status_reason` | `ok`, `no_service`, `cached`, `api_error`, or `api_timeout` |
| `data_source` | `live` or `cache` |
| `is_scheduled` | `true` when the next arrival is marked as scheduled (timetable) rather than real-time |
| `remark` | Operator remark for the next arrival (e.g. `Scheduled bus`) |
| `last_updated` | Time of the last successful update (ISO 8601) |

## Automation Example

Notify when the next bus is 5 minutes away or less (replace the entity ID with your sensor):

```yaml
automation:
  - alias: "Bus arriving soon"
    trigger:
      - platform: numeric_state
        entity_id: sensor.hk_bus_ctb_969_central_causeway_bay  # your ETA sensor
        below: 6  # state is minutes; fires at 5 or less
    action:
      - service: notify.notify
        data:
          message: "Your bus is 5 minutes away or less"
```

## Troubleshooting

Check the `status_reason` attribute:

| `status_reason` | Meaning |
|---|---|
| `ok` | Live data |
| `no_service` | No upcoming departures (e.g. outside service hours) |
| `cached` | The operator API failed; showing the last good data for a few minutes |
| `api_error` / `api_timeout` | The operator API could not be reached |

- **Sensor is `unknown`**: no upcoming arrivals right now (`no_service` is normal late at night).
- **Sensor is `unavailable`**: the API failed and there is no recent data to fall back on. It recovers automatically on the next successful update.
- **Wrong stop or route picked**: remove the entry and add it again, using the stop ID if the name is ambiguous.

Enable debug logging for the integration:

```yaml
logger:
  default: info
  logs:
    custom_components.hkpublictransport: debug
```

## Data Sources

Official open data APIs via data.gov.hk / etabus, no API key required:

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

CI runs pytest on Python 3.13 and 3.14, on Python 3.12 against Home Assistant 2024.1, plus Home Assistant `hassfest` validation and the HACS action.

## License

MIT. See [LICENSE](LICENSE).

> This project is not affiliated with KMB, Citybus or NLB. Data is provided by the operators through data.gov.hk.
