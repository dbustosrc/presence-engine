"""Tests for v1.0 sensor-family adapters, config_loader, and memoized SnapshotPresenter."""

from __future__ import annotations

import unittest

from presence_engine.adapters.config_loader import (
    build_default_adapter_factory,
    load_configuration,
)
from presence_engine.adapters.presenter import SnapshotPresenter
from presence_engine.application.engine import PresenceEngineUseCase
from presence_engine.domain.models import EvidenceKind, SignalTier
from presence_engine.domain.policies import EnginePolicies


SAMPLE_CONFIG = {
    "schema_version": 1,
    "areas": {
        "office": "second_floor",
        "living_room": "first_floor",
        "dining_room": "first_floor",
        "kitchen": "first_floor",
        "garage": "first_floor",
    },
    "adjacency": {
        "living_room": ["dining_room", "kitchen"],
        "dining_room": ["living_room", "kitchen"],
        "kitchen": ["living_room", "dining_room"],
    },
    "identities": {"person:david": "david_bustos"},
    "cameras": {
        "first-floor_camera": {
            "floor": "first_floor",
            "movement_entity_id": "input_select.ptz_status",
            "moving_states": ["Moving"],
            "profile_entity_id": "select.ptz_profile",
            "profile_to_area": {"living": "living_room"},
            "zone_to_area": {"dining-room": "dining_room", "kitchen": "kitchen"},
        },
        "front-door_camera": {
            "floor": "first_floor",
            "admission_mode": "mapped_current_zone",
            "zone_to_area": {"garage": "garage"},
        },
    },
    "sources": [
        {
            "source_id": "radar_office",
            "adapter": "binary_presence",
            "area": "office",
            "entity_ids": ["binary_sensor.office_radar", "sensor.office_target_x"],
            "options": {"radar_channels": {"sensor.office_target_x": {"metric": "x"}}},
        },
        {
            "source_id": "mtr_kitchen",
            "adapter": "mtr_count",
            "entity_ids": [
                "sensor.kitchen_zone_1",
                "sensor.kitchen_zone_2",
                "sensor.kitchen_target_1_x",
            ],
            "options": {
                "zone_areas": {
                    "sensor.kitchen_zone_1": "kitchen",
                    "sensor.kitchen_zone_2": "dining_room",
                }
            },
        },
        {
            "source_id": "ble_david",
            "adapter": "bermuda_area",
            "identity": "david_bustos",
            "entity_ids": ["sensor.pixel_area"],
            "options": {"area_map": {"Office": "office", "Living Room": "living_room"}},
        },
        {
            "source_id": "wifi_david",
            "adapter": "wifi_tracker",
            "identity": "david_bustos",
            "entity_ids": ["device_tracker.pixel_wifi"],
            "options": {"ap_attribute": "connected_ap", "ap_area_map": {"AP Office": "office"}},
        },
        {
            "source_id": "person_david",
            "adapter": "person_home",
            "identity": "david_bustos",
            "entity_ids": ["person.david"],
            "options": {"ignored_source_prefixes": ["device_tracker.indoor_"]},
        },
        {
            "source_id": "frigate_events",
            "adapter": "frigate_events",
            "topics": ["frigate/events"],
            "options": {"labels": ["person", "dog", "cat"]},
        },
        {
            "source_id": "frigate_faces",
            "adapter": "frigate_face",
            "topics": ["frigate/tracked_object_update"],
            "options": {
                "recognition_threshold": 0.9,
                "identity_map": {"David Bustos": "david_bustos"},
            },
        },
        {
            "source_id": "cam_health",
            "adapter": "source_health",
            "entity_ids": ["sensor.cam_health"],
            "options": {"healthy_states": ["ok", "online"]},
        },
        {
            "source_id": "legacy_light_activity",
            "adapter": "auxiliary_activity",
            "area": "office",
            "entity_ids": ["light.office"],
        },
    ],
}


