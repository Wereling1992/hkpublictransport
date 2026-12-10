"""Provider aggregator for HK Public Transport."""

from __future__ import annotations

import asyncio
import logging
from collections import Counter
from typing import Any

import aiohttp

from ..const import OPERATOR_CTB, OPERATOR_KMB, OPERATOR_LWB, OPERATOR_NLB
from ..models import EtaResult, StopInfo
from ..utils import title_case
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


def _short_label(option: dict[str, Any]) -> str:
    """Return the plain ``OPERATOR route → destination (direction)`` label."""
    operator = option["operator"]
    prefix = _OPERATOR_LABELS.get(operator, operator.upper())
    destination = title_case(option.get("destination")) or "?"
    direction = option.get("direction") or ""
    return f"{prefix} {option['route']} → {destination} ({direction})"


def _type_text(option: dict[str, Any]) -> str:
    """Return the service type of an option as display text."""
    return str(option.get("service_type") or "?")


def _assign_labels(options: list[dict[str, Any]]) -> None:
    """Set ``label`` on route options, adding context only where they collide.

    A route that runs once in each direction keeps its short label. Routes
    sharing the same number, direction and destination (different service
    types, e.g. KMB 98D) get their origin and service type so the choices in
    the picker are actually distinguishable.
    """
    shorts = [_short_label(option) for option in options]
    counts = Counter(shorts)

    labels: list[str] = []
    for option, short in zip(options, shorts, strict=True):
        if counts[short] == 1:
            labels.append(short)
            continue

        group = [
            candidate
            for candidate, candidate_short in zip(options, shorts, strict=True)
            if candidate_short == short
        ]
        origins = {candidate.get("origin") or "" for candidate in group}
        if len(origins) > 1:
            prefix = _OPERATOR_LABELS.get(
                option["operator"], option["operator"].upper()
            )
            labels.append(
                f"{prefix} {option['route']} "
                f"{title_case(option.get('origin')) or '?'} → "
                f"{title_case(option.get('destination')) or '?'} "
                f"({option.get('direction') or ''} · type {_type_text(option)})"
            )
        else:
            labels.append(f"{short} · type {_type_text(option)}")

    # Anything still identical is told apart by its route id when there is one.
    label_counts = Counter(labels)
    for option, label in zip(options, labels, strict=True):
        if label_counts[label] > 1 and option.get("route_id"):
            label = f"{label} · {option['route_id']}"
        option["label"] = label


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
                    }
                )
        _assign_labels(options)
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
                label = title_case(stop.name_en) or stop.stop_id
                if location and title_case(location) != label:
                    label = f"{label} @ {title_case(location)}"
                if detail:
                    label = f"{label} ({title_case(detail)})"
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
        self, operator: str, stop_id: str, *, fast: bool = False
    ) -> list[dict[str, Any]]:
        """Return Config Flow options for routes serving a stop."""
        provider = self.get_provider(operator)
        if provider is None:
            return []
        try:
            routes = await provider.get_routes_for_stop(stop_id, fast=fast)
        except Exception as err:
            _LOGGER.warning("Reverse route lookup failed for %s %s: %s", operator, stop_id, err)
            return []
        options = [
            {
                "operator": r.operator,
                "route": r.route,
                "direction": r.direction,
                "service_type": r.service_type,
                "origin": r.origin,
                "destination": r.destination,
                "route_id": r.route_id,
            }
            for r in routes
        ]
        _assign_labels(options)
        return options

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
