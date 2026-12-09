"""Tests for the KMB / LWB provider."""

from __future__ import annotations

import time

import pytest

from custom_components.hkpublictransport.const import STATIC_CACHE_TTL
from custom_components.hkpublictransport.providers.kmb_lwb import KmbLwbProvider


def _route_data() -> dict:
    return {
        "data": [
            {
                "route": "1",
                "bound": "O",
                "service_type": "1",
                "orig_en": "Star Ferry",
                "dest_en": "Chuk Yuen",
                "co": "KMB",
            },
            {
                "route": "A41",
                "bound": "I",
                "service_type": "1",
                "orig_en": "Airport",
                "dest_en": "Sha Tin",
                "co": "LWB",
            },
        ]
    }


def _stop_data() -> dict:
    return {
        "data": [
            {"stop": "S1", "name_en": "First Stop", "name_tc": "一站", "lat": "22.3", "long": "114.1"},
            {"stop": "S2", "name_en": "Second Stop", "name_tc": "二站", "lat": "22.4", "long": "114.2"},
        ]
    }


@pytest.mark.asyncio
async def test_fetch_eta_filters_direction_and_sorts_none(session_factory) -> None:
    session = session_factory(
        {
            "/eta/": {
                "data": [
                    {"dir": "I", "eta": "2026-12-09T08:01:00+08:00", "eta_seq": 1},
                    {"dir": "O", "eta": None, "eta_seq": 2},
                    {"dir": "O", "eta": "2026-12-09T08:05:00+08:00", "eta_seq": 1},
                ]
            }
        }
    )
    provider = KmbLwbProvider(session)
    result = await provider.fetch_eta("S1", "1", direction="O", service_type="1")

    assert result.status_reason == "ok"
    assert len(result.upcoming_arrivals) == 2
    assert all(a.remark is None for a in result.upcoming_arrivals)
    # None ETA sorts last, no TypeError.
    assert result.upcoming_arrivals[-1].eta is None


@pytest.mark.asyncio
async def test_get_routes_uses_cache_and_refreshes_after_ttl(session_factory) -> None:
    calls = {"n": 0}

    def route_payload(url: str) -> dict:
        calls["n"] += 1
        return _route_data()

    session = session_factory({"/route/": route_payload})
    provider = KmbLwbProvider(session)

    first = await provider.get_routes()
    second = await provider.get_routes()
    assert first == second
    assert calls["n"] == 1

    provider._routes_cache_ts = time.monotonic() - STATIC_CACHE_TTL.total_seconds() - 10
    await provider.get_routes()
    assert calls["n"] == 2


@pytest.mark.asyncio
async def test_get_routes_stale_fallback_on_failure(session_factory) -> None:
    session = session_factory({"/route/": _route_data()})
    provider = KmbLwbProvider(session)
    first = await provider.get_routes()

    session.routes["/route/"] = None
    provider._routes_cache_ts = time.monotonic() - STATIC_CACHE_TTL.total_seconds() - 10
    second = await provider.get_routes()

    assert second is first


@pytest.mark.asyncio
async def test_get_routes_for_stop_reverse_index_dedupes(session_factory) -> None:
    session = session_factory(
        {
            "/route-stop": {
                "data": [
                    {"route": "1", "bound": "O", "service_type": "1", "stop": "S1"},
                    {"route": "1", "bound": "O", "service_type": "1", "stop": "S1"},
                    {"route": "2", "bound": "I", "service_type": "1", "stop": "S1"},
                ]
            },
            "/route/": _route_data(),
        }
    )
    provider = KmbLwbProvider(session)
    routes = await provider.get_routes_for_stop("S1")

    assert len(routes) == 2
    assert routes[0].destination == "Chuk Yuen"
    assert {r.direction for r in routes} == {"O", "I"}


@pytest.mark.asyncio
async def test_get_stops_for_route_enriches_names(session_factory) -> None:
    session = session_factory(
        {
            "/route-stop/1/outbound/1": {"data": [{"stop": "S1"}, {"stop": "S2"}]},
            "/stop": _stop_data(),
        }
    )
    provider = KmbLwbProvider(session)
    stops = await provider.get_stops_for_route("1", direction="O", service_type="1")

    assert [s.name_en for s in stops] == ["First Stop", "Second Stop"]


@pytest.mark.asyncio
async def test_fetch_eta_timeout_returns_status(session_factory) -> None:
    session = session_factory({"/eta/": TimeoutError()})
    provider = KmbLwbProvider(session)
    result = await provider.fetch_eta("S1", "1", direction="O")

    assert result.status_reason == "api_timeout"
    assert result.data_source == "error"
