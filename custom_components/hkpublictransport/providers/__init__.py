"""Provider aggregator for HK Public Transport."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

import aiohttp

from ..const import OPERATOR_CTB, OPERATOR_KMB, OPERATOR_LWB, OPERATOR_NLB
from ..models import EtaResult, RouteInfo, StopInfo
from .base import BaseProvider
from .citybus import CitybusProvider
from .kmb_lwb import KmbLwbProvider
from .nlb import NlbProvider

_LOGGER = logging.getLogger(__name__)

_OPERATOR_LABELS = {
    OPERATOR_KMB: "KMB",
    OPERATOR_CTB: "CTB",
    OPERATOR_NLB: "NLB",
}


class ProviderHub:
    """Aggregates multiple operator providers and provides unified search."""

    def __init__(self, session: aiohttp.ClientSession) -> None:
        self.session = session
        self.providers: dict[str, BaseProvider] = {
            OPERATOR_KMB: KmbLwbProvider(session),
            OPERATOR_CTB: CitybusProvider(session),
            OPERATOR_NLB: NlbProvider(session),
        }

    def get_provider(self, operator: str) -> BaseProvider | None:
        """Return the provider for an operator.

        ``lwb`` is kept as a legacy alias of ``kmb`` so config entries
        created before the operator merge keep working.
        """
        key = operator.lower()
        if key == OPERATOR_LWB:
            key = OPERATOR_KMB
        return self.providers.get(key)

    @staticmethod
    def _label(operator: str, route: RouteInfo) -> str:
        prefix = _OPERATOR_LABELS.get(operator, operator.upper())
        destination = route.destination or "?"
        direction = route.direction or ""
        return f"{prefix} {route.route} → {destination} ({direction})"

    async def search_routes(self, route_number: str) -> list[dict[str, Any]]:
        """Search routes across all providers concurrently."""
        route_number = route_number.strip().upper()
        if not route_number:
            return []

        targets: list[tuple[str, BaseProvider]] = list(self.providers.items())

        results = await asyncio.gather(
            *(provider.search_routes(route_number) for _, provider in targets),
            return_exceptions=True,
        )

        options: list[dict[str, Any]] = []
        for (op, _provider), found in zip(targets, results, strict=True):
            if isinstance(found, Exception):
                _LOGGER.warning("Route search failed for %s: %s", op, found)
                continue
            for r in found:
                options.append(
                    {
                        "operator": r.operator,
                        "route": r.route,
                        "direction": r.direction,
                        "service_type": r.service_type,
                        "origin": r.origin,
                        "destination": r.destination,
                        "route_id": r.route_id,
                        "label": self._label(r.operator, r),
                    }
                )
        return options

    async def search_stops(self, keyword: str) -> list[dict[str, Any]]:
        """Search stops across providers, tagging the operator."""
        keyword = keyword.strip()
        if not keyword:
            return []

        targets: list[BaseProvider] = list(self.providers.values())
        results = await asyncio.gather(
            *(provider.search_stops(keyword) for provider in targets),
            return_exceptions=True,
        )

        options: list[dict[str, Any]] = []
        for provider, found in zip(targets, results, strict=True):
            if isinstance(found, Exception):
                _LOGGER.warning("Stop search failed for %s: %s", provider.name, found)
                continue
            op = provider.operator
            prefix = _OPERATOR_LABELS.get(op, op.upper())
            for stop in found:
                location = getattr(stop, "location", None)
                detail = getattr(stop, "detail", None)
                label = stop.name_en or stop.stop_id
                if location and location != label:
                    label = f"{label} @ {location}"
                if detail:
                    label = f"{label} ({detail})"
                options.append(
                    {
                        "operator": op,
                        "stop_id": stop.stop_id,
                        "name_en": stop.name_en,
                        "location": location,
                        "detail": detail,
                        "label": f"[{prefix}] {label} ({stop.stop_id})",
                    }
                )
        return options

    async def get_routes_for_stop(
        self, operator: str, stop_id: str
    ) -> list[dict[str, Any]]:
        """Return Config Flow options for routes serving a stop."""
        provider = self.get_provider(operator)
        if provider is None:
            return []
        try:
            routes = await provider.get_routes_for_stop(stop_id)
        except Exception as err:
            _LOGGER.warning("Reverse route lookup failed for %s %s: %s", operator, stop_id, err)
            return []
        return [
            {
                "operator": r.operator,
                "route": r.route,
                "direction": r.direction,
                "service_type": r.service_type,
                "origin": r.origin,
                "destination": r.destination,
                "route_id": r.route_id,
                "label": self._label(r.operator, r),
            }
            for r in routes
        ]

    async def get_stops_for_route(
        self,
        operator: str,
        route: str,
        direction: str | None,
        service_type: str | None,
        route_id: str | None = None,
    ) -> list[StopInfo]:
        provider = self.get_provider(operator)
        if provider is None:
            return []
        return await provider.get_stops_for_route(
            route, direction, service_type, route_id=route_id
        )

    async def fetch_eta(
        self,
        operator: str,
        stop_id: str,
        route: str,
        direction: str | None = None,
        service_type: str | None = None,
        stop_name: str | None = None,
        destination: str | None = None,
        stop_seq: int | None = None,
        route_id: str | None = None,
    ) -> EtaResult:
        provider = self.get_provider(operator)
        if not provider:
            return EtaResult(
                operator=operator,
                route=route,
                direction=direction,
                service_type=service_type,
                destination=destination,
                stop_id=stop_id,
                stop_name=stop_name,
                stop_seq=stop_seq,
                status_reason="api_error",
                data_source="error",
            )
        return await provider.fetch_eta(
            stop_id=stop_id,
            route=route,
            direction=direction,
            service_type=service_type,
            stop_name=stop_name,
            destination=destination,
            stop_seq=stop_seq,
            route_id=route_id,
        )
