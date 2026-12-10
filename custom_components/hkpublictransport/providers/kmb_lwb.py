"""KMB and LWB provider using official data.etabus.gov.hk APIs."""

from __future__ import annotations

import asyncio
import logging
import re
import time
from collections.abc import Iterable
from dataclasses import replace
from datetime import timedelta
from typing import Any

import aiohttp
from homeassistant.util import dt as dt_util

from ..const import (
    KMB_API_BASE,
    OPERATOR_KMB,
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

# The upstream API is fronted by an Azure WAF that intermittently blocks
# requests with 403/429; those are worth retrying with backoff.
_RETRYABLE_STATUS = frozenset({403, 429, 500, 502, 503, 504})
_RETRY_ATTEMPTS = 3
_RETRY_BASE_DELAY = 1.5

# The full ``/stop`` export is ~1 MB and is the payload the WAF blocks most
# often, so it gets fewer attempts than the small endpoints.
_STOPS_LIST_ATTEMPTS = 2

# A per-stop ``/stop/{stop_id}`` lookup is a few hundred bytes and answers
# reliably, so it is the preferred way to resolve a stop name.
_STOP_FETCH_ATTEMPTS = 2
_STOP_FETCH_MISS_TTL = timedelta(minutes=5)

# After a failed full stop list load, wait this long before trying again so a
# single config flow cannot trigger one blocked download per stop. The real
# block lasts well under a minute, so the window stays short.
_STOPS_LIST_RETRY_DELAY = timedelta(seconds=90)

_STOP_FETCH_CONCURRENCY = 5

# Every KMB/LWB stop ID is 16 hexadecimal characters.
_STOP_ID_PATTERN = re.compile(r"^[0-9A-F]{16}$")


class KmbLwbProvider(BaseProvider):
    """Provider for Kowloon Motor Bus and Long Win Bus."""

    operator = OPERATOR_KMB
    name = "KMB / LWB"

    def __init__(self, session: aiohttp.ClientSession) -> None:
        super().__init__(session)
        self._routes_cache: list[RouteInfo] | None = None
        self._routes_cache_ts: float | None = None
        self._stops_cache: dict[str, StopInfo] = {}
        self._stops_cache_ts: float | None = None
        self._route_stops_cache: dict[str, tuple[float, list[StopInfo]]] = {}
        self._stop_route_index: dict[str, list[RouteInfo]] | None = None
        self._stop_route_index_ts: float | None = None
        self._stop_eta_cache: dict[str, tuple[float, list[RouteInfo]]] = {}
        self._stop_fetch_misses: dict[str, float] = {}
        self._stops_list_blocked_until: float | None = None

    async def _get_json(
        self, path: str, *, attempts: int = _RETRY_ATTEMPTS
    ) -> dict[str, Any] | None:
        """Fetch JSON, retrying transient blocks (403/429/5xx) with backoff.

        The upstream API sits behind an Azure WAF that intermittently blocks
        large payloads with HTTP 403; those are worth retrying rather than
        treating as "no data".
        """
        url = f"{KMB_API_BASE}{path}"
        last_status: int | None = None
        for attempt in range(attempts):
            try:
                async with self.session.get(
                    url, timeout=aiohttp.ClientTimeout(total=REQUEST_TIMEOUT)
                ) as resp:
                    if resp.status == 200:
                        return await resp.json()
                    last_status = resp.status
                    if resp.status not in _RETRYABLE_STATUS:
                        _LOGGER.warning("KMB API %s returned %s", path, resp.status)
                        return None
                    _LOGGER.warning(
                        "KMB API %s returned %s (attempt %s/%s), retrying",
                        path,
                        resp.status,
                        attempt + 1,
                        attempts,
                    )
            except TimeoutError:
                _LOGGER.warning("KMB API timeout: %s", path)
                raise
            except Exception as err:
                _LOGGER.error("KMB API error %s: %s", path, err)
                return None

            # Do not wait after the final attempt; nobody would use the result.
            if attempt < attempts - 1:
                await asyncio.sleep(_RETRY_BASE_DELAY * (2**attempt))

        _LOGGER.warning(
            "KMB API %s failed after %s attempts (last status %s)",
            path,
            attempts,
            last_status,
        )
        return None

    async def get_routes(self) -> list[RouteInfo]:
        """Fetch all KMB/LWB routes (24h TTL with stale fallback)."""
        if self._routes_cache is not None and self._is_cache_valid(
            self._routes_cache_ts, STATIC_CACHE_TTL
        ):
            return self._routes_cache

        data = await self._get_json("/route/")
        if not data or "data" not in data:
            if self._routes_cache is not None:
                _LOGGER.warning("KMB route refresh failed; using stale cache")
                return self._routes_cache
            return []

        routes: list[RouteInfo] = []
        for item in data["data"]:
            # The KMB API serves KMB and LWB routes together and always
            # reports "co": "KMB", so there is no way to tell them apart.
            # Everything is therefore labelled under the shared KMB operator.
            routes.append(
                RouteInfo(
                    operator=OPERATOR_KMB,
                    route=item.get("route", ""),
                    direction=item.get("bound"),  # "O" or "I"
                    service_type=str(item.get("service_type", "1")),
                    origin=item.get("orig_en"),
                    destination=item.get("dest_en"),
                    bound=item.get("bound"),
                )
            )
        self._routes_cache = routes
        self._routes_cache_ts = time.monotonic()
        return routes

    async def _load_all_stops(self) -> dict[str, StopInfo]:
        """Load the full stop list into cache (24h TTL with stale fallback).

        The full export is the payload the WAF blocks most often, so a failed
        load is remembered for a few minutes. Without that guard a single
        config flow would retry the 1 MB download once per stop.
        """
        if self._stops_cache and self._is_cache_valid(
            self._stops_cache_ts, STATIC_CACHE_TTL
        ):
            return self._stops_cache

        if (
            self._stops_list_blocked_until is not None
            and time.monotonic() < self._stops_list_blocked_until
        ):
            return self._stops_cache

        data = await self._get_json("/stop", attempts=_STOPS_LIST_ATTEMPTS)
        if not data or "data" not in data:
            self._stops_list_blocked_until = (
                time.monotonic() + _STOPS_LIST_RETRY_DELAY.total_seconds()
            )
            if self._stops_cache:
                _LOGGER.warning("KMB stop refresh failed; using stale cache")
            else:
                _LOGGER.warning(
                    "KMB stop list unavailable; falling back to per-stop lookups"
                )
            return self._stops_cache

        for item in data["data"]:
            stop_id = item.get("stop")
            if not stop_id:
                continue
            self._stops_cache[stop_id] = StopInfo(
                stop_id=stop_id,
                name_en=item.get("name_en"),
                name_tc=item.get("name_tc"),
                lat=float(item["lat"]) if item.get("lat") else None,
                long=float(item["long"]) if item.get("long") else None,
                operator=OPERATOR_KMB,
            )
        self._stops_cache_ts = time.monotonic()
        self._stops_list_blocked_until = None
        return self._stops_cache

    async def _fetch_stop(self, stop_id: str) -> StopInfo | None:
        """Fetch one stop from the small ``/stop/{stop_id}`` endpoint.

        That payload is a few hundred bytes and answers reliably, unlike the
        ~1 MB full export, so it is the preferred way to resolve a stop name.
        Misses are cached briefly to avoid hammering an invalid ID.
        """
        cached = self._stops_cache.get(stop_id)
        if cached is not None:
            return cached

        miss_ts = self._stop_fetch_misses.get(stop_id)
        if miss_ts is not None and self._is_cache_valid(
            miss_ts, _STOP_FETCH_MISS_TTL
        ):
            return None

        data = await self._get_json(
            f"/stop/{stop_id}", attempts=_STOP_FETCH_ATTEMPTS
        )
        if data is None:
            # A blocked or timed-out request says nothing about the stop; it
            # must not be remembered as a miss or a temporary WAF block would
            # hide the name for the whole miss-cache window.
            return None

        item = data.get("data")
        if isinstance(item, list):
            item = item[0] if item else None
        if not item or not item.get("stop"):
            self._stop_fetch_misses[stop_id] = time.monotonic()
            return None

        stop = StopInfo(
            stop_id=item["stop"],
            name_en=item.get("name_en"),
            name_tc=item.get("name_tc"),
            lat=float(item["lat"]) if item.get("lat") else None,
            long=float(item["long"]) if item.get("long") else None,
            operator=OPERATOR_KMB,
        )
        self._stops_cache[stop_id] = stop
        self._stop_fetch_misses.pop(stop_id, None)
        return stop

    async def get_stops_for_route(
        self,
        route: str,
        direction: str | None = None,
        service_type: str | None = None,
        route_id: str | None = None,
    ) -> list[StopInfo]:
        """Return ordered stops for a route + direction + service_type.

        direction should be "O"/"I" or "outbound"/"inbound".
        """
        if not direction:
            return []

        normalized = normalize_direction(direction) or "O"
        dir_path = _DIRECTION_PATHS.get(normalized, "outbound")
        st = service_type or "1"
        cache_key = f"{route}:{dir_path}:{st}"

        cached = self._route_stops_cache.get(cache_key)
        if cached and self._is_cache_valid(cached[0], STATIC_CACHE_TTL):
            return cached[1]

        data = await self._get_json(f"/route-stop/{route}/{dir_path}/{st}")
        if not data or "data" not in data:
            if cached:
                _LOGGER.warning("KMB route-stop refresh failed; using stale cache")
                return cached[1]
            return []

        # Enrich with stop names. The full stop list is the payload the WAF
        # blocks most often, so remaining names are resolved one stop at a
        # time and callers always receive named stops.
        if not self._stops_cache or not self._is_cache_valid(
            self._stops_cache_ts, STATIC_CACHE_TTL
        ):
            await self._load_all_stops()

        stops: list[StopInfo] = []
        for item in data["data"]:
            stop_id = item.get("stop")
            if not stop_id:
                continue
            stop_info = self._stops_cache.get(stop_id)
            if stop_info is None:
                stop_info = StopInfo(stop_id=stop_id, name_en=None, operator=OPERATOR_KMB)
            stops.append(stop_info)

        missing = [s.stop_id for s in stops if not s.name_en]
        if missing:
            names = await self.get_stop_names(missing)
            if names:
                stops = [
                    replace(s, name_en=names[s.stop_id]) if s.stop_id in names else s
                    for s in stops
                ]

        self._route_stops_cache[cache_key] = (time.monotonic(), stops)
        return stops

    async def _build_stop_route_index(self) -> dict[str, list[RouteInfo]]:
        """Build and cache a stop_id -> [RouteInfo] reverse index (24h TTL).

        This relies on the full ``/route-stop`` export, which is a ~3 MB
        payload the upstream WAF frequently blocks. It is only used as a
        fallback; :meth:`get_routes_for_stop` prefers the small per-stop
        ``/stop-eta/{stop_id}`` endpoint.
        """
        if self._stop_route_index is not None and self._is_cache_valid(
            self._stop_route_index_ts, STATIC_CACHE_TTL
        ):
            return self._stop_route_index

        routes = await self.get_routes()
        data = await self._get_json("/route-stop")
        if not routes or not data or "data" not in data:
            if self._stop_route_index is not None:
                _LOGGER.warning("KMB reverse index refresh failed; using stale cache")
                return self._stop_route_index
            return {}

        route_lookup: dict[tuple[str, str, str], RouteInfo] = {}
        for route in routes:
            key = (route.route, route.bound or route.direction or "", route.service_type or "1")
            route_lookup.setdefault(key, route)

        index: dict[str, list[RouteInfo]] = {}
        seen: dict[str, set[tuple[str, str, str]]] = {}
        for item in data["data"]:
            stop_id = item.get("stop")
            if not stop_id:
                continue
            bound = item.get("bound") or ""
            service_type = str(item.get("service_type", "1"))
            base = route_lookup.get((item.get("route", ""), bound, service_type))
            if base is None:
                base = RouteInfo(
                    operator=OPERATOR_KMB,
                    route=item.get("route", ""),
                    direction=bound or None,
                    service_type=service_type,
                    origin=None,
                    destination=None,
                    bound=bound or None,
                )
            dedupe_key = (base.route, base.direction or "", base.service_type or "1")
            if dedupe_key in seen.setdefault(stop_id, set()):
                continue
            seen[stop_id].add(dedupe_key)
            index.setdefault(stop_id, []).append(base)

        self._stop_route_index = index
        self._stop_route_index_ts = time.monotonic()
        return index

    async def _routes_for_stop_via_stop_eta(
        self, stop_id: str, *, attempts: int = _RETRY_ATTEMPTS
    ) -> list[RouteInfo] | None:
        """Look up routes serving a stop via ``/stop-eta/{stop_id}``.

        Returns ``None`` when the endpoint could not be read, so the caller
        can fall back to the full reverse index.
        """
        cached = self._stop_eta_cache.get(stop_id)
        if cached and self._is_cache_valid(cached[0], STATIC_CACHE_TTL):
            return list(cached[1])

        data = await self._get_json(f"/stop-eta/{stop_id}", attempts=attempts)
        if data is None or "data" not in data:
            return None

        rows = data.get("data") or []
        routes = await self.get_routes()
        lookup: dict[tuple[str, str, str], RouteInfo] = {}
        for route in routes:
            key = (
                route.route,
                route.bound or route.direction or "",
                route.service_type or "1",
            )
            lookup.setdefault(key, route)

        results: list[RouteInfo] = []
        seen: set[tuple[str, str, str]] = set()
        for item in rows:
            route_no = item.get("route")
            if not route_no:
                continue
            bound = normalize_direction(item.get("dir"))
            service_type = str(item.get("service_type", "1"))
            base = lookup.get((route_no, bound or "", service_type))
            if base is None:
                base = RouteInfo(
                    operator=OPERATOR_KMB,
                    route=route_no,
                    direction=bound,
                    service_type=service_type,
                    origin=None,
                    destination=item.get("dest_en"),
                    bound=bound,
                )
            key = (base.route, base.direction or "", base.service_type or "1")
            if key in seen:
                continue
            seen.add(key)
            results.append(base)

        self._stop_eta_cache[stop_id] = (time.monotonic(), list(results))
        return list(results)

    async def get_routes_for_stop(
        self, stop_id: str, *, fast: bool = False
    ) -> list[RouteInfo]:
        """Return every KMB/LWB route serving a stop.

        Prefers the small per-stop endpoint; falls back to the full
        ``/route-stop`` reverse index when that fails. In ``fast`` mode there
        is one attempt and no fallback download, for interactive previews.
        """
        routes = await self._routes_for_stop_via_stop_eta(
            stop_id, attempts=1 if fast else _RETRY_ATTEMPTS
        )
        if routes is not None:
            return routes

        if fast:
            return []

        _LOGGER.warning(
            "KMB per-stop lookup failed for %s, falling back to full route index",
            stop_id,
        )
        index = await self._build_stop_route_index()
        return list(index.get(stop_id, []))

    async def search_routes(self, route_number: str) -> list[RouteInfo]:
        """Return KMB/LWB routes matching the route number."""
        wanted = route_number.strip().upper()
        if not wanted:
            return []
        return [r for r in await self.get_routes() if r.route.upper() == wanted]

    async def search_stops(self, keyword: str) -> list[StopInfo]:
        """Search stops by English name keyword or exact stop_id."""
        keyword_upper = keyword.strip().upper()
        if not keyword_upper:
            return []

        # A bare 16-hex stop ID is resolved with the tiny per-stop endpoint
        # instead of pulling the ~1 MB full stop list.
        if _STOP_ID_PATTERN.match(keyword_upper):
            stop = await self._fetch_stop(keyword_upper)
            if stop is not None:
                return [stop]

        await self._load_all_stops()

        results: list[StopInfo] = []
        for stop in self._stops_cache.values():
            if stop.stop_id.upper() == keyword_upper:
                results.append(stop)
                continue
            if stop.name_en and keyword_upper in stop.name_en.upper():
                results.append(stop)
        return results[:30]  # limit for UI

    async def get_stop_name(self, stop_id: str) -> str | None:
        """Return English stop name."""
        stop = await self._fetch_stop(stop_id)
        if stop is None and stop_id not in self._stops_cache:
            await self._load_all_stops()
            stop = self._stops_cache.get(stop_id)
        return stop.name_en if stop else None

    async def get_stop_names(self, stop_ids: Iterable[str]) -> dict[str, str]:
        """Resolve English names for several stops with bounded concurrency.

        Uses the small per-stop endpoint so a blocked full stop list does not
        cost one multi-second retry per stop. Gives up after the first batch
        that resolves nothing, so a blocked endpoint is not hammered.
        """
        wanted = [stop_id for stop_id in dict.fromkeys(stop_ids) if stop_id]
        if not wanted:
            return {}

        names: dict[str, str] = {}
        for start in range(0, len(wanted), _STOP_FETCH_CONCURRENCY):
            batch = wanted[start : start + _STOP_FETCH_CONCURRENCY]
            results = await asyncio.gather(
                *(self._resolve_stop_name(stop_id) for stop_id in batch)
            )
            hits = 0
            for stop_id, name in results:
                if name:
                    names[stop_id] = name
                    hits += 1
            if hits == 0 and start == 0:
                _LOGGER.warning(
                    "KMB per-stop lookups failing; showing stop IDs instead of names"
                )
                break
        return names

    async def _resolve_stop_name(self, stop_id: str) -> tuple[str, str | None]:
        """Return ``(stop_id, name)`` for one stop, never raising."""
        stop = await self._fetch_stop(stop_id)
        return stop_id, (stop.name_en if stop else None)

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
        """Fetch ETA for stop + route + service_type, filtering by direction."""
        st = service_type or "1"
        now = dt_util.now()

        try:
            data = await self._get_json(f"/eta/{stop_id}/{route}/{st}")
        except TimeoutError:
            return EtaResult(
                operator=self.operator,
                route=route,
                direction=direction,
                service_type=st,
                destination=destination,
                stop_id=stop_id,
                stop_name=stop_name,
                stop_seq=stop_seq,
                status_reason=STATUS_API_TIMEOUT,
                data_source="error",
                last_updated=now,
            )

        if data is None:
            return EtaResult(
                operator=self.operator,
                route=route,
                direction=direction,
                service_type=st,
                destination=destination,
                stop_id=stop_id,
                stop_name=stop_name,
                stop_seq=stop_seq,
                status_reason=STATUS_API_ERROR,
                data_source="error",
                last_updated=now,
            )

        wanted_dir = normalize_direction(direction)
        arrivals: list[Arrival] = []
        raw_list = data.get("data") or []

        for item in raw_list:
            item_dir = normalize_direction(item.get("dir") or item.get("bound"))
            if wanted_dir and item_dir and item_dir != wanted_dir:
                continue

            eta_dt = parse_hk_datetime(item.get("eta"))
            minutes = calculate_minutes_away(eta_dt, now)
            rmk = item.get("rmk_en") or item.get("rmk_tc") or ""
            is_scheduled = "scheduled" in rmk.lower() or "原定" in rmk

            arrivals.append(
                Arrival(
                    eta=eta_dt,
                    minutes_away=minutes,
                    destination=item.get("dest_en") or destination,
                    is_scheduled=is_scheduled,
                    remark=rmk or None,
                    eta_seq=item.get("eta_seq"),
                )
            )

        arrivals.sort(key=arrival_sort_key)

        status = STATUS_OK if arrivals else STATUS_NO_SERVICE

        return EtaResult(
            operator=self.operator,
            route=route,
            direction=direction,
            service_type=st,
            destination=destination or (arrivals[0].destination if arrivals else None),
            stop_id=stop_id,
            stop_name=stop_name,
            stop_seq=stop_seq,
            upcoming_arrivals=arrivals,
            status_reason=status,
            data_source="live",
            last_updated=now,
        )
