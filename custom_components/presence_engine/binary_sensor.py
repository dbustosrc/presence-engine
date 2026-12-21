"""Binary occupancy and coverage sensors for Presence Engine v1.0."""

from __future__ import annotations

from typing import Any

from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import PresenceEngineConfigEntry
from .domain.models import HomeSnapshot
from .entity import PresenceEngineEntity
from .infrastructure.runtime import HaPresenceRuntime


async def async_setup_entry(
    hass: HomeAssistant,
    entry: PresenceEngineConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Register home occupancy, per-area occupancy, and coverage binary sensors."""
    runtime = entry.runtime_data
    entities: list[BinarySensorEntity] = [
        PresenceHomeOccupiedBinarySensor(runtime),
        PresenceCoverageBinarySensor(runtime),
    ]
    for area_id in sorted(runtime.config.topology.areas.keys()):
        entities.append(PresenceAreaOccupancyBinarySensor(runtime, area_id))
    async_add_entities(entities)


class PresenceHomeOccupiedBinarySensor(PresenceEngineEntity, BinarySensorEntity):
    """Binary whole-home occupancy sensor (on/off)."""

    _attr_translation_key = "home_occupied"
    _attr_device_class = BinarySensorDeviceClass.OCCUPANCY

    def __init__(self, runtime: HaPresenceRuntime) -> None:
        super().__init__(runtime)
        self._attr_unique_id = f"{runtime.entry_id}_home_occupied"

    @property
    def is_on(self) -> bool:
        return self._runtime.snapshot.is_occupied

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        _on, attrs = self._entity_state_payload(self._runtime.snapshot)
        return attrs

    def _entity_state_payload(self, snapshot: HomeSnapshot) -> tuple[Any, dict[str, Any]]:
        return self._runtime.presenter.home_occupied_state_and_attrs(snapshot)


class PresenceAreaOccupancyBinarySensor(PresenceEngineEntity, BinarySensorEntity):
    """Binary occupancy sensor for one configured physical area."""

    _attr_device_class = BinarySensorDeviceClass.OCCUPANCY

    def __init__(self, runtime: HaPresenceRuntime, area_id: str) -> None:
        super().__init__(runtime)
        self._area_id = area_id
        self._attr_unique_id = f"{runtime.entry_id}_area_{area_id}"
        self._attr_name = f"{area_id.replace('_', ' ').title()} occupancy"

    @property
    def is_on(self) -> bool:
        val, _attrs = self._entity_state_payload(self._runtime.snapshot)
        return bool(val)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        _val, attrs = self._entity_state_payload(self._runtime.snapshot)
        return attrs

    def _entity_state_payload(self, snapshot: HomeSnapshot) -> tuple[Any, dict[str, Any]]:
        area = snapshot.areas.get(self._area_id)
        if area is None:
            return (False, {"area_id": self._area_id, "count": 0, "occupants": []})
        return self._runtime.presenter.area_state_and_attrs(area)


class PresenceCoverageBinarySensor(PresenceEngineEntity, BinarySensorEntity):
    """Diagnostic sensor indicating whether any monitored health source is degraded."""

    _attr_translation_key = "coverage_degraded"
    _attr_icon = "mdi:shield-alert-outline"
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, runtime: HaPresenceRuntime) -> None:
        super().__init__(runtime)
        self._attr_unique_id = f"{runtime.entry_id}_coverage_degraded"

    @property
    def is_on(self) -> bool:
        return self._runtime.snapshot.coverage_degraded

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        _val, attrs = self._entity_state_payload(self._runtime.snapshot)
        return attrs

    def _entity_state_payload(self, snapshot: HomeSnapshot) -> tuple[Any, dict[str, Any]]:
        return (
            snapshot.coverage_degraded,
            {"degraded_sources": list(snapshot.degraded_sources)},
        )
