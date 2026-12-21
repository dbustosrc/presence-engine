"""Unit tests for the 4-stage Presence Engine v1.0 Clean Architecture pipeline."""

from __future__ import annotations

import json
import unittest

from presence_engine.application.engine import PresenceEngineUseCase
from presence_engine.domain.models import (
    AreaDefinition,
    EvidenceKind,
    NormalizedSignal,
    SignalTier,
    Topology,
)
from presence_engine.domain.policies import EnginePolicies


def _build_topology() -> Topology:
    areas = {
        "office": AreaDefinition("office", "second_floor", frozenset({"hallway"})),
        "hallway": AreaDefinition(
            "hallway", "second_floor", frozenset({"office", "master_bedroom", "living_room"})
        ),
        "master_bedroom": AreaDefinition("master_bedroom", "second_floor", frozenset({"hallway"})),
        "living_room": AreaDefinition(
            "living_room", "first_floor", frozenset({"hallway", "dining_room", "kitchen"})
        ),
        "dining_room": AreaDefinition(
            "dining_room", "first_floor", frozenset({"living_room", "kitchen"})
        ),
        "kitchen": AreaDefinition(
            "kitchen", "first_floor", frozenset({"living_room", "dining_room"})
        ),
    }
    return Topology(
        areas=areas,
        known_people=("david", "nelly"),
        radar_monitored_areas=frozenset({"office", "living_room", "dining_room", "kitchen"}),
    )


def _sig(
    key: str,
    tier: SignalTier,
    kind: EvidenceKind,
    *,
    active: bool = True,
    now: float = 1000.0,
    area: str | None = None,
    person: str | None = None,
    count: int = 0,
    confidence: float = 1.0,
    distance_m: float | None = None,
    expires_at: float | None = None,
    source_id: str = "src",
    healthy: bool = True,
) -> NormalizedSignal:
    return NormalizedSignal(
        signal_key=key,
        source_id=source_id,
        tier=tier,
        kind=kind,
        is_active=active,
        observed_at=now,
        area_id=area,
        person_id=person,
        count=count,
        confidence=confidence,
        distance_m=distance_m,
        expires_at=expires_at,
        is_healthy=healthy,
    )


