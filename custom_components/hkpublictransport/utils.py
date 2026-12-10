"""Display helpers for HK Public Transport.

The official APIs return station and destination names in upper case
(``PUI SHING ROAD``). They are shown in title case while the raw values stay
untouched in config entry data, attributes and unique ids.
"""

from __future__ import annotations

# Tokens that are acronyms and must stay fully upper case.
KEEP_UPPER = frozenset({"KMB", "LWB", "CTB", "NLB", "MTR", "OK", "PTI"})

# Characters that separate tokens. An apostrophe is deliberately not a
# separator, so ``KING'S PARK`` becomes ``King's Park``.
_SEPARATORS = frozenset(" \t\r\n,()-")


def _capitalise_token(token: str) -> str:
    """Lower-case a token and capitalise its first letter."""
    if not token:
        return token
    if token.upper() in KEEP_UPPER:
        return token.upper()
    if any(char.isdigit() for char in token):
        # Route numbers and other codes (98D, 290A, T3) stay as published.
        return token

    lowered = token.lower()
    for index, char in enumerate(lowered):
        if char.isalpha():
            return lowered[:index] + char.upper() + lowered[index + 1 :]
    return token


def title_case(value: str | None) -> str | None:
    """Return display text in title case, keeping acronyms and codes intact.

    ``None`` and empty strings are returned unchanged.
    """
    if not value:
        return value

    parts: list[str] = []
    token: list[str] = []
    for char in value:
        if char in _SEPARATORS:
            if token:
                parts.append(_capitalise_token("".join(token)))
                token = []
            parts.append(char)
        else:
            token.append(char)
    if token:
        parts.append(_capitalise_token("".join(token)))
    return "".join(parts)
