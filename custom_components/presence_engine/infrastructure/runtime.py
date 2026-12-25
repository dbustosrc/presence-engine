"""Home Assistant runtime coordinator with 200ms burst coalescing and lean I/O."""

from __future__ import annotations

import json
import time
from typing import Any, Callable

try:
    from homeassistant.core import callback
except ImportError:  # pragma: no cover - local stdlib unit tests without HA

    def callback(func: Any) -> Any:
        return func

from ..adapters.config_loader import (
    LoadedConfiguration,
    build_default_adapter_factory,
    load_configuration,
)
from ..adapters.presenter import SnapshotPresenter
from ..application.engine import EvaluationResult, PresenceEngineUseCase
from ..const import (
    CONF_AWAY_GRACE,
    CONF_BLE_DEBOUNCE,
    CONF_CONFIGURATION,
    CONF_FACE_HOLD,
    CONF_HEALTH_DEBOUNCE,
    CONF_SAVE_DELAY,
    CONF_VIRTUAL_HOLD,
    DEFAULT_SAVE_DELAY,
    EVENT_RESULT,
    STORAGE_KEY_PREFIX,
    STORAGE_VERSION,
)
from ..domain.models import DetectionEvent, HomeSnapshot, NormalizedSignal
from ..domain.policies import EnginePolicies
from ..domain.ports import LoggerPort, StateStorePort
from .logging import StructuredJsonLogger
from .storage import HaStateStoreRepository

SnapshotListener = Callable[[HomeSnapshot], None]
EventListener = Callable[[DetectionEvent], None]


