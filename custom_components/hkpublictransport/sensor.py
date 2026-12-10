"""Sensor platform for HK Public Transport."""

from __future__ import annotations

from homeassistant.components.sensor import SensorEntity, SensorStateClass
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, OPERATORS
from .coordinator import HkBusEtaCoordinator
from .models import EtaResult, service_type_suffix
from .utils import title_case


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up sensor from a config entry."""
    coordinator: HkBusEtaCoordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities([HkBusEtaSensor(coordinator, entry)])


class HkBusEtaSensor(CoordinatorEntity[HkBusEtaCoordinator], SensorEntity):
    """Representation of a HK Public Transport ETA sensor."""

    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = "min"
    _attr_icon = "mdi:bus-clock"
    _attr_has_entity_name = True

    def __init__(self, coordinator: HkBusEtaCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator)
        self.entry = entry
        cfg = entry.data

        operator = cfg.get("operator", "kmb").upper()
        route = cfg["route"]
        stop_name = title_case(cfg.get("stop_name")) or cfg.get("stop_id", "")
        dest = title_case(cfg.get("destination")) or ""

        self._attr_unique_id = (
            f"hkpublictransport_{cfg.get('operator', 'kmb')}_{route}_"
            f"{cfg.get('direction', '')}_{cfg.get('service_type', '1')}_{cfg['stop_id']}"
        ).lower()

        # Only the stop (and destination) in the entity name; HA already shows
        # the route through the device name. Service type variants such as
        # KMB 98D type 2 add a suffix so they stay distinguishable.
        self._attr_name = f"{stop_name} ({dest})" if dest else stop_name
        suffix = service_type_suffix(cfg.get("service_type", "1"))
        if suffix:
            self._attr_name = f"{self._attr_name}{suffix}"

        operator_key = cfg.get("operator", "kmb").lower()
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, f"{operator_key}_{route.upper()}")},
            name=f"HK Bus {operator} {route.upper()}",
            manufacturer=OPERATORS.get(operator_key, operator),
            model=f"Route {route.upper()}",
            entry_type=DeviceEntryType.SERVICE,
        )

    @property
    def native_value(self) -> int | None:
        """Return minutes until next bus."""
        data: EtaResult | None = self.coordinator.data
        if data is None:
            return None
        return data.state_minutes

    @property
    def extra_state_attributes(self) -> dict:
        """Return extra attributes."""
        data: EtaResult | None = self.coordinator.data
        if data is None:
            return {}
        return data.to_attributes()

    @property
    def available(self) -> bool:
        """Return True if entity is available."""
        return self.coordinator.last_update_success
