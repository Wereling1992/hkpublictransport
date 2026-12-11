"""Tests for the config flow and options flow."""

from __future__ import annotations

import asyncio
import time
from typing import Any

import pytest

try:  # Home Assistant ships its own voluptuous shim.
    from voluptuous import Invalid
except ImportError:  # pragma: no cover - fallback for plain voluptuous
    from voluptuous.error import Invalid  # type: ignore[no-redef]

from custom_components.hkpublictransport.config_flow import (
    HkBusEtaConfigFlow,
    HkBusEtaOptionsFlow,
)
from custom_components.hkpublictransport.models import StopInfo
from custom_components.hkpublictransport.utils import title_case


class FakeHub:
    def __init__(self, **responses: Any) -> None:
        self.responses = responses
        self.calls: list[tuple[str, Any]] = []
        self.provider = _FakeProvider()

    async def search_routes(self, route: str) -> list[dict[str, Any]]:
        self.calls.append(("search_routes", route))
        return self.responses.get("search_routes", [])

    async def search_stops(self, keyword: str) -> list[dict[str, Any]]:
        self.calls.append(("search_stops", keyword))
        return self.responses.get("search_stops", [])

    async def get_routes_for_stop(
        self, operator: str, stop_id: str, *, fast: bool = False
    ) -> list[dict[str, Any]]:
        self.calls.append(("get_routes_for_stop", (operator, stop_id, fast)))
        by_stop = self.responses.get("routes_by_stop")
        if by_stop is not None:
            value = by_stop.get(stop_id, [])
            if isinstance(value, Exception):
                raise value
            return value
        return self.responses.get("get_routes_for_stop", [])

    async def get_stops_for_route(
        self,
        operator: str,
        route: str,
        direction: str | None,
        service_type: str | None,
        route_id: str | None = None,
    ) -> list[StopInfo]:
        self.calls.append(("get_stops_for_route", (operator, route)))
        return self.responses.get("get_stops_for_route", [])

    def get_provider(self, operator: str) -> Any:
        return self.provider


class _FakeProvider:
    """Minimal provider stand-in exposing batched stop-name lookups."""

    name = "Fake"

    def __init__(self) -> None:
        self.name_calls: list[list[str]] = []

    async def get_stop_names(self, stop_ids: Any) -> dict[str, str]:
        self.name_calls.append(list(stop_ids))
        return {}

    async def get_stop_name(self, stop_id: str) -> str | None:
        return None


def _kmb_route() -> dict[str, Any]:
    return {
        "operator": "kmb",
        "route": "1",
        "direction": "O",
        "service_type": "1",
        "origin": "A",
        "destination": "B",
        "route_id": None,
        "label": "KMB 1 → B (O)",
    }


def _ctb_route() -> dict[str, Any]:
    return {
        "operator": "ctb",
        "route": "969",
        "direction": "O",
        "service_type": "1",
        "origin": "A",
        "destination": "B",
        "route_id": "969",
        "label": "CTB 969 → B (O)",
    }


def _make_flow(hub: FakeHub) -> HkBusEtaConfigFlow:
    flow = HkBusEtaConfigFlow()

    async def _get_hub() -> FakeHub:
        return hub

    async def _set_unique_id(unique_id: str | None = None) -> None:
        flow._test_unique_id = unique_id

    flow._get_hub = _get_hub
    flow.async_set_unique_id = _set_unique_id
    flow._abort_if_unique_id_configured = lambda **kwargs: None
    return flow


@pytest.mark.asyncio
async def test_stop_select_resolves_missing_names_in_one_batch() -> None:
    """A blocked stop list must not cost one lookup per stop."""
    hub = FakeHub(
        search_routes=[_kmb_route()],
        get_stops_for_route=[
            StopInfo(stop_id=f"S{i}", name_en=None, operator="kmb") for i in range(1, 6)
        ],
    )
    flow = _make_flow(hub)

    await flow.async_step_route({"route": "1"})
    form = await flow.async_step_route_select({"selection": "0"})

    assert form["step_id"] == "stop_select"
    assert hub.provider.name_calls == [["S1", "S2", "S3", "S4", "S5"]]
    # Without names the stop ID is shown, which is far better than a stalled flow.
    assert list(form["data_schema"].schema["stop"].container.values())[0] == "1. S1"


