"""Tests for data models and shared helpers."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from custom_components.hkpublictransport.models import (
    Arrival,
    EtaResult,
    HONG_KONG_TZ,
    arrival_sort_key,
    calculate_minutes_away,
    normalize_direction,
    parse_hk_datetime,
)


def test_calculate_minutes_away_none() -> None:
    assert calculate_minutes_away(None) is None


def test_calculate_minutes_away_negative_clamps_to_zero() -> None:
    now = datetime(2026, 12, 9, 8, 0, tzinfo=HONG_KONG_TZ)
    assert calculate_minutes_away(now - timedelta(minutes=3), now) == 0


def test_calculate_minutes_away_cross_timezone() -> None:
    now = datetime(2026, 12, 9, 8, 0, tzinfo=HONG_KONG_TZ)
    eta = datetime(2026, 12, 9, 0, 10, tzinfo=timezone.utc)  # 08:10 HK
    assert calculate_minutes_away(eta, now) == 10


def test_state_minutes_clamps_negative() -> None:
    result = EtaResult(
        operator="kmb",
        route="1",
        direction="O",
        service_type="1",
        destination="A",
        stop_id="S1",
        stop_name="Stop",
        stop_seq=1,
        upcoming_arrivals=[Arrival(eta=None, minutes_away=-5)],
    )
    assert result.state_minutes == 0


def test_to_attributes_limits_arrivals_and_empty_case() -> None:
    arrivals = [Arrival(eta=None, minutes_away=i) for i in range(8)]
    result = EtaResult(
        operator="kmb",
        route="1",
        direction="O",
        service_type="1",
        destination="A",
        stop_id="S1",
        stop_name="Stop",
        stop_seq=2,
        upcoming_arrivals=arrivals,
    )
    attrs = result.to_attributes()
    assert len(attrs["upcoming_arrivals"]) == 5
    assert attrs["next_arrival"] is None

    empty = EtaResult(
        operator="nlb",
        route="1",
        direction="2",
        service_type="1",
        destination=None,
        stop_id="S2",
        stop_name=None,
        stop_seq=None,
    )
    empty_attrs = empty.to_attributes()
    assert empty_attrs["upcoming_arrivals"] == []
    for key in ("next_arrival", "second_arrival", "third_arrival"):
        assert empty_attrs[key] is None
    assert empty_attrs["is_scheduled"] is False


def test_parse_hk_datetime_offset_and_space_format() -> None:
    iso = parse_hk_datetime("2026-12-09T08:00:38+08:00")
    assert iso is not None
    assert iso.utcoffset() == timedelta(hours=8)

    space = parse_hk_datetime("2026-12-09 08:00:38")
    assert space is not None
    assert space.tzinfo is not None
    assert space.utcoffset() == timedelta(hours=8)


def test_parse_hk_datetime_invalid_returns_none() -> None:
    assert parse_hk_datetime("not a date") is None
    assert parse_hk_datetime(None) is None


def test_normalize_direction_variants() -> None:
    assert normalize_direction("outbound") == "O"
    assert normalize_direction("I") == "I"
    assert normalize_direction("inbound") == "I"
    assert normalize_direction(None) is None


def test_arrival_sort_key_handles_none_eta() -> None:
    now = datetime(2026, 12, 9, 8, 0, tzinfo=HONG_KONG_TZ)
    a_none = Arrival(eta=None, minutes_away=None, eta_seq=1)
    a_later = Arrival(eta=now + timedelta(minutes=10), minutes_away=10, eta_seq=2)
    ordered = sorted([a_none, a_later], key=arrival_sort_key)
    assert ordered[0] is a_later
