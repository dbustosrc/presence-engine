"""Adapters for binary mmWave radars, numeric counters, and multi-zone MTR radars."""

from __future__ import annotations

from typing import Any

from ..domain.models import EvidenceKind, NormalizedSignal, SignalTier
from .base import is_unavailable, parse_int

ON_STATES = frozenset({"on", "true", "detected", "home", "occupied", "1"})


class BinaryRadarAdapter:
    """Translates binary occupancy sensors (e.g. Apollo MSR-2) into PHYSICAL signals."""

    adapter_type = "binary_presence"

    def parse_entity_state(
        self,
        source_cfg: dict[str, Any],
        entity_id: str,
        state: str | None,
        attributes: dict[str, Any],
        observed_at: float,
    ) -> list[NormalizedSignal]:
        # Ignore auxiliary radar distance channels on binary radar sources.
        radar_channels = (source_cfg.get("options") or {}).get("radar_channels") or {}
        if entity_id in radar_channels:
            return []
        source_id = str(source_cfg["source_id"])
        area_id = source_cfg.get("area")
        floor_id = source_cfg.get("floor")
        is_on = (not is_unavailable(state)) and str(state).strip().lower() in ON_STATES
        return [
            NormalizedSignal(
                signal_key=f"radar:{source_id}:{entity_id}",
                source_id=source_id,
                tier=SignalTier.PHYSICAL,
                kind=EvidenceKind.RADAR_PRESENCE,
                is_active=is_on,
                observed_at=observed_at,
                area_id=area_id,
                floor_id=floor_id,
                count=1 if is_on else 0,
                confidence=1.0 if is_on else 0.0,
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


class CountRadarAdapter:
    """Translates simple single-area numeric presence counters into PHYSICAL signals."""

    adapter_type = "count"

    def parse_entity_state(
        self,
        source_cfg: dict[str, Any],
        entity_id: str,
        state: str | None,
        attributes: dict[str, Any],
        observed_at: float,
    ) -> list[NormalizedSignal]:
        source_id = str(source_cfg["source_id"])
        count = parse_int(state) or 0
        return [
            NormalizedSignal(
                signal_key=f"count:{source_id}:{entity_id}",
                source_id=source_id,
                tier=SignalTier.PHYSICAL,
                kind=EvidenceKind.RADAR_PRESENCE,
                is_active=count > 0,
                observed_at=observed_at,
                area_id=source_cfg.get("area"),
                floor_id=source_cfg.get("floor"),
                count=count,
                confidence=1.0 if count > 0 else 0.0,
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


class MultiZoneRadarAdapter:
    """Translates Apollo MTR-1 calibrated zone target counts into per-area PHYSICAL signals.

    Deliberately ignores high-frequency raw X/Y/speed radar channels to keep CPU and storage lean.
    """

    adapter_type = "mtr_count"

    def parse_entity_state(
        self,
        source_cfg: dict[str, Any],
        entity_id: str,
        state: str | None,
        attributes: dict[str, Any],
        observed_at: float,
    ) -> list[NormalizedSignal]:
        options = source_cfg.get("options") or {}
        zone_areas: dict[str, str] = options.get("zone_areas") or {}
        area_id = zone_areas.get(entity_id)
        if not area_id:
            return []
        source_id = str(source_cfg["source_id"])
        count = parse_int(state) or 0
        return [
            NormalizedSignal(
                signal_key=f"mtr:{source_id}:{entity_id}",
                source_id=source_id,
                tier=SignalTier.PHYSICAL,
                kind=EvidenceKind.RADAR_PRESENCE,
                is_active=count > 0,
                observed_at=observed_at,
                area_id=area_id,
                floor_id=source_cfg.get("floor"),
                count=count,
                confidence=1.0 if count > 0 else 0.0,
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
