"""Tests for the NLB provider."""

from __future__ import annotations

from datetime import timedelta

import pytest

from custom_components.hkpublictransport.providers.nlb import NlbProvider

_ROUTES = {
    "routes": [
        {"routeId": 1, "routeNo": "1", "routeName_e": "Tai O > Mui Wo Ferry Pier"},
        {"routeId": 2, "routeNo": "1", "routeName_e": "Mui Wo Ferry Pier > Tai O"},
    ]
}

_STOPS_1 = {
    "stops": [
        {"stopId": 100, "stopName_e": "Tai O Market", "stopLocation_e": "Tai O", "latitude": "22.2", "longitude": "113.8"},
        {"stopId": 101, "stopName_e": "Mui Wo Pier", "stopLocation_e": "Mui Wo", "latitude": "22.3", "longitude": "114.0"},
    ]
}

_STOPS_2 = {
    "stops": [
        {"stopId": 100, "stopName_e": "Tai O Market", "stopLocation_e": "Tai O", "latitude": "22.2", "longitude": "113.8"},
    ]
}


@pytest.mark.asyncio
async def test_get_routes_maps_route_id_and_names(session_factory) -> None:
    session = session_factory({"/route.php?action=list": _ROUTES})
    provider = NlbProvider(session)
    routes = await provider.get_routes()

    assert len(routes) == 2
    first = routes[0]
    assert first.route == "1"
    assert first.direction == "1"
    assert first.route_id == "1"
    assert first.origin == "Tai O"
    assert first.destination == "Mui Wo Ferry Pier"
    assert first.service_type == "1"


@pytest.mark.asyncio
async def test_fetch_eta_parses_plus_0800_and_no_gps(session_factory) -> None:
    session = session_factory(
        {
            "/stop.php?action=estimatedArrivals": {
                "estimatedArrivals": [
                    {
                        "estimatedArrivalTime": "2026-12-09 08:10:00",
                        "noGPS": 1,
                        "departed": 0,
                    },
                    {
                        "estimatedArrivalTime": "2026-12-09 08:05:00",
                        "noGPS": 0,
                        "departed": 0,
                    },
                    {
                        "estimatedArrivalTime": "2026-12-09 08:01:00",
                        "noGPS": 0,
                        "departed": 1,
                    },
                ]
            }
        }
    )
    provider = NlbProvider(session)
    result = await provider.fetch_eta("100", "1", direction="1")

    assert len(result.upcoming_arrivals) == 2
    first = result.upcoming_arrivals[0]
    assert first.eta is not None
    assert first.eta.utcoffset() == timedelta(hours=8)
    scheduled = result.upcoming_arrivals[1]
    assert scheduled.is_scheduled is True
    assert scheduled.remark == "Scheduled / No GPS"


@pytest.mark.asyncio
async def test_get_routes_for_stop_reverse_index(session_factory) -> None:
    session = session_factory(
        {
            "/route.php?action=list": _ROUTES,
            "routeId=1": _STOPS_1,
            "routeId=2": _STOPS_2,
        }
    )
    provider = NlbProvider(session)
    routes = await provider.get_routes_for_stop("100")

    assert {r.route_id for r in routes} == {"1", "2"}


@pytest.mark.asyncio
async def test_search_stops_by_name_and_id(session_factory) -> None:
    session = session_factory(
        {
            "/route.php?action=list": _ROUTES,
            "routeId=1": _STOPS_1,
            "routeId=2": _STOPS_2,
        }
    )
    provider = NlbProvider(session)

    by_name = await provider.search_stops("Mui Wo")
    assert any(s.stop_id == "101" for s in by_name)

    by_id = await provider.search_stops("100")
    assert any(s.stop_id == "100" for s in by_id)


@pytest.mark.asyncio
async def test_fetch_eta_timeout(session_factory) -> None:
    provider = NlbProvider(session_factory({"/stop.php": TimeoutError()}))
    result = await provider.fetch_eta("100", "1", direction="1")
    assert result.status_reason == "api_timeout"


_DUP_ROUTES = {
    "routes": [
        {
            "routeId": 1,
            "routeNo": "1",
            "routeName_e": "Mui Wo Ferry Pier > Tai O",
        },
        {
            "routeId": 2,
            "routeNo": "1",
            "routeName_e": "Tai O > Mui Wo Ferry Pier",
        },
    ]
}

_DUP_STOP_BOARDING = {
    "stops": [
        {
            "stopId": 1,
            "stopName_e": "Mui Wo Ferry Pier",
            "stopLocation_e": "Mui Wo Ferry Pier",
            "latitude": "22.26",
            "longitude": "114.00",
        },
    ]
}

_DUP_STOP_ALIGHTING = {
    "stops": [
        {
            "stopId": 305,
            "stopName_e": "Mui Wo Ferry Pier",
            "stopLocation_e": "Mui Wo Ferry Pier",
            "latitude": "22.26",
            "longitude": "114.00",
        },
    ]
}


@pytest.mark.asyncio
async def test_search_stops_disambiguates_same_name_stops(session_factory) -> None:
    """Stops sharing a name get a boarding/alighting marker."""
    session = session_factory(
        {
            "/route.php?action=list": _DUP_ROUTES,
            "routeId=1": _DUP_STOP_BOARDING,
            "routeId=2": _DUP_STOP_ALIGHTING,
        }
    )
    provider = NlbProvider(session)

    stops = {s.stop_id: s for s in await provider.search_stops("Mui Wo Ferry Pier")}

    assert stops["1"].detail == "boarding point"
    assert stops["305"].detail == "alighting point"


@pytest.mark.asyncio
async def test_get_routes_for_stop_fast_uses_local_index(session_factory) -> None:
    """The picker preview for NLB costs no extra request: the index is local."""
    session = session_factory(
        {
            "/route.php?action=list": _ROUTES,
            "routeId=1": _STOPS_1,
            "routeId=2": _STOPS_2,
        }
    )
    provider = NlbProvider(session)
    await provider.search_stops("Mui Wo")  # builds the reverse index

    calls_before = len(session.calls)
    routes = await provider.get_routes_for_stop("101", fast=True)

    assert {r.route_id for r in routes}
    assert len(session.calls) == calls_before
