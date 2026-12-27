"""Stage 3: Identity home/away state machine and strict-hierarchy room resolver."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from ...domain.models import (
    EvidenceKind,
    HomeState,
    NormalizedSignal,
    PersonDecision,
    PhysicalAreaState,
    SignalTier,
    Topology,
)
from ...domain.policies import EnginePolicies


_FACE_MIN_LOCK_S = 5.0
_DUAL_PHYSICAL_DWELL_S = 8.0
_PURE_BLE_SWITCH_DWELL_S = 3.0


@dataclass
class _PersonMemory:
    """Minimal internal state remembered across evaluations for one person."""

    is_home: bool = False
    area_id: str | None = None
    last_area_id: str | None = None
    source_tier: str = "none"
    is_virtual_hold: bool = False
    last_confirmed_at: float | None = None
    area_entered_at: float | None = None
    last_indoor_seen_at: float | None = None
    away_deadline_at: float | None = None
    departed_at: float | None = None
    ble_challenger_area: str | None = None
    ble_challenger_since: float | None = None
    ble_challenger_deadline_at: float | None = None
    ble_yielded_from_area: str | None = None
    ble_yielded_to_area: str | None = None
    invalidated_face_at: float | None = None
    face_recheck_deadline_at: float | None = None


class IdentityLocationResolver:
    """Resolves each person to a binary home state and at most one decided room."""

    def __init__(self, topology: Topology, policies: EnginePolicies) -> None:
        self._topology = topology
        self._policies = policies
        self._memory: dict[str, _PersonMemory] = {
            pid: _PersonMemory() for pid in topology.known_people
        }

    def restore_memory(self, persisted: dict[str, dict[str, Any]]) -> None:
        """Restore compact per-person continuity after Home Assistant restart."""
        for pid, entry in persisted.items():
            if not isinstance(entry, dict):
                continue
            mem = self._memory.setdefault(pid, _PersonMemory())
            mem.is_home = bool(entry.get("is_home", False))
            area = entry.get("area_id")
            mem.area_id = area if area in self._topology.areas else None
            last_area = entry.get("last_area_id")
            mem.last_area_id = (
                last_area if last_area in self._topology.areas else mem.area_id
            )
            mem.source_tier = str(entry.get("source_tier") or "none")
            mem.is_virtual_hold = bool(entry.get("is_virtual_hold", False))
            mem.last_confirmed_at = _as_float(entry.get("last_confirmed_at"))
            mem.last_indoor_seen_at = _as_float(entry.get("last_indoor_seen_at"))

    def dump_memory(self) -> dict[str, dict[str, Any]]:
        """Serialize minimal semantic memory (~200 B per person)."""
        return {
            pid: {
                "is_home": mem.is_home,
                "area_id": mem.area_id,
                "last_area_id": mem.last_area_id,
                "source_tier": mem.source_tier,
                "is_virtual_hold": mem.is_virtual_hold,
                "last_confirmed_at": mem.last_confirmed_at,
                "last_indoor_seen_at": mem.last_indoor_seen_at,
            }
            for pid, mem in sorted(self._memory.items())
        }

    def resolve(
        self,
        signals: list[NormalizedSignal],
        physical: dict[str, PhysicalAreaState],
        now: float,
    ) -> dict[str, PersonDecision]:
        """Resolve all known people with strict hierarchy and immediate hold clearing."""
        by_person = self._group_by_person(signals)
        all_people = sorted(set(self._topology.known_people) | set(by_person.keys()))
        for pid in all_people:
            self._memory.setdefault(pid, _PersonMemory())

        # Step 1: Decide binary home/away state for every person first.
        home_flags: dict[str, bool] = {}
        for pid in all_people:
            home_flags[pid] = self._resolve_home_state(
                self._memory[pid], by_person.get(pid, []), physical, now
            )

        people_home_count = sum(1 for is_h in home_flags.values() if is_h)

        # Step 2: Decide at most ONE room per home person using strict hierarchy.
        decisions: dict[str, PersonDecision] = {}
        for pid in all_people:
            decisions[pid] = self._resolve_person_room(
                person_id=pid,
                is_home=home_flags[pid],
                person_signals=by_person.get(pid, []),
                physical=physical,
                is_sole_home_person=(people_home_count == 1 and home_flags[pid]),
                now=now,
            )
        return decisions

    def next_deadline(self, now: float) -> float | None:
        """Return the earliest future hold, away-grace, or confirmation deadline."""
        deadlines: list[float] = []
        for mem in self._memory.values():
            if not mem.is_home:
                continue
            if (
                mem.is_virtual_hold
                and mem.last_confirmed_at is not None
                and self._topology.is_physically_monitored(mem.area_id)
            ):
                hold_exp = mem.last_confirmed_at + self._policies.virtual_hold_ttl_s
                if hold_exp > now:
                    deadlines.append(hold_exp)
            if mem.away_deadline_at is not None and mem.away_deadline_at > now:
                deadlines.append(mem.away_deadline_at)
            if mem.ble_challenger_deadline_at is not None and mem.ble_challenger_deadline_at > now:
                deadlines.append(mem.ble_challenger_deadline_at)
            if mem.face_recheck_deadline_at is not None and mem.face_recheck_deadline_at > now:
                deadlines.append(mem.face_recheck_deadline_at)
        return min(deadlines) if deadlines else None

    def _group_by_person(
        self, signals: list[NormalizedSignal]
    ) -> dict[str, list[NormalizedSignal]]:
        grouped: dict[str, list[NormalizedSignal]] = {}
        for sig in signals:
            if sig.person_id:
                grouped.setdefault(sig.person_id, []).append(sig)
        return grouped

    def _resolve_home_state(
        self,
        mem: _PersonMemory,
        person_signals: list[NormalizedSignal],
        physical: dict[str, PhysicalAreaState],
        now: float,
    ) -> bool:
        has_indoor = any(
            s.is_active and s.tier in (SignalTier.FACE, SignalTier.BLE, SignalTier.WIFI)
            for s in person_signals
        )
        # Physical body continuity: if the person's last confirmed room still has an active
        # radar/camera body, keep them HOME even if their phone is powered off or battery dead.
        physical_retains_body = (
            mem.is_home
            and mem.area_id is not None
            and mem.area_id in physical
            and physical[mem.area_id].is_occupied
        )
        if has_indoor or physical_retains_body:
            mem.is_home = True
            mem.last_indoor_seen_at = now
            mem.away_deadline_at = None
            mem.departed_at = None
            return True

        # Evaluate HOME_SCOPE freshness causally (ignore frozen GPS echoes predating departure).
        last_room_radar_empty = (
            mem.area_id is not None
            and mem.area_id in self._topology.radar_monitored_areas
            and mem.area_id in physical
            and not physical[mem.area_id].is_occupied
        )
        disconnect_times = [
            s.observed_at
            for s in person_signals
            if (not s.is_active) and s.kind in (EvidenceKind.BERMUDA_AREA, EvidenceKind.WIFI_AP)
        ]
        local_disconnect_at = max(disconnect_times) if disconnect_times else 0.0

        fresh_gps_entities: set[str] = set()
        has_fresh_gps_home = False
        for sig in person_signals:
            if sig.kind != EvidenceKind.GPS_HOME or not sig.is_active:
                continue
            # A GPS fix observed BEFORE a confirmed departure (or before walking out of a
            # radar-empty room & dropping BLE/Wi-Fi) cannot prove post-departure presence.
            if mem.departed_at is not None and sig.observed_at <= mem.departed_at:
                continue
            if last_room_radar_empty and local_disconnect_at > 0.0 and sig.observed_at < local_disconnect_at:
                continue
            has_fresh_gps_home = True
            ent = sig.metadata.get("entity_id")
            if isinstance(ent, str) and ent:
                fresh_gps_entities.add(ent)

        has_fresh_person_home = False
        for sig in person_signals:
            if sig.kind != EvidenceKind.PERSON_HOME or not sig.is_active:
                continue
            tracker_src = str(sig.metadata.get("tracker_source") or "")
            if tracker_src and tracker_src in self._topology.gps_entity_ids:
                if tracker_src in fresh_gps_entities:
                    has_fresh_person_home = True
            else:
                has_fresh_person_home = True

        if has_fresh_gps_home or has_fresh_person_home:
            mem.is_home = True
            mem.away_deadline_at = None
            mem.departed_at = None
            return True

        # Require HOME_SCOPE consensus before shortening away_grace_ttl_s so one dead/stale
        # secondary GPS tracker cannot trigger an early away while person.* or primary GPS is home.
        has_any_home_scope_active = any(
            s.is_active and s.kind in (EvidenceKind.PERSON_HOME, EvidenceKind.GPS_HOME)
            for s in person_signals
        )
        has_explicit_away = (not has_any_home_scope_active) and any(
            (not s.is_active) and s.kind in (EvidenceKind.PERSON_HOME, EvidenceKind.GPS_HOME)
            for s in person_signals
        )

        # Never drop HOME -> AWAY during brief room transitions or unmonitored sleep (phone off).
        if mem.is_home and mem.last_indoor_seen_at is not None:
            since_indoor = now - mem.last_indoor_seen_at
            if has_explicit_away:
                if since_indoor <= self._policies.ble_unknown_debounce_s:
                    mem.away_deadline_at = mem.last_indoor_seen_at + self._policies.ble_unknown_debounce_s
                    return True
            else:
                # If last confirmed area has NO radar (e.g. bedroom) and no GPS confirmed away,
                # do not invent a departure when the phone simply powers off or GPS goes stale.
                last_area = mem.area_id or mem.last_area_id
                if last_area is not None and last_area not in self._topology.radar_monitored_areas:
                    mem.away_deadline_at = None
                    return True
                if since_indoor <= self._policies.away_grace_ttl_s:
                    mem.away_deadline_at = mem.last_indoor_seen_at + self._policies.away_grace_ttl_s
                    return True

        if mem.is_home:
            mem.departed_at = now
        mem.is_home = False
        mem.area_id = None
        mem.last_area_id = None
        mem.area_entered_at = None
        mem.is_virtual_hold = False
        mem.source_tier = "none"
        mem.away_deadline_at = None
        mem.ble_challenger_area = None
        mem.ble_challenger_since = None
        mem.ble_challenger_deadline_at = None
        mem.ble_yielded_from_area = None
        mem.ble_yielded_to_area = None
        mem.face_recheck_deadline_at = None
        return False

    def _resolve_person_room(
        self,
        person_id: str,
        is_home: bool,
        person_signals: list[NormalizedSignal],
        physical: dict[str, PhysicalAreaState],
        is_sole_home_person: bool,
        now: float,
    ) -> PersonDecision:
        mem = self._memory[person_id]
        if not is_home:
            return PersonDecision(
                person_id=person_id,
                is_home=False,
                area_id=None,
                floor_id=None,
                state=HomeState.AWAY.value,
                source_tier="none",
                is_virtual_hold=False,
                last_confirmed_at=mem.last_confirmed_at,
                internal_score=0.0,
                candidate_scores={},
                decision_reason="away",
            )

        scores, tiers = self._score_candidates(
            mem, person_signals, physical, is_sole_home_person, now
        )
        return self._decide_from_scores(person_id, mem, scores, tiers, now)

    def _score_candidates(
        self,
        mem: _PersonMemory,
        person_signals: list[NormalizedSignal],
        physical: dict[str, PhysicalAreaState],
        is_sole_home_person: bool,
        now: float,
    ) -> tuple[dict[str, float], dict[str, str]]:
        scores: dict[str, float] = {}
        tiers: dict[str, str] = {}
        ble_area_sig = self._best_ble_area(person_signals)

        # Tier 1: Direct Face Recognition (highest authority unless physically invalidated).
        face_winner = self._resolve_face_candidate(mem, person_signals, physical, ble_area_sig, now)
        if face_winner is not None:
            face_area, face_score = face_winner
            mem.ble_challenger_area = None
            mem.ble_challenger_since = None
            mem.ble_challenger_deadline_at = None
            mem.ble_yielded_from_area = None
            mem.ble_yielded_to_area = None
            scores[face_area] = face_score
            tiers[face_area] = "face"
            return scores, tiers

        # Tier 2 + 3: Bermuda BLE fused with Physical Radar/Camera confirmation & veto.
        ble_dist_by_area = self._best_ble_distances(person_signals)
        has_ble = ble_area_sig is not None or bool(ble_dist_by_area)

        if ble_area_sig is not None and ble_area_sig.area_id is not None:
            scores[ble_area_sig.area_id] = self._policies.ble_area_score
            tiers[ble_area_sig.area_id] = "ble"

        for area_id, dist_m in ble_dist_by_area.items():
            dist_score = self._distance_to_score(dist_m)
            if area_id in scores:
                scores[area_id] = min(0.86, scores[area_id] + dist_score * 0.15)
            elif ble_area_sig is None:
                scores[area_id] = dist_score
                tiers[area_id] = "ble"

        # Apply physical radar/camera confirmation & empty-room veto.
        self._apply_physical_fusion(
            mem, scores, tiers, physical, ble_area_sig, is_sole_home_person, now
        )

        # Physical body continuity (Physical > BLE): protect a physically occupied current room
        # against phone-off silence and brief uncorroborated BLE blips into other rooms.
        self._apply_physical_continuity(mem, scores, tiers, physical, ble_area_sig, now)

        # Tier 4: Wi-Fi AP fallback ONLY when no Face, BLE, or physical-handoff candidate exists,
        # and NEVER displace a higher-tier room while its hold (or unmonitored room hold) is valid.
        can_use_wifi = (
            mem.area_id is None
            or mem.source_tier == "wifi"
            or not self._can_hold_current_room(mem, now)
        )
        if not has_ble and not scores and can_use_wifi:
            wifi_sigs = [
                s
                for s in person_signals
                if (
                    s.is_active
                    and s.kind == EvidenceKind.WIFI_AP
                    and s.area_id in self._topology.areas
                    and not self._is_radar_confirmed_empty(s.area_id, physical)
                )
            ]
            if wifi_sigs:
                latest_wifi = max(wifi_sigs, key=lambda s: s.observed_at)
                assert latest_wifi.area_id is not None
                scores[latest_wifi.area_id] = self._policies.wifi_fallback_score
                tiers[latest_wifi.area_id] = "wifi"

        return scores, tiers

    def _resolve_face_candidate(
        self,
        mem: _PersonMemory,
        person_signals: list[NormalizedSignal],
        physical: dict[str, PhysicalAreaState],
        ble_area_sig: NormalizedSignal | None,
        now: float,
    ) -> tuple[str, float] | None:
        """Select Tier 1 face winner unless the face room emptied and the person moved."""
        mem.face_recheck_deadline_at = None
        face_sigs = [
            s
            for s in person_signals
            if (
                s.is_active
                and s.kind == EvidenceKind.FACE_RECOGNITION
                and s.area_id in self._topology.areas
            )
        ]
        if not face_sigs:
            return None
        best_face = max(face_sigs, key=lambda s: (s.confidence, s.observed_at))
        assert best_face.area_id is not None
        if mem.invalidated_face_at is not None and best_face.observed_at <= mem.invalidated_face_at:
            return None

        face_area = best_face.area_id
        face_ts = best_face.observed_at

        # Causal non-regression: a late-arriving face recognition whose camera detection time
        # predates our confirmed entry into another room must never rewind location backwards.
        if (
            mem.area_id is not None
            and mem.area_id != face_area
            and not mem.is_virtual_hold
            and mem.area_entered_at is not None
            and mem.area_entered_at > face_ts
        ):
            mem.invalidated_face_at = max(mem.invalidated_face_at or 0.0, face_ts)
            return None

        face_phys_occupied = self._is_physically_confirmed(face_area, physical)
        other_ble_after_face = (
            ble_area_sig is not None
            and not ble_area_sig.metadata.get("debounced")
            and ble_area_sig.area_id is not None
            and ble_area_sig.area_id != face_area
            and ble_area_sig.observed_at > face_ts
        )
        if other_ble_after_face:
            assert ble_area_sig is not None and ble_area_sig.area_id is not None
            target_confirmed = self._is_physically_confirmed(ble_area_sig.area_id, physical)
            track_ended = bool(best_face.metadata.get("track_ended"))
            if (not face_phys_occupied) or target_confirmed or track_ended:
                mem.invalidated_face_at = max(mem.invalidated_face_at or 0.0, face_ts)
                return None

        if not face_phys_occupied:
            other_phys_active = any(
                aid != face_area and self._is_physically_confirmed(aid, physical)
                for aid in physical
            )
            if other_phys_active:
                other_phys_newer = any(
                    aid != face_area
                    and self._is_physically_confirmed(aid, physical)
                    and physical[aid].last_active_at is not None
                    and physical[aid].last_active_at > face_ts
                    for aid in physical
                )
                if other_phys_newer or (now - face_ts) > _FACE_MIN_LOCK_S:
                    mem.invalidated_face_at = max(mem.invalidated_face_at or 0.0, face_ts)
                    return None
                mem.face_recheck_deadline_at = face_ts + _FACE_MIN_LOCK_S

        return face_area, round(self._policies.face_score * best_face.confidence, 3)

    def _apply_physical_continuity(
        self,
        mem: _PersonMemory,
        scores: dict[str, float],
        tiers: dict[str, str],
        physical: dict[str, PhysicalAreaState],
        ble_area_sig: NormalizedSignal | None,
        now: float,
    ) -> None:
        """Protect confirmed room against brief uncorroborated, empty-radar, or dual-radar blips."""
        cur_area = mem.area_id
        if cur_area is None:
            mem.ble_challenger_area = None
            mem.ble_challenger_since = None
            mem.ble_challenger_deadline_at = None
            return

        cur_phys_active = self._is_physically_occupied(cur_area, physical)
        ble_area = ble_area_sig.area_id if ble_area_sig is not None else None
        cur_is_unmonitored = cur_area not in self._topology.radar_monitored_areas
        ble_target_phys_active = (
            ble_area is not None
            and ble_area != cur_area
            and self._is_physically_confirmed(ble_area, physical)
        )
        ble_target_confirmed_empty = (
            ble_area is not None
            and ble_area != cur_area
            and self._is_radar_confirmed_empty(ble_area, physical)
        )

        # Abandoned-phone protection: while the person's current room is physically occupied
        # (radar or person camera) and BLE only points to a radar-confirmed-empty room, hold
        # the current room without expiring the 12s timer so visitors/pets cannot steal it.
        if cur_phys_active and ble_target_confirmed_empty:
            mem.ble_challenger_area = None
            mem.ble_challenger_since = None
            mem.ble_challenger_deadline_at = None
            target_score = max(self._policies.physical_handoff_score, scores.get(ble_area, 0.0))
            if scores.get(cur_area, 0.0) < target_score:
                scores[cur_area] = target_score
                tiers[cur_area] = "physical_hold"
            return

        ble_target_empty_radar = (
            ble_area is not None
            and ble_area != cur_area
            and ble_area in self._topology.radar_monitored_areas
            and not ble_target_phys_active
            and (
                ble_target_confirmed_empty
                or (not mem.is_virtual_hold and cur_is_unmonitored)
            )
        )
        pure_ble_unconfirmed_switch = (
            not mem.is_virtual_hold
            and not cur_phys_active
            and not ble_target_phys_active
            and ble_area is not None
            and ble_area != cur_area
        )

        if not cur_phys_active and not ble_target_empty_radar and not pure_ble_unconfirmed_switch:
            mem.ble_challenger_area = None
            mem.ble_challenger_since = None
            mem.ble_challenger_deadline_at = None
            return

        dual_physical = cur_phys_active and ble_target_phys_active
        if dual_physical:
            dwell_s = _DUAL_PHYSICAL_DWELL_S
        elif cur_phys_active or ble_target_empty_radar:
            dwell_s = self._policies.ble_unknown_debounce_s
        else:
            dwell_s = _PURE_BLE_SWITCH_DWELL_S

        if ble_area is not None and ble_area != cur_area:
            if mem.ble_challenger_area != ble_area:
                mem.ble_challenger_area = ble_area
                mem.ble_challenger_since = now
            assert mem.ble_challenger_since is not None
            deadline = mem.ble_challenger_since + dwell_s
            if now >= deadline:
                mem.ble_challenger_deadline_at = None
                if cur_phys_active:
                    mem.ble_yielded_from_area = cur_area
                    mem.ble_yielded_to_area = ble_area
                return
            mem.ble_challenger_deadline_at = deadline
        else:
            mem.ble_challenger_area = None
            mem.ble_challenger_since = None
            mem.ble_challenger_deadline_at = None

        # During virtual_hold (e.g. startup restore), suppress an empty-radar BLE challenger
        # without falsely re-confirming cur_area as non-virtual.
        if mem.is_virtual_hold and ble_target_confirmed_empty and not cur_phys_active:
            assert ble_area is not None
            scores.pop(ble_area, None)
            tiers.pop(ble_area, None)
            return

        # If cur_area is now empty and another room already has a physical handoff candidate,
        # suppress only the blocked BLE challenger so the physical room wins cleanly.
        if not cur_phys_active and any(
            aid != cur_area and tiers.get(aid) in ("physical", "physical_ble")
            for aid in scores
        ):
            if ble_area is not None and ble_area != cur_area:
                scores.pop(ble_area, None)
                tiers.pop(ble_area, None)
            return

        target_score = (
            max(self._policies.physical_handoff_score, scores.get(ble_area, 0.0))
            if dual_physical and ble_area is not None
            else self._policies.physical_handoff_score
        )
        if scores.get(cur_area, 0.0) < target_score:
            scores[cur_area] = target_score
            if cur_phys_active:
                tiers[cur_area] = "physical_hold"
            else:
                tiers[cur_area] = mem.source_tier if mem.source_tier != "none" else "ble"

    def _can_hold_current_room(self, mem: _PersonMemory, now: float) -> bool:
        """Return whether the current room is still protected by virtual or unmonitored hold."""
        if mem.area_id is None or mem.last_confirmed_at is None:
            return False
        if not self._topology.is_physically_monitored(mem.area_id):
            return True
        return (now - mem.last_confirmed_at) <= self._policies.virtual_hold_ttl_s

    def _is_physically_occupied(
        self, area_id: str, physical: dict[str, PhysicalAreaState]
    ) -> bool:
        """Return whether an area has active radar or person-camera occupancy (never pets)."""
        phys = physical.get(area_id)
        return phys is not None and phys.is_occupied

    def _is_physically_confirmed(
        self, area_id: str, physical: dict[str, PhysicalAreaState]
    ) -> bool:
        """Use radar occupancy for radar-monitored rooms, camera occupancy otherwise."""
        phys = physical.get(area_id)
        if phys is None:
            return False
        if area_id in self._topology.radar_monitored_areas:
            return phys.radar_occupied
        return phys.is_occupied

    def _is_radar_confirmed_empty(
        self, area_id: str | None, physical: dict[str, PhysicalAreaState]
    ) -> bool:
        """Return whether a radar-monitored area has actively reported no occupancy."""
        if not area_id or area_id not in self._topology.radar_monitored_areas:
            return False
        phys = physical.get(area_id)
        return phys is not None and phys.radar_reported and not phys.radar_occupied

    def _apply_physical_fusion(
        self,
        mem: _PersonMemory,
        scores: dict[str, float],
        tiers: dict[str, str],
        physical: dict[str, PhysicalAreaState],
        ble_area_sig: NormalizedSignal | None,
        is_sole_home_person: bool,
        now: float,
    ) -> None:
        phys_occupied_ids = [aid for aid, p in physical.items() if p.is_occupied]
        any_physical_active = bool(phys_occupied_ids)
        ble_area_id = ble_area_sig.area_id if ble_area_sig else None
        ble_floor = self._topology.floor_of(ble_area_id)
        prev_area = mem.area_id

        # Clear yield latch as soon as BLE moves away from the yielded destination or the
        # yielded source room clears physically.
        if mem.ble_yielded_from_area is not None:
            src_phys = physical.get(mem.ble_yielded_from_area)
            if (
                ble_area_id != mem.ble_yielded_to_area
                or src_phys is None
                or not src_phys.is_occupied
            ):
                mem.ble_yielded_from_area = None
                mem.ble_yielded_to_area = None

        # Boost physically confirmed candidates; veto radar-monitored empty rooms when another room is active.
        for area_id in list(scores.keys()):
            phys = physical.get(area_id)
            if phys is None:
                continue
            if phys.is_occupied:
                scores[area_id] = min(0.98, scores[area_id] + self._policies.physical_confirm_bonus)
                tiers[area_id] = "physical_ble"
            elif (
                area_id in self._topology.radar_monitored_areas
                and any_physical_active
                and not self._was_recently_active(phys, now)
            ):
                scores[area_id] = max(0.0, scores[area_id] - self._policies.physical_empty_veto)

        # Resolve physical-only areas (e.g. Dining Room with no BLE proxy) & sub-second radar handoff.
        for area_id, phys in physical.items():
            if not phys.is_occupied:
                continue
            if area_id == mem.ble_yielded_from_area:
                continue
            same_floor_as_ble = ble_floor is not None and phys.floor_id == ble_floor
            adj_to_ble = self._topology.are_adjacent(area_id, ble_area_id)
            adj_to_prev = self._topology.are_adjacent(area_id, prev_area)
            ble_room_phys_empty = (
                ble_area_id is not None
                and ble_area_id in self._topology.radar_monitored_areas
                and not physical[ble_area_id].is_occupied
            )
            ble_room_not_phys_occupied = (
                ble_area_id is not None
                and ble_area_id in physical
                and not physical[ble_area_id].is_occupied
            )
            sole_phys_override = (
                is_sole_home_person
                and ble_room_phys_empty
                and len(phys_occupied_ids) == 1
            )
            eligible_handoff = (
                (same_floor_as_ble and adj_to_ble and ble_room_phys_empty)
                or (
                    is_sole_home_person
                    and adj_to_prev
                    and phys.radar_occupied
                    and ble_room_not_phys_occupied
                )
                or (is_sole_home_person and ble_area_id is None)
                or sole_phys_override
            )
            if eligible_handoff and scores.get(area_id, 0.0) < self._policies.physical_handoff_score:
                scores[area_id] = self._policies.physical_handoff_score
                tiers[area_id] = "physical"

    def _decide_from_scores(
        self,
        person_id: str,
        mem: _PersonMemory,
        scores: dict[str, float],
        tiers: dict[str, str],
        now: float,
    ) -> PersonDecision:
        rounded = {aid: round(val, 3) for aid, val in scores.items()}
        viable = {aid: val for aid, val in scores.items() if val >= self._policies.min_room_score}

        if viable:
            best_area, best_score = max(viable.items(), key=lambda kv: kv[1])
            chosen_area = best_area
            chosen_score = best_score
            reason = f"selected_{tiers.get(best_area, 'signal')}"

            # Apply gentle hysteresis ONLY when switching away from an actively confirmed room.
            # Direct face recognition always wins immediately; virtual holds clear immediately.
            if (
                mem.area_id is not None
                and mem.area_id != best_area
                and not mem.is_virtual_hold
                and mem.area_id in viable
                and tiers.get(best_area) != "face"
                and (best_score - viable[mem.area_id]) < self._policies.switch_hysteresis
            ):
                chosen_area = mem.area_id
                chosen_score = viable[mem.area_id]
                reason = "hysteresis_retained"
            elif mem.area_id is not None and mem.area_id != best_area and mem.is_virtual_hold:
                reason = f"virtual_hold_cleared_by_{tiers.get(best_area, 'signal')}"

            if chosen_area != mem.area_id or mem.area_entered_at is None:
                mem.ble_challenger_area = None
                mem.ble_challenger_since = None
                mem.ble_challenger_deadline_at = None
                mem.area_entered_at = now
            mem.area_id = chosen_area
            mem.last_area_id = chosen_area
            mem.source_tier = tiers.get(chosen_area, "ble")
            mem.is_virtual_hold = False
            mem.last_confirmed_at = now
            return PersonDecision(
                person_id=person_id,
                is_home=True,
                area_id=chosen_area,
                floor_id=self._topology.floor_of(chosen_area),
                state=chosen_area,
                source_tier=mem.source_tier,
                is_virtual_hold=False,
                last_confirmed_at=now,
                internal_score=round(chosen_score, 3),
                candidate_scores=rounded,
                decision_reason=reason,
            )

        # No active room signal: hold bounded virtual hold, or retain an unmonitored room
        # (no radar and no camera, e.g. bedroom while phone is off) until relocated or away.
        if mem.area_id is not None and mem.last_confirmed_at is not None:
            within_ttl = (now - mem.last_confirmed_at) <= self._policies.virtual_hold_ttl_s
            is_unmonitored = not self._topology.is_physically_monitored(mem.area_id)
            if within_ttl or is_unmonitored:
                mem.is_virtual_hold = True
                reason = "virtual_hold" if within_ttl else "unmonitored_room_hold"
                return PersonDecision(
                    person_id=person_id,
                    is_home=True,
                    area_id=mem.area_id,
                    floor_id=self._topology.floor_of(mem.area_id),
                    state=mem.area_id,
                    source_tier=mem.source_tier,
                    is_virtual_hold=True,
                    last_confirmed_at=mem.last_confirmed_at,
                    internal_score=0.25,
                    candidate_scores=rounded,
                    decision_reason=reason,
                )

        # Still HOME, but no room currently known.
        mem.area_id = None
        mem.area_entered_at = None
        mem.is_virtual_hold = False
        mem.source_tier = "home_scope"
        return PersonDecision(
            person_id=person_id,
            is_home=True,
            area_id=None,
            floor_id=None,
            state=HomeState.HOME.value,
            source_tier="home_scope",
            is_virtual_hold=False,
            last_confirmed_at=mem.last_confirmed_at,
            internal_score=0.1,
            candidate_scores=rounded,
            decision_reason="home_no_area",
        )

    def _best_ble_area(self, person_signals: list[NormalizedSignal]) -> NormalizedSignal | None:
        candidates = [
            s for s in person_signals
            if s.is_active and s.kind == EvidenceKind.BERMUDA_AREA and s.area_id in self._topology.areas
        ]
        if not candidates:
            return None
        # Prefer fresh (non-debounced) over debounced, then most recent.
        return max(
            candidates,
            key=lambda s: (0 if s.metadata.get("debounced") else 1, s.observed_at),
        )

    def _best_ble_distances(self, person_signals: list[NormalizedSignal]) -> dict[str, float]:
        best: dict[str, float] = {}
        for sig in person_signals:
            if (
                not sig.is_active
                or sig.kind != EvidenceKind.BERMUDA_DISTANCE
                or sig.area_id not in self._topology.areas
                or sig.distance_m is None
                or sig.distance_m <= 0.0
                or sig.distance_m > self._policies.ble_distance_max_m
            ):
                continue
            prev = best.get(sig.area_id)
            if prev is None or sig.distance_m < prev:
                best[sig.area_id] = sig.distance_m
        return best

    def _distance_to_score(self, distance_m: float) -> float:
        max_m = max(1.0, self._policies.ble_distance_max_m)
        ratio = max(0.0, min(1.0, 1.0 - (distance_m / max_m)))
        return self._policies.ble_distance_max_score * ratio

    def _was_recently_active(self, phys: PhysicalAreaState, now: float) -> bool:
        return phys.last_active_at is not None and (now - phys.last_active_at) <= self._policies.physical_recent_s


def _as_float(value: Any) -> float | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    return None
