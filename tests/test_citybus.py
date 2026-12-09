"""Tests for the Citybus provider."""

from __future__ import annotations

import pytest

from custom_components.hkpublictransport.providers.citybus import CitybusProvider

_DETAIL = {
    "data": {
        "co": "CTB",
        "route": "969",
        "orig_en": "Tin Shui Wai",
        "dest_en": "Causeway Bay",
    }
}


@pytest.mark.asyncio
async def test_search_routes_probes_directions_and_swaps(session_factory) -> None:
    session = session_factory(
        {
            "/route-stop/CTB/969/outbound": {"data": [{"stop": "001122", "seq": "1"}]},
            "/route-stop/CTB/969/inbound": {"data": [{"stop": "002233", "seq": "1"}]},
            "/route/CTB/969": _DETAIL,
        }
    )
    provider = CitybusProvider(session)
    routes = await provider.search_routes("969")

    assert len(routes) == 2
    outbound = next(r for r in routes if r.direction == "O")
    inbound = next(r for r in routes if r.direction == "I")
    assert outbound.destination == "Causeway Bay"
    assert inbound.destination == "Tin Shui Wai"
    assert outbound.route_id == "969"


@pytest.mark.asyncio
async def test_search_routes_drops_empty_direction(session_factory) -> None:
    session = session_factory(
        {
            "/route-stop/CTB/969/outbound": {"data": [{"stop": "001122", "seq": "1"}]},
            "/route-stop/CTB/969/inbound": {"data": []},
            "/route/CTB/969": _DETAIL,
        }
    )
    provider = CitybusProvider(session)
    routes = await provider.search_routes("969")

    assert [r.direction for r in routes] == ["O"]


@pytest.mark.asyncio
async def test_get_routes_returns_empty(session_factory) -> None:
    provider = CitybusProvider(session_factory({}))
    assert await provider.get_routes() == []


@pytest.mark.asyncio
async def test_get_stops_for_route_fetches_names_concurrently(session_factory) -> None:
    session = session_factory(
        {
            "/route-stop/CTB/969/outbound": {
                "data": [
                    {"stop": "001122", "seq": "1"},
                    {"stop": "002233", "seq": "2"},
                ]
            },
            "/stop/001122": {"data": {"stop": "001122", "name_en": "First"}},
            "/stop/002233": {"data": {"stop": "002233", "name_en": "Second"}},
        }
    )
    provider = CitybusProvider(session)
    stops = await provider.get_stops_for_route("969", direction="O")

    assert [s.name_en for s in stops] == ["First", "Second"]
    # Cached stop lookups should not refetch.
    await provider.get_stops_for_route("969", direction="O")
    assert len([c for c in session.calls if "/stop/001122" in c]) == 1


@pytest.mark.asyncio
async def test_search_stops_six_digit_id(session_factory) -> None:
    session = session_factory(
        {"/stop/001122": {"data": {"stop": "001122", "name_en": "Central"}}}
    )
    provider = CitybusProvider(session)
    stops = await provider.search_stops("001122")

    assert len(stops) == 1
    assert stops[0].name_en == "Central"


@pytest.mark.asyncio
async def test_fetch_eta_filters_and_parses(session_factory) -> None:
    session = session_factory(
        {
            "/eta/CTB/001122/969": {
                "data": [
                    {"dir": "I", "eta": "2026-12-09T08:01:00+08:00", "eta_seq": 1},
                    {
                        "dir": "O",
                        "eta": "2026-12-09T08:03:00+08:00",
                        "eta_seq": 2,
                        "rmk_en": "Scheduled bus",
                        "dest_en": "Causeway Bay",
                    },
                ]
            }
        }
    )
    provider = CitybusProvider(session)
    result = await provider.fetch_eta("001122", "969", direction="O")

    assert len(result.upcoming_arrivals) == 1
    assert result.upcoming_arrivals[0].is_scheduled is True
    assert result.status_reason == "ok"


@pytest.mark.asyncio
async def test_fetch_eta_timeout(session_factory) -> None:
    provider = CitybusProvider(session_factory({"/eta/": TimeoutError()}))
    result = await provider.fetch_eta("001122", "969", direction="O")
    assert result.status_reason == "api_timeout"
