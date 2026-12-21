"""Adapter registry (Factory pattern) and shared parsing helpers."""

from __future__ import annotations

from typing import Any

from ..domain.ports import SourceAdapterPort

UNAVAILABLE_STATES = frozenset({"", "unknown", "unavailable", "none", "null"})


def is_unavailable(state: str | None) -> bool:
    """Return whether a raw Home Assistant state string is unavailable."""
    if state is None:
        return True
    return str(state).strip().lower() in UNAVAILABLE_STATES


def parse_float(value: Any) -> float | None:
    """Safely coerce a numeric string/value to a finite float."""
    if value is None or isinstance(value, bool):
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    return num if num == num and num not in (float("inf"), float("-inf")) else None


def parse_int(value: Any) -> int | None:
    """Safely coerce a numeric string/value to a non-negative integer."""
    num = parse_float(value)
    if num is None:
        return None
    return max(0, int(round(num)))


def normalize_area_id(raw_value: str | None, area_map: dict[str, str] | None = None) -> str | None:
    """Map a display area name or slug to a canonical area ID."""
    if is_unavailable(raw_value):
        return None
    text = str(raw_value).strip()
    if area_map:
        if text in area_map:
            return area_map[text]
        low = text.lower()
        for k, v in area_map.items():
            if k.lower() == low:
                return v
    return text.lower().replace(" ", "_")


class AdapterFactory:
    """Open/Closed Factory mapping source adapter names to Strategy implementations."""

    def __init__(self) -> None:
        self._adapters: dict[str, SourceAdapterPort] = {}

    def register(self, adapter: SourceAdapterPort) -> None:
        """Register one family adapter by its adapter_type key."""
        self._adapters[adapter.adapter_type] = adapter

    def get(self, adapter_type: str) -> SourceAdapterPort | None:
        """Resolve an adapter strategy by type name, or None if retired/unsupported."""
        return self._adapters.get(adapter_type)

    def supported_types(self) -> tuple[str, ...]:
        """Return sorted supported adapter type identifiers."""
        return tuple(sorted(self._adapters.keys()))