@pytest.mark.asyncio
async def test_stop_select_labels_use_title_case() -> None:
    """Add by Route shows the same title-case stop names as Add by Stop."""
    hub = FakeHub(
        search_routes=[_kmb_route()],
        get_stops_for_route=[
            StopInfo(
                stop_id="S1",
                name_en="PUI SHING ROAD, NAN FUNG PLAZA",
                operator="kmb",
            )
        ],
    )
    flow = _make_flow(hub)

    await flow.async_step_route({"route": "1"})
    form = await flow.async_step_route_select({"selection": "0"})

    labels = list(form["data_schema"].schema["stop"].container.values())
    assert labels == ["1. Pui Shing Road, Nan Fung Plaza", "← Back"]
    assert "PUI SHING ROAD" not in labels[0]


@pytest.mark.asyncio
async def test_add_by_route_creates_entry() -> None:
    hub = FakeHub(
        search_routes=[_kmb_route()],
        get_stops_for_route=[
            StopInfo(stop_id="S1", name_en="First Stop", operator="kmb"),
            StopInfo(stop_id="S2", name_en="Second Stop", operator="kmb"),
        ],
    )
    flow = _make_flow(hub)

    form = await flow.async_step_route({"route": "1"})
    assert form["step_id"] == "route_select"

    form = await flow.async_step_route_select({"selection": "0"})
    assert form["step_id"] == "stop_select"

    result = await flow.async_step_stop_select({"stop": "1"})
    assert result["type"] == "create_entry"
    assert result["data"]["stop_id"] == "S2"
    assert result["data"]["stop_seq"] == 2
    assert flow._test_unique_id == "hkpublictransport_kmb_1_o_1_s2"


@pytest.mark.asyncio
async def test_entry_keeps_raw_values_and_title_cases_display() -> None:
    """Title case is display only: entry data and unique id stay raw."""
    route = _kmb_route()
    route["destination"] = "TSIM SHA TSUI EAST"
    route["label"] = "KMB 1 → TSIM SHA TSUI EAST (O)"
    hub = FakeHub(
        search_routes=[route],
        get_stops_for_route=[
            StopInfo(stop_id="S1", name_en="PUI SHING ROAD", operator="kmb")
        ],
    )
    flow = _make_flow(hub)

    await flow.async_step_route({"route": "1"})
    await flow.async_step_route_select({"selection": "0"})
    result = await flow.async_step_stop_select({"stop": "0"})

    assert result["type"] == "create_entry"
    assert result["title"] == "KMB 1 - Pui Shing Road (Tsim Sha Tsui East)"
    assert result["data"]["stop_name"] == "PUI SHING ROAD"
    assert result["data"]["destination"] == "TSIM SHA TSUI EAST"
    assert flow._test_unique_id == "hkpublictransport_kmb_1_o_1_s1"


@pytest.mark.asyncio
async def test_add_by_stop_kmb_uses_reverse_route_lookup() -> None:
    hub = FakeHub(
        search_stops=[
            {"operator": "kmb", "stop_id": "S1", "name_en": "First Stop", "label": "[KMB] First Stop (S1)"}
        ],
        get_routes_for_stop=[_kmb_route()],
        get_stops_for_route=[StopInfo(stop_id="S1", name_en="First Stop", operator="kmb")],
    )
    flow = _make_flow(hub)

    form = await flow.async_step_stop({"keyword": "First"})
    assert form["step_id"] == "stop_match"

    form = await flow.async_step_stop_match({"selection": "0"})
    assert form["step_id"] == "stop_route_select"

    result = await flow.async_step_stop_route_select({"selection": "0"})
    assert result["type"] == "create_entry"
    assert result["data"]["operator"] == "kmb"
    assert result["data"]["stop_id"] == "S1"


@pytest.mark.asyncio
async def test_add_by_stop_citybus_requires_route_number() -> None:
    hub = FakeHub(
        search_stops=[
            {
                "operator": "ctb",
                "stop_id": "001122",
                "name_en": "CENTRAL (EXCHANGE SQUARE)",
                "label": "[CTB] Central (Exchange Square) (001122)",
            }
        ],
        search_routes=[_ctb_route()],
        get_stops_for_route=[
            StopInfo(
                stop_id="001122",
                name_en="CENTRAL (EXCHANGE SQUARE)",
                operator="ctb",
            )
        ],
    )
    flow = _make_flow(hub)

    form = await flow.async_step_stop({"keyword": "001122"})
    assert form["step_id"] == "stop_match"

    form = await flow.async_step_stop_match({"selection": "0"})
    assert form["step_id"] == "stop_ctb_route"
    assert form["description_placeholders"] == {
        "stop_id": "001122",
        "stop_name": "Central (Exchange Square)",
    }

    form = await flow.async_step_stop_ctb_route({"route": "969"})
    assert form["step_id"] == "stop_route_select"

    result = await flow.async_step_stop_route_select({"selection": "0"})
    assert result["type"] == "create_entry"
    assert result["data"]["operator"] == "ctb"
    assert result["data"]["route_id"] == "969"