class PipelineCoreTests(unittest.TestCase):
    """Verify binary decided outputs, strict hierarchy, zero duplication, and stability."""

    def setUp(self) -> None:
        self.topology = _build_topology()
        self.policies = EnginePolicies()
        self.engine = PresenceEngineUseCase(self.topology, self.policies)

    def test_strict_hierarchy_wifi_never_overrides_or_duplicates_ble(self) -> None:
        res = self.engine.ingest_and_evaluate(
            [
                _sig("ble:david", SignalTier.BLE, EvidenceKind.BERMUDA_AREA, area="office", person="david", now=100.0),
                _sig("wifi:david", SignalTier.WIFI, EvidenceKind.WIFI_AP, area="master_bedroom", person="david", now=100.0),
            ],
            100.0,
        )
        snap = res.snapshot
        self.assertEqual(snap.people["david"].state, "office")
        self.assertEqual(snap.people["david"].source_tier, "ble")
        self.assertEqual(snap.areas["office"].occupants, ("david",))
        self.assertEqual(snap.areas["master_bedroom"].occupants, ())
        self.assertEqual(snap.total_count, 1)
        # Every person appears in at most one area
        all_occupants = [p for a in snap.areas.values() for p in a.occupants]
        self.assertEqual(all_occupants.count("david"), 1)

    def test_wifi_works_as_fallback_only_when_no_ble_or_face_exists(self) -> None:
        res = self.engine.ingest_and_evaluate(
            [
                _sig("wifi:nelly", SignalTier.WIFI, EvidenceKind.WIFI_AP, area="living_room", person="nelly", now=100.0),
            ],
            100.0,
        )
        self.assertEqual(res.snapshot.people["nelly"].state, "living_room")
        self.assertEqual(res.snapshot.people["nelly"].source_tier, "wifi")

    def test_face_recognition_overrides_ble_immediately(self) -> None:
        self.engine.ingest_and_evaluate(
            [_sig("ble:david", SignalTier.BLE, EvidenceKind.BERMUDA_AREA, area="living_room", person="david", now=100.0)],
            100.0,
        )
        res = self.engine.ingest_and_evaluate(
            [
                _sig(
                    "face:david",
                    SignalTier.FACE,
                    EvidenceKind.FACE_RECOGNITION,
                    area="hallway",
                    person="david",
                    confidence=0.95,
                    expires_at=145.0,
                    now=101.0,
                )
            ],
            101.0,
        )
        self.assertEqual(res.snapshot.people["david"].state, "hallway")
        self.assertEqual(res.snapshot.people["david"].source_tier, "face")
        self.assertEqual(res.events[0].event_type, "person_moved_area")
        self.assertEqual(self.engine.next_deadline(101.0), 145.0)

    def test_brief_ble_unknown_blip_never_drops_to_away_or_home(self) -> None:
        self.engine.ingest_and_evaluate(
            [
                _sig("person:david", SignalTier.HOME_SCOPE, EvidenceKind.PERSON_HOME, active=True, person="david", now=100.0),
                _sig("ble:david", SignalTier.BLE, EvidenceKind.BERMUDA_AREA, area="office", person="david", now=100.0),
            ],
            100.0,
        )
        # BLE drops to unknown for 5 seconds
        res = self.engine.ingest_and_evaluate(
            [_sig("ble:david", SignalTier.BLE, EvidenceKind.BERMUDA_AREA, active=False, area=None, person="david", now=105.0)],
            105.0,
        )
        self.assertFalse(res.semantic_changed)
        self.assertEqual(res.snapshot.people["david"].state, "office")
        self.assertTrue(res.snapshot.people["david"].is_home)
        self.assertFalse(res.snapshot.people["david"].is_virtual_hold)

    def test_virtual_hold_clears_immediately_upon_relocation(self) -> None:
        self.engine.ingest_and_evaluate(
            [
                _sig("person:david", SignalTier.HOME_SCOPE, EvidenceKind.PERSON_HOME, active=True, person="david", now=100.0),
                _sig("ble:david", SignalTier.BLE, EvidenceKind.BERMUDA_AREA, area="office", person="david", now=100.0),
            ],
            100.0,
        )
        # Drop BLE and advance beyond 12s debounce into virtual_hold
        self.engine.ingest_and_evaluate(
            [_sig("ble:david", SignalTier.BLE, EvidenceKind.BERMUDA_AREA, active=False, area=None, person="david", now=101.0)],
            101.0,
        )
        held = self.engine.evaluate(120.0)
        self.assertEqual(held.snapshot.people["david"].state, "office")
        self.assertTrue(held.snapshot.people["david"].is_virtual_hold)

        # Immediately detected in kitchen via BLE -> old virtual hold clears instantly!
        moved = self.engine.ingest_and_evaluate(
            [_sig("ble:david", SignalTier.BLE, EvidenceKind.BERMUDA_AREA, area="kitchen", person="david", now=125.0)],
            125.0,
        )
        self.assertEqual(moved.snapshot.people["david"].state, "kitchen")
        self.assertFalse(moved.snapshot.people["david"].is_virtual_hold)
        self.assertEqual(moved.snapshot.areas["office"].occupants, ())
        self.assertEqual(moved.snapshot.areas["kitchen"].occupants, ("david",))
        self.assertEqual(moved.snapshot.people["david"].decision_reason, "virtual_hold_cleared_by_ble")

    def test_radar_handoff_resolves_dining_room_and_cross_floor_ble_bleed(self) -> None:
        # Sole home person has stale BLE in Office (2nd floor), Office radar is EMPTY, Dining Room radar is ON.
        self.engine.ingest_and_evaluate(
            [
                _sig("ble:david", SignalTier.BLE, EvidenceKind.BERMUDA_AREA, area="office", person="david", now=100.0),
                _sig("radar:office", SignalTier.PHYSICAL, EvidenceKind.RADAR_PRESENCE, active=False, area="office", count=0, now=100.0),
                _sig("radar:dining", SignalTier.PHYSICAL, EvidenceKind.RADAR_PRESENCE, active=True, area="dining_room", count=1, now=100.0),
            ],
            100.0,
        )
        snap = self.engine.snapshot
        self.assertEqual(snap.people["david"].state, "dining_room")
        self.assertEqual(snap.areas["dining_room"].count, 1)
        self.assertEqual(snap.areas["dining_room"].unidentified_count, 0)
        self.assertFalse(snap.areas["office"].is_occupied)

    def test_reconciliation_1_to_1_with_unidentified_person_and_pet(self) -> None:
        res = self.engine.ingest_and_evaluate(
            [
                _sig("ble:david", SignalTier.BLE, EvidenceKind.BERMUDA_AREA, area="living_room", person="david", now=100.0),
                _sig("radar:living", SignalTier.PHYSICAL, EvidenceKind.RADAR_PRESENCE, active=True, area="living_room", count=2, now=100.0),
                _sig("cam:dog", SignalTier.PHYSICAL, EvidenceKind.CAMERA_PET, active=True, area="living_room", count=1, now=100.0),
            ],
            100.0,
        )
        area = res.snapshot.areas["living_room"]
        self.assertTrue(area.is_occupied)
        self.assertEqual(area.occupants, ("david",))
        self.assertEqual(area.unidentified_count, 1)
        self.assertEqual(area.count, 2)
        self.assertEqual(area.pet_count, 1)
        self.assertEqual(res.snapshot.total_count, 2)

    def test_genuine_departure_emits_left_home_and_idle_deadline_is_none(self) -> None:
        self.engine.ingest_and_evaluate(
            [
                _sig("person:david", SignalTier.HOME_SCOPE, EvidenceKind.PERSON_HOME, active=True, person="david", now=100.0),
                _sig("ble:david", SignalTier.BLE, EvidenceKind.BERMUDA_AREA, area="hallway", person="david", now=100.0),
            ],
            100.0,
        )
        # Person leaves: BLE off + person.* not_home
        self.engine.ingest_and_evaluate(
            [
                _sig("person:david", SignalTier.HOME_SCOPE, EvidenceKind.PERSON_HOME, active=False, person="david", now=101.0),
                _sig("ble:david", SignalTier.BLE, EvidenceKind.BERMUDA_AREA, active=False, area=None, person="david", now=101.0),
            ],
            101.0,
        )
        # After debounce expires, person cleanly transitions to away
        left = self.engine.evaluate(120.0)
        self.assertEqual(left.snapshot.people["david"].state, "away")
        self.assertFalse(left.snapshot.is_occupied)
        self.assertEqual(left.snapshot.total_count, 0)
        self.assertEqual(left.events[0].event_type, "person_left_home")
        self.assertIsNone(self.engine.next_deadline(120.0))

    def test_compact_state_dump_and_restore_under_2kb(self) -> None:
        self.engine.ingest_and_evaluate(
            [_sig("ble:david", SignalTier.BLE, EvidenceKind.BERMUDA_AREA, area="office", person="david", now=200.0)],
            200.0,
        )
        dumped = self.engine.dump_state()
        raw_bytes = len(json.dumps(dumped).encode("utf-8"))
        self.assertLess(raw_bytes, 2048)

        restored = PresenceEngineUseCase(self.topology, self.policies)
        restored.restore_state(dumped)
        # Restored person remains in office via virtual hold immediately after restart
        res = restored.evaluate(210.0)
        self.assertEqual(res.snapshot.people["david"].state, "office")
        self.assertTrue(res.snapshot.people["david"].is_virtual_hold)


if __name__ == "__main__":
    unittest.main()
