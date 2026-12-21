"""Domain timing, scoring, and hysteresis policies for Presence Engine v1.0."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class EnginePolicies:
    """Explicit, justified scoring and stability parameters."""

    # Debounce brief Bermuda 'unknown' blips without losing current room.
    ble_unknown_debounce_s: float = 12.0

    # Keep last confirmed room while stationary/BLE silent; cleared immediately on relocation.
    virtual_hold_ttl_s: float = 180.0

    # Grace period before transitioning HOME -> AWAY when no indoor signal remains.
    away_grace_ttl_s: float = 90.0

    # Face recognition anchor duration.
    face_hold_s: float = 45.0

    # Window during which recent physical radar/camera activity counts as confirming.
    physical_recent_s: float = 12.0

    # Internal tier base weights (never exposed in public entity states).
    face_score: float = 1.00
    ble_area_score: float = 0.72
    ble_distance_max_score: float = 0.65
    ble_distance_max_m: float = 6.5
    wifi_fallback_score: float = 0.35

    # Physical radar/camera confirmation & empty-room veto adjustments.
    physical_confirm_bonus: float = 0.24
    physical_empty_veto: float = 0.22
    physical_handoff_score: float = 0.84

    # Minimum score to decide a room and hysteresis margin to switch rooms.
    min_room_score: float = 0.30
    switch_hysteresis: float = 0.10

    # Burst coalescing window for Home Assistant state events.
    coalesce_window_s: float = 0.20

    # Debounce brief 1-3s infrastructure/ESPHome dropouts before flagging coverage_degraded.
    source_health_debounce_s: float = 15.0
