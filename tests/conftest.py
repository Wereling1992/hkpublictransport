"""Shared pytest fixtures and fake aiohttp helpers."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest


class FakeResponse:
    """Minimal aiohttp response stand-in."""

    def __init__(self, payload: Any, status: int = 200) -> None:
        self._payload = payload
        self.status = status

    async def json(self, content_type: str | None = None) -> Any:
        return self._payload


class _RequestContext:
    def __init__(self, value: Any) -> None:
        self._value = value

    async def __aenter__(self) -> FakeResponse:
        if isinstance(self._value, Exception):
            raise self._value
        if isinstance(self._value, tuple):
            payload, status = self._value
            return FakeResponse(payload, status)
        return FakeResponse(self._value)

    async def __aexit__(self, *exc_info: Any) -> bool:
        return False


class FakeSession:
    """URL-matching fake aiohttp ClientSession."""

    def __init__(self, routes: dict[str, Any]) -> None:
        self.routes = routes
        self.calls: list[str] = []

    def get(self, url: str, timeout: Any = None) -> _RequestContext:
        self.calls.append(url)
        for marker, value in self.routes.items():
            if callable(value):
                value = value(url)
            if marker in url:
                return _RequestContext(value)
        return _RequestContext(None)

    async def close(self) -> None:
        return None


@pytest.fixture
def session_factory() -> Callable[[dict[str, Any]], FakeSession]:
    """Return a factory that builds a FakeSession from URL markers."""
    return FakeSession
