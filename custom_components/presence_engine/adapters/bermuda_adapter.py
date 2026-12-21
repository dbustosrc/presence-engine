"""Adapters for Bermuda BLE area selection and per-scanner distance signals."""

from __future__ import annotations

from typing import Any

from ..domain.models import EvidenceKind, NormalizedSignal, SignalTier
from .base import is_unavailable, normalize_area_id, parse_float


class BermudaAreaAdapter:
    """Translates Bermuda area sensors into BLE-tier signals."""

    adapter_type = "bermuda_area"

    def parse_entity_state(
        self,
        source_cfg: dict[str, Any],
        entity_id: str,
        state: str | None,
        attributes: dict[str, Any],
        observed_at: float,
    ) -> list[NormalizedSignal]:
        source_id = str(source_cfg["source_id"])
        options = source_cfg.get("options") or {}
        area_map = options.get("area_map") or {}
        area_id = normalize_area_id(state, area_map)
        is_active = area_id is not None and not is_unavailable(state)
        return [
            NormalizedSignal(
                signal_key=f"bermuda_area:{source_id}",
                source_id=source_id,
                tier=SignalTier.BLE,
                kind=EvidenceKind.BERMUDA_AREA,
                is_active=is_active,
                observed_at=observed_at,
                area_id=area_id,
                person_id=source_cfg.get("identity"),
                device_id=options.get("target_id") or options.get("device_id"),
                confidence=0.85 if is_active else 0.0,
            )
        ]

    def parse_mqtt_message(
        self,
        source_cfg: dict[str, Any],
        topic: str,
        payload: dict[str, Any],
        observed_at: float,
    ) -> list[NormalizedSignal]:
        return []


class BermudaSignalAdapter:
    """Translates Bermuda per-scanner distance sensors into BLE distance signals."""

    adapter_type = "bermuda_signal"

    def parse_entity_state(
        self,
        source_cfg: dict[str, Any],
        entity_id: str,
        state: str | None,
        attributes: dict[str, Any],
        observed_at: float,
    ) -> list[NormalizedSignal]:
        source_id = str(source_cfg["source_id"])
        options = source_cfg.get("options") or {}
        distance_m = parse_float(state)
        is_active = distance_m is not None and distance_m > 0.0
        return [
            NormalizedSignal(
                signal_key=f"bermuda_dist:{source_id}",
                source_id=source_id,
                tier=SignalTier.BLE,
                kind=EvidenceKind.BERMUDA_DISTANCE,
                is_active=is_active,
                observed_at=observed_at,
                area_id=source_cfg.get("area"),
                floor_id=source_cfg.get("floor"),
                person_id=source_cfg.get("identity"),
                device_id=options.get("device_id"),
                distance_m=distance_m,
                confidence=0.75 if is_active else 0.0,
            )
        ]

    def parse_mqtt_message(
        self,
        source_cfg: dict[str, Any],
        topic: str,
        payload: dict[str, Any],
        observed_at: float,
    ) -> list[NormalizedSignal]:
        return []
