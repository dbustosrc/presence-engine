"""Lean sensor platform for Presence Engine v1.0."""

from __future__ import annotations

from typing import Any

from homeassistant.components.sensor import SensorEntity, SensorStateClass
from homeassistant.const import PERCENTAGE, EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import PresenceEngineConfigEntry
from .const import CONF_COMPARISON_MODE, CONTRACT_VERSION, DEFAULT_COMPARISON_MODE
from .domain.models import HomeSnapshot
from .entity import PresenceEngineEntity
from .infrastructure.runtime import HaPresenceRuntime


async def async_setup_entry(
    hass: HomeAssistant,
    entry: PresenceEngineConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Register decided home/person sensors and disabled-by-default diagnostics."""
    runtime = entry.runtime_data
    comparison = bool((entry.options or {}).get(CONF_COMPARISON_MODE, DEFAULT_COMPARISON_MODE))
    entities: list[SensorEntity] = [
        PresenceHomeSummarySensor(runtime),
        PresenceSnapshotDiagnosticSensor(runtime, enabled_default=comparison),
        PresenceRevisionDiagnosticSensor(runtime),
    ]
    for person_id in runtime.config.topology.known_people:
        entities.append(PresencePersonSensor(runtime, person_id))
        entities.append(PresencePersonDiagnosticsSensor(runtime, person_id))
    async_add_entities(entities)


class PresenceHomeSummarySensor(PresenceEngineEntity, SensorEntity):
    """Exact integer count of people in the home with lean memoized summary attributes."""

    _attr_translation_key = "presence"
    _attr_icon = "mdi:account-group"
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, runtime: HaPresenceRuntime) -> None:
        super().__init__(runtime)
        self._attr_unique_id = f"{runtime.entry_id}_presence"

    @property
    def native_value(self) -> int:
        return self._runtime.snapshot.total_count

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return self._runtime.presenter.home_summary_attrs(self._runtime.snapshot)

    def _entity_state_payload(self, snapshot: HomeSnapshot) -> tuple[Any, dict[str, Any]]:
        return (snapshot.total_count, self._runtime.presenter.home_summary_attrs(snapshot))


class PresencePersonSensor(PresenceEngineEntity, SensorEntity):
    """Decided location for one known person (area_id, home, or away). No global revision."""

    _attr_icon = "mdi:account-location"

    def __init__(self, runtime: HaPresenceRuntime, person_id: str) -> None:
        super().__init__(runtime)
        self._person_id = person_id
        self._attr_unique_id = f"{runtime.entry_id}_{person_id}_record"
        self._attr_name = person_id.replace("_", " ").title()

    @property
    def native_value(self) -> str:
        val, _attrs = self._entity_state_payload(self._runtime.snapshot)
        return str(val)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        _val, attrs = self._entity_state_payload(self._runtime.snapshot)
        return attrs

    def _entity_state_payload(self, snapshot: HomeSnapshot) -> tuple[Any, dict[str, Any]]:
        person = snapshot.people.get(self._person_id)
        if person is None:
            return ("away", {"person_id": self._person_id, "is_home": False})
        return self._runtime.presenter.person_state_and_attrs(person)


class PresencePersonDiagnosticsSensor(PresenceEngineEntity, SensorEntity):
    """Internal confidence score & candidate scores (disabled by default)."""

    _attr_icon = "mdi:chart-bar"
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_entity_registry_enabled_default = False
    _attr_native_unit_of_measurement = PERCENTAGE

    def __init__(self, runtime: HaPresenceRuntime, person_id: str) -> None:
        super().__init__(runtime)
        self._person_id = person_id
        self._attr_unique_id = f"{runtime.entry_id}_{person_id}_diagnostics"
        self._attr_name = f"{person_id.replace('_', ' ').title()} diagnostics"

    @property
    def native_value(self) -> float:
        val, _attrs = self._entity_state_payload(self._runtime.snapshot)
        return float(val)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        _val, attrs = self._entity_state_payload(self._runtime.snapshot)
        return attrs

    def _entity_state_payload(self, snapshot: HomeSnapshot) -> tuple[Any, dict[str, Any]]:
        person = snapshot.people.get(self._person_id)
        if person is None:
            return (0.0, {"person_id": self._person_id, "decided_state": "away"})
        return self._runtime.presenter.person_diagnostics_state_and_attrs(person)


class PresenceSnapshotDiagnosticSensor(PresenceEngineEntity, SensorEntity):
    """Full diagnostic snapshot sensor (disabled by default to protect Recorder)."""

    _attr_translation_key = "snapshot"
    _attr_icon = "mdi:file-document-outline"
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, runtime: HaPresenceRuntime, *, enabled_default: bool = False) -> None:
        super().__init__(runtime)
        self._attr_unique_id = f"{runtime.entry_id}_snapshot"
        self._attr_entity_registry_enabled_default = enabled_default

    @property
    def native_value(self) -> int:
        return self._runtime.snapshot.total_count

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return self._runtime.presenter.full_diagnostic_snapshot(self._runtime.snapshot)

    def _entity_state_payload(self, snapshot: HomeSnapshot) -> tuple[Any, dict[str, Any]]:
        return (snapshot.total_count, self._runtime.presenter.full_diagnostic_snapshot(snapshot))


class PresenceRevisionDiagnosticSensor(PresenceEngineEntity, SensorEntity):
    """Monotonic semantic revision counter (disabled by default)."""

    _attr_translation_key = "revision"
    _attr_icon = "mdi:source-commit"
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_entity_registry_enabled_default = False

    def __init__(self, runtime: HaPresenceRuntime) -> None:
        super().__init__(runtime)
        self._attr_unique_id = f"{runtime.entry_id}_revision"

    @property
    def native_value(self) -> int:
        return self._runtime.snapshot.revision

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        _val, attrs = self._entity_state_payload(self._runtime.snapshot)
        return attrs

    def _entity_state_payload(self, snapshot: HomeSnapshot) -> tuple[Any, dict[str, Any]]:
        return (
            snapshot.revision,
            {
                "contract_version": CONTRACT_VERSION,
                "coverage_degraded": snapshot.coverage_degraded,
            },
        )
