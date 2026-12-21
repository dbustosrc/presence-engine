"""Stage 1: Signal stabilizer (BLE unknown debounce, expiration, health)."""

from __future__ import annotations

from dataclasses import replace

from ...domain.models import EvidenceKind, NormalizedSignal
from ...domain.policies import EnginePolicies


class SignalStabilizer:
    """Maintains latest signals per key and debounces brief BLE dropouts."""

    def __init__(self, policies: EnginePolicies) -> None:
        self._policies = policies
        self._signals: dict[str, NormalizedSignal] = {}
        self._ble_hold_until: dict[str, tuple[NormalizedSignal, float]] = {}

    def ingest(self, signals: list[NormalizedSignal], now: float) -> None:
        """Store incoming normalized signals with BLE unknown debounce."""
        for sig in signals:
            if sig.kind == EvidenceKind.BERMUDA_AREA:
                self._ingest_bermuda_area(sig, now)
            else:
                self._signals[sig.signal_key] = sig

    def active_signals(self, now: float) -> list[NormalizedSignal]:
        """Return all non-expired signals (including debounced BLE holds)."""
        result: list[NormalizedSignal] = []
        expired_keys: list[str] = []
        for key, sig in self._signals.items():
            if sig.is_expired(now):
                expired_keys.append(key)
                continue
            if sig.kind == EvidenceKind.BERMUDA_AREA and not sig.is_active:
                held = self._active_ble_hold(key, now)
                if held is not None:
                    result.append(held)
                    continue
            result.append(sig)
        for key in expired_keys:
            self._signals.pop(key, None)
        return result

    def degraded_sources(self, now: float) -> tuple[str, ...]:
        """Return sorted source IDs currently reporting unhealthy coverage."""
        degraded = sorted(
            {
                sig.source_id
                for sig in self._signals.values()
                if sig.kind == EvidenceKind.SOURCE_HEALTH
                and not sig.is_expired(now)
                and not sig.is_healthy
            }
        )
        return tuple(degraded)

    def next_deadline(self, now: float) -> float | None:
        """Return the earliest future expiration or BLE debounce deadline, if any."""
        deadlines: list[float] = []
        for sig in self._signals.values():
            if sig.expires_at is not None and sig.expires_at > now:
                deadlines.append(sig.expires_at)
        for _held_sig, hold_until in self._ble_hold_until.values():
            if hold_until > now:
                deadlines.append(hold_until)
        return min(deadlines) if deadlines else None

    def clear(self) -> None:
        """Reset all in-memory signal caches."""
        self._signals.clear()
        self._ble_hold_until.clear()

    def _ingest_bermuda_area(self, sig: NormalizedSignal, now: float) -> None:
        key = sig.signal_key
        if sig.is_active and sig.area_id:
            self._signals[key] = sig
            self._ble_hold_until.pop(key, None)
            return

        previous = self._signals.get(key)
        if previous is not None and previous.is_active and previous.area_id:
            hold_until = now + self._policies.ble_unknown_debounce_s
            self._ble_hold_until[key] = (previous, hold_until)
        self._signals[key] = sig

    def _active_ble_hold(self, key: str, now: float) -> NormalizedSignal | None:
        entry = self._ble_hold_until.get(key)
        if entry is None:
            return None
        held_sig, hold_until = entry
        if now <= hold_until:
            return replace(held_sig, metadata={**held_sig.metadata, "debounced": True})
        self._ble_hold_until.pop(key, None)
        return None
