"""Compact Home Assistant Store repository saving only on semantic state changes."""

from __future__ import annotations

from typing import Any

try:
    from homeassistant.core import callback
except ImportError:  # pragma: no cover - local stdlib unit tests without HA

    def callback(func: Any) -> Any:
        return func

from ..domain.ports import LoggerPort


class HaStateStoreRepository:
    """Persists compact semantic continuity (~2 KB) via HA Store with debounced writes."""

    def __init__(
        self,
        hass: Any,
        storage_key: str,
        storage_version: int,
        save_delay_s: float,
        logger: LoggerPort,
    ) -> None:
        from homeassistant.helpers.storage import Store

        class _PresenceStore(Store):
            async def _async_migrate_func(
                self, old_major_version: int, old_minor_version: int, old_data: Any
            ) -> Any:
                # v1 -> v2 drops bulky legacy observation series; live seeding rebuilds clean v2 state.
                return None

        self._store: Any = _PresenceStore(hass, storage_version, storage_key)
        self._save_delay_s = max(5.0, float(save_delay_s))
        self._logger = logger
        self._pending_payload: dict[str, Any] | None = None

    async def async_load(self) -> dict[str, Any] | None:
        """Load persisted compact state from .storage, handling errors safely."""
        try:
            data = await self._store.async_load()
            return data if isinstance(data, dict) else None
        except Exception as exc:  # noqa: BLE001
            self._logger.error("log.storage.load_failed", "storage", exc)
            return None

    def schedule_save(self, payload: dict[str, Any]) -> None:
        """Schedule a debounced save (called ONLY when semantic state actually changed)."""
        self._pending_payload = payload
        self._store.async_delay_save(self._provide_payload, self._save_delay_s)

    async def async_save_now(self, payload: dict[str, Any]) -> None:
        """Flush compact semantic state immediately (e.g. on HA shutdown/unload)."""
        self._pending_payload = payload
        try:
            await self._store.async_save(payload)
        except Exception as exc:  # noqa: BLE001
            self._logger.error("log.storage.save_failed", "storage", exc)

    @callback
    def _provide_payload(self) -> dict[str, Any]:
        return self._pending_payload or {}
