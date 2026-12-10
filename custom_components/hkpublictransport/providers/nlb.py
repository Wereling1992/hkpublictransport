"""New Lantao Bus (NLB) provider using rt.data.gov.hk v2 APIs."""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

import aiohttp
from homeassistant.util import dt as dt_util

from ..const import (
    NLB_API_BASE,
    OPERATOR_NLB,
    REQUEST_TIMEOUT,
    STATIC_CACHE_TTL,
    STATUS_API_ERROR,
    STATUS_API_TIMEOUT,
    STATUS_NO_SERVICE,
    STATUS_OK,
)
from ..models import (
    Arrival,
    EtaResult,
    RouteInfo,
    StopInfo,
    arrival_sort_key,
    calculate_minutes_away,
    parse_hk_datetime,
)
from .base import BaseProvider

_LOGGER = logging.getLogger(__name__)

_STOP_CONCURRENCY = 6


class NlbProvider(BaseProvider):
    """Provider for New Lantao Bus (NLB)."""

    operator = OPERATOR_NLB
    name = "NLB"

    def __init__(self, session: aiohttp.ClientSession) -> None:
        super().__init__(session)
        self._routes_cache: list[RouteInfo] | None = None
        self._routes_cache_ts: float | None = None
        self._stops_cache: dict[str, tuple[float, list[StopInfo]]] = {}
        self._stop_locations: dict[str, str] = {}
        self._stop_names: dict[str, str] = {}
        self._stop_route_index: dict[str, list[RouteInfo]] | None = None
        self._stop_route_index_ts: float | None = None

    async def _get_json(self, path: str) -> dict[str, Any] | None:
        url = f"{NLB_API_BASE}{path}"
        try:
            async with self.session.get(
                url, timeout=aiohttp.ClientTimeout(total=REQUEST_TIMEOUT)
            ) as resp:
                if resp.status != 200:
                    _LOGGER.warning("NLB API %s returned %s", path, resp.status)
                    return None
                return await resp.json(content_type=None)
        except TimeoutError:
            _LOGGER.warning("NLB API timeout: %s", path)
            raise
        except Exception as err:
            _LOGGER.error("NLB API error %s: %s", path, err)
            return None

    async def get_routes(self) -> list[RouteInfo]:
        """Fetch all NLB route directions (24h TTL with stale fallback)."""
        if self._routes_cache is not None and self._is_cache_valid(
            self._routes_cache_ts, STATIC_CACHE_TTL
        ):
            return self._routes_cache

        payload = await self._get_json("/route.php?action=list")
        if not payload or not isinstance(payload.get("routes"), list):
            if self._routes_cache is not None:
                _LOGGER.warning("NLB route refresh failed; using stale cache")
                return self._routes_cache
            return []

        routes: list[RouteInfo] = []
        for item in payload["routes"]:
            route_id = item.get("routeId")
            if route_id is None:
                continue
            name = item.get("routeName_e") or ""
            origin, _, destination = name.partition(">")
            routes.append(
                RouteInfo(
                    operator=OPERATOR_NLB,
                    route=str(item.get("routeNo") or ""),
                    direction=str(route_id),
                    service_type="1",
                    origin=origin.strip() or None,
                    destination=destination.strip() or None,
                    bound=str(route_id),
                    route_id=str(route_id),
                )
            )

        self._routes_cache = routes
        self._routes_cache_ts = time.monotonic()
        return routes

    async def _fetch_route_stops(self, route_id: str) -> list[StopInfo]:
        """Fetch ordered stops for one NLB routeId, with 24h TTL cache."""
        cached = self._stops_cache.get(route_id)
        if cached and self._is_cache_valid(cached[0], STATIC_CACHE_TTL):
            return cached[1]

        payload = await self._get_json(
            f"/stop.php?action=list&routeId={route_id}"
        )
        rows = payload.get("stops") if payload else None
        if not isinstance(rows, list):
            return cached[1] if cached else []

        stops: list[StopInfo] = []
        for item in rows:
            stop_id = item.get("stopId")
            if stop_id is None:
                continue
            stop = StopInfo(
                stop_id=str(stop_id),
                name_en=item.get("stopName_e"),
                name_tc=item.get("stopName_c"),
                lat=float(item["latitude"]) if item.get("latitude") else None,
                long=float(item["longitude"]) if item.get("longitude") else None,
                operator=OPERATOR_NLB,
                location=item.get("stopLocation_e") or None,
            )
            stops.append(stop)
            if stop.name_en:
                self._stop_names[stop.stop_id] = stop.name_en
            location = item.get("stopLocation_e")
            if location:
                self._stop_locations[stop.stop_id] = location

        self._stops_cache[route_id] = (time.monotonic(), stops)
        return stops

    async def get_stops_for_route(
        self,
        route: str,
        direction: str | None = None,
        service_type: str | None = None,
        route_id: str | None = None,
    ) -> list[StopInfo]:
        """Return ordered NLB stops for a route direction."""
        rid = route_id or direction
        if not rid:
            return []
        return await self._fetch_route_stops(str(rid))

    async def _build_stop_route_index(self) -> dict[str, list[RouteInfo]]:
        """Build stop_id -> [RouteInfo] by loading every route's stops (24h TTL)."""
        if self._stop_route_index is not None and self._is_cache_valid(
            self._stop_route_index_ts, STATIC_CACHE_TTL
        ):
            return self._stop_route_index

        routes = await self.get_routes()
        if not routes:
            if self._stop_route_index is not None:
                return self._stop_route_index
            return {}

        semaphore = asyncio.Semaphore(_STOP_CONCURRENCY)

        async def _bounded(route: RouteInfo) -> tuple[RouteInfo, list[StopInfo]]:
            async with semaphore:
                stops = await self._fetch_route_stops(str(route.route_id or route.direction))
                return route, stops

        results = await asyncio.gather(
            *(_bounded(route) for route in routes), return_exceptions=True
        )

        index: dict[str, list[RouteInfo]] = {}
        for result in results:
            if isinstance(result, Exception):
                _LOGGER.warning("NLB route-stop load failed: %s", result)
                continue
            route, stops = result
            for stop in stops:
                index.setdefault(stop.stop_id, []).append(route)

        self._stop_route_index = index
        self._stop_route_index_ts = time.monotonic()
        return index

    async def get_routes_for_stop(
        self, stop_id: str, *, fast: bool = False
    ) -> list[RouteInfo]:
        """Return NLB route directions serving a stop.

        The index is built from data the stop search already downloaded, so
        this needs no extra request; ``fast`` changes nothing.
        """
        index = await self._build_stop_route_index()
        return list(index.get(str(stop_id), []))

    async def search_stops(self, keyword: str) -> list[StopInfo]:
        """Search NLB stops by English name, location, or stopId."""
        keyword = keyword.strip()
        if not keyword:
            return []
        keyword_upper = keyword.upper()

        index = await self._build_stop_route_index()
        results: list[StopInfo] = []
        seen: set[str] = set()

        for stop_id in index:
            if stop_id in seen:
                continue
            name = self._stop_names.get(stop_id)
            location = self._stop_locations.get(stop_id) or ""
            if (
                stop_id == keyword
                or (name and keyword_upper in name.upper())
                or (location and keyword_upper in location.upper())
            ):
                results.append(
                    StopInfo(
                        stop_id=stop_id,
                        name_en=name,
                        operator=OPERATOR_NLB,
                        location=location or None,
                    )
                )
                seen.add(stop_id)

        # Some stops share the same English name (e.g. Mui Wo Ferry Pier
        # exists both as the boarding and as the alighting point), so those
        # stops are marked with the role they play to tell them apart.
        name_counts: dict[str, int] = {}
        for stop in results:
            if stop.name_en:
                name_counts[stop.name_en] = name_counts.get(stop.name_en, 0) + 1

        for stop in results:
            if not stop.name_en or name_counts.get(stop.name_en, 0) < 2:
                continue
            routes = index.get(stop.stop_id, [])
            is_origin = any(r.origin == stop.name_en for r in routes)
            is_destination = any(r.destination == stop.name_en for r in routes)
            if is_origin and not is_destination:
                stop.detail = "boarding point"
            elif is_destination and not is_origin:
                stop.detail = "alighting point"
            else:
                stop.detail = "boarding/alighting point"

        return results[:30]

    async def fetch_eta(
        self,
        stop_id: str,
        route: str,
        direction: str | None = None,
        service_type: str | None = None,
        stop_name: str | None = None,
        destination: str | None = None,
        stop_seq: int | None = None,
        route_id: str | None = None,
    ) -> EtaResult:
        """Fetch ETA for one NLB route direction + stop."""
        rid = route_id or direction
        now = dt_util.now()

        if not rid:
            return EtaResult(
                operator=OPERATOR_NLB,
                route=route,
                direction=direction,
                service_type=service_type or "1",
                destination=destination,
                stop_id=stop_id,
                stop_name=stop_name,
                stop_seq=stop_seq,
                status_reason=STATUS_API_ERROR,
                data_source="error",
                last_updated=now,
            )

        try:
            payload = await self._get_json(
                f"/stop.php?action=estimatedArrivals&routeId={rid}"
                f"&stopId={stop_id}&language=en"
            )
        except TimeoutError:
            return EtaResult(
                operator=OPERATOR_NLB,
                route=route,
                direction=direction,
                service_type=service_type or "1",
                destination=destination,
                stop_id=stop_id,
                stop_name=stop_name,
                stop_seq=stop_seq,
                status_reason=STATUS_API_TIMEOUT,
                data_source="error",
                last_updated=now,
            )

        if payload is None:
            return EtaResult(
                operator=OPERATOR_NLB,
                route=route,
                direction=direction,
                service_type=service_type or "1",
                destination=destination,
                stop_id=stop_id,
                stop_name=stop_name,
                stop_seq=stop_seq,
                status_reason=STATUS_API_ERROR,
                data_source="error",
                last_updated=now,
            )

        rows = payload.get("estimatedArrivals") or []
        arrivals: list[Arrival] = []
        for item in rows:
            if item.get("departed") in (1, True, "1", "true"):
                continue
            eta_dt = parse_hk_datetime(item.get("estimatedArrivalTime"))
            if eta_dt is None:
                continue
            no_gps = str(item.get("noGPS", "0")) in ("1", "true", "True")
            remark = item.get("routeVariantName")
            if no_gps:
                remark = "Scheduled / No GPS"
            arrivals.append(
                Arrival(
                    eta=eta_dt,
                    minutes_away=calculate_minutes_away(eta_dt, now),
                    destination=destination,
                    is_scheduled=no_gps,
                    remark=remark,
                    eta_seq=None,
                )
            )

        arrivals.sort(key=arrival_sort_key)

        return EtaResult(
            operator=OPERATOR_NLB,
            route=route,
            direction=direction,
            service_type=service_type or "1",
            destination=destination,
            stop_id=stop_id,
            stop_name=stop_name,
            stop_seq=stop_seq,
            upcoming_arrivals=arrivals,
            status_reason=STATUS_OK if arrivals else STATUS_NO_SERVICE,
            data_source="live",
            last_updated=now,
        )
