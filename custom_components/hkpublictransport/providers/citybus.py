"""Citybus provider using the official rt.data.gov.hk v2 APIs."""

from __future__ import annotations

import asyncio
import logging
import re
import time
from typing import Any

import aiohttp
from homeassistant.util import dt as dt_util

from ..const import (
    CTB_API_BASE,
    OPERATOR_CTB,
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
    normalize_direction,
    parse_hk_datetime,
)
from .base import BaseProvider

_LOGGER = logging.getLogger(__name__)

_DIRECTION_PATHS = {"O": "outbound", "I": "inbound"}
_STOP_ID_RE = re.compile(r"^\d{6}$")
_STOP_CONCURRENCY = 8


class CitybusProvider(BaseProvider):
    """Provider for Citybus (CTB)."""

    operator = OPERATOR_CTB
    name = "Citybus"

    def __init__(self, session: aiohttp.ClientSession) -> None:
        super().__init__(session)
        self._stops_cache: dict[str, tuple[float, StopInfo]] = {}
        self._route_stops_cache: dict[str, tuple[float, list[StopInfo]]] = {}

    async def _get_json(self, path: str) -> dict[str, Any] | None:
        url = f"{CTB_API_BASE}{path}"
        try:
            async with self.session.get(
                url, timeout=aiohttp.ClientTimeout(total=REQUEST_TIMEOUT)
            ) as resp:
                if resp.status != 200:
                    _LOGGER.warning("Citybus API %s returned %s", path, resp.status)
                    return None
                return await resp.json()
        except TimeoutError:
            _LOGGER.warning("Citybus API timeout: %s", path)
            raise
        except Exception as err:
            _LOGGER.error("Citybus API error %s: %s", path, err)
            return None

    async def get_routes(self) -> list[RouteInfo]:
        """Citybus has no usable full-route endpoint, so returns [].

        The official ``/route/CTB`` endpoint times out in practice; routes
        are resolved one at a time through :meth:`search_routes`.
        """
        return []

    async def search_routes(self, route_number: str) -> list[RouteInfo]:
        """Look up one Citybus route and probe both directions."""
        wanted = route_number.strip().upper()
        if not wanted:
            return []

        detail = await self._get_json(f"/route/CTB/{wanted}")
        if not detail or not isinstance(detail.get("data"), dict):
            return []

        data = detail["data"]
        route = str(data.get("route") or wanted)
        orig_en = data.get("orig_en")
        dest_en = data.get("dest_en")

        async def _load(direction: str) -> tuple[str, list[dict[str, Any]]]:
            path = _DIRECTION_PATHS[direction]
            payload = await self._get_json(f"/route-stop/CTB/{route}/{path}")
            stops = payload.get("data") if payload else None
            return direction, stops if isinstance(stops, list) else []

        results = await asyncio.gather(
            _load("O"), _load("I"), return_exceptions=True
        )

        routes: list[RouteInfo] = []
        for result in results:
            if isinstance(result, Exception):
                _LOGGER.warning("Citybus direction probe failed: %s", result)
                continue
            direction, stops = result
            if not stops:
                continue
            outbound = direction == "O"
            routes.append(
                RouteInfo(
                    operator=OPERATOR_CTB,
                    route=route,
                    direction=direction,
                    service_type="1",
                    origin=orig_en if outbound else dest_en,
                    destination=dest_en if outbound else orig_en,
                    bound=direction,
                    route_id=route,
                )
            )
        return routes

    async def _get_stop(self, stop_id: str) -> StopInfo | None:
        """Fetch and cache one Citybus stop (24h TTL)."""
        cached = self._stops_cache.get(stop_id)
        if cached and self._is_cache_valid(cached[0], STATIC_CACHE_TTL):
            return cached[1]

        payload = await self._get_json(f"/stop/{stop_id}")
        data = payload.get("data") if payload else None
        if not isinstance(data, dict):
            return cached[1] if cached else None

        stop = StopInfo(
            stop_id=str(data.get("stop") or stop_id),
            name_en=data.get("name_en"),
            name_tc=data.get("name_tc"),
            lat=float(data["lat"]) if data.get("lat") else None,
            long=float(data["long"]) if data.get("long") else None,
            operator=OPERATOR_CTB,
        )
        self._stops_cache[stop_id] = (time.monotonic(), stop)
        return stop

    async def get_stops_for_route(
        self,
        route: str,
        direction: str | None = None,
        service_type: str | None = None,
        route_id: str | None = None,
    ) -> list[StopInfo]:
        """Return ordered stops, resolving names concurrently."""
        if not direction:
            return []
        normalized = normalize_direction(direction) or "O"
        dir_path = _DIRECTION_PATHS.get(normalized, "outbound")
        cache_key = f"{route}:{dir_path}"

        cached = self._route_stops_cache.get(cache_key)
        if cached and self._is_cache_valid(cached[0], STATIC_CACHE_TTL):
            return cached[1]

        payload = await self._get_json(f"/route-stop/CTB/{route}/{dir_path}")
        rows = payload.get("data") if payload else None
        if not isinstance(rows, list):
            return cached[1] if cached else []

        ids = [str(row.get("stop")) for row in rows if row.get("stop")]
        semaphore = asyncio.Semaphore(_STOP_CONCURRENCY)

        async def _bounded(stop_id: str) -> StopInfo | None:
            async with semaphore:
                return await self._get_stop(stop_id)

        fetched = await asyncio.gather(
            *(_bounded(stop_id) for stop_id in ids), return_exceptions=True
        )

        stops: list[StopInfo] = []
        for stop_id, result in zip(ids, fetched, strict=True):
            if isinstance(result, Exception):
                _LOGGER.warning("Citybus stop lookup failed for %s: %s", stop_id, result)
                stops.append(StopInfo(stop_id=stop_id, name_en=None, operator=OPERATOR_CTB))
            elif result is None:
                stops.append(StopInfo(stop_id=stop_id, name_en=None, operator=OPERATOR_CTB))
            else:
                stops.append(result)

        self._route_stops_cache[cache_key] = (time.monotonic(), stops)
        return stops

    async def search_stops(self, keyword: str) -> list[StopInfo]:
        """Search cached stops; accept a 6-digit stop ID for direct lookup."""
        keyword = keyword.strip()
        if not keyword:
            return []
        keyword_upper = keyword.upper()

        results: list[StopInfo] = []
        seen: set[str] = set()
        for _, stop in self._stops_cache.values():
            if stop.stop_id in seen:
                continue
            if stop.stop_id == keyword or (stop.name_en and keyword_upper in stop.name_en.upper()):
                results.append(stop)
                seen.add(stop.stop_id)

        if _STOP_ID_RE.match(keyword) and keyword not in seen:
            stop = await self._get_stop(keyword)
            if stop is not None:
                results.insert(0, stop)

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
        """Fetch ETA for one Citybus stop + route."""
        now = dt_util.now()
        try:
            payload = await self._get_json(f"/eta/CTB/{stop_id}/{route}")
        except TimeoutError:
            return EtaResult(
                operator=OPERATOR_CTB,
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
                operator=OPERATOR_CTB,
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

        wanted_dir = normalize_direction(direction)
        rows = payload.get("data") or []
        arrivals: list[Arrival] = []
        for item in rows:
            item_dir = normalize_direction(item.get("dir"))
            if wanted_dir and item_dir and item_dir != wanted_dir:
                continue
            eta_dt = parse_hk_datetime(item.get("eta"))
            rmk = item.get("rmk_en") or ""
            arrivals.append(
                Arrival(
                    eta=eta_dt,
                    minutes_away=calculate_minutes_away(eta_dt, now),
                    destination=item.get("dest_en") or destination,
                    is_scheduled="scheduled" in rmk.lower(),
                    remark=rmk or None,
                    eta_seq=item.get("eta_seq"),
                )
            )

        arrivals.sort(key=arrival_sort_key)

        return EtaResult(
            operator=OPERATOR_CTB,
            route=route,
            direction=direction,
            service_type=service_type or "1",
            destination=destination or (arrivals[0].destination if arrivals else None),
            stop_id=stop_id,
            stop_name=stop_name,
            stop_seq=stop_seq,
            upcoming_arrivals=arrivals,
            status_reason=STATUS_OK if arrivals else STATUS_NO_SERVICE,
            data_source="live",
            last_updated=now,
        )
