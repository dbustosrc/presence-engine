"""Unit tests for ConfigDraft graphical mutations and runtime policy options."""

from __future__ import annotations

import unittest

from presence_engine.infrastructure.config_draft import ConfigDraft, mapping_to_rows, rows_to_mapping
from presence_engine.infrastructure.runtime import _policies_from_options


class ConfigDraftTests(unittest.TestCase):
    """Verify pure draft CRUD operations for people, areas, cameras, and sources."""

    def test_area_and_person_full_lifecycle(self) -> None:
        draft = ConfigDraft()
        draft.upsert_area("office", "second_floor", [])
        draft.upsert_area("hallway", "second_floor", ["office"])
        self.assertEqual(draft.area_ids(), ["hallway", "office"])

        # Add person with all 4 sensor types + face name
        draft.upsert_person(
            "Ana Perez",
            person_entity="person.ana",
            bermuda_entity="sensor.ana_area",
            wifi_entity="device_tracker.ana_wifi",
            gps_entities=["device_tracker.ana_gps", "device_tracker.ana_gmaps"],
            gps_ttl_seconds=600,
            face_names=["Ana Pérez"],
        )
        self.assertIn("ana_perez", draft.person_ids())
        profile = draft.get_person_profile("ana_perez")
        self.assertEqual(profile["person_entity"], "person.ana")
        self.assertEqual(profile["bermuda_entity"], "sensor.ana_area")
        self.assertEqual(profile["wifi_entity"], "device_tracker.ana_wifi")
        self.assertEqual(profile["gps_entities"], ["device_tracker.ana_gmaps", "device_tracker.ana_gps"])
        self.assertEqual(profile["gps_ttl_seconds"], 600)
        self.assertEqual(profile["face_names"], ["Ana Pérez"])

        # Update person removing Wi-Fi and one GPS tracker cleanly
        draft.upsert_person(
            "ana_perez",
            person_entity="person.ana",
            bermuda_entity="sensor.ana_area",
            wifi_entity=None,
            gps_entities=["device_tracker.ana_gps"],
            gps_ttl_seconds=900,
            face_names=[],
        )
        profile2 = draft.get_person_profile("ana_perez")
        self.assertIsNone(profile2["wifi_entity"])
        self.assertEqual(profile2["gps_entities"], ["device_tracker.ana_gps"])
        self.assertEqual(profile2["face_names"], [])

        # Remove person cleanly cleans sources & identities
        draft.remove_person("ana_perez")
        self.assertNotIn("ana_perez", draft.person_ids())

    def test_area_deletion_blocked_when_referenced_by_source_or_camera(self) -> None:
        draft = ConfigDraft()
        draft.upsert_area("kitchen", "first_floor", [])
        draft.upsert_source(
            "radar_kitchen",
            adapter="binary_presence",
            enabled=True,
            area="kitchen",
            floor="first_floor",
            identity=None,
            entity_ids=["binary_sensor.kitchen_radar"],
            topics=[],
            expires_after_seconds=None,
            options_updates={},
        )
        with self.assertRaises(ValueError):
            draft.remove_area("kitchen")

        draft.remove_source("radar_kitchen")
        draft.remove_area("kitchen")
        self.assertEqual(draft.area_ids(), [])

    def test_camera_upsert_preserves_unknown_keys_and_kv_roundtrip(self) -> None:
        draft = ConfigDraft({"areas": {"living_room": "first_floor"}, "cameras": {"cam1": {"floor": "first_floor", "custom_meta": 42}}})
        draft.upsert_camera(
            "cam1",
            floor_id="first_floor",
            fixed_area="living_room",
            admission_mode="any_detection",
            zone_to_area={"living-room": "living_room"},
        )
        self.assertEqual(draft.data["cameras"]["cam1"]["custom_meta"], 42)
        rows = mapping_to_rows({"sensor.z1": "living_room", "sensor.z3": None})
        restored = rows_to_mapping(rows, allow_empty_as_none=True)
        self.assertEqual(restored, {"sensor.z1": "living_room", "sensor.z3": None})

    def test_policies_from_options_reads_timings_section(self) -> None:
        policies = _policies_from_options(
            {
                "comparison_mode": False,
                "save_delay_seconds": 30,
                "timings": {
                    "ble_unknown_debounce_s": 8,
                    "away_grace_ttl_s": 120,
                    "virtual_hold_ttl_s": 240,
                    "face_hold_s": 60,
                    "source_health_debounce_s": 20,
                },
            }
        )
        self.assertEqual(policies.ble_unknown_debounce_s, 8.0)
        self.assertEqual(policies.away_grace_ttl_s, 120.0)
        self.assertEqual(policies.virtual_hold_ttl_s, 240.0)
        self.assertEqual(policies.face_hold_s, 60.0)
        self.assertEqual(policies.source_health_debounce_s, 20.0)


if __name__ == "__main__":
    unittest.main()
