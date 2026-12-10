"""Tests for the KMB / LWB provider."""

from __future__ import annotations

import time

import pytest

from custom_components.hkpublictransport.const import STATIC_CACHE_TTL
from custom_components.hkpublictransport.providers import kmb_lwb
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


@pytest.mark.asyncio
async def test_get_routes_for_stop_prefers_stop_eta(session_factory) -> None:
    """The small per-stop endpoint is used instead of the 3 MB export."""
    session = session_factory(
        {
            "/stop-eta/S1": {
                "data": [
                    {"route": "1", "dir": "O", "service_type": 1, "dest_en": "Chuk Yuen"},
                    {"route": "2", "dir": "I", "service_type": 1, "dest_en": "Fo Tan"},
                    # Duplicate rows must not create duplicate routes.
                    {"route": "1", "dir": "O", "service_type": 1, "dest_en": "Chuk Yuen"},
                ]
            },
            "/route/": _route_data(),
        }
    )
    provider = KmbLwbProvider(session)
    routes = await provider.get_routes_for_stop("S1")

    assert len(routes) == 2
    assert {r.route for r in routes} == {"1", "2"}
    assert {r.direction for r in routes} == {"O", "I"}
    # The full /route-stop export must not be downloaded.
    assert not any("/route-stop" in url for url in session.calls)


@pytest.mark.asyncio
async def test_get_routes_for_stop_falls_back_to_route_stop(
    session_factory, monkeypatch
) -> None:
    """When /stop-eta fails, the full reverse index is used as a fallback."""
    monkeypatch.setattr(kmb_lwb, "_RETRY_BASE_DELAY", 0)
    session = session_factory(
        {
            "/stop-eta/S1": (None, 403),
            "/route-stop": {
                "data": [
                    {"route": "1", "bound": "O", "service_type": "1", "stop": "S1"},
                ]
            },
            "/route/": _route_data(),
        }
    )
    provider = KmbLwbProvider(session)
    routes = await provider.get_routes_for_stop("S1")

    assert len(routes) == 1
    assert routes[0].route == "1"


@pytest.mark.asyncio
async def test_get_json_retries_on_403(session_factory, monkeypatch) -> None:
    """A blocked request is retried with backoff before giving up."""
    monkeypatch.setattr(kmb_lwb, "_RETRY_BASE_DELAY", 0)
    attempts = {"n": 0}

    def payload(url: str) -> tuple[dict, int]:
        attempts["n"] += 1
        if attempts["n"] < 3:
            return (None, 403)
        return ({"data": []}, 200)

    session = session_factory({"/route/": payload})
    provider = KmbLwbProvider(session)

    data = await provider._get_json("/route/")

    assert data == {"data": []}
    assert attempts["n"] == 3


@pytest.mark.asyncio
async def test_get_json_gives_up_after_max_attempts(session_factory, monkeypatch) -> None:
    """Persistent blocks return None instead of raising."""
    monkeypatch.setattr(kmb_lwb, "_RETRY_BASE_DELAY", 0)
    session = session_factory({"/route/": (None, 403)})
    provider = KmbLwbProvider(session)

    assert await provider._get_json("/route/") is None
    assert len(session.calls) == 3


@pytest.mark.asyncio
async def test_get_json_does_not_sleep_after_last_attempt(
    session_factory, monkeypatch
) -> None:
    """Sleeping after the final failure just delays everyone by one backoff."""
    sleeps: list[float] = []

    async def fake_sleep(delay: float) -> None:
        sleeps.append(delay)

    monkeypatch.setattr(kmb_lwb.asyncio, "sleep", fake_sleep)
    monkeypatch.setattr(kmb_lwb, "_RETRY_BASE_DELAY", 1.0)
    session = session_factory({"/route/": (None, 403)})
    provider = KmbLwbProvider(session)

    assert await provider._get_json("/route/") is None
    assert sleeps == [1.0, 2.0]


def _single_stop(stop_id: str, name: str) -> dict:
    return {
        "data": {
            "stop": stop_id,
            "name_en": name,
            "name_tc": name,
            "lat": "22.3",
            "long": "114.1",
        }
    }


@pytest.mark.asyncio
async def test_search_stops_by_stop_id_skips_full_stop_list(session_factory) -> None:
    """A 16-hex stop ID is resolved with the tiny per-stop endpoint."""
    stop_id = "B8B04CD1E568B8F6"
    session = session_factory({f"/stop/{stop_id}": _single_stop(stop_id, "Belvedere")})
    provider = KmbLwbProvider(session)

    stops = await provider.search_stops(stop_id.lower())

    assert [s.name_en for s in stops] == ["Belvedere"]
    # The ~1 MB full export must not be downloaded.
    assert not any(url.endswith("/kmb/stop") for url in session.calls)


@pytest.mark.asyncio
async def test_get_stop_names_uses_per_stop_endpoint(session_factory) -> None:
    """Missing names are resolved per stop, never via the full export."""
    ids = ["AAAAAAAAAAAAAAAA", "BBBBBBBBBBBBBBBB", "CCCCCCCCCCCCCCCC"]

    def payload(url: str) -> dict:
        stop_id = url.rsplit("/", 1)[-1]
        return _single_stop(stop_id, f"Stop {stop_id[:2]}")

    session = session_factory({"/stop/": payload})
    provider = KmbLwbProvider(session)

    names = await provider.get_stop_names(ids)

    assert names == {stop_id: f"Stop {stop_id[:2]}" for stop_id in ids}
    assert not any(url.endswith("/kmb/stop") for url in session.calls)


