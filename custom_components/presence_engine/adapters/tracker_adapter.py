"""Adapters for Wi-Fi trackers, Home Assistant person entities, GPS, and source health."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from ..domain.models import EvidenceKind, NormalizedSignal, SignalTier
from .base import is_unavailable, normalize_area_id, parse_float


class WifiTrackerAdapter:
    """Translates Wi-Fi AP device trackers into lowest-priority WIFI-tier signals."""

    adapter_type = "wifi_tracker"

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
        is_home = (not is_unavailable(state)) and str(state).strip().lower() == "home"
        ap_attr = str(options.get("ap_attribute") or "connected_ap")
        ap_area_map = options.get("ap_area_map") or {}
        area_id = normalize_area_id(attributes.get(ap_attr), ap_area_map) if is_home else None
        return [
            NormalizedSignal(
                signal_key=f"wifi:{source_id}",
                source_id=source_id,
                tier=SignalTier.WIFI,
                kind=EvidenceKind.WIFI_AP,
                is_active=is_home,
                observed_at=observed_at,
                area_id=area_id,
                person_id=source_cfg.get("identity"),
                device_id=options.get("device_id"),
                confidence=0.35 if is_home else 0.0,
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


class PersonHomeAdapter:
    """Translates HA person.* entities into HOME_SCOPE signals (home/away only)."""

    adapter_type = "person_home"

    def parse_entity_state(
        self,
        source_cfg: dict[str, Any],
        entity_id: str,
        state: str | None,
        attributes: dict[str, Any],
        observed_at: float,
    ) -> list[NormalizedSignal]:
        if is_unavailable(state):
            return []
        options = source_cfg.get("options") or {}
        tracker_src = str(attributes.get("source") or "")
        ignored_prefixes = tuple(options.get("ignored_source_prefixes") or ())
        if tracker_src and any(tracker_src.startswith(p) for p in ignored_prefixes):
            return []

        source_id = str(source_cfg["source_id"])
        is_home = str(state).strip().lower() == "home"
        return [
            NormalizedSignal(
                signal_key=f"person_home:{source_id}",
                source_id=source_id,
                tier=SignalTier.HOME_SCOPE,
                kind=EvidenceKind.PERSON_HOME,
                is_active=is_home,
                observed_at=observed_at,
                person_id=source_cfg.get("identity"),
                confidence=0.9 if is_home else 0.0,
                metadata={"tracker_source": tracker_src} if tracker_src else {},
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


class GpsTrackerAdapter:
    """Translates GPS device trackers into HOME_SCOPE signals with TTL freshness."""

    adapter_type = "gps_tracker"

    def parse_entity_state(
        self,
        source_cfg: dict[str, Any],
        entity_id: str,
        state: str | None,
        attributes: dict[str, Any],
        observed_at: float,
    ) -> list[NormalizedSignal]:
        if is_unavailable(state):
            return []
        source_id = str(source_cfg["source_id"])
        options = source_cfg.get("options") or {}
        is_home = str(state).strip().lower() == "home"
        ttl = parse_float(source_cfg.get("expires_after_seconds"))
        ts_attr = options.get("timestamp_attribute")
        effective_ts = (
            _parse_timestamp_attr(attributes.get(ts_attr), observed_at) if ts_attr else observed_at
        )
        expires_at = (effective_ts + ttl) if (is_home and ttl is not None and ttl > 0.0) else None
        return [
            NormalizedSignal(
                signal_key=f"gps:{source_id}",
                source_id=source_id,
                tier=SignalTier.HOME_SCOPE,
                kind=EvidenceKind.GPS_HOME,
                is_active=is_home,
                observed_at=effective_ts,
                person_id=source_cfg.get("identity"),
                device_id=options.get("device_id"),
                confidence=0.8 if is_home else 0.0,
                expires_at=expires_at,
                metadata={"entity_id": entity_id},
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


class SourceHealthAdapter:
    """Tracks sensor/proxy availability for coverage_degraded diagnostics."""

    adapter_type = "source_health"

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
        norm = "" if state is None else str(state).strip().lower()
        healthy_list = [str(s).strip().lower() for s in (options.get("healthy_states") or ())]
        unhealthy_list = [str(s).strip().lower() for s in (options.get("unhealthy_states") or ())]

        if healthy_list:
            is_healthy = norm in healthy_list
        elif unhealthy_list:
            is_healthy = norm not in unhealthy_list
        else:
            is_healthy = not is_unavailable(state)

        return [
            NormalizedSignal(
                signal_key=f"health:{source_id}:{entity_id}",
                source_id=source_id,
                tier=SignalTier.HOME_SCOPE,
                kind=EvidenceKind.SOURCE_HEALTH,
                is_active=True,
                observed_at=observed_at,
                is_healthy=is_healthy,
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


def _parse_timestamp_attr(raw: Any, fallback: float) -> float:
    if isinstance(raw, (int, float)) and not isinstance(raw, bool) and raw > 0:
        return float(raw)
    if isinstance(raw, str) and raw.strip():
        try:
            dt = datetime.fromisoformat(raw.strip().replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.timestamp()
        except ValueError:
            return fallback
    return fallback
