"""Tests for the ProviderHub and coordinator behaviour."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
from typing import Any

import pytest

from custom_components.hkpublictransport.const import (
    CONF_ROUTE_ID,
    DEFAULT_SCAN_INTERVAL_SECONDS,
    ETA_CACHE_TTL,
    STATIC_CACHE_TTL,
)
from custom_components.hkpublictransport.coordinator import HkBusEtaCoordinator
from custom_components.hkpublictransport.models import EtaResult
from custom_components.hkpublictransport.providers import ProviderHub


@dataclass
class FakeEntry:
    data: dict[str, Any]
    options: dict[str, Any]
    entry_id: str = "entry1"


def _coordinator(entry: FakeEntry, hub: Any) -> HkBusEtaCoordinator:
    coordinator = object.__new__(HkBusEtaCoordinator)
    coordinator.entry = entry
    coordinator.hub = hub
    coordinator._last_good = None
    coordinator._last_good_ts = None
    return coordinator


@pytest.mark.asyncio
async def test_hub_search_routes_aggregates_operators(session_factory) -> None:
    session = session_factory(
        {
            "/route-stop/CTB/969/outbound": {"data": [{"stop": "001122", "seq": "1"}]},
            "/route-stop/CTB/969/inbound": {"data": []},
            "/route/CTB/969": {
                "data": {
                    "co": "CTB",
                    "route": "969",
                    "orig_en": "Tin Shui Wai",
                    "dest_en": "Causeway Bay",
                }
            },
            "/route.php?action=list": {
                "routes": [
                    {"routeId": 1, "routeNo": "969", "routeName_e": "Tin Shui Wai > Causeway Bay"}
                ]
            },
            "/route/": {
                "data": [
                    {
                        "route": "969",
                        "bound": "O",
                        "service_type": "1",
                        "orig_en": "Tin Shui Wai",
                        "dest_en": "Causeway Bay",
                        "co": "KMB",
                    }
                ]
            },
        }
    )
    hub = ProviderHub(session)
    options = await hub.search_routes("969")

    operators = {opt["operator"] for opt in options}
    assert {"kmb", "nlb", "ctb"} <= operators
    assert all("label" in opt and "route_id" in opt for opt in options)


@pytest.mark.asyncio
async def test_hub_search_stops_labels_operators(session_factory) -> None:
    session = session_factory(
        {
            "/route.php?action=list": {
                "routes": [
                    {"routeId": 1, "routeNo": "1", "routeName_e": "Tai O > Mui Wo"}
                ]
            },
            "routeId=1": {
                "stops": [
                    {
                        "stopId": 100,
                        "stopName_e": "Tsuen Wan Market",
                        "stopLocation_e": "Tsuen Wan",
                    }
                ]
            },
            "/stop": {
                "data": [
                    {
                        "stop": "S1",
                        "name_en": "Tsuen Wan Station",
                        "name_tc": "荃灣站",
                        "lat": "22.3",
                        "long": "114.1",
                    }
                ]
            },
        }
    )
    hub = ProviderHub(session)
    options = await hub.search_stops("Tsuen Wan")

    labels = [opt["label"] for opt in options]
    assert any(label.startswith("[KMB]") for label in labels)
    assert any(label.startswith("[NLB]") for label in labels)


def test_coordinator_scan_interval_clamped() -> None:
    entry = FakeEntry(data={"route": "1", "stop_id": "S1"}, options={})
    coordinator = _coordinator(entry, hub=None)
    assert coordinator._scan_interval() == timedelta(seconds=50)

    entry.options = {"scan_interval": 10}
    assert coordinator._scan_interval() == timedelta(seconds=30)

    entry.options = {"scan_interval": 900}
    assert coordinator._scan_interval() == timedelta(seconds=300)

    entry.options = {"scan_interval": 120}
    assert coordinator._scan_interval() == timedelta(seconds=120)


@pytest.mark.asyncio
async def test_coordinator_forwards_route_id(session_factory) -> None:
    class RecordingHub:
        def __init__(self) -> None:
            self.kwargs: dict[str, Any] = {}

        async def fetch_eta(self, **kwargs: Any) -> EtaResult:
            self.kwargs = kwargs
            return EtaResult(
                operator=kwargs["operator"],
                route=kwargs["route"],
                direction=kwargs.get("direction"),
                service_type=kwargs.get("service_type"),
                destination=None,
                stop_id=kwargs["stop_id"],
                stop_name=kwargs.get("stop_name"),
                stop_seq=None,
            )

    hub = RecordingHub()
    entry = FakeEntry(
        data={"operator": "nlb", "route": "1", "stop_id": "100", CONF_ROUTE_ID: "1"},
        options={},
    )
    coordinator = _coordinator(entry, hub)
    await coordinator._async_update_data()

    assert hub.kwargs[CONF_ROUTE_ID] == "1"


@pytest.mark.asyncio
async def test_coordinator_cache_fallback_does_not_mutate(session_factory) -> None:
    class FailingHub:
        async def fetch_eta(self, **kwargs: Any) -> EtaResult:
            raise RuntimeError("boom")

    original = EtaResult(
        operator="kmb",
        route="1",
        direction="O",
        service_type="1",
        destination="A",
        stop_id="S1",
        stop_name="Stop",
        stop_seq=1,
    )
    entry = FakeEntry(data={"route": "1", "stop_id": "S1"}, options={})
    coordinator = _coordinator(entry, FailingHub())
    coordinator._last_good = original

    cached = await coordinator._async_update_data()

    assert cached.status_reason == "cached"
    assert cached.data_source == "cache"
    assert cached is not original
    assert original.status_reason == "ok"
    assert original.data_source == "live"


def test_static_cache_ttl_is_24_hours() -> None:
    assert STATIC_CACHE_TTL == timedelta(hours=24)


def test_eta_cache_ttl_covers_two_poll_intervals() -> None:
    """The cached-value fallback has to survive at least two failed polls."""
    assert ETA_CACHE_TTL >= timedelta(seconds=DEFAULT_SCAN_INTERVAL_SECONDS * 2)


def test_hub_resolves_legacy_lwb_operator_to_kmb(session_factory) -> None:
    """Config entries created before the operator merge keep working."""
    hub = ProviderHub(session_factory({}))
    kmb_provider = hub.get_provider("kmb")

    assert hub.get_provider("lwb") is kmb_provider
    assert hub.get_provider("LWB") is kmb_provider
