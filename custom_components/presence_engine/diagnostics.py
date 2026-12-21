"""Redacted Home Assistant diagnostics for Presence Engine v1.0."""

from __future__ import annotations

from typing import Any

from homeassistant.core import HomeAssistant

from . import PresenceEngineConfigEntry

REDACTED_KEYS = frozenset(
    {"password", "token", "access_token", "secret", "latitude", "longitude", "mac", "bssid"}
)


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant,
    entry: PresenceEngineConfigEntry,
) -> dict[str, Any]:
    """Return redacted configuration summary, full diagnostic snapshot, and recent events."""
    runtime = entry.runtime_data
    cfg = runtime.config
    return {
        "configuration": {
            "areas": {aid: area.floor_id for aid, area in sorted(cfg.topology.areas.items())},
            "known_people": list(cfg.topology.known_people),
            "radar_monitored_areas": sorted(cfg.topology.radar_monitored_areas),
            "cameras": sorted(cfg.cameras.keys()),
            "enabled_sources": [
                {
                    "source_id": str(src.get("source_id") or ""),
                    "adapter": str(src.get("adapter") or ""),
                    "area": src.get("area"),
                    "identity": src.get("identity"),
                    "entity_count": len(src.get("entity_ids") or ()),
                    "topic_count": len(src.get("topics") or ()),
                }
                for src in cfg.enabled_sources
            ],
        },
        "snapshot": _redact_dict(runtime.get_snapshot_payload()),
        "recent_detections": runtime.get_recent_detections_payload(),
    }


def _redact_dict(obj: Any) -> Any:
    if isinstance(obj, dict):
        return {
            k: "[redacted]" if str(k).lower() in REDACTED_KEYS else _redact_dict(v)
            for k, v in obj.items()
        }
    if isinstance(obj, list):
        return [_redact_dict(item) for item in obj]
    return obj
