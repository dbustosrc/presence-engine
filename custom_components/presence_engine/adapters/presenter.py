"""Memoized presenter converting pure HomeSnapshot into lean HA states & diagnostics."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from ..domain.models import AreaDecision, DetectionEvent, HomeSnapshot, PersonDecision


class SnapshotPresenter:
    """Caches rendered entity payloads per snapshot revision to minimize CPU overhead."""

    def __init__(self) -> None:
        self._cached_revision: int = -1
        self._home_summary_cache: dict[str, Any] = {}
        self._full_snapshot_cache: dict[str, Any] = {}

    def person_state_and_attrs(self, person: PersonDecision) -> tuple[str, dict[str, Any]]:
        """Return lean, Recorder-friendly state & attributes for one person.

        Deliberately omits global revision/snapshot_id so absent people emit zero DB rows.
        """
        attrs: dict[str, Any] = {
            "person_id": person.person_id,
            "is_home": person.is_home,
            "area_id": person.area_id,
            "floor_id": person.floor_id,
            "source_tier": person.source_tier,
            "is_virtual_hold": person.is_virtual_hold,
            "last_confirmed_at": _iso_utc(person.last_confirmed_at),
        }
        return person.state, attrs

    def person_diagnostics_state_and_attrs(
        self, person: PersonDecision
    ) -> tuple[float, dict[str, Any]]:
        """Return internal scoring diagnostics (for disabled-by-default diagnostic entity)."""
        return round(person.internal_score * 100.0, 1), {
            "person_id": person.person_id,
            "decided_state": person.state,
            "source_tier": person.source_tier,
            "is_virtual_hold": person.is_virtual_hold,
            "decision_reason": person.decision_reason,
            "candidate_scores": dict(person.candidate_scores),
        }

    def area_state_and_attrs(self, area: AreaDecision) -> tuple[bool, dict[str, Any]]:
        """Return lean binary occupancy state & exact integer counts for one area."""
        return area.is_occupied, {
            "area_id": area.area_id,
            "floor_id": area.floor_id,
            "count": area.count,
            "occupants": list(area.occupants),
            "unidentified_count": area.unidentified_count,
            "pet_count": area.pet_count,
            "physical_occupied": area.physical_occupied,
        }

    def home_occupied_state_and_attrs(self, snapshot: HomeSnapshot) -> tuple[bool, dict[str, Any]]:
        """Return lean binary home occupancy state & attributes."""
        return snapshot.is_occupied, {
            "count": snapshot.total_count,
            "known_people": list(snapshot.known_people_home),
            "occupied_areas": list(snapshot.occupied_areas),
        }

    def home_summary_attrs(self, snapshot: HomeSnapshot) -> dict[str, Any]:
        """Return memoized lean home summary attributes for sensor.home_presence_detection."""
        self._ensure_cache(snapshot)
        return self._home_summary_cache

    def full_diagnostic_snapshot(self, snapshot: HomeSnapshot) -> dict[str, Any]:
        """Return complete diagnostic snapshot for get_snapshot service & diagnostics.py."""
        self._ensure_cache(snapshot)
        return self._full_snapshot_cache

    def format_detection_event(self, event: DetectionEvent) -> dict[str, Any]:
        """Serialize a semantic DetectionEvent for HA event entity and bus."""
        return {
            "detection_id": event.detection_id,
            "occurred_at": _iso_utc(event.occurred_at),
            "event_type": event.event_type,
            "person_id": event.person_id,
            "area_id": event.area_id,
            "floor_id": event.floor_id,
            "previous_area_id": event.previous_area_id,
            "source_tier": event.source_tier,
        }

    def _ensure_cache(self, snapshot: HomeSnapshot) -> None:
        if self._cached_revision == snapshot.revision:
            return
        self._cached_revision = snapshot.revision

        self._home_summary_cache = {
            "is_occupied": snapshot.is_occupied,
            "count": snapshot.total_count,
            "known_people": list(snapshot.known_people_home),
            "occupied_areas": list(snapshot.occupied_areas),
            "people": {
                pid: {
                    "state": p.state,
                    "is_home": p.is_home,
                    "area_id": p.area_id,
                    "source_tier": p.source_tier,
                }
                for pid, p in sorted(snapshot.people.items())
            },
            "areas": {
                aid: {
                    "occupied": a.is_occupied,
                    "count": a.count,
                    "occupants": list(a.occupants),
                    "unidentified_count": a.unidentified_count,
                }
                for aid, a in sorted(snapshot.areas.items())
            },
        }

        self._full_snapshot_cache = {
            "contract_version": 2,
            "revision": snapshot.revision,
            "updated_at": _iso_utc(snapshot.updated_at),
            "is_occupied": snapshot.is_occupied,
            "count": snapshot.total_count,
            "known_people": list(snapshot.known_people_home),
            "occupied_areas": list(snapshot.occupied_areas),
            "coverage_degraded": snapshot.coverage_degraded,
            "degraded_sources": list(snapshot.degraded_sources),
            "people": {
                pid: {
                    "state": p.state,
                    "is_home": p.is_home,
                    "area_id": p.area_id,
                    "floor_id": p.floor_id,
                    "source_tier": p.source_tier,
                    "is_virtual_hold": p.is_virtual_hold,
                    "internal_score": p.internal_score,
                    "candidate_scores": dict(p.candidate_scores),
                    "decision_reason": p.decision_reason,
                    "last_confirmed_at": _iso_utc(p.last_confirmed_at),
                }
                for pid, p in sorted(snapshot.people.items())
            },
            "areas": {
                aid: {
                    "occupied": a.is_occupied,
                    "count": a.count,
                    "occupants": list(a.occupants),
                    "unidentified_count": a.unidentified_count,
                    "pet_count": a.pet_count,
                    "physical_occupied": a.physical_occupied,
                }
                for aid, a in sorted(snapshot.areas.items())
            },
        }


def _iso_utc(ts: float | None) -> str | None:
    if ts is None or ts <= 0.0:
        return None
    return datetime.fromtimestamp(ts, tz=timezone.utc).isoformat()
