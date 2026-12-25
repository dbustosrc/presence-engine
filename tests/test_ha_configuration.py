"""Native Home Assistant config flow, runtime, entity, and diagnostics checks."""

from __future__ import annotations

import importlib.util
import json
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock

HA_AVAILABLE = importlib.util.find_spec("homeassistant") is not None

if HA_AVAILABLE:
    import asyncio
    import threading
    from homeassistant.core import Event, HassJob, HassJobType, HomeAssistant, State, is_callback
    from homeassistant.helpers.config_validation import custom_serializer
    from presence_engine.binary_sensor import (
        PresenceAreaOccupancyBinarySensor,
        PresenceCoverageBinarySensor,
        PresenceHomeOccupiedBinarySensor,
    )
    from presence_engine.config_flow import PresenceEngineConfigFlow, PresenceEngineOptionsFlow
    from presence_engine.const import CONF_COMPARISON_MODE, CONF_CONFIGURATION, CONF_SAVE_DELAY
    from presence_engine.diagnostics import async_get_config_entry_diagnostics
    from presence_engine.infrastructure.runtime import HaPresenceRuntime
    from presence_engine.sensor import (
        PresenceHomeSummarySensor,
        PresencePersonDiagnosticsSensor,
        PresencePersonSensor,
        PresenceRevisionDiagnosticSensor,
        PresenceSnapshotDiagnosticSensor,
    )
    from probatio import to_field_list as convert


MINIMAL_HA_CONFIG = {
    "schema_version": 1,
    "areas": {"office": "second_floor", "kitchen": "first_floor"},
    "adjacency": {"office": [], "kitchen": []},
    "identities": {"person:david": "david", "person:nelly": "nelly"},
    "cameras": {},
    "frigate": {"url": "http://frigate.local", "password": "top-secret-password"},
    "sources": [
        {
            "source_id": "ble_david",
            "adapter": "bermuda_area",
            "identity": "david",
            "entity_ids": ["sensor.david_area"],
            "options": {"area_map": {"Office": "office", "Kitchen": "kitchen"}},
        }
    ],
}


