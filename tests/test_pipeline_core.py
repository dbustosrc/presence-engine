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
        camera_monitored_areas=frozenset({"hallway", "living_room", "dining_room", "kitchen"}),
        gps_entity_ids=frozenset({"device_tracker.pixel_10_pro_2", "device_tracker.google_maps_david"}),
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
    metadata: dict | None = None,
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
        metadata=metadata or {},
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

    def test_phone_powered_off_in_radar_room_stays_confirmed_by_physical_body(self) -> None:
        self.engine.ingest_and_evaluate(
            [
                _sig("ble:david", SignalTier.BLE, EvidenceKind.BERMUDA_AREA, area="office", person="david", now=100.0),
                _sig("wifi:david", SignalTier.WIFI, EvidenceKind.WIFI_AP, area="office", person="david", now=100.0),
                _sig("radar:office", SignalTier.PHYSICAL, EvidenceKind.RADAR_PRESENCE, active=True, area="office", count=1, now=100.0),
            ],
            100.0,
        )
        # User powers off phone: BLE -> unknown, Wi-Fi -> not_home, but Office radar stays ON
        self.engine.ingest_and_evaluate(
            [
                _sig("ble:david", SignalTier.BLE, EvidenceKind.BERMUDA_AREA, active=False, area=None, person="david", now=120.0),
                _sig("wifi:david", SignalTier.WIFI, EvidenceKind.WIFI_AP, active=False, area=None, person="david", now=120.0),
            ],
            120.0,
        )
        # Even 10 minutes later, radar body keeps David solidly confirmed in office
        later = self.engine.evaluate(720.0)
        david = later.snapshot.people["david"]
        self.assertTrue(david.is_home)
        self.assertEqual(david.state, "office")
        self.assertIn(david.source_tier, ("physical", "physical_hold"))
        self.assertFalse(david.is_virtual_hold)

    def test_phone_powered_off_in_unmonitored_bedroom_does_not_invent_departure(self) -> None:
        self.engine.ingest_and_evaluate(
            [
                _sig(
                    "gps:pixel",
                    SignalTier.HOME_SCOPE,
                    EvidenceKind.GPS_HOME,
                    active=True,
                    person="david",
                    now=50.0,
                    expires_at=950.0,
                    metadata={"entity_id": "device_tracker.pixel_10_pro_2"},
                ),
                _sig("ble:david", SignalTier.BLE, EvidenceKind.BERMUDA_AREA, area="master_bedroom", person="david", now=100.0),
                _sig("wifi:david", SignalTier.WIFI, EvidenceKind.WIFI_AP, area="master_bedroom", person="david", now=100.0),
            ],
            100.0,
        )
        # Phone powers off while in master_bedroom (no radar, no camera, no GPS away)
        self.engine.ingest_and_evaluate(
            [
                _sig("ble:david", SignalTier.BLE, EvidenceKind.BERMUDA_AREA, active=False, area=None, person="david", now=120.0),
                _sig("wifi:david", SignalTier.WIFI, EvidenceKind.WIFI_AP, active=False, area=None, person="david", now=120.0),
            ],
            120.0,
        )
        # After virtual_hold (180s) AND after GPS TTL (900s) across multiple ticks: NEVER home or away!
        after_vhold = self.engine.evaluate(400.0)
        self.assertTrue(after_vhold.snapshot.people["david"].is_home)
        self.assertEqual(after_vhold.snapshot.people["david"].state, "master_bedroom")
        self.assertTrue(after_vhold.snapshot.people["david"].is_virtual_hold)

        after_gps = self.engine.evaluate(1000.0)
        self.assertTrue(after_gps.snapshot.people["david"].is_home)
        self.assertEqual(after_gps.snapshot.people["david"].state, "master_bedroom")

        second_tick = self.engine.evaluate(1050.0)
        self.assertTrue(second_tick.snapshot.people["david"].is_home)
        self.assertEqual(second_tick.snapshot.people["david"].state, "master_bedroom")

        # Walking out into hallway (face recognition, still no phone) clears hold immediately!
        hall = self.engine.ingest_and_evaluate(
            [
                _sig(
                    "face:david",
                    SignalTier.FACE,
                    EvidenceKind.FACE_RECOGNITION,
                    area="hallway",
                    person="david",
                    confidence=0.96,
                    expires_at=1110.0,
                    now=1065.0,
                )
            ],
            1065.0,
        )
        self.assertEqual(hall.snapshot.people["david"].state, "hallway")
        self.assertFalse(hall.snapshot.people["david"].is_virtual_hold)

        # Entering office (radar ON, still no phone) transitions cleanly to office!
        office = self.engine.ingest_and_evaluate(
            [_sig("radar:office", SignalTier.PHYSICAL, EvidenceKind.RADAR_PRESENCE, active=True, area="office", count=1, now=1071.0)],
            1071.0,
        )
        self.assertEqual(office.snapshot.people["david"].state, "office")
        self.assertEqual(office.snapshot.total_count, 1)

    def test_real_departure_with_frozen_companion_gps_and_empty_radar_goes_away(self) -> None:
        # Companion GPS reported home right before leaving; person.* echoes that same GPS.
        self.engine.ingest_and_evaluate(
            [
                _sig(
                    "gps:pixel",
                    SignalTier.HOME_SCOPE,
                    EvidenceKind.GPS_HOME,
                    active=True,
                    person="david",
                    now=100.0,
                    expires_at=1000.0,
                    metadata={"entity_id": "device_tracker.pixel_10_pro_2"},
                ),
                _sig(
                    "person:david",
                    SignalTier.HOME_SCOPE,
                    EvidenceKind.PERSON_HOME,
                    active=True,
                    person="david",
                    now=100.0,
                    metadata={"tracker_source": "device_tracker.pixel_10_pro_2"},
                ),
                _sig("wifi:david", SignalTier.WIFI, EvidenceKind.WIFI_AP, area="kitchen", person="david", now=100.0),
                _sig("ble:david", SignalTier.BLE, EvidenceKind.BERMUDA_AREA, area="kitchen", person="david", now=100.0),
                _sig("radar:kitchen", SignalTier.PHYSICAL, EvidenceKind.RADAR_PRESENCE, active=True, area="kitchen", count=1, now=100.0),
            ],
            100.0,
        )
        # User walks out of kitchen: Wi-Fi off, BLE off, kitchen radar confirmed empty (0)
        self.engine.ingest_and_evaluate(
            [
                _sig("wifi:david", SignalTier.WIFI, EvidenceKind.WIFI_AP, active=False, area=None, person="david", now=130.0),
                _sig("ble:david", SignalTier.BLE, EvidenceKind.BERMUDA_AREA, active=False, area=None, person="david", now=140.0),
                _sig("radar:kitchen", SignalTier.PHYSICAL, EvidenceKind.RADAR_PRESENCE, active=False, area="kitchen", count=0, now=140.0),
            ],
            140.0,
        )
        # After away_grace_ttl_s (90s) + ble debounce (12s), frozen pre-departure GPS does not hold home
        away_res = self.engine.evaluate(250.0)
        self.assertEqual(away_res.snapshot.people["david"].state, "away")
        self.assertFalse(away_res.snapshot.is_occupied)
        self.assertEqual(away_res.events[0].event_type, "person_left_home")
        # Next evaluation MUST stay away (no resurrection by pre-departure frozen GPS)
        stay_away = self.engine.evaluate(255.0)
        self.assertEqual(stay_away.snapshot.people["david"].state, "away")
        self.assertFalse(stay_away.snapshot.is_occupied)

    def test_source_health_debounce_ignores_brief_blips_and_flags_sustained_outage(self) -> None:
        # 2-second blip should NOT trigger coverage_degraded
        self.engine.ingest_and_evaluate(
            [_sig("health:cam1", SignalTier.HOME_SCOPE, EvidenceKind.SOURCE_HEALTH, healthy=False, source_id="cam1", now=100.0)],
            100.0,
        )
        self.assertFalse(self.engine.snapshot.coverage_degraded)
        self.assertEqual(self.engine.next_deadline(100.0), 115.0)
        self.engine.ingest_and_evaluate(
            [_sig("health:cam1", SignalTier.HOME_SCOPE, EvidenceKind.SOURCE_HEALTH, healthy=True, source_id="cam1", now=102.0)],
            102.0,
        )
        self.assertFalse(self.engine.evaluate(120.0).snapshot.coverage_degraded)

        # Sustained outage >= 15s DOES trigger coverage_degraded
        self.engine.ingest_and_evaluate(
            [_sig("health:cam1", SignalTier.HOME_SCOPE, EvidenceKind.SOURCE_HEALTH, healthy=False, source_id="cam1", now=200.0)],
            200.0,
        )
        self.assertFalse(self.engine.evaluate(210.0).snapshot.coverage_degraded)
        res = self.engine.evaluate(216.0)
        self.assertTrue(res.snapshot.coverage_degraded)
        self.assertEqual(res.snapshot.degraded_sources, ("cam1",))

    def test_face_anchor_invalidated_immediately_when_face_room_empties_and_person_moves(self) -> None:
        # Face recognition anchors David in kitchen at t=100 (45s TTL -> t=145).
        self.engine.ingest_and_evaluate(
            [
                _sig("ble:david", SignalTier.BLE, EvidenceKind.BERMUDA_AREA, area="kitchen", person="david", now=100.0),
                _sig("radar:kitchen", SignalTier.PHYSICAL, EvidenceKind.RADAR_PRESENCE, active=True, area="kitchen", count=1, now=100.0),
                _sig(
                    "face:david",
                    SignalTier.FACE,
                    EvidenceKind.FACE_RECOGNITION,
                    area="kitchen",
                    person="david",
                    confidence=0.96,
                    expires_at=145.0,
                    now=100.0,
                ),
            ],
            100.0,
        )
        self.assertEqual(self.engine.snapshot.people["david"].state, "kitchen")
        self.assertEqual(self.engine.snapshot.people["david"].source_tier, "face")

        # At t=109, kitchen radar empties; at t=111, David enters living_room (radar + BLE).
        res = self.engine.ingest_and_evaluate(
            [
                _sig("radar:kitchen", SignalTier.PHYSICAL, EvidenceKind.RADAR_PRESENCE, active=False, area="kitchen", count=0, now=109.0),
                _sig("radar:living", SignalTier.PHYSICAL, EvidenceKind.RADAR_PRESENCE, active=True, area="living_room", count=1, now=111.0),
                _sig("ble:david", SignalTier.BLE, EvidenceKind.BERMUDA_AREA, area="living_room", person="david", now=111.0),
            ],
            111.0,
        )
        self.assertEqual(res.snapshot.people["david"].state, "living_room")
        self.assertEqual(res.snapshot.people["david"].source_tier, "physical_ble")
        self.assertEqual(res.snapshot.total_count, 1)
        self.assertEqual(res.snapshot.occupied_areas, ("living_room",))

        # Brief BLE blip back to empty kitchen at t=118 must NOT resurrect the invalidated face anchor.
        blip = self.engine.ingest_and_evaluate(
            [
                _sig("radar:living", SignalTier.PHYSICAL, EvidenceKind.RADAR_PRESENCE, active=False, area="living_room", count=0, now=115.0),
                _sig("ble:david", SignalTier.BLE, EvidenceKind.BERMUDA_AREA, area="kitchen", person="david", now=118.0),
            ],
            118.0,
        )
        self.assertNotEqual(blip.snapshot.people["david"].source_tier, "face")

    def test_radar_occupied_current_room_blocks_uncorroborated_ble_blip(self) -> None:
        self.engine.ingest_and_evaluate(
            [
                _sig("ble:david", SignalTier.BLE, EvidenceKind.BERMUDA_AREA, area="office", person="david", now=100.0),
                _sig("radar:office", SignalTier.PHYSICAL, EvidenceKind.RADAR_PRESENCE, active=True, area="office", count=1, now=100.0),
            ],
            100.0,
        )
        self.assertEqual(self.engine.snapshot.people["david"].state, "office")

        # 2-second uncorroborated BLE blip to hallway while office radar stays ON -> stays office, cnt=1!
        blip = self.engine.ingest_and_evaluate(
            [_sig("ble:david", SignalTier.BLE, EvidenceKind.BERMUDA_AREA, area="hallway", person="david", now=110.0)],
            110.0,
        )
        self.assertEqual(blip.snapshot.people["david"].state, "office")
        self.assertEqual(blip.snapshot.total_count, 1)
        self.assertEqual(blip.snapshot.occupied_areas, ("office",))
        self.assertEqual(self.engine.next_deadline(110.0), 122.0)

        # When office radar clears at t=113 (real exit), switches cleanly to hallway immediately!
        left = self.engine.ingest_and_evaluate(
            [_sig("radar:office", SignalTier.PHYSICAL, EvidenceKind.RADAR_PRESENCE, active=False, area="office", count=0, now=113.0)],
            113.0,
        )
        self.assertEqual(left.snapshot.people["david"].state, "hallway")
        self.assertEqual(left.snapshot.total_count, 1)

    def test_steady_ble_in_other_room_yields_after_debounce_when_guest_remains_in_radar_room(self) -> None:
        self.engine.ingest_and_evaluate(
            [
                _sig("ble:david", SignalTier.BLE, EvidenceKind.BERMUDA_AREA, area="office", person="david", now=100.0),
                _sig("radar:office", SignalTier.PHYSICAL, EvidenceKind.RADAR_PRESENCE, active=True, area="office", count=1, now=100.0),
            ],
            100.0,
        )
        # David walks to master_bedroom (no radar), while another person keeps office radar ON.
        self.engine.ingest_and_evaluate(
            [_sig("ble:david", SignalTier.BLE, EvidenceKind.BERMUDA_AREA, area="master_bedroom", person="david", now=110.0)],
            110.0,
        )
        self.assertEqual(self.engine.snapshot.people["david"].state, "office")
        # After 12s steady BLE in master_bedroom, David moves and office keeps 1 unidentified occupant.
        moved = self.engine.evaluate(122.5)
        self.assertEqual(moved.snapshot.people["david"].state, "master_bedroom")
        self.assertEqual(moved.snapshot.areas["office"].unidentified_count, 1)
        self.assertEqual(moved.snapshot.total_count, 2)

    def test_late_face_from_previous_room_never_overwrites_newer_ble_location(self) -> None:
        # David walks from kitchen (camera detected at t=101) into living_room (BLE at t=103).
        self.engine.ingest_and_evaluate(
            [
                _sig("ble:david", SignalTier.BLE, EvidenceKind.BERMUDA_AREA, area="kitchen", person="david", now=100.0),
                _sig("radar:kitchen", SignalTier.PHYSICAL, EvidenceKind.RADAR_PRESENCE, active=True, area="kitchen", count=1, now=100.0),
            ],
            100.0,
        )
        self.engine.ingest_and_evaluate(
            [
                _sig("radar:kitchen", SignalTier.PHYSICAL, EvidenceKind.RADAR_PRESENCE, active=False, area="kitchen", count=0, now=102.0),
                _sig("ble:david", SignalTier.BLE, EvidenceKind.BERMUDA_AREA, area="living_room", person="david", now=103.0),
            ],
            103.0,
        )
        # Pure-BLE move without target radar settles after 3s anti-blip dwell (t=106).
        self.engine.evaluate(106.5)
        self.assertEqual(self.engine.snapshot.people["david"].state, "living_room")

        # Late face recognition from kitchen arrives at t=107, but its detection time was t=101 (< 106.5).
        late_face = self.engine.ingest_and_evaluate(
            [
                _sig(
                    "face:david",
                    SignalTier.FACE,
                    EvidenceKind.FACE_RECOGNITION,
                    area="kitchen",
                    person="david",
                    confidence=0.97,
                    now=101.0,
                    expires_at=146.0,
                    metadata={"event_id": "100.0-abc", "recognized_at": 107.0, "track_ended": True},
                )
            ],
            107.0,
        )
        # Must NOT overwrite living_room with kitchen!
        self.assertEqual(late_face.snapshot.people["david"].state, "living_room")
        self.assertFalse(late_face.semantic_changed)
        self.assertEqual(late_face.snapshot.total_count, 1)
        self.assertEqual(late_face.snapshot.occupied_areas, ("living_room",))

    def test_exiting_room_does_not_blip_into_empty_radar_room_on_stale_ble(self) -> None:
        # David is in living_room (radar ON); Bermuda blips to empty kitchen, then living_room radar clears.
        self.engine.ingest_and_evaluate(
            [
                _sig("ble:david", SignalTier.BLE, EvidenceKind.BERMUDA_AREA, area="living_room", person="david", now=100.0),
                _sig("radar:living", SignalTier.PHYSICAL, EvidenceKind.RADAR_PRESENCE, active=True, area="living_room", count=1, now=100.0),
                _sig("radar:kitchen", SignalTier.PHYSICAL, EvidenceKind.RADAR_PRESENCE, active=False, area="kitchen", count=0, now=100.0),
            ],
            100.0,
        )
        self.engine.ingest_and_evaluate(
            [_sig("ble:david", SignalTier.BLE, EvidenceKind.BERMUDA_AREA, area="kitchen", person="david", now=103.0)],
            103.0,
        )
        self.assertEqual(self.engine.snapshot.people["david"].state, "living_room")

        # Living room radar clears while BLE is still on the stale empty-kitchen blip -> stays living_room!
        exited = self.engine.ingest_and_evaluate(
            [_sig("radar:living", SignalTier.PHYSICAL, EvidenceKind.RADAR_PRESENCE, active=False, area="living_room", count=0, now=106.0)],
            106.0,
        )
        self.assertEqual(exited.snapshot.people["david"].state, "living_room")

        # Moving to unmonitored hallway without camera holds 3s anti-blip dwell, then switches
        # well before the 12s empty-radar guard (and switches in 0s if camera activates).
        self.engine.ingest_and_evaluate(
            [_sig("ble:david", SignalTier.BLE, EvidenceKind.BERMUDA_AREA, area="hallway", person="david", now=107.0)],
            107.0,
        )
        self.assertEqual(self.engine.snapshot.people["david"].state, "living_room")
        hall = self.engine.evaluate(110.5)
        self.assertEqual(hall.snapshot.people["david"].state, "hallway")

    def test_wifi_fallback_does_not_displace_master_bedroom_during_ble_sleep(self) -> None:
        # David is in master_bedroom via BLE while phone is attached to Hallway Wi-Fi AP.
        self.engine.ingest_and_evaluate(
            [
                _sig("ble:david", SignalTier.BLE, EvidenceKind.BERMUDA_AREA, area="master_bedroom", person="david", now=100.0),
                _sig("wifi:david", SignalTier.WIFI, EvidenceKind.WIFI_AP, area="hallway", person="david", now=100.0),
            ],
            100.0,
        )
        self.assertEqual(self.engine.snapshot.people["david"].state, "master_bedroom")

        # BLE sleeps (unknown) for 30s (> 12s debounce), while Hallway Wi-Fi stays connected.
        self.engine.ingest_and_evaluate(
            [_sig("ble:david", SignalTier.BLE, EvidenceKind.BERMUDA_AREA, active=False, area=None, person="david", now=110.0)],
            110.0,
        )
        after_debounce = self.engine.evaluate(140.0)
        self.assertEqual(after_debounce.snapshot.people["david"].state, "master_bedroom")
        self.assertTrue(after_debounce.snapshot.people["david"].is_virtual_hold)

    def test_dual_radar_active_requires_sustained_ble_dwell_to_prevent_ping_pong(self) -> None:
        # David in kitchen (radar ON), dog/second person triggers living_room radar simultaneously.
        self.engine.ingest_and_evaluate(
            [
                _sig("ble:david", SignalTier.BLE, EvidenceKind.BERMUDA_AREA, area="kitchen", person="david", now=100.0),
                _sig("radar:kitchen", SignalTier.PHYSICAL, EvidenceKind.RADAR_PRESENCE, active=True, area="kitchen", count=1, now=100.0),
                _sig("radar:living", SignalTier.PHYSICAL, EvidenceKind.RADAR_PRESENCE, active=True, area="living_room", count=1, now=105.0),
            ],
            105.0,
        )
        self.assertEqual(self.engine.snapshot.people["david"].state, "kitchen")

        # Brief 5s BLE flip to living_room while kitchen radar stays ON -> stays kitchen!
        flip = self.engine.ingest_and_evaluate(
            [_sig("ble:david", SignalTier.BLE, EvidenceKind.BERMUDA_AREA, area="living_room", person="david", now=106.0)],
            106.0,
        )
        self.assertEqual(flip.snapshot.people["david"].state, "kitchen")
        self.assertEqual(self.engine.evaluate(111.0).snapshot.people["david"].state, "kitchen")

        # After 8s steady BLE in living_room (real move while guest/dog remains in kitchen) -> moves!
        moved = self.engine.evaluate(114.5)
        self.assertEqual(moved.snapshot.people["david"].state, "living_room")

        # If kitchen radar turns OFF immediately on real exit, transition happens in 0s.
        self.engine.ingest_and_evaluate(
            [_sig("ble:david", SignalTier.BLE, EvidenceKind.BERMUDA_AREA, area="kitchen", person="david", now=120.0)],
            120.0,
        )
        self.assertEqual(self.engine.snapshot.people["david"].state, "living_room")
        instant = self.engine.ingest_and_evaluate(
            [_sig("radar:living", SignalTier.PHYSICAL, EvidenceKind.RADAR_PRESENCE, active=False, area="living_room", count=0, now=121.0)],
            121.0,
        )
        self.assertEqual(instant.snapshot.people["david"].state, "kitchen")

    def test_dead_secondary_gps_does_not_shorten_away_grace_when_person_is_home(self) -> None:
        # Reproduce 2026-12-25 garage arrival: primary GPS + person.* report home, while a stale
        # secondary Google Maps tracker reports not_home. A 24s BLE gap must use 90s away_grace,
        # never collapsing to the 12s explicit-away debounce.
        self.engine.ingest_and_evaluate(
            [
                _sig(
                    "gps:pixel",
                    SignalTier.HOME_SCOPE,
                    EvidenceKind.GPS_HOME,
                    active=True,
                    person="david",
                    now=90.0,
                    expires_at=990.0,
                    metadata={"entity_id": "device_tracker.pixel_10_pro_2"},
                ),
                _sig(
                    "gps:gmaps",
                    SignalTier.HOME_SCOPE,
                    EvidenceKind.GPS_HOME,
                    active=False,
                    person="david",
                    now=90.0,
                    metadata={"entity_id": "device_tracker.google_maps_david"},
                ),
                _sig(
                    "person:david",
                    SignalTier.HOME_SCOPE,
                    EvidenceKind.PERSON_HOME,
                    active=True,
                    person="david",
                    now=90.0,
                    metadata={"tracker_source": "device_tracker.pixel_10_pro_2"},
                ),
                _sig("ble:david", SignalTier.BLE, EvidenceKind.BERMUDA_AREA, area="kitchen", person="david", now=100.0),
                _sig("radar:kitchen", SignalTier.PHYSICAL, EvidenceKind.RADAR_PRESENCE, active=False, area="kitchen", count=0, now=100.0),
            ],
            100.0,
        )
        # BLE drops for 24 seconds (105 -> 129) while crossing garage into the house.
        self.engine.ingest_and_evaluate(
            [_sig("ble:david", SignalTier.BLE, EvidenceKind.BERMUDA_AREA, active=False, area=None, person="david", now=105.0)],
            105.0,
        )
        # At t=125 (20s elapsed, > 12s debounce but < 90s away_grace): MUST remain HOME!
        mid_gap = self.engine.evaluate(125.0)
        self.assertTrue(mid_gap.snapshot.people["david"].is_home)
        self.assertNotEqual(mid_gap.snapshot.people["david"].state, "away")

        # After 90s away_grace without indoor signal, real departure still goes away cleanly.
        after_grace = self.engine.evaluate(200.0)
        self.assertEqual(after_grace.snapshot.people["david"].state, "away")

    def test_pure_ble_1s_blip_and_empty_radar_garage_flips_are_suppressed(self) -> None:
        # Scenario A: Sitting still in office (radar briefly off) -> 1s BLE blip to hallway -> back.
        self.engine.ingest_and_evaluate(
            [
                _sig("ble:david", SignalTier.BLE, EvidenceKind.BERMUDA_AREA, area="office", person="david", now=100.0),
                _sig("radar:office", SignalTier.PHYSICAL, EvidenceKind.RADAR_PRESENCE, active=False, area="office", count=0, now=100.0),
            ],
            100.0,
        )
        blip = self.engine.ingest_and_evaluate(
            [_sig("ble:david", SignalTier.BLE, EvidenceKind.BERMUDA_AREA, area="hallway", person="david", now=110.0)],
            110.0,
        )
        self.assertEqual(blip.snapshot.people["david"].state, "office")
        self.assertFalse(blip.semantic_changed)

        back = self.engine.ingest_and_evaluate(
            [_sig("ble:david", SignalTier.BLE, EvidenceKind.BERMUDA_AREA, area="office", person="david", now=111.0)],
            111.0,
        )
        self.assertEqual(back.snapshot.people["david"].state, "office")
        self.assertFalse(back.semantic_changed)

        # Scenario B: Rapid kitchen <-> living_room flips while both radars are confirmed empty.
        self.engine.ingest_and_evaluate(
            [
                _sig("radar:kitchen", SignalTier.PHYSICAL, EvidenceKind.RADAR_PRESENCE, active=False, area="kitchen", count=0, now=200.0),
                _sig("radar:living", SignalTier.PHYSICAL, EvidenceKind.RADAR_PRESENCE, active=False, area="living_room", count=0, now=200.0),
                _sig("ble:david", SignalTier.BLE, EvidenceKind.BERMUDA_AREA, area="kitchen", person="david", now=200.0),
            ],
            200.0,
        )
        self.engine.evaluate(213.0)
        self.assertEqual(self.engine.snapshot.people["david"].state, "kitchen")

        # 5-second flip to empty living_room stays locked in kitchen with zero semantic writes.
        flip = self.engine.ingest_and_evaluate(
            [_sig("ble:david", SignalTier.BLE, EvidenceKind.BERMUDA_AREA, area="living_room", person="david", now=220.0)],
            220.0,
        )
        self.assertEqual(flip.snapshot.people["david"].state, "kitchen")
        self.assertFalse(flip.semantic_changed)
        self.assertEqual(self.engine.evaluate(225.0).snapshot.people["david"].state, "kitchen")

    def test_wifi_fallback_does_not_assign_confirmed_empty_radar_room(self) -> None:
        # Wi-Fi AP reports office, but office radar actively reports empty (0) and no BLE/face exists.
        res = self.engine.ingest_and_evaluate(
            [
                _sig("wifi:nelly", SignalTier.WIFI, EvidenceKind.WIFI_AP, area="office", person="nelly", now=100.0),
                _sig("radar:office", SignalTier.PHYSICAL, EvidenceKind.RADAR_PRESENCE, active=False, area="office", count=0, now=100.0),
            ],
            100.0,
        )
        self.assertTrue(res.snapshot.people["nelly"].is_home)
        self.assertEqual(res.snapshot.people["nelly"].state, "home")
        self.assertEqual(res.snapshot.people["nelly"].decision_reason, "home_no_area")
        self.assertEqual(res.snapshot.areas["office"].occupants, ())

    def test_abandoned_phone_in_empty_radar_room_never_expires_kitchen_hold_with_visitor_or_pet(self) -> None:
        # Reproduce Dec 26 13:48-14:06 & 20:50-20:55: phone left on desk in Office (radar off),
        # David moves downstairs to Kitchen (radar on).
        self.engine.ingest_and_evaluate(
            [
                _sig("ble:david", SignalTier.BLE, EvidenceKind.BERMUDA_AREA, area="office", person="david", now=100.0),
                _sig("radar:office", SignalTier.PHYSICAL, EvidenceKind.RADAR_PRESENCE, active=False, area="office", count=0, now=100.0),
                _sig("radar:kitchen", SignalTier.PHYSICAL, EvidenceKind.RADAR_PRESENCE, active=True, area="kitchen", count=1, now=100.0),
            ],
            100.0,
        )
        self.assertEqual(self.engine.snapshot.people["david"].state, "kitchen")

        # 30s later (> 12s debounce), visitor passes Hallway (adjacent to empty Office) AND
        # dog triggers dining_room radar -> David MUST stay solidly in kitchen (count=3, no teleport!).
        vis = self.engine.ingest_and_evaluate(
            [
                _sig("cam:hallway", SignalTier.PHYSICAL, EvidenceKind.CAMERA_PERSON, active=True, area="hallway", count=1, now=130.0),
                _sig("radar:dining", SignalTier.PHYSICAL, EvidenceKind.RADAR_PRESENCE, active=True, area="dining_room", count=1, now=130.0),
            ],
            130.0,
        )
        self.assertEqual(vis.snapshot.people["david"].state, "kitchen")
        self.assertEqual(vis.snapshot.areas["kitchen"].occupants, ("david",))
        self.assertEqual(vis.snapshot.areas["hallway"].unidentified_count, 1)

        # Brief 3s kitchen radar dropout starts a FRESH 12s empty-radar guard (not 0.2s instant jump!).
        blink = self.engine.ingest_and_evaluate(
            [
                _sig("cam:hallway", SignalTier.PHYSICAL, EvidenceKind.CAMERA_PERSON, active=False, area="hallway", count=0, now=140.0),
                _sig("radar:dining", SignalTier.PHYSICAL, EvidenceKind.RADAR_PRESENCE, active=False, area="dining_room", count=0, now=140.0),
                _sig("radar:kitchen", SignalTier.PHYSICAL, EvidenceKind.RADAR_PRESENCE, active=False, area="kitchen", count=0, now=140.0),
            ],
            140.0,
        )
        self.assertEqual(blink.snapshot.people["david"].state, "kitchen")
        self.assertEqual(self.engine.evaluate(145.0).snapshot.people["david"].state, "kitchen")

        # Returning physically to Office (office radar turns ON) immediately restores David to office!
        ret = self.engine.ingest_and_evaluate(
            [_sig("radar:office", SignalTier.PHYSICAL, EvidenceKind.RADAR_PRESENCE, active=True, area="office", count=1, now=147.0)],
            147.0,
        )
        self.assertEqual(ret.snapshot.people["david"].state, "office")

    def test_person_camera_holds_current_room_across_radar_blind_spot(self) -> None:
        # Reproduce 20:51:09-20:51:19: kitchen radar drops to 0 in blind spot, but person camera
        # still sees David in kitchen while phone sits in radar-empty Office.
        self.engine.ingest_and_evaluate(
            [
                _sig("ble:david", SignalTier.BLE, EvidenceKind.BERMUDA_AREA, area="office", person="david", now=100.0),
                _sig("radar:office", SignalTier.PHYSICAL, EvidenceKind.RADAR_PRESENCE, active=False, area="office", count=0, now=100.0),
                _sig("radar:kitchen", SignalTier.PHYSICAL, EvidenceKind.RADAR_PRESENCE, active=True, area="kitchen", count=1, now=100.0),
                _sig("cam:kitchen", SignalTier.PHYSICAL, EvidenceKind.CAMERA_PERSON, active=True, area="kitchen", count=1, now=100.0),
            ],
            100.0,
        )
        self.assertEqual(self.engine.snapshot.people["david"].state, "kitchen")

        # Radar drops to 0, camera person remains active for 25s -> stays kitchen throughout!
        self.engine.ingest_and_evaluate(
            [_sig("radar:kitchen", SignalTier.PHYSICAL, EvidenceKind.RADAR_PRESENCE, active=False, area="kitchen", count=0, now=105.0)],
            105.0,
        )
        self.assertEqual(self.engine.evaluate(125.0).snapshot.people["david"].state, "kitchen")

    def test_restored_virtual_hold_does_not_flicker_into_confirmed_empty_radar_room(self) -> None:
        # Reproduce 20:55:37 restart restore: David restored in kitchen (virtual_hold), Office
        # radar reports off, BLE Office arrives 0.5s before kitchen radar comes online.
        self.engine.ingest_and_evaluate(
            [
                _sig("radar:kitchen", SignalTier.PHYSICAL, EvidenceKind.RADAR_PRESENCE, active=True, area="kitchen", count=1, now=100.0),
                _sig("ble:david", SignalTier.BLE, EvidenceKind.BERMUDA_AREA, area="kitchen", person="david", now=100.0),
            ],
            100.0,
        )
        dumped = self.engine.dump_state()
        restored = PresenceEngineUseCase(self.topology, self.policies)
        restored.restore_state(dumped)
        self.assertEqual(restored.evaluate(110.0).snapshot.people["david"].state, "kitchen")
        self.assertTrue(restored.snapshot.people["david"].is_virtual_hold)

        # Office radar reports empty, then abandoned phone BLE Office arrives -> must NOT flicker to office!
        res = restored.ingest_and_evaluate(
            [
                _sig("radar:office", SignalTier.PHYSICAL, EvidenceKind.RADAR_PRESENCE, active=False, area="office", count=0, now=111.0),
                _sig("ble:david", SignalTier.BLE, EvidenceKind.BERMUDA_AREA, area="office", person="david", now=111.5),
            ],
            111.5,
        )
        self.assertEqual(res.snapshot.people["david"].state, "kitchen")
        self.assertTrue(res.snapshot.people["david"].is_virtual_hold)

        # Kitchen radar loads 0.5s later -> clears virtual_hold cleanly in kitchen with zero office blip.
        res2 = restored.ingest_and_evaluate(
            [_sig("radar:kitchen", SignalTier.PHYSICAL, EvidenceKind.RADAR_PRESENCE, active=True, area="kitchen", count=1, now=112.0)],
            112.0,
        )
        self.assertEqual(res2.snapshot.people["david"].state, "kitchen")
        self.assertFalse(res2.snapshot.people["david"].is_virtual_hold)

    def test_adjacent_yield_after_12s_does_not_snap_back_in_1s_loop(self) -> None:
        # Reproduce Dec 25 02:45:19 -> 02:45:21: office (radar ON) yields to adjacent hallway
        # after 12s of steady BLE -> must STAY in hallway instead of snapping back 1s later.
        self.engine.ingest_and_evaluate(
            [
                _sig("ble:david", SignalTier.BLE, EvidenceKind.BERMUDA_AREA, area="office", person="david", now=100.0),
                _sig("radar:office", SignalTier.PHYSICAL, EvidenceKind.RADAR_PRESENCE, active=True, area="office", count=1, now=100.0),
            ],
            100.0,
        )
        self.engine.ingest_and_evaluate(
            [_sig("ble:david", SignalTier.BLE, EvidenceKind.BERMUDA_AREA, area="hallway", person="david", now=110.0)],
            110.0,
        )
        self.assertEqual(self.engine.snapshot.people["david"].state, "office")

        # At 122.5 (> 12s): yields cleanly to hallway.
        yielded = self.engine.evaluate(122.5)
        self.assertEqual(yielded.snapshot.people["david"].state, "hallway")

        # 1s and 5s later with office radar still ON and BLE still hallway -> NO snap-back!
        self.assertEqual(self.engine.evaluate(123.5).snapshot.people["david"].state, "hallway")
        self.assertEqual(self.engine.evaluate(128.0).snapshot.people["david"].state, "hallway")

        # When BLE returns to office, cleanly returns to office via physical_ble!
        back = self.engine.ingest_and_evaluate(
            [_sig("ble:david", SignalTier.BLE, EvidenceKind.BERMUDA_AREA, area="office", person="david", now=130.0)],
            130.0,
        )
        self.assertEqual(back.snapshot.people["david"].state, "office")


if __name__ == "__main__":
    unittest.main()
