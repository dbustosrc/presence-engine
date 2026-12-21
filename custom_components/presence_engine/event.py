"""Semantic detection event entity for Presence Engine v1.0."""

from __future__ import annotations

from homeassistant.components.event import EventEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import PresenceEngineConfigEntry
from .domain.models import DetectionEvent
from .entity import PresenceEngineEntity
from .infrastructure.runtime import HaPresenceRuntime

EVENT_TYPES = ["person_arrived_home", "person_moved_area", "person_left_home"]


async def async_setup_entry(
    hass: HomeAssistant,
    entry: PresenceEngineConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Register the semantic detection event entity."""
    async_add_entities((PresenceDetectionEventEntity(entry.runtime_data),))


class PresenceDetectionEventEntity(PresenceEngineEntity, EventEntity):
    """Emits decided arrival, relocation, and departure events."""

    _attr_translation_key = "detection"
    _attr_event_types = EVENT_TYPES

    def __init__(self, runtime: HaPresenceRuntime) -> None:
        super().__init__(runtime)
        self._attr_unique_id = f"{runtime.entry_id}_detection"

    async def async_added_to_hass(self) -> None:
        """Subscribe only to semantic detection events (not every snapshot)."""
        self.async_on_remove(self._runtime.add_event_listener(self._on_detection))

    @callback
    def _on_detection(self, event: DetectionEvent) -> None:
        payload = self._runtime.presenter.format_detection_event(event)
        self._trigger_event(event.event_type, payload)
        self.async_write_ha_state()