@pytest.mark.asyncio
async def test_add_by_stop_without_routes_shows_error() -> None:
    hub = FakeHub(
        search_stops=[
            {"operator": "nlb", "stop_id": "100", "name_en": "Tai O", "label": "[NLB] Tai O (100)"}
        ],
        get_routes_for_stop=[],
    )
    flow = _make_flow(hub)

    await flow.async_step_stop({"keyword": "Tai O"})
    form = await flow.async_step_stop_match({"selection": "0"})

    assert form["step_id"] == "stop_match"
    assert form["errors"] == {"base": "no_routes_at_stop"}


@pytest.mark.asyncio
async def test_duplicate_entry_aborts() -> None:
    hub = FakeHub(
        search_routes=[_kmb_route()],
        get_stops_for_route=[StopInfo(stop_id="S1", name_en="First Stop", operator="kmb")],
    )
    flow = _make_flow(hub)

    def _abort(**kwargs: Any) -> None:
        raise RuntimeError("already_configured")

    flow._abort_if_unique_id_configured = _abort

    await flow.async_step_route({"route": "1"})
    await flow.async_step_route_select({"selection": "0"})

    with pytest.raises(RuntimeError, match="already_configured"):
        await flow.async_step_stop_select({"stop": "0"})
    assert flow._test_unique_id == "hkpublictransport_kmb_1_o_1_s1"


class _FakeEntries:
    def __init__(self, entry: Any) -> None:
        self.entry = entry

    def async_get_known_entry(self, entry_id: str) -> Any:
        return self.entry


class _FakeHass:
    def __init__(self, entry: Any) -> None:
        self.config_entries = _FakeEntries(entry)


class _FakeEntry:
    entry_id = "entry1"
    domain = "hkpublictransport"
    options: dict[str, Any] = {}


@pytest.mark.asyncio
async def test_options_flow_defaults_and_creates_entry() -> None:
    entry = _FakeEntry()
    flow = HkBusEtaOptionsFlow(entry)

    form = await flow.async_step_init()
    assert form["step_id"] == "init"
    schema = form["data_schema"]
    assert schema({"scan_interval": 50}) == {"scan_interval": 50}
    # Home Assistant ships its own voluptuous shim, so the concrete error
    # class depends on the installed HA version.
    with pytest.raises(Invalid):
        schema({"scan_interval": 20})
    with pytest.raises(Invalid):
        schema({"scan_interval": 301})

    result = await flow.async_step_init({"scan_interval": 120})
    assert result["type"] == "create_entry"
    assert result["data"] == {"scan_interval": 120}


@pytest.mark.asyncio
async def test_entry_title_adds_service_type_suffix() -> None:
    """Two 98D variants at one stop must not create identical entry titles."""
    route = dict(_kmb_route(), route="98D", service_type="2", destination="TSIM SHA TSUI EAST")
    hub = FakeHub(
        search_routes=[route],
        get_stops_for_route=[StopInfo(stop_id="S1", name_en="First Stop", operator="kmb")],
    )
    flow = _make_flow(hub)

    await flow.async_step_route({"route": "98D"})
    await flow.async_step_route_select({"selection": "0"})
    result = await flow.async_step_stop_select({"stop": "0"})

    assert result["type"] == "create_entry"
    assert result["title"] == "KMB 98D - First Stop (Tsim Sha Tsui East) · type 2"
    assert result["data"]["service_type"] == "2"
    assert flow._test_unique_id == "hkpublictransport_kmb_98d_o_2_s1"


@pytest.mark.asyncio
async def test_entry_title_unchanged_for_default_service_type() -> None:
    hub = FakeHub(
        search_routes=[_kmb_route()],
        get_stops_for_route=[StopInfo(stop_id="S1", name_en="First Stop", operator="kmb")],
    )
    flow = _make_flow(hub)

    await flow.async_step_route({"route": "1"})
    await flow.async_step_route_select({"selection": "0"})
    result = await flow.async_step_stop_select({"stop": "0"})

    assert result["title"] == "KMB 1 - First Stop (B)"
    assert "type" not in result["title"]