@unittest.skipUnless(HA_AVAILABLE, "Requires a Home Assistant interpreter (CI Docker)")
class NativeHomeAssistantTests(unittest.IsolatedAsyncioTestCase):
    """Validate v1.0 config flow schemas, per-entity change suppression, and diagnostics."""

    async def test_config_and_options_flow_schemas_serialize_cleanly(self) -> None:
        from presence_engine.infrastructure.config_draft import SUPPORTED_ADAPTERS

        flow = PresenceEngineConfigFlow()
        flow.hass = SimpleNamespace(config_entries=SimpleNamespace(async_entries=lambda *a: []))
        flow._area_choices = lambda: [{"value": "office", "label": "Office"}]
        flow._floor_choices = lambda: [{"value": "second_floor", "label": "Second Floor"}]

        # Initial step shows graphical menu
        menu = await flow.async_step_user()
        self.assertEqual(menu["type"], "menu")
        self.assertIn("people", menu["menu_options"])
        self.assertIn("advanced", menu["menu_options"])

        # Every graphical form step serializes cleanly with HA probatio
        for step_name in ("people", "person_edit", "areas", "area_edit", "cameras", "camera_edit", "sources", "source_type", "advanced", "save"):
            res = await getattr(flow, f"async_step_{step_name}")()
            if "data_schema" in res:
                convert(res["data_schema"], custom_serializer=custom_serializer)

        for adapter in SUPPORTED_ADAPTERS:
            flow._selected_id = ""
            flow._selected_adapter = adapter
            res = await flow.async_step_source_edit()
            convert(res["data_schema"], custom_serializer=custom_serializer)

        # Graphical person creation works without touching JSON
        flow._selected_id = ""
        res = await flow.async_step_person_edit(
            {
                "person_id": "ana_perez",
                "person_entity": "person.ana",
                "bermuda_entity": "sensor.ana_area",
                "gps_entities": ["device_tracker.ana_gps"],
                "gps_ttl_seconds": 600,
                "face_names": ["Ana"],
            }
        )
        self.assertEqual(res["type"], "menu")
        self.assertIn("ana_perez", flow._draft.person_ids())

        # Invalid JSON in optional advanced step yields invalid_configuration error
        bad = await flow.async_step_advanced({CONF_CONFIGURATION: "{not valid json"})
        self.assertEqual(bad["errors"][CONF_CONFIGURATION], "invalid_configuration")

        # Options flow serializes cleanly including collapsible timings section
        opt_entry = SimpleNamespace(options={})
        opt_flow = PresenceEngineOptionsFlow()
        opt_flow.handler = "test_entry_1"
        opt_flow.hass = SimpleNamespace(
            config_entries=SimpleNamespace(async_get_known_entry=lambda _hid: opt_entry)
        )
        opt_step = await opt_flow.async_step_init()
        self.assertTrue(convert(opt_step["data_schema"], custom_serializer=custom_serializer))
        defaults = opt_step["data_schema"]({})
        self.assertFalse(defaults[CONF_COMPARISON_MODE])
        self.assertEqual(defaults[CONF_SAVE_DELAY], 30.0)
        self.assertIn("timings", defaults)

    async def test_per_entity_suppression_and_redacted_diagnostics(self) -> None:
        hass = HomeAssistant("/tmp/presence-engine-v1-test")
        entry = SimpleNamespace(
            entry_id="test_entry_1",
            data={CONF_CONFIGURATION: MINIMAL_HA_CONFIG},
            options={},
            runtime_data=None,
        )
        store = SimpleNamespace(
            async_load=AsyncMock(return_value=None),
            schedule_save=Mock(),
            async_save_now=AsyncMock(),
        )
        runtime = HaPresenceRuntime(hass=hass, entry=entry, store=store)
        entry.runtime_data = runtime

        # Diagnostic entities are disabled by default
        self.assertFalse(PresenceSnapshotDiagnosticSensor(runtime).entity_registry_enabled_default)
        self.assertFalse(PresenceRevisionDiagnosticSensor(runtime).entity_registry_enabled_default)
        self.assertFalse(PresencePersonDiagnosticsSensor(runtime, "david").entity_registry_enabled_default)

        # Primary entities: david & nelly sensors + home/area binary sensors
        david_sensor = PresencePersonSensor(runtime, "david")
        nelly_sensor = PresencePersonSensor(runtime, "nelly")
        office_bin = PresenceAreaOccupancyBinarySensor(runtime, "office")
        kitchen_bin = PresenceAreaOccupancyBinarySensor(runtime, "kitchen")
        home_bin = PresenceHomeOccupiedBinarySensor(runtime)
        summary = PresenceHomeSummarySensor(runtime)
        coverage = PresenceCoverageBinarySensor(runtime)

        for ent in (david_sensor, nelly_sensor, office_bin, kitchen_bin, home_bin, summary, coverage):
            ent.async_write_ha_state = Mock()
            ent._last_fingerprint = ent._compute_fingerprint(runtime.snapshot)
            runtime.add_snapshot_listener(ent._on_snapshot)

        # Simulate David entering Office
        from presence_engine.domain.models import EvidenceKind, NormalizedSignal, SignalTier

        result = runtime._engine.ingest_and_evaluate(
            [
                NormalizedSignal(
                    signal_key="ble:david",
                    source_id="ble_david",
                    tier=SignalTier.BLE,
                    kind=EvidenceKind.BERMUDA_AREA,
                    is_active=True,
                    observed_at=100.0,
                    area_id="office",
                    person_id="david",
                )
            ],
            100.0,
        )
        runtime._dispatch_result(result)

        # David, office, home_occupied, summary updated ONCE; absent Nelly & empty Kitchen wrote ZERO times!
        self.assertEqual(david_sensor.async_write_ha_state.call_count, 1)
        self.assertEqual(office_bin.async_write_ha_state.call_count, 1)
        self.assertEqual(home_bin.async_write_ha_state.call_count, 1)
        self.assertEqual(summary.async_write_ha_state.call_count, 1)
        self.assertEqual(nelly_sensor.async_write_ha_state.call_count, 0)
        self.assertEqual(kitchen_bin.async_write_ha_state.call_count, 0)
        self.assertEqual(coverage.async_write_ha_state.call_count, 0)

        # Diagnostics never leak secrets
        diag = await async_get_config_entry_diagnostics(hass, entry)
        self.assertNotIn("top-secret-password", json.dumps(diag))
        self.assertEqual(diag["snapshot"]["count"], 1)

    async def test_runtime_callbacks_classified_as_event_loop_callbacks(self) -> None:
        """Native HassJob regression: state & MQTT listeners must run on the event loop."""
        loop = asyncio.get_running_loop()
        prev_debug = loop.get_debug()
        loop.set_debug(True)
        try:
            hass = HomeAssistant("/tmp/presence-engine-v1-callback-test")
            entry = SimpleNamespace(
                entry_id="test_entry_cb",
                data={
                    CONF_CONFIGURATION: {
                        **MINIMAL_HA_CONFIG,
                        "sources": [
                            *MINIMAL_HA_CONFIG["sources"],
                            {
                                "source_id": "frigate_events",
                                "adapter": "frigate_events",
                                "mqtt_topics": ["frigate/events"],
                                "options": {},
                            },
                        ],
                    }
                },
                options={},
                runtime_data=None,
            )
            store = SimpleNamespace(
                async_load=AsyncMock(return_value=None),
                schedule_save=Mock(),
                async_save_now=AsyncMock(),
            )
            runtime = HaPresenceRuntime(hass=hass, entry=entry, store=store)

            for method in (
                runtime._on_state_change,
                runtime._on_mqtt_message,
                runtime._flush_coalesced_batch,
                runtime._on_deadline,
            ):
                self.assertTrue(is_callback(method), f"{method.__name__} must be @callback")
                job = HassJob(method)
                self.assertEqual(
                    job.job_type,
                    HassJobType.Callback,
                    f"{method.__name__} must classify as HassJobType.Callback, got {job.job_type}",
                )

            main_thread = threading.get_ident()
            observed_threads: list[int] = []
            orig_enqueue = runtime._enqueue_signals

            def _tracked_enqueue(signals: list) -> None:
                observed_threads.append(threading.get_ident())
                orig_enqueue(signals)

            runtime._enqueue_signals = _tracked_enqueue  # type: ignore[method-assign]

            state_job = HassJob(runtime._on_state_change)
            state_event = Event(
                "state_changed",
                {
                    "entity_id": "sensor.david_area",
                    "new_state": State("sensor.david_area", "Office"),
                },
            )
            fut = hass.async_run_hass_job(state_job, state_event)
            if fut is not None:
                await fut
            self.assertEqual(observed_threads[-1], main_thread)
            self.assertIsNotNone(runtime._coalesce_handle)
            runtime._coalesce_handle.cancel()
            runtime._coalesce_handle = None

            mqtt_job = HassJob(runtime._on_mqtt_message)
            mqtt_msg = SimpleNamespace(
                topic="frigate/events",
                payload=json.dumps({"type": "new", "after": {"id": "ev1", "label": "person"}}),
            )
            fut2 = hass.async_run_hass_job(mqtt_job, mqtt_msg)
            if fut2 is not None:
                await fut2
            if runtime._coalesce_handle is not None:
                runtime._coalesce_handle.cancel()
                runtime._coalesce_handle = None
        finally:
            loop.set_debug(prev_debug)


if __name__ == "__main__":
    unittest.main()
