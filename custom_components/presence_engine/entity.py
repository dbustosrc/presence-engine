"""Shared base entity with per-entity change suppression for lean Recorder writes."""

from __future__ import annotations

import json
from typing import Any

from homeassistant.core import callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import Entity

from .const import DOMAIN, INTEGRATION_VERSION
from .domain.models import HomeSnapshot
from .infrastructure.runtime import HaPresenceRuntime


class PresenceEngineEntity(Entity):
    """Push entity that writes to HA state machine ONLY when its own output changes."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, runtime: HaPresenceRuntime) -> None:
        self._runtime = runtime
        self._last_fingerprint: str | None = None
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, runtime.entry_id)},
            name="Presence Engine",
            manufacturer="Presence Engine",
            model="Decided Presence Engine v1.0",
            sw_version=INTEGRATION_VERSION,
        )

    @property
    def runtime(self) -> HaPresenceRuntime:
        """Return the active runtime adapter."""
        return self._runtime

    async def async_added_to_hass(self) -> None:
        """Subscribe to semantic snapshot updates from the push runtime."""
        self._last_fingerprint = self._compute_fingerprint(self._runtime.snapshot)
        self.async_on_remove(self._runtime.add_snapshot_listener(self._on_snapshot))

    @callback
    def _on_snapshot(self, snapshot: HomeSnapshot) -> None:
        """Write state to Home Assistant only if this entity's own payload changed."""
        fp = self._compute_fingerprint(snapshot)
        if fp == self._last_fingerprint:
            return
        self._last_fingerprint = fp
        self.async_write_ha_state()

    def _entity_state_payload(self, snapshot: HomeSnapshot) -> tuple[Any, dict[str, Any]]:
        """Return this entity's (state_value, attributes) pair for change detection."""
        return (None, {})

    def _compute_fingerprint(self, snapshot: HomeSnapshot) -> str:
        val, attrs = self._entity_state_payload(snapshot)
        return json.dumps({"s": val, "a": attrs}, sort_keys=True, default=str)
