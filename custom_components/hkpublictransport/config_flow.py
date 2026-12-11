"""Config flow for HK Public Transport."""

from __future__ import annotations

import asyncio
import logging
import re
from copy import deepcopy
from typing import Any

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.data_entry_flow import FlowResult
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .const import (
    BUS_ROUTE_PREFIX,
    CITYBUS_ROUTE_HINT,
    CONF_SCAN_INTERVAL,
    DEFAULT_SCAN_INTERVAL_SECONDS,
    DOMAIN,
    MAX_SCAN_INTERVAL_SECONDS,
    MIN_SCAN_INTERVAL_SECONDS,
    OPERATOR_CTB,
    STOP_PREVIEW_BUDGET,
    STOP_PREVIEW_CONCURRENCY,
    STOP_PREVIEW_MAX_ROUTES,
    STOP_PREVIEW_STOP_TIMEOUT,
)
from .models import StopInfo, service_type_suffix
from .providers import ProviderHub
from .utils import title_case

_LOGGER = logging.getLogger(__name__)

STEP_USER_MENU = "user"
STEP_ROUTE = "route"
STEP_ROUTE_SELECT = "route_select"
STEP_STOP_SELECT = "stop_select"
STEP_STOP = "stop"
STEP_STOP_MATCH = "stop_match"
STEP_STOP_ROUTE_SELECT = "stop_route_select"
STEP_STOP_CTB_ROUTE = "stop_ctb_route"

_MAX_STOP_OPTIONS = 30

# Reserved select key that returns to the previous step.
BACK_KEY = "back"
BACK_LABEL = "← Back"

_ROUTE_NUMBER_PREFIX = re.compile(r"^(\d+)")


def _route_sort_key(route_number: str) -> tuple[int, int, str]:
    """Sort route numbers numerically where they start with digits."""
    match = _ROUTE_NUMBER_PREFIX.match(route_number)
    if match:
        return (0, int(match.group(1)), route_number)
    return (1, 0, route_number)


def _summarise_routes(routes: list[dict[str, Any]]) -> str:
    """Turn route options into ``98D, 98P, 290A, 798`` with a ``+N`` overflow."""
    numbers = {
        str(route.get("route") or "").strip().upper()
        for route in routes
        if route.get("route")
    }
    if not numbers:
        return ""
    ordered = sorted(numbers, key=_route_sort_key)
    if len(ordered) > STOP_PREVIEW_MAX_ROUTES:
        overflow = len(ordered) - STOP_PREVIEW_MAX_ROUTES
        return f"{', '.join(ordered[:STOP_PREVIEW_MAX_ROUTES])} +{overflow}"
    return ", ".join(ordered)


class HkBusEtaConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Handle a config flow for HK Public Transport."""

    VERSION = 1

    def __init__(self) -> None:
        self._hub: ProviderHub | None = None
        self._route_options: list[dict[str, Any]] = []
        self._selected_route: dict[str, Any] | None = None
        self._stop_options: list[dict[str, Any]] = []
        self._selected_stop: dict[str, Any] | None = None
        self._keyword: str = ""
        self._stop_errors: dict[str, str] = {}

    async def _get_hub(self) -> ProviderHub:
        if self._hub is None:
            session = async_get_clientsession(self.hass)
            self._hub = ProviderHub(session)
        return self._hub

    @staticmethod
    @callback
    def async_get_options_flow(
        config_entry: config_entries.ConfigEntry,
    ) -> HkBusEtaOptionsFlow:
        """Return the options flow for this integration."""
        return HkBusEtaOptionsFlow(config_entry)

    # ------------------------------------------------------------------
    # Add by Route
    # ------------------------------------------------------------------
    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Show menu: Add by Route or Add by Stop."""
        return self.async_show_menu(
            step_id=STEP_USER_MENU,
            menu_options=[STEP_ROUTE, STEP_STOP],
        )

    async def async_step_route(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Step: enter route number."""
        errors: dict[str, str] = {}

        if user_input is not None:
            route_no = user_input.get("route", "").strip().upper()
            if not route_no:
                errors["base"] = "invalid_route"
            else:
                hub = await self._get_hub()
                self._route_options = await hub.search_routes(route_no)
                if not self._route_options:
                    errors["base"] = "route_not_found"
                else:
                    return await self.async_step_route_select()

        return self.async_show_form(
            step_id=STEP_ROUTE,
            data_schema=vol.Schema({vol.Required("route"): str}),
            errors=errors,
        )

    async def async_step_route_select(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Select specific operator + direction + service_type."""
        if user_input is not None:
            if user_input.get("selection") == BACK_KEY:
                return await self.async_step_route()
            self._selected_route = self._option_by_index(
                self._route_options, user_input.get("selection")
            )
            if self._selected_route is None:
                return self.async_abort(reason="invalid_route")
            return await self.async_step_stop_select()

        options = {str(i): opt["label"] for i, opt in enumerate(self._route_options)}
        options[BACK_KEY] = BACK_LABEL
        return self.async_show_form(
            step_id=STEP_ROUTE_SELECT,
            data_schema=vol.Schema({vol.Required("selection"): vol.In(options)}),
        )

    async def async_step_stop_select(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Select a stop along the chosen route."""
        if self._selected_route is None:
            return self.async_abort(reason="no_route")

        if user_input is not None and user_input.get("stop") == BACK_KEY:
            # The route list is still cached, so this costs no API call.
            return await self.async_step_route_select()

        hub = await self._get_hub()
        r = self._selected_route
        provider = hub.get_provider(r["operator"])
        if provider is None:
            return self.async_abort(reason="unknown_operator")

        stops = await hub.get_stops_for_route(
            operator=r["operator"],
            route=r["route"],
            direction=r.get("direction"),
            service_type=r.get("service_type"),
            route_id=r.get("route_id"),
        )
        if not stops:
            return self.async_abort(reason="no_stops")

        if user_input is not None:
            stop = self._stop_by_index(stops, user_input.get("stop"))
            if stop is None:
                return self.async_abort(reason="invalid_stop")
            return await self._create_entry(r, stop, self._index_of_stop(stops, stop))

        # Resolve any missing stop names in one batched provider call. Asking
        # the provider per stop would multiply a blocked stop-list download by
        # the number of stops on the route.
        missing = [s.stop_id for s in stops if not s.name_en]
        names: dict[str, str] = {}
        if missing and provider is not None:
            names = await provider.get_stop_names(missing)

        options: dict[str, str] = {}
        for i, s in enumerate(stops):
            # Title case is display only; stop_id stays as published.
            name = title_case(s.name_en or names.get(s.stop_id)) or s.stop_id
            options[str(i)] = f"{i + 1}. {name}"
        options[BACK_KEY] = BACK_LABEL

        return self.async_show_form(
            step_id=STEP_STOP_SELECT,
            data_schema=vol.Schema({vol.Required("stop"): vol.In(options)}),
        )

    # ------------------------------------------------------------------
    # Add by Stop
    # ------------------------------------------------------------------
    async def async_step_stop(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Add by stop keyword / stop ID."""
        errors: dict[str, str] = {}

        if user_input is not None:
            keyword = user_input.get("keyword", "").strip()
            if not keyword:
                errors["base"] = "invalid_stop"
            else:
                hub = await self._get_hub()
                self._stop_options = await hub.search_stops(keyword)
                if not self._stop_options:
                    errors["base"] = "stop_not_found"
                else:
                    self._keyword = keyword
                    await self._preview_stop_routes(hub)
                    return await self.async_step_stop_match()

        return self.async_show_form(
            step_id=STEP_STOP,
            data_schema=vol.Schema({vol.Required("keyword"): str}),
            errors=errors,
            description_placeholders={"example": "e.g. Tsuen Wan or stop ID"},
        )

    async def _preview_stop_routes(self, hub: ProviderHub) -> None:
        """Append the routes serving each candidate stop to its label.

        The preview is best effort and strictly time-boxed: a stop whose
        lookup fails or times out keeps its plain label, and the whole preview
        never holds the flow for more than ``STOP_PREVIEW_BUDGET`` seconds.
        Lookups run with the provider in "fast" mode, so there is no retry
        backoff (a stalled picker is worse than a missing route list).
        """
        candidates = self._stop_options[:_MAX_STOP_OPTIONS]
        if not candidates:
            return

        semaphore = asyncio.Semaphore(STOP_PREVIEW_CONCURRENCY)

        async def preview(option: dict[str, Any]) -> None:
            if option["operator"] == OPERATOR_CTB:
                # Citybus has no "routes at stop" endpoint.
                option["routes_preview"] = CITYBUS_ROUTE_HINT
                return
            try:
                async with semaphore, asyncio.timeout(STOP_PREVIEW_STOP_TIMEOUT):
                    routes = await hub.get_routes_for_stop(
                        option["operator"], option["stop_id"], fast=True
                    )
            except Exception:  # noqa: BLE001 - a preview must never break the flow
                _LOGGER.debug("Route preview failed for %s", option["stop_id"])
                return
            summary = _summarise_routes(routes)
            if summary:
                option["routes_preview"] = summary

        tasks = [asyncio.create_task(preview(option)) for option in candidates]
        try:
            async with asyncio.timeout(STOP_PREVIEW_BUDGET):
                await asyncio.gather(*tasks)
        except TimeoutError:
            _LOGGER.debug("Stop route preview ran out of time; showing partial data")
            for task in tasks:
                task.cancel()

        for option in candidates:
            summary = option.get("routes_preview")
            if summary:
                # One line, stop id last: the frontend collapses newlines, and
                # the id reads better after the route list than before it.
                stop_id = option["stop_id"]
                base = option["label"].removesuffix(f" ({stop_id})")
                option["label"] = (
                    f"{base} - {BUS_ROUTE_PREFIX}{summary} ({stop_id})"
                )

    async def async_step_stop_match(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Pick one matching stop."""
        if user_input is not None:
            if user_input.get("selection") == BACK_KEY:
                # The keyword form keeps the previous search, no new lookup.
                return await self.async_step_stop()
            self._selected_stop = self._option_by_index(
                self._stop_options, user_input.get("selection")
            )
            if self._selected_stop is None:
                return self.async_abort(reason="invalid_stop")

            if self._selected_stop["operator"] == OPERATOR_CTB:
                return await self.async_step_stop_ctb_route()
            return await self._load_routes_for_selected_stop()

        options = {
            str(i): opt["label"]
            for i, opt in enumerate(self._stop_options[:_MAX_STOP_OPTIONS])
        }
        options[BACK_KEY] = BACK_LABEL
        return self.async_show_form(
            step_id=STEP_STOP_MATCH,
            data_schema=vol.Schema({vol.Required("selection"): vol.In(options)}),
        )

    async def _load_routes_for_selected_stop(self) -> FlowResult:
        """Load all routes serving the selected KMB/LWB or NLB stop."""
        stop = self._selected_stop
        if stop is None:
            return self.async_abort(reason="invalid_stop")

        hub = await self._get_hub()
        routes = await hub.get_routes_for_stop(stop["operator"], stop["stop_id"])
        if not routes:
            return self.async_show_form(
                step_id=STEP_STOP_MATCH,
                data_schema=vol.Schema(
                    {
                        vol.Required("selection"): vol.In(
                            {
                                **{
                                    str(i): opt["label"]
                                    for i, opt in enumerate(
                                        self._stop_options[:_MAX_STOP_OPTIONS]
                                    )
                                },
                                BACK_KEY: BACK_LABEL,
                            }
                        )
                    }
                ),
                errors={"base": "no_routes_at_stop"},
            )

        self._route_options = routes
        return await self.async_step_stop_route_select()

    async def async_step_stop_ctb_route(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Citybus needs a route number for a 6-digit stop ID."""
        errors: dict[str, str] = {}
        if user_input is not None:
            route_no = user_input.get("route", "").strip().upper()
            if not route_no:
                errors["base"] = "invalid_route"
            else:
                hub = await self._get_hub()
                routes = await hub.search_routes(route_no)
                self._route_options = [
                    r for r in routes if r["operator"] == OPERATOR_CTB
                ]
                if not self._route_options:
                    errors["base"] = "route_not_found"
                else:
                    return await self.async_step_stop_route_select()

        return self.async_show_form(
            step_id=STEP_STOP_CTB_ROUTE,
            data_schema=vol.Schema({vol.Required("route"): str}),
            errors=errors,
            description_placeholders={
                "stop_id": (self._selected_stop or {}).get("stop_id", ""),
                "stop_name": title_case(
                    (self._selected_stop or {}).get("name_en")
                )
                or "",
            },
        )

    async def async_step_stop_route_select(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Select a route + direction serving the chosen stop, then create entry."""
        if self._selected_stop is None:
            return self.async_abort(reason="invalid_stop")

        errors = self._stop_errors
        self._stop_errors = {}

        if user_input is not None:
            if user_input.get("selection") == BACK_KEY:
                return await self.async_step_stop_match()
            route_opt = self._option_by_index(
                self._route_options, user_input.get("selection")
            )
            if route_opt is None:
                return self.async_abort(reason="invalid_route")
            return await self._create_entry_for_stop_route(route_opt)

        options = {str(i): opt["label"] for i, opt in enumerate(self._route_options)}
        options[BACK_KEY] = BACK_LABEL
        return self.async_show_form(
            step_id=STEP_STOP_ROUTE_SELECT,
            data_schema=vol.Schema({vol.Required("selection"): vol.In(options)}),
            errors=errors,
        )

    async def _create_entry_for_stop_route(self, route_opt: dict[str, Any]) -> FlowResult:
        """Verify the selected stop is on the route direction and create the entry."""
        stop = self._selected_stop
        if stop is None:
            return self.async_abort(reason="invalid_stop")

        hub = await self._get_hub()
        stops = await hub.get_stops_for_route(
            operator=route_opt["operator"],
            route=route_opt["route"],
            direction=route_opt.get("direction"),
            service_type=route_opt.get("service_type"),
            route_id=route_opt.get("route_id"),
        )
        match = self._find_stop(stops, stop["stop_id"])
        if match is None:
            self._stop_errors = {"base": "stop_not_on_route"}
            return await self.async_step_stop_route_select()

        stop_info, idx = match
        return await self._create_entry(route_opt, stop_info, idx)

    # ------------------------------------------------------------------
    # Shared helpers
    # ------------------------------------------------------------------
    @staticmethod
    def _option_by_index(options: list[dict[str, Any]], selection: Any) -> dict[str, Any] | None:
        try:
            idx = int(selection)
        except (TypeError, ValueError):
            return None
        if 0 <= idx < len(options):
            return options[idx]
        return None

    @staticmethod
    def _stop_by_index(stops: list[StopInfo], selection: Any) -> StopInfo | None:
        try:
            idx = int(selection)
        except (TypeError, ValueError):
            return None
        if 0 <= idx < len(stops):
            return stops[idx]
        return None

    @staticmethod
    def _index_of_stop(stops: list[StopInfo], stop: StopInfo) -> int:
        for idx, candidate in enumerate(stops):
            if candidate.stop_id == stop.stop_id:
                return idx
        return 0

    @staticmethod
    def _find_stop(stops: list[StopInfo], stop_id: str) -> tuple[StopInfo, int] | None:
        for idx, stop in enumerate(stops):
            if stop.stop_id == stop_id:
                return stop, idx
        return None

    async def _create_entry(
        self, route_opt: dict[str, Any], stop: StopInfo, stop_index: int
    ) -> FlowResult:
        """Build entry data and create the config entry."""
        operator = route_opt["operator"]
        route = route_opt["route"]
        raw_stop_name = stop.name_en or (self._selected_stop or {}).get("name_en") or stop.stop_id
        stop_name = title_case(raw_stop_name) or raw_stop_name
        destination = route_opt.get("destination")
        display_destination = title_case(destination) or destination

        data = {
            "operator": operator,
            "route": route,
            "direction": route_opt.get("direction"),
            "service_type": route_opt.get("service_type") or "1",
            "destination": destination,
            "stop_id": stop.stop_id,
            "stop_name": raw_stop_name,
            "stop_seq": stop_index + 1,
            "route_id": route_opt.get("route_id"),
        }

        unique = (
            f"hkpublictransport_{operator}_{route}_"
            f"{data['direction']}_{data['service_type']}_{stop.stop_id}"
        ).lower()
        await self.async_set_unique_id(unique)
        self._abort_if_unique_id_configured()

        title = f"{operator.upper()} {route} - {stop_name}"
        if display_destination:
            title += f" ({display_destination})"
        title += service_type_suffix(data["service_type"])

        return self.async_create_entry(title=title, data=data)


# ``OptionsFlowWithConfigEntry`` exists since Home Assistant 2024.1 and is
# kept for custom integrations; the plain ``OptionsFlow`` only exposes
# ``config_entry`` from 2024.12 onwards.
_OptionsFlowBase = getattr(
    config_entries, "OptionsFlowWithConfigEntry", config_entries.OptionsFlow
)


class HkBusEtaOptionsFlow(_OptionsFlowBase):
    """Options flow: tune the polling interval for one entry.

    ``OptionsFlowWithConfigEntry`` is used instead of the plain
    ``OptionsFlow`` because the latter only exposes ``config_entry`` from
    Home Assistant 2024.12 onwards, while this integration supports 2024.1.
    """

    def __init__(self, config_entry: config_entries.ConfigEntry) -> None:
        # The base class initialiser is deliberately not called: recent
        # Home Assistant versions run ``report_usage()`` from
        # ``OptionsFlowWithConfigEntry.__init__`` to flag the class as
        # deprecated, and that call raises unless a Home Assistant instance
        # is running (it also raises in unit tests). The two attributes the
        # base class sets are assigned directly instead, which behaves the
        # same on every supported Home Assistant version.
        self._config_entry = config_entry
        self._options = deepcopy(dict(config_entry.options))

    @property
    def config_entry(self) -> config_entries.ConfigEntry:
        """Return the config entry backing this options flow."""
        return self._config_entry

    @property
    def _entry_options(self) -> dict[str, Any]:
        """Return the live options of the config entry backing this flow.

        The ``options`` property of the base class is a snapshot taken at
        construction time, so the entry is read directly instead.
        """
        return self._config_entry.options

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Manage the polling interval."""
        if user_input is not None:
            return self.async_create_entry(title="", data=user_input)

        default = self._entry_options.get(
            CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL_SECONDS
        )
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_SCAN_INTERVAL, default=default): vol.All(
                        vol.Coerce(int),
                        vol.Range(
                            min=MIN_SCAN_INTERVAL_SECONDS,
                            max=MAX_SCAN_INTERVAL_SECONDS,
                        ),
                    )
                }
            ),
        )
