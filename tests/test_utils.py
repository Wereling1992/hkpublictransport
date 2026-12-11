"""Tests for the display helpers."""

from __future__ import annotations

import pytest

from custom_components.hkpublictransport.utils import title_case


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("PUI SHING ROAD", "Pui Shing Road"),
        ("TSIM SHA TSUI EAST", "Tsim Sha Tsui East"),
        ("PUI SHING ROAD, NAN FUNG PLAZA", "Pui Shing Road, Nan Fung Plaza"),
        ("HANG HAU (NORTH)", "Hang Hau (North)"),
        ("KING'S PARK", "King's Park"),
        ("KING'S PARK - HO MAN TIN", "King's Park - Ho Man Tin"),
        ("MTR TAI PO MARKET STATION", "MTR Tai Po Market Station"),
        ("OK STORE", "OK Store"),
        ("QUEEN'S ROAD CENTRAL", "Queen's Road Central"),
    ],
)
def test_title_case_capitalises_each_word(raw: str, expected: str) -> None:
    assert title_case(raw) == expected


@pytest.mark.parametrize("acronym", ["KMB", "LWB", "CTB", "NLB", "MTR", "OK", "PTI"])
def test_title_case_keeps_acronyms_upper(acronym: str) -> None:
    assert title_case(acronym) == acronym
    assert title_case(f"{acronym} STOP") == f"{acronym} Stop"


def test_title_case_keeps_codes_with_digits() -> None:
    assert title_case("98D") == "98D"
    assert title_case("290A TSIM SHA TSUI") == "290A Tsim Sha Tsui"


def test_title_case_handles_mixed_and_empty_values() -> None:
    assert title_case("pui shing ROAD") == "Pui Shing Road"
    assert title_case("") == ""
    assert title_case(None) is None

def test_repo_has_no_bis_route_typo() -> None:
    """The label prefix is ``Bus Route`` everywhere in the shipped repo."""
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    offenders: list[str] = []
    for path in root.rglob("*"):
        if not path.is_file():
            continue
        parts = set(path.parts)
        if {".git", ".venv", "__pycache__", ".ruff_cache", ".pytest_cache"} & parts:
            continue
        if path.name in {"PLAN.md", "REVIEW.md", "STATUS.md"}:
            continue
        if path.suffix not in {".py", ".md", ".json", ".yaml", ".yml", ".toml"}:
            continue
        needle = "Bis" + " Route"  # built at runtime so this test never self-matches
        if needle in path.read_text(encoding="utf-8", errors="ignore"):
            offenders.append(str(path.relative_to(root)))

    assert offenders == []