def _stop_option(stop_id: str, name: str, operator: str = "kmb") -> dict[str, Any]:
    return {
        "operator": operator,
        "stop_id": stop_id,
        "name_en": name,
        "location": None,
        "detail": None,
        # Mirrors ProviderHub.search_stops, which title-cases display text.
        "label": f"[{operator.upper()}] {title_case(name)} ({stop_id})",
    }


def _labels(form: dict[str, Any]) -> list[str]:
    return list(form["data_schema"].schema["selection"].container.values())


@pytest.mark.asyncio
async def test_stop_match_labels_include_serving_routes() -> None:
    """Each KMB candidate shows the routes that serve it."""
    hub = FakeHub(
        search_stops=[
            _stop_option("S1", "PUI SHING ROAD, NAN FUNG PLAZA"),
            _stop_option("S2", "PUI SHING ROAD"),
        ],
        routes_by_stop={
            "S1": [{"route": "98D"}, {"route": "290A"}, {"route": "98P"}],
            "S2": [{"route": "798"}],
        },
    )
    flow = _make_flow(hub)

    form = await flow.async_step_stop({"keyword": "Pui Shing"})

    assert form["step_id"] == "stop_match"
    assert _labels(form) == [
        "[KMB] Pui Shing Road, Nan Fung Plaza - Bus Route: 98D, 98P, 290A (S1)",
        "[KMB] Pui Shing Road - Bus Route: 798 (S2)",
        "← Back",
    ]
    # The stop ID appears once, at the end of the single-line label.
    assert _labels(form)[0].count("(S1)") == 1
    assert _labels(form)[0].endswith("(S1)")
    # Previews must run in fast mode (no retry backoff).
    assert all(call[1][2] is True for call in hub.calls if call[0] == "get_routes_for_stop")


@pytest.mark.asyncio
async def test_stop_preview_keeps_label_when_lookup_fails() -> None:
    """A failing stop keeps its plain label and the flow still shows the form."""
    hub = FakeHub(
        search_stops=[
            _stop_option("S1", "PUI SHING ROAD"),
            _stop_option("S2", "PUI SHING ROAD, NAN FUNG PLAZA"),
        ],
        routes_by_stop={"S1": RuntimeError("boom"), "S2": [{"route": "98D"}]},
    )
    flow = _make_flow(hub)

    form = await flow.async_step_stop({"keyword": "Pui Shing"})

    assert form["step_id"] == "stop_match"
    assert _labels(form) == [
        "[KMB] Pui Shing Road (S1)",
        "[KMB] Pui Shing Road, Nan Fung Plaza - Bus Route: 98D (S2)",
        "← Back",
    ]


@pytest.mark.asyncio
async def test_stop_preview_citybus_shows_hint() -> None:
    """Citybus has no routes-at-stop endpoint, so it shows a fixed hint."""
    hub = FakeHub(
        search_stops=[_stop_option("001122", "Central", operator="ctb")],
    )
    flow = _make_flow(hub)

    form = await flow.async_step_stop({"keyword": "Central"})

    assert _labels(form) == [
        "[CTB] Central - Bus Route: enter route after selecting (001122)",
        "← Back",
    ]
    # No route lookup at all for Citybus.
    assert not [call for call in hub.calls if call[0] == "get_routes_for_stop"]


@pytest.mark.asyncio
async def test_stop_preview_truncates_long_route_lists() -> None:
    """More than 8 routes are summarised with a +N counter."""
    routes = [{"route": str(number)} for number in (1, 2, 3, 5, 6, 9, 11, 12, 14, 15, 16)]
    hub = FakeHub(
        search_stops=[_stop_option("S1", "Many Routes")],
        routes_by_stop={"S1": routes},
    )
    flow = _make_flow(hub)

    form = await flow.async_step_stop({"keyword": "Many"})

    label = _labels(form)[0]
    assert label.endswith(" - Bus Route: 1, 2, 3, 5, 6, 9, 11, 12 +3 (S1)")


