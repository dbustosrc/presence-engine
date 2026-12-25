"""Domain entities, value objects, and invariants for Presence Engine v1.0."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import IntEnum, StrEnum
from typing import Any


class SignalTier(IntEnum):
    """Strict sensor hierarchy (lower integer = higher authority)."""

    FACE = 10
    PHYSICAL = 20
    BLE = 30
    WIFI = 40
    HOME_SCOPE = 50


class HomeState(StrEnum):
    """Decided binary home/away state for a known person."""

    HOME = "home"
    AWAY = "away"


class EvidenceKind(StrEnum):
    """Normalized signal categories consumed by the core pipeline."""

    FACE_RECOGNITION = "face_recognition"
    RADAR_PRESENCE = "radar_presence"
    CAMERA_PERSON = "camera_person"
    CAMERA_PET = "camera_pet"
    BERMUDA_AREA = "bermuda_area"
    BERMUDA_DISTANCE = "bermuda_distance"
    WIFI_AP = "wifi_ap"
    PERSON_HOME = "person_home"
    GPS_HOME = "gps_home"
    SOURCE_HEALTH = "source_health"


@dataclass(frozen=True, slots=True)
class AreaDefinition:
    """Static physical area definition within the home topology."""

    area_id: str
    floor_id: str
    adjacent_areas: frozenset[str] = field(default_factory=frozenset)


@dataclass(frozen=True, slots=True)
class Topology:
    """Immutable house topology and known people registry."""

    areas: dict[str, AreaDefinition]
    known_people: tuple[str, ...]
    radar_monitored_areas: frozenset[str] = field(default_factory=frozenset)
    camera_monitored_areas: frozenset[str] = field(default_factory=frozenset)
    gps_entity_ids: frozenset[str] = field(default_factory=frozenset)

    def floor_of(self, area_id: str | None) -> str | None:
        """Return the floor ID for an area, or None if unknown."""
        if not area_id:
            return None
        area = self.areas.get(area_id)
        return area.floor_id if area is not None else None

    def are_adjacent(self, area_a: str | None, area_b: str | None) -> bool:
        """Return whether two areas share a physical boundary."""
        if not area_a or not area_b or area_a == area_b:
            return False
        area = self.areas.get(area_a)
        return area is not None and area_b in area.adjacent_areas

    def is_physically_monitored(self, area_id: str | None) -> bool:
        """Return whether an area has at least one radar or camera sensor."""
        if not area_id:
            return False
        return area_id in self.radar_monitored_areas or area_id in self.camera_monitored_areas


@dataclass(frozen=True, slots=True)
class NormalizedSignal:
    """Single sensor observation translated by an adapter into domain language."""

    signal_key: str
    source_id: str
    tier: SignalTier
    kind: EvidenceKind
    is_active: bool
    observed_at: float
    area_id: str | None = None
    floor_id: str | None = None
    person_id: str | None = None
    device_id: str | None = None
    count: int = 0
    confidence: float = 1.0
    distance_m: float | None = None
    expires_at: float | None = None
    is_healthy: bool = True
    metadata: dict[str, Any] = field(default_factory=dict)

    def is_expired(self, now: float) -> bool:
        """Return whether this observation has expired at the given timestamp."""
        return self.expires_at is not None and now >= self.expires_at


@dataclass(frozen=True, slots=True)
class PhysicalAreaState:
    """Decided physical occupancy for one area computed solely from radars/cameras."""

    area_id: str
    floor_id: str
    is_occupied: bool
    body_count: int
    radar_occupied: bool
    camera_occupied: bool
    pet_count: int
    last_active_at: float | None
    active_sources: tuple[str, ...]
    radar_reported: bool = False


@dataclass(frozen=True, slots=True)
class PersonDecision:
    """Decided public location and internal diagnostics for one known person."""

    person_id: str
    is_home: bool
    area_id: str | None
    floor_id: str | None
    state: str
    source_tier: str
    is_virtual_hold: bool
    last_confirmed_at: float | None
    internal_score: float
    candidate_scores: dict[str, float]
    decision_reason: str


@dataclass(frozen=True, slots=True)
class AreaDecision:
    """Decided binary occupancy and exact integer count for one area."""

    area_id: str
    floor_id: str
    is_occupied: bool
    count: int
    occupants: tuple[str, ...]
    unidentified_count: int
    pet_count: int
    physical_occupied: bool


@dataclass(frozen=True, slots=True)
class DetectionEvent:
    """Semantic presence change emitted when a person or occupancy changes."""

    detection_id: str
    occurred_at: float
    event_type: str
    person_id: str | None
    area_id: str | None
    floor_id: str | None
    previous_area_id: str | None
    source_tier: str


@dataclass(frozen=True, slots=True)
class HomeSnapshot:
    """Coherent, immutable, decided snapshot of whole-home presence."""

    revision: int
    updated_at: float
    is_occupied: bool
    total_count: int
    known_people_home: tuple[str, ...]
    occupied_areas: tuple[str, ...]
    people: dict[str, PersonDecision]
    areas: dict[str, AreaDecision]
    coverage_degraded: bool
    degraded_sources: tuple[str, ...]

    def semantic_key(self) -> tuple[Any, ...]:
        """Return a stable fingerprint of public semantic state (ignores revision/time)."""
        people_sig = tuple(
            (
                pid,
                p.is_home,
                p.state,
                p.area_id,
                p.source_tier,
                p.is_virtual_hold,
            )
            for pid, p in sorted(self.people.items())
        )
        areas_sig = tuple(
            (
                aid,
                a.is_occupied,
                a.count,
                a.occupants,
                a.unidentified_count,
                a.pet_count,
                a.physical_occupied,
            )
            for aid, a in sorted(self.areas.items())
        )
        return (
            self.is_occupied,
            self.total_count,
            self.known_people_home,
            self.occupied_areas,
            people_sig,
            areas_sig,
            self.coverage_degraded,
            self.degraded_sources,
        )
