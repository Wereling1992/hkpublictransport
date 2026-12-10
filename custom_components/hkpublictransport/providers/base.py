"""Abstract base provider for bus operators."""

from __future__ import annotations

import time
from abc import ABC, abstractmethod
from collections.abc import Iterable
from datetime import timedelta

import aiohttp

from ..models import EtaResult, RouteInfo, StopInfo


class BaseProvider(ABC):
    """Base class for operator-specific providers."""

    operator: str
    name: str

    def __init__(self, session: aiohttp.ClientSession) -> None:
        self.session = session

    @staticmethod
    def _is_cache_valid(ts: float | None, ttl: timedelta) -> bool:
        """Return True when a monotonic timestamp is still inside its TTL."""
        if ts is None:
            return False
        return (time.monotonic() - ts) < ttl.total_seconds()

    @abstractmethod
    async def get_routes(self) -> list[RouteInfo]:
        """Return list of routes for this operator."""

    async def search_routes(self, route_number: str) -> list[RouteInfo]:
        """Return routes matching a route number.

        Default implementation filters :meth:`get_routes`; operators with a
        cheaper single-route endpoint may override this.
        """
        wanted = route_number.strip().upper()
        if not wanted:
            return []
        return [r for r in await self.get_routes() if r.route.upper() == wanted]

    async def get_routes_for_stop(
        self, stop_id: str, *, fast: bool = False
    ) -> list[RouteInfo]:
        """Return routes serving a stop.

        ``fast`` asks for a single attempt with no retries and no expensive
        fallback, which is what interactive previews need: a stalled picker is
        worse than a missing route list.
        """
        return []

    @abstractmethod
    async def get_stops_for_route(
        self,
        route: str,
        direction: str | None = None,
        service_type: str | None = None,
        route_id: str | None = None,
    ) -> list[StopInfo]:
        """Return ordered stops for a route."""

    @abstractmethod
    async def search_stops(self, keyword: str) -> list[StopInfo]:
        """Search stops by name or stop_id keyword."""

    async def get_stop_names(self, stop_ids: Iterable[str]) -> dict[str, str]:
        """Resolve English stop names for several stop IDs at once.

        Operators without a cheap per-stop lookup keep the default: no names.
        """
        return {}

    @abstractmethod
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
        """Fetch real-time ETA for a specific stop + route."""

    async def close(self) -> None:
        """Optional cleanup hook for providers holding extra resources."""
        return None