@pytest.mark.asyncio
async def test_get_stop_names_gives_up_when_endpoint_is_blocked(
    session_factory, monkeypatch
) -> None:
    """A blocked per-stop endpoint is not hammered once per stop."""
    monkeypatch.setattr(kmb_lwb, "_RETRY_BASE_DELAY", 0)
    ids = [f"{i:016X}" for i in range(1, 21)]
    session = session_factory({"/stop/": (None, 403)})
    provider = KmbLwbProvider(session)

    assert await provider.get_stop_names(ids) == {}
    # One batch of at most the concurrency limit, with no retry storm.
    assert len(session.calls) <= kmb_lwb._STOP_FETCH_CONCURRENCY * (
        kmb_lwb._STOP_FETCH_ATTEMPTS
    )


@pytest.mark.asyncio
async def test_get_stops_for_route_names_stops_without_full_list(
    session_factory, monkeypatch
) -> None:
    """A blocked full stop list is covered by per-stop lookups."""
    monkeypatch.setattr(kmb_lwb, "_RETRY_BASE_DELAY", 0)
    session = session_factory(
        {
            "/route-stop/1/outbound/1": {
                "data": [{"stop": "AAAAAAAAAAAAAAAA"}, {"stop": "BBBBBBBBBBBBBBBB"}]
            },
            "/stop/": lambda url: _single_stop(
                url.rsplit("/", 1)[-1], f"Stop {url.rsplit('/', 1)[-1][:2]}"
            ),
            "/stop": (None, 403),
        }
    )
    provider = KmbLwbProvider(session)
    stops = await provider.get_stops_for_route("1", direction="O", service_type="1")

    assert [s.name_en for s in stops] == ["Stop AA", "Stop BB"]
    # The blocked export is tried once (with its limited attempts), not per stop.
    full_list_calls = [u for u in session.calls if u.endswith("/kmb/stop")]
    assert len(full_list_calls) == kmb_lwb._STOPS_LIST_ATTEMPTS


@pytest.mark.asyncio
async def test_fetch_stop_does_not_cache_transient_failures(
    session_factory, monkeypatch
) -> None:
    """A blocked per-stop request must not hide the name after recovery."""
    monkeypatch.setattr(kmb_lwb, "_RETRY_BASE_DELAY", 0)
    stop_id = "B8B04CD1E568B8F6"
    session = session_factory({f"/stop/{stop_id}": (None, 403)})
    provider = KmbLwbProvider(session)

    assert await provider.get_stop_name(stop_id) is None
    assert provider._stop_fetch_misses == {}

    session.routes[f"/stop/{stop_id}"] = _single_stop(stop_id, "Belvedere Garden")

    assert await provider.get_stop_name(stop_id) == "Belvedere Garden"


@pytest.mark.asyncio
async def test_fetch_stop_caches_a_real_miss(session_factory, monkeypatch) -> None:
    """An answered-but-empty response is a real miss and is cached."""
    monkeypatch.setattr(kmb_lwb, "_RETRY_BASE_DELAY", 0)
    stop_id = "FFFFFFFFFFFFFFFF"
    session = session_factory({f"/stop/{stop_id}": {"data": {}}})
    provider = KmbLwbProvider(session)

    assert await provider.get_stop_name(stop_id) is None
    assert stop_id in provider._stop_fetch_misses

    calls_before = [u for u in session.calls if u.endswith(stop_id)]
    assert await provider.get_stop_name(stop_id) is None
    # The cached miss means the per-stop endpoint is not asked again.
    assert [u for u in session.calls if u.endswith(stop_id)] == calls_before


@pytest.mark.asyncio
async def test_failed_stop_list_is_not_retried_per_stop(
    session_factory, monkeypatch
) -> None:
    """A blocked full stop list is remembered instead of retried per stop."""
    monkeypatch.setattr(kmb_lwb, "_RETRY_BASE_DELAY", 0)
    session = session_factory({"/stop": (None, 403)})
    provider = KmbLwbProvider(session)

    for stop_id in ("S1", "S2", "S3", "S4"):
        assert await provider.get_stop_name(stop_id) is None

    full_list_calls = [url for url in session.calls if url.endswith("/kmb/stop")]
    assert len(full_list_calls) == kmb_lwb._STOPS_LIST_ATTEMPTS


@pytest.mark.asyncio
async def test_get_routes_for_stop_fast_skips_retries_and_fallback(
    session_factory, monkeypatch
) -> None:
    """Preview mode makes one attempt and never downloads the full index."""
    monkeypatch.setattr(kmb_lwb, "_RETRY_BASE_DELAY", 0)
    session = session_factory({"/stop-eta/S1": (None, 403), "/route/": _route_data()})
    provider = KmbLwbProvider(session)

    assert await provider.get_routes_for_stop("S1", fast=True) == []
    per_stop_calls = [u for u in session.calls if "/stop-eta/" in u]
    assert len(per_stop_calls) == 1
    assert not any("/route-stop" in u for u in session.calls)
