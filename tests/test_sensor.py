"""Tests for the sensor platform (device grouping and naming)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from custom_components.hkpublictransport.const import DOMAIN
from custom_components.hkpublictransport.models import EtaResult
from custom_components.hkpublictransport.sensor import HkBusEtaSensor


@dataclass
class FakeCoordinator:
    data: EtaResult | None = None
    last_update_success: bool = True


@dataclass
class FakeEntry:
    data: dict[str, Any] = field(default_factory=dict)
    entry_id: str = "entry1"


def _make_sensor(entry_data: dict[str, Any]) -> HkBusEtaSensor:
    return HkBusEtaSensor(FakeCoordinator(), FakeEntry(data=entry_data))


def _entry_data(stop_id: str, destination: str, route: str = "969") -> dict[str, Any]:
    return {
        "operator": "ctb",
        "route": route,
        "direction": "O",
        "service_type": "1",
        "stop_id": stop_id,
        "stop_name": f"Stop {stop_id}",
        "destination": destination,
    }


def test_same_route_shares_device_identifier() -> None:
    first = _make_sensor(_entry_data("001122", "Causeway Bay"))
    second = _make_sensor(_entry_data("002233", "Causeway Bay"))

    assert (
        first.device_info["identifiers"]
        == second.device_info["identifiers"]
        == {(DOMAIN, "ctb_969")}
    )
    assert first.device_info["name"] == "HK Bus CTB 969"
    assert first.device_info["manufacturer"] == "Citybus"
    assert first.device_info["model"] == "Route 969"


def test_different_routes_use_different_devices() -> None:
    first = _make_sensor(_entry_data("S1", "A", route="969"))
    second = _make_sensor(_entry_data("S1", "A", route="962"))

    assert first.device_info["identifiers"] != second.device_info["identifiers"]


def test_unique_id_stays_backward_compatible() -> None:
    sensor = _make_sensor(_entry_data("001122", "Causeway Bay"))
    assert sensor.unique_id == "hkpublictransport_ctb_969_o_1_001122"


def test_entity_name_excludes_route_and_includes_destination() -> None:
    sensor = _make_sensor(_entry_data("001122", "Causeway Bay"))
    assert sensor.name == "Stop 001122 (Causeway Bay)"
    assert "969" not in sensor.name


def test_entity_name_without_destination() -> None:
    data = _entry_data("001122", "Causeway Bay")
    data["destination"] = None
    sensor = _make_sensor(data)
    assert sensor.name == "Stop 001122"


def test_native_value_and_attributes() -> None:
    coordinator = FakeCoordinator()
    sensor = HkBusEtaSensor(coordinator, FakeEntry(data=_entry_data("001122", "Causeway Bay")))
    assert sensor.native_value is None

    coordinator.data = EtaResult(
        operator="ctb",
        route="969",
        direction="O",
        service_type="1",
        destination="Causeway Bay",
        stop_id="001122",
        stop_name="Stop 001122",
        stop_seq=1,
    )
    assert sensor.native_value is None
    assert sensor.extra_state_attributes["route"] == "969"
    assert sensor.available is True


def test_entity_name_adds_service_type_when_not_default() -> None:
    """98D type 2 and type 1 sensors in one device must differ."""
    default = _entry_data("S1", "TSIM SHA TSUI EAST", route="98D")
    variant = dict(default, service_type="2")

    assert _make_sensor(default).name == "Stop S1 (Tsim Sha Tsui East)"
    assert _make_sensor(variant).name == "Stop S1 (Tsim Sha Tsui East) · type 2"


def test_empty_service_type_keeps_plain_name() -> None:
    data = _entry_data("S1", "Causeway Bay")
    data["service_type"] = None

    assert _make_sensor(data).name == "Stop S1 (Causeway Bay)"


def test_unique_id_includes_original_service_type() -> None:
    """The unique id format must not change for existing entities."""
    data = _entry_data("S1", "TSIM SHA TSUI EAST", route="98D")
    data["service_type"] = "2"

    assert _make_sensor(data).unique_id == "hkpublictransport_ctb_98d_o_2_s1"