class HaPresenceRuntime:
    """Connects Home Assistant events & MQTT topics to the pure PresenceEngineUseCase."""

    def __init__(
        self,
        hass: Any,
        entry: Any,
        policies: EnginePolicies | None = None,
        store: StateStorePort | None = None,
        logger: LoggerPort | None = None,
    ) -> None:
        self._hass = hass
        self._entry = entry
        self._policies = policies or _policies_from_options(entry.options or {})
        self._logger: LoggerPort = logger or StructuredJsonLogger()
        raw_cfg = (entry.data or {}).get(CONF_CONFIGURATION) or {}
        self._config: LoadedConfiguration = load_configuration(raw_cfg)
        self._factory, self._geometry = build_default_adapter_factory(
            self._config.cameras, self._policies
        )
        self._engine = PresenceEngineUseCase(self._config.topology, self._policies)
        self._presenter = SnapshotPresenter()

        save_delay = float((entry.options or {}).get(CONF_SAVE_DELAY, DEFAULT_SAVE_DELAY))
        self._store: StateStorePort = store or HaStateStoreRepository(
            hass=hass,
            storage_key=f"{STORAGE_KEY_PREFIX}.{entry.entry_id}",
            storage_version=STORAGE_VERSION,
            save_delay_s=save_delay,
            logger=self._logger,
        )

        self._snapshot_listeners: list[SnapshotListener] = []
        self._event_listeners: list[EventListener] = []
        self._unsubs: list[Callable[[], None]] = []
        self._pending_signals: list[NormalizedSignal] = []
        self._coalesce_handle: Any = None
        self._deadline_handle: Any = None

    @property
    def entry_id(self) -> str:
        return str(self._entry.entry_id)

    @property
    def config(self) -> LoadedConfiguration:
        return self._config

    @property
    def presenter(self) -> SnapshotPresenter:
        return self._presenter

    @property
    def snapshot(self) -> HomeSnapshot:
        return self._engine.snapshot

    def add_snapshot_listener(self, listener: SnapshotListener) -> Callable[[], None]:
        """Register an entity callback invoked only on semantic snapshot changes."""
        self._snapshot_listeners.append(listener)
        return lambda: self._remove_listener(self._snapshot_listeners, listener)

    def add_event_listener(self, listener: EventListener) -> Callable[[], None]:
        """Register a listener for semantic detection events."""
        self._event_listeners.append(listener)
        return lambda: self._remove_listener(self._event_listeners, listener)

    async def async_start(self) -> None:
        """Restore compact state, seed current HA states, and subscribe selectively."""
        persisted = await self._store.async_load()
        self._engine.restore_state(persisted)

        now = time.time()
        self._seed_initial_states(now)
        self._engine.evaluate(now)
        self._schedule_next_deadline(now)

        self._subscribe_entities()
        await self._async_subscribe_mqtt()
        self._subscribe_shutdown()

        self._logger.info(
            "log.runtime.started",
            self.entry_id,
            {
                "areas": len(self._config.topology.areas),
                "people": len(self._config.topology.known_people),
                "subscribed_entities": len(self._config.entity_to_sources),
                "mqtt_topics": len(self._config.topic_to_sources),
            },
        )

    async def async_stop(self) -> None:
        """Cancel timers, unsubscribe listeners, and flush compact state to disk."""
        if self._coalesce_handle is not None:
            self._coalesce_handle.cancel()
            self._coalesce_handle = None
        if self._deadline_handle is not None:
            self._deadline_handle.cancel()
            self._deadline_handle = None
        for unsub in self._unsubs:
            try:
                unsub()
            except Exception as exc:  # noqa: BLE001
                self._logger.error("log.runtime.unsub_failed", self.entry_id, exc)
        self._unsubs.clear()
        await self._store.async_save_now(self._engine.dump_state())
        self._logger.info("log.runtime.stopped", self.entry_id)

    def get_snapshot_payload(self) -> dict[str, Any]:
        """Return full diagnostic snapshot payload for service calls."""
        return self._presenter.full_diagnostic_snapshot(self._engine.snapshot)

    def get_detection_payload(self, detection_id: str) -> dict[str, Any] | None:
        """Return serialized detection event by ID, or None if not found."""
        ev = self._engine.get_detection(detection_id)
        return self._presenter.format_detection_event(ev) if ev is not None else None

    def get_recent_detections_payload(self) -> list[dict[str, Any]]:
        """Return serialized bounded recent detection events for diagnostics."""
        return [
            self._presenter.format_detection_event(ev)
            for ev in self._engine.recent_detections()
        ]

    def _seed_initial_states(self, now: float) -> None:
        for eid in self._config.ptz_entity_ids:
            st = self._hass.states.get(eid)
            if st is not None:
                self._geometry.update_entity_state(eid, st.state)

        initial_signals: list[NormalizedSignal] = []
        for eid, sources in self._config.entity_to_sources.items():
            st = self._hass.states.get(eid)
            if st is None:
                continue
            attrs = dict(st.attributes or {})
            for src in sources:
                adapter = self._factory.get(str(src.get("adapter") or ""))
                if adapter is not None:
                    initial_signals.extend(
                        adapter.parse_entity_state(src, eid, st.state, attrs, now)
                    )
        if initial_signals:
            self._engine.ingest_and_evaluate(initial_signals, now)

    def _subscribe_entities(self) -> None:
        from homeassistant.helpers.event import async_track_state_change_event

        watched = sorted(set(self._config.entity_to_sources.keys()) | set(self._config.ptz_entity_ids))
        if not watched:
            return
        unsub = async_track_state_change_event(self._hass, watched, self._on_state_change)
        self._unsubs.append(unsub)

    async def _async_subscribe_mqtt(self) -> None:
        if not self._config.topic_to_sources:
            return
        try:
            from homeassistant.components import mqtt

            for topic in sorted(self._config.topic_to_sources.keys()):
                unsub = await mqtt.async_subscribe(self._hass, topic, self._on_mqtt_message)
                self._unsubs.append(unsub)
        except Exception as exc:  # noqa: BLE001
            self._logger.error("log.runtime.mqtt_subscribe_failed", self.entry_id, exc)

    def _subscribe_shutdown(self) -> None:
        from homeassistant.const import EVENT_HOMEASSISTANT_STOP

        async def _on_stop(_event: Any) -> None:
            await self._store.async_save_now(self._engine.dump_state())

        unsub = self._hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, _on_stop)
        self._unsubs.append(unsub)

    @callback
    def _on_state_change(self, event: Any) -> None:
        data = event.data or {}
        eid = data.get("entity_id")
        new_state = data.get("new_state")
        if not eid or new_state is None:
            return

        now = time.time()
        if eid in self._config.ptz_entity_ids:
            self._geometry.update_entity_state(eid, new_state.state)

        attrs = dict(new_state.attributes or {})
        parsed: list[NormalizedSignal] = []
        for src in self._config.entity_to_sources.get(eid, ()):
            adapter = self._factory.get(str(src.get("adapter") or ""))
            if adapter is None:
                continue
            try:
                parsed.extend(adapter.parse_entity_state(src, eid, new_state.state, attrs, now))
            except Exception as exc:  # noqa: BLE001
                self._logger.error(
                    "log.adapter.entity_parse_failed",
                    self.entry_id,
                    exc,
                    {"entity_id": eid, "source_id": src.get("source_id")},
                )
        if parsed:
            self._enqueue_signals(parsed)

    @callback
    def _on_mqtt_message(self, msg: Any) -> None:
        topic = getattr(msg, "topic", "")
        raw_payload = getattr(msg, "payload", "")
        if not topic or not raw_payload:
            return
        try:
            payload = json.loads(raw_payload) if isinstance(raw_payload, str) else raw_payload
        except Exception as exc:  # noqa: BLE001
            self._logger.warn("log.mqtt.invalid_json", self.entry_id, {"topic": topic, "err": str(exc)})
            return
        if not isinstance(payload, dict):
            return

        now = time.time()
        parsed: list[NormalizedSignal] = []
        for src in self._config.topic_to_sources.get(topic, ()):
            adapter = self._factory.get(str(src.get("adapter") or ""))
            if adapter is None:
                continue
            try:
                parsed.extend(adapter.parse_mqtt_message(src, topic, payload, now))
            except Exception as exc:  # noqa: BLE001
                self._logger.error(
                    "log.adapter.mqtt_parse_failed",
                    self.entry_id,
                    exc,
                    {"topic": topic, "source_id": src.get("source_id")},
                )
        if parsed:
            self._enqueue_signals(parsed)

    def _enqueue_signals(self, signals: list[NormalizedSignal]) -> None:
        self._pending_signals.extend(signals)
        if self._coalesce_handle is not None:
            return
        self._coalesce_handle = self._hass.loop.call_later(
            self._policies.coalesce_window_s,
            self._flush_coalesced_batch,
        )

    @callback
    def _flush_coalesced_batch(self) -> None:
        self._coalesce_handle = None
        batch = self._pending_signals
        self._pending_signals = []
        if not batch:
            return
        now = time.time()
        result = self._engine.ingest_and_evaluate(batch, now)
        self._dispatch_result(result)
        self._schedule_next_deadline(now)

    def _schedule_next_deadline(self, now: float) -> None:
        if self._deadline_handle is not None:
            self._deadline_handle.cancel()
            self._deadline_handle = None
        deadline = self._engine.next_deadline(now)
        if deadline is None or getattr(self._hass, "loop", None) is None:
            return
        delay = max(0.05, deadline - now + 0.05)
        self._deadline_handle = self._hass.loop.call_later(delay, self._on_deadline)

    @callback
    def _on_deadline(self) -> None:
        self._deadline_handle = None
        now = time.time()
        result = self._engine.evaluate(now)
        self._dispatch_result(result)
        self._schedule_next_deadline(now)

    def _dispatch_result(self, result: EvaluationResult) -> None:
        if not result.semantic_changed:
            return
        # Persist compact state ONLY when semantic state actually changed.
        self._store.schedule_save(self._engine.dump_state())

        for listener in list(self._snapshot_listeners):
            try:
                listener(result.snapshot)
            except Exception as exc:  # noqa: BLE001
                self._logger.error("log.runtime.listener_failed", self.entry_id, exc)

        for ev in result.events:
            formatted = self._presenter.format_detection_event(ev)
            self._hass.bus.async_fire(EVENT_RESULT, formatted)
            for ev_listener in list(self._event_listeners):
                try:
                    ev_listener(ev)
                except Exception as exc:  # noqa: BLE001
                    self._logger.error("log.runtime.event_listener_failed", self.entry_id, exc)

    @staticmethod
    def _remove_listener(target: list[Any], item: Any) -> None:
        try:
            target.remove(item)
        except ValueError:
            pass


def _policies_from_options(options: dict[str, Any]) -> EnginePolicies:
    """Build EnginePolicies overriding defaults with user-configured runtime options."""
    defaults = EnginePolicies()
    timings = options.get("timings") if isinstance(options.get("timings"), dict) else options
    return EnginePolicies(
        ble_unknown_debounce_s=float(timings.get(CONF_BLE_DEBOUNCE, defaults.ble_unknown_debounce_s)),
        away_grace_ttl_s=float(timings.get(CONF_AWAY_GRACE, defaults.away_grace_ttl_s)),
        virtual_hold_ttl_s=float(timings.get(CONF_VIRTUAL_HOLD, defaults.virtual_hold_ttl_s)),
        face_hold_s=float(timings.get(CONF_FACE_HOLD, defaults.face_hold_s)),
        source_health_debounce_s=float(
            timings.get(CONF_HEALTH_DEBOUNCE, defaults.source_health_debounce_s)
        ),
    )
