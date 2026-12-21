"""Presence Engine v1.0 Home Assistant integration entrypoint."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, TypeAlias, cast

from .adapters.config_loader import load_configuration
from .const import (
    CONF_CONFIGURATION,
    DOMAIN,
    PLATFORMS,
    SERVICE_GET_DETECTION,
    SERVICE_GET_SNAPSHOT,
)

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry
    from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse

    from .infrastructure.runtime import HaPresenceRuntime

    PresenceEngineConfigEntry: TypeAlias = ConfigEntry[HaPresenceRuntime]
else:
    PresenceEngineConfigEntry: TypeAlias = Any


async def async_setup(hass: HomeAssistant, config: dict[str, Any]) -> bool:
    """Register read-only query services once for the integration."""
    import voluptuous as vol
    from homeassistant.core import SupportsResponse
    from homeassistant.exceptions import ServiceValidationError
    from homeassistant.helpers import config_validation as cv

    async def async_get_snapshot(call: ServiceCall) -> ServiceResponse:
        runtime = _loaded_runtime(hass, call.data.get("config_entry_id"))
        return runtime.get_snapshot_payload()

    async def async_get_detection(call: ServiceCall) -> ServiceResponse:
        runtime = _loaded_runtime(hass, call.data.get("config_entry_id"))
        payload = runtime.get_detection_payload(call.data["detection_id"])
        if payload is None:
            raise ServiceValidationError("Detection not found")
        return payload

    entry_schema = vol.Schema({vol.Optional("config_entry_id"): cv.string})
    hass.services.async_register(
        DOMAIN,
        SERVICE_GET_SNAPSHOT,
        async_get_snapshot,
        schema=entry_schema,
        supports_response=SupportsResponse.ONLY,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_GET_DETECTION,
        async_get_detection,
        schema=entry_schema.extend({vol.Required("detection_id"): cv.string}),
        supports_response=SupportsResponse.ONLY,
    )
    return True


async def async_setup_entry(
    hass: HomeAssistant,
    entry: PresenceEngineConfigEntry,
) -> bool:
    """Validate configuration and start the Presence Engine v1.0 runtime."""
    from homeassistant.exceptions import ConfigEntryError

    from .infrastructure.runtime import HaPresenceRuntime

    try:
        load_configuration((entry.data or {}).get(CONF_CONFIGURATION))
    except (KeyError, TypeError, ValueError) as err:
        raise ConfigEntryError(f"Invalid Presence Engine configuration: {err}") from err

    runtime = HaPresenceRuntime(hass=hass, entry=entry)
    try:
        await runtime.async_start()
        entry.runtime_data = runtime
        await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    except Exception:
        await runtime.async_stop()
        raise
    return True


async def async_unload_entry(
    hass: HomeAssistant,
    entry: PresenceEngineConfigEntry,
) -> bool:
    """Unload platforms and flush compact persisted state cleanly."""
    if not await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        return False
    await entry.runtime_data.async_stop()
    return True


def _loaded_runtime(
    hass: HomeAssistant,
    requested_entry_id: str | None,
) -> HaPresenceRuntime:
    from homeassistant.config_entries import ConfigEntryState
    from homeassistant.exceptions import ServiceValidationError

    entries = [
        entry
        for entry in hass.config_entries.async_entries(DOMAIN)
        if entry.state is ConfigEntryState.LOADED
        and (requested_entry_id is None or entry.entry_id == requested_entry_id)
    ]
    if len(entries) != 1:
        raise ServiceValidationError("Exactly one loaded Presence Engine entry is required")
    return cast(PresenceEngineConfigEntry, entries[0]).runtime_data
