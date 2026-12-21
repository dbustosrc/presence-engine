"""Abstract domain ports enforcing the Dependency Inversion Principle."""

from __future__ import annotations

from typing import Any, Protocol

from .models import NormalizedSignal


class SourceAdapterPort(Protocol):
    """Strategy interface implemented by each sensor-family adapter."""

    adapter_type: str

    def parse_entity_state(
        self,
        source_cfg: dict[str, Any],
        entity_id: str,
        state: str | None,
        attributes: dict[str, Any],
        observed_at: float,
    ) -> list[NormalizedSignal]:
        """Translate a Home Assistant entity state into normalized domain signals."""

    def parse_mqtt_message(
        self,
        source_cfg: dict[str, Any],
        topic: str,
        payload: dict[str, Any],
        observed_at: float,
    ) -> list[NormalizedSignal]:
        """Translate an MQTT JSON payload into normalized domain signals."""


class StateStorePort(Protocol):
    """Repository interface for compact semantic state persistence."""

    async def async_load(self) -> dict[str, Any] | None:
        """Load persisted compact state, returning None if absent or incompatible."""

    def schedule_save(self, payload: dict[str, Any]) -> None:
        """Schedule a debounced write only when semantic state changes."""

    async def async_save_now(self, payload: dict[str, Any]) -> None:
        """Flush compact state immediately (e.g. on Home Assistant shutdown)."""


class LoggerPort(Protocol):
    """Structured bilingual-key JSON logger port."""

    def debug(self, i18n_key: str, request_id: str, metadata: dict[str, Any] | None = None) -> None:
        """Emit a structured DEBUG log entry."""

    def info(self, i18n_key: str, request_id: str, metadata: dict[str, Any] | None = None) -> None:
        """Emit a structured INFO log entry."""

    def warn(self, i18n_key: str, request_id: str, metadata: dict[str, Any] | None = None) -> None:
        """Emit a structured WARN log entry."""

    def error(
        self,
        i18n_key: str,
        request_id: str,
        exc: Exception,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        """Emit a structured ERROR log entry with native exception context."""
