"""Constants for the Presence Engine v1.0 integration."""

from __future__ import annotations

DOMAIN = "presence_engine"
PLATFORMS = ("sensor", "binary_sensor", "event")
INTEGRATION_VERSION = "1.1.0"

CONF_CONFIGURATION = "configuration"
CONF_COMPARISON_MODE = "comparison_mode"
CONF_SAVE_DELAY = "save_delay_seconds"
CONF_BLE_DEBOUNCE = "ble_unknown_debounce_s"
CONF_AWAY_GRACE = "away_grace_ttl_s"
CONF_VIRTUAL_HOLD = "virtual_hold_ttl_s"
CONF_FACE_HOLD = "face_hold_s"
CONF_HEALTH_DEBOUNCE = "source_health_debounce_s"

DEFAULT_COMPARISON_MODE = False
DEFAULT_SAVE_DELAY = 30.0

SERVICE_GET_SNAPSHOT = "get_snapshot"
SERVICE_GET_DETECTION = "get_detection"

EVENT_RESULT = f"{DOMAIN}_result"
STORAGE_KEY_PREFIX = DOMAIN
STORAGE_VERSION = 2

CONTRACT_VERSION = 2
CONFIG_SCHEMA_VERSION = 1

FRIGATE_EVENTS_TOPIC = "frigate/events"
FRIGATE_TRACKED_OBJECT_UPDATE_TOPIC = "frigate/tracked_object_update"
