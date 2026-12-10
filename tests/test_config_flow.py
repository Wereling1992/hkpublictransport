"""Tests for the config flow and options flow."""

from __future__ import annotations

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

    async def get_routes_for_stop(self, operator: str, stop_id: str) -> list[dict[str, Any]]:
        self.calls.append(("get_routes_for_stop", (operator, stop_id)))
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
                "name_en": "Central",
                "label": "[CTB] Central (001122)",
            }
        ],
        search_routes=[_ctb_route()],
        get_stops_for_route=[StopInfo(stop_id="001122", name_en="Central", operator="ctb")],
    )
    flow = _make_flow(hub)

    form = await flow.async_step_stop({"keyword": "001122"})
    assert form["step_id"] == "stop_match"

    form = await flow.async_step_stop_match({"selection": "0"})
    assert form["step_id"] == "stop_ctb_route"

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
    assert result["title"] == "KMB 98D - First Stop (TSIM SHA TSUI EAST) · type 2"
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
