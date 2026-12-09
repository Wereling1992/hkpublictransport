"""DataUpdateCoordinator for HK Public Transport."""

from __future__ import annotations

import dataclasses
import logging
from datetime import datetime, timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .const import (
    CONF_ROUTE_ID,
    CONF_SCAN_INTERVAL,
    DEFAULT_SCAN_INTERVAL_SECONDS,
    DOMAIN,
    ETA_CACHE_TTL,
    MAX_SCAN_INTERVAL_SECONDS,
    MIN_SCAN_INTERVAL_SECONDS,
    STATUS_CACHED,
    STATUS_OK,
)
from .models import EtaResult
from .providers import ProviderHub

_LOGGER = logging.getLogger(__name__)


class HkBusEtaCoordinator(DataUpdateCoordinator[EtaResult]):
    """Coordinator that fetches ETA for one monitored target."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        hub: ProviderHub,
    ) -> None:
        self.entry = entry
        self.hub = hub
        self._last_good: EtaResult | None = None
        self._last_good_ts: datetime | None = None

        super().__init__(
            hass,
            _LOGGER,
            name=f"{DOMAIN}_{entry.entry_id}",
            update_interval=self._scan_interval(),
        )

    def _scan_interval(self) -> timedelta:
        """Return the configured polling interval, clamped to 30-300 seconds."""
        raw = self.entry.options.get(
            CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL_SECONDS
        )
        try:
            seconds = int(raw)
        except (TypeError, ValueError):
            seconds = DEFAULT_SCAN_INTERVAL_SECONDS
        seconds = max(MIN_SCAN_INTERVAL_SECONDS, min(MAX_SCAN_INTERVAL_SECONDS, seconds))
        return timedelta(seconds=seconds)

    @property
    def config(self) -> dict[str, Any]:
        return self.entry.data

    def _cached_result(self) -> EtaResult | None:
        """Return an immutable copy of the last good result marked as cached."""
        if self._last_good is None:
            return None
        return dataclasses.replace(
            self._last_good,
            status_reason=STATUS_CACHED,
            data_source="cache",
        )

    async def _async_update_data(self) -> EtaResult:
        """Fetch latest ETA from the appropriate provider."""
        cfg = self.config
        operator = cfg.get("operator", "kmb")
        route = cfg["route"]
        stop_id = cfg["stop_id"]
        direction = cfg.get("direction")
        service_type = cfg.get("service_type", "1")
        stop_name = cfg.get("stop_name")
        destination = cfg.get("destination")
        stop_seq = cfg.get("stop_seq")
        route_id = cfg.get(CONF_ROUTE_ID)

        try:
            result = await self.hub.fetch_eta(
                operator=operator,
                stop_id=stop_id,
                route=route,
                direction=direction,
                service_type=service_type,
                stop_name=stop_name,
                destination=destination,
                stop_seq=stop_seq,
                route_id=route_id,
            )
        except Exception as err:
            _LOGGER.warning("ETA update failed for %s %s: %s", route, stop_id, err)
            cached = self._cached_result()
            if cached is not None:
                return cached
            raise UpdateFailed(f"Error fetching ETA: {err}") from err

        if result.status_reason in (STATUS_OK, "no_service"):
            self._last_good = result
            self._last_good_ts = dt_util.now()
        elif self._last_good is not None and self._last_good_ts is not None:
            age = dt_util.now() - self._last_good_ts
            if age < ETA_CACHE_TTL * 2:
                cached = self._cached_result()
                if cached is not None:
                    return cached

        return result