@pytest.mark.asyncio
async def test_stop_preview_respects_concurrency_limit() -> None:
    """At most STOP_PREVIEW_CONCURRENCY lookups run at the same time."""
    from custom_components.hkpublictransport import config_flow as cf

    active = 0
    peak = 0

    class SlowHub(FakeHub):
        async def get_routes_for_stop(self, operator, stop_id, *, fast=False):
            nonlocal active, peak
            active += 1
            peak = max(peak, active)
            await asyncio.sleep(0)
            active -= 1
            return [{"route": "1"}]

    hub = SlowHub(
        search_stops=[_stop_option(f"S{i}", f"Stop {i}") for i in range(1, 21)]
    )
    flow = _make_flow(hub)

    await flow.async_step_stop({"keyword": "Stop"})

    assert peak <= cf.STOP_PREVIEW_CONCURRENCY


@pytest.mark.asyncio
async def test_stop_preview_is_time_boxed(monkeypatch) -> None:
    """A hanging lookup cannot hold the flow past the preview budget."""
    from custom_components.hkpublictransport import config_flow as cf

    async def never_returns(*_args, **_kwargs):
        await asyncio.sleep(3600)

    monkeypatch.setattr(cf, "STOP_PREVIEW_BUDGET", 0.05)
    monkeypatch.setattr(cf, "STOP_PREVIEW_STOP_TIMEOUT", 3600.0)

    hub = FakeHub(search_stops=[_stop_option("S1", "Slow Stop")])
    hub.get_routes_for_stop = never_returns
    flow = _make_flow(hub)

    started = time.monotonic()
    form = await flow.async_step_stop({"keyword": "Slow"})
    elapsed = time.monotonic() - started

    assert form["step_id"] == "stop_match"
    assert elapsed < 1.0
    assert _labels(form) == ["[KMB] Slow Stop (S1)", "← Back"]


def _values(form: dict[str, Any], key: str) -> list[str]:
    return list(form["data_schema"].schema[key].container.values())


@pytest.mark.asyncio
async def test_route_select_back_returns_to_route_form_without_lookup() -> None:
    """Back on the route list shows the route form again, no new API call."""
    hub = FakeHub(search_routes=[_kmb_route()])
    flow = _make_flow(hub)
    await flow.async_step_route({"route": "1"})

    calls_before = list(hub.calls)
    form = await flow.async_step_route_select({"selection": "back"})

    assert form["step_id"] == "route"
    assert hub.calls == calls_before


@pytest.mark.asyncio
async def test_stop_select_back_returns_to_route_select_without_lookup() -> None:
    """Back on the stop list re-renders the cached route list."""
    hub = FakeHub(
        search_routes=[_kmb_route()],
        get_stops_for_route=[StopInfo(stop_id="S1", name_en="First Stop", operator="kmb")],
    )
    flow = _make_flow(hub)
    await flow.async_step_route({"route": "1"})
    form = await flow.async_step_route_select({"selection": "0"})
    assert _values(form, "stop")[-1] == "← Back"

    calls_before = list(hub.calls)
    form = await flow.async_step_stop_select({"stop": "back"})

    assert form["step_id"] == "route_select"
    assert _values(form, "selection") == ["KMB 1 → B (O)", "← Back"]
    assert hub.calls == calls_before


@pytest.mark.asyncio
async def test_stop_match_back_returns_to_keyword_form_without_lookup() -> None:
    """Back on the stop match list shows the keyword form again."""
    hub = FakeHub(
        search_stops=[_stop_option("S1", "PUI SHING ROAD")],
        routes_by_stop={"S1": [{"route": "98D"}]},
    )
    flow = _make_flow(hub)
    await flow.async_step_stop({"keyword": "Pui Shing"})

    calls_before = list(hub.calls)
    form = await flow.async_step_stop_match({"selection": "back"})

    assert form["step_id"] == "stop"
    assert hub.calls == calls_before


@pytest.mark.asyncio
async def test_stop_route_select_back_returns_to_stop_match_without_lookup() -> None:
    """Back on the route list keeps the searched stops, no new API call."""
    hub = FakeHub(
        search_stops=[_stop_option("S1", "PUI SHING ROAD")],
        get_routes_for_stop=[_kmb_route()],
    )
    flow = _make_flow(hub)
    form = await flow.async_step_stop({"keyword": "Pui Shing"})
    assert _values(form, "selection")[-1] == "← Back"
    form = await flow.async_step_stop_match({"selection": "0"})
    assert form["step_id"] == "stop_route_select"

    calls_before = list(hub.calls)
    form = await flow.async_step_stop_route_select({"selection": "back"})

    assert form["step_id"] == "stop_match"
    assert _values(form, "selection") == [
        "[KMB] Pui Shing Road - Bus Route: 1 (S1)",
        "← Back",
    ]
    assert hub.calls == calls_before