class AdaptersAndPresenterTests(unittest.TestCase):
    """Verify config loading, all adapter families, and lean presenter guarantees."""

    def setUp(self) -> None:
        self.policies = EnginePolicies()
        self.loaded = load_configuration(SAMPLE_CONFIG)
        self.factory, self.geometry = build_default_adapter_factory(
            self.loaded.cameras, self.policies
        )

    def test_config_loader_skips_retired_adapters_and_raw_radar_xy_channels(self) -> None:
        self.assertNotIn("light.office", self.loaded.entity_to_sources)
        self.assertNotIn("sensor.office_target_x", self.loaded.entity_to_sources)
        self.assertNotIn("sensor.kitchen_target_1_x", self.loaded.entity_to_sources)
        self.assertIn("binary_sensor.office_radar", self.loaded.entity_to_sources)
        self.assertIn("sensor.kitchen_zone_1", self.loaded.entity_to_sources)
        self.assertEqual(
            self.loaded.topology.radar_monitored_areas,
            frozenset({"office", "kitchen", "dining_room"}),
        )

    def test_frigate_events_respects_ptz_movement_and_mapped_zone_mode(self) -> None:
        ev_adapter = self.factory.get("frigate_events")
        assert ev_adapter is not None
        src = next(s for s in self.loaded.enabled_sources if s["source_id"] == "frigate_events")

        # Front door camera requires mapped_current_zone: outside garage zone -> inactive
        out_sigs = ev_adapter.parse_mqtt_message(
            src,
            "frigate/events",
            {"type": "new", "after": {"id": "e1", "camera": "front-door_camera", "label": "person", "current_zones": []}},
            100.0,
        )
        self.assertFalse(out_sigs[0].is_active)

        # PTZ moving suppresses area resolution
        self.geometry.update_entity_state("input_select.ptz_status", "Moving")
        moving_sigs = ev_adapter.parse_mqtt_message(
            src,
            "frigate/events",
            {"type": "new", "after": {"id": "e2", "camera": "first-floor_camera", "label": "person", "current_zones": ["dining-room"]}},
            101.0,
        )
        self.assertFalse(moving_sigs[0].is_active)

        # PTZ stable resolves dining_room cleanly
        self.geometry.update_entity_state("input_select.ptz_status", "Available")
        ok_sigs = ev_adapter.parse_mqtt_message(
            src,
            "frigate/events",
            {"type": "new", "after": {"id": "e2", "camera": "first-floor_camera", "label": "dog", "current_zones": ["dining-room"]}},
            102.0,
        )
        self.assertTrue(ok_sigs[0].is_active)
        self.assertEqual(ok_sigs[0].area_id, "dining_room")
        self.assertEqual(ok_sigs[0].kind, EvidenceKind.CAMERA_PET)

    def test_frigate_face_filters_below_threshold_and_maps_identity(self) -> None:
        face_adapter = self.factory.get("frigate_face")
        assert face_adapter is not None
        src = next(s for s in self.loaded.enabled_sources if s["source_id"] == "frigate_faces")

        low = face_adapter.parse_mqtt_message(
            src,
            "frigate/tracked_object_update",
            {"camera": "first-floor_camera", "name": "David Bustos", "score": 0.72, "current_zones": ["kitchen"]},
            100.0,
        )
        self.assertEqual(low, [])

        high = face_adapter.parse_mqtt_message(
            src,
            "frigate/tracked_object_update",
            {"camera": "first-floor_camera", "name": "David Bustos", "score": 0.94, "current_zones": ["kitchen"]},
            100.0,
        )
        self.assertEqual(len(high), 1)
        self.assertEqual(high[0].tier, SignalTier.FACE)
        self.assertEqual(high[0].person_id, "david_bustos")
        self.assertEqual(high[0].area_id, "kitchen")

    def test_frigate_face_correlates_detection_timestamp_and_area_from_frigate_event(self) -> None:
        ev_adapter = self.factory.get("frigate_events")
        face_adapter = self.factory.get("frigate_face")
        assert ev_adapter is not None and face_adapter is not None
        ev_src = next(s for s in self.loaded.enabled_sources if s["source_id"] == "frigate_events")
        face_src = next(s for s in self.loaded.enabled_sources if s["source_id"] == "frigate_faces")

        # Non-face tracked_object_update messages are ignored cleanly.
        non_face = face_adapter.parse_mqtt_message(
            face_src,
            "frigate/tracked_object_update",
            {"type": "description", "camera": "first-floor_camera", "name": "David Bustos", "score": 0.99},
            1000.0,
        )
        self.assertEqual(non_face, [])

        # Frigate detects person in kitchen at frame_time=1001.0 (event ends at 1002.0).
        ev_adapter.parse_mqtt_message(
            ev_src,
            "frigate/events",
            {
                "type": "new",
                "after": {
                    "id": "1000.0-abc",
                    "camera": "first-floor_camera",
                    "label": "person",
                    "start_time": 1000.0,
                    "frame_time": 1001.0,
                    "current_zones": ["kitchen"],
                },
            },
            1001.2,
        )
        ev_adapter.parse_mqtt_message(
            ev_src,
            "frigate/events",
            {
                "type": "end",
                "after": {
                    "id": "1000.0-abc",
                    "camera": "first-floor_camera",
                    "label": "person",
                    "start_time": 1000.0,
                    "frame_time": 1001.0,
                    "end_time": 1002.0,
                    "current_zones": [],
                },
            },
            1002.1,
        )

        # Late highres face recognition arrives at t=1006.0 with recognized_at timestamp and NO zones.
        face_sigs = face_adapter.parse_mqtt_message(
            face_src,
            "presence_engine/frigate_face/highres",
            {
                "type": "face",
                "id": "1000.0-abc",
                "camera": "first-floor_camera",
                "timestamp": 1005.8,
                "name": "David Bustos",
                "score": 0.96,
            },
            1006.0,
        )
        self.assertEqual(len(face_sigs), 1)
        self.assertEqual(face_sigs[0].area_id, "kitchen")
        self.assertEqual(face_sigs[0].observed_at, 1001.0)
        self.assertEqual(face_sigs[0].expires_at, 1001.0 + self.policies.face_hold_s)
        self.assertTrue(face_sigs[0].metadata["track_ended"])

        # Already expired on arrival (arrives > face_hold_s after detection) -> discarded.
        too_late = face_adapter.parse_mqtt_message(
            face_src,
            "presence_engine/frigate_face/highres",
            {
                "type": "face",
                "id": "1000.0-abc",
                "camera": "first-floor_camera",
                "timestamp": 1060.0,
                "name": "David Bustos",
                "score": 0.96,
            },
            1060.0,
        )
        self.assertEqual(too_late, [])

    def test_person_home_keeps_phone_gps_and_ignores_legacy_indoor_loop(self) -> None:
        person_adapter = self.factory.get("person_home")
        assert person_adapter is not None
        src = next(s for s in self.loaded.enabled_sources if s["source_id"] == "person_david")

        kept = person_adapter.parse_entity_state(
            src, "person.david", "home", {"source": "device_tracker.pixel_10_pro"}, 100.0
        )
        self.assertEqual(len(kept), 1)
        self.assertTrue(kept[0].is_active)

        ignored = person_adapter.parse_entity_state(
            src, "person.david", "home", {"source": "device_tracker.indoor_david_bustos"}, 100.0
        )
        self.assertEqual(ignored, [])

    def test_presenter_omits_global_revision_from_person_and_area_attrs_and_memoizes(self) -> None:
        engine = PresenceEngineUseCase(self.loaded.topology, self.policies)
        ble_adapter = self.factory.get("bermuda_area")
        assert ble_adapter is not None
        src = next(s for s in self.loaded.enabled_sources if s["source_id"] == "ble_david")
        sigs = ble_adapter.parse_entity_state(src, "sensor.pixel_area", "Office", {}, 100.0)
        snap = engine.ingest_and_evaluate(sigs, 100.0).snapshot

        presenter = SnapshotPresenter()
        p_state, p_attrs = presenter.person_state_and_attrs(snap.people["david_bustos"])
        self.assertEqual(p_state, "office")
        self.assertNotIn("revision", p_attrs)
        self.assertNotIn("snapshot_id", p_attrs)

        a_state, a_attrs = presenter.area_state_and_attrs(snap.areas["office"])
        self.assertTrue(a_state)
        self.assertNotIn("revision", a_attrs)
        self.assertNotIn("snapshot_id", a_attrs)

        # Memoization returns exact same dict object for the same snapshot revision
        first_summary = presenter.home_summary_attrs(snap)
        second_summary = presenter.home_summary_attrs(snap)
        self.assertIs(first_summary, second_summary)


if __name__ == "__main__":
    unittest.main()
