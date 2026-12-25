"""Stage 2: Physical occupancy resolver (radars and cameras only)."""

from __future__ import annotations

from ...domain.models import (
    EvidenceKind,
    NormalizedSignal,
    PhysicalAreaState,
    SignalTier,
    Topology,
)


class PhysicalOccupancyResolver:
    """Computes decided binary occupancy and integer body counts per area."""

    def __init__(self, topology: Topology) -> None:
        self._topology = topology
        self._last_active: dict[str, float] = {}

    def resolve(
        self,
        signals: list[NormalizedSignal],
        now: float,
    ) -> dict[str, PhysicalAreaState]:
        """Aggregate radar and camera physical signals into per-area occupancy."""
        radar_counts: dict[str, int] = {}
        radar_reported_areas: set[str] = set()
        cam_person_counts: dict[str, int] = {}
        pet_counts: dict[str, int] = {}
        sources_by_area: dict[str, set[str]] = {}

        for sig in signals:
            if sig.tier != SignalTier.PHYSICAL or not sig.area_id:
                continue
            if sig.area_id not in self._topology.areas:
                continue
            if sig.kind == EvidenceKind.RADAR_PRESENCE:
                radar_reported_areas.add(sig.area_id)
            if not sig.is_active:
                continue
            self._accumulate_signal(
                sig, radar_counts, cam_person_counts, pet_counts, sources_by_area
            )

        result: dict[str, PhysicalAreaState] = {}
        for area_id, area_def in self._topology.areas.items():
            radar_n = radar_counts.get(area_id, 0)
            cam_n = cam_person_counts.get(area_id, 0)
            pet_n = pet_counts.get(area_id, 0)
            body_count = max(radar_n, cam_n)
            is_occupied = body_count > 0
            if is_occupied:
                self._last_active[area_id] = now
            result[area_id] = PhysicalAreaState(
                area_id=area_id,
                floor_id=area_def.floor_id,
                is_occupied=is_occupied,
                body_count=body_count,
                radar_occupied=radar_n > 0,
                camera_occupied=cam_n > 0,
                pet_count=pet_n,
                last_active_at=self._last_active.get(area_id),
                active_sources=tuple(sorted(sources_by_area.get(area_id, set()))),
                radar_reported=(area_id in radar_reported_areas),
            )
        return result

    def _accumulate_signal(
        self,
        sig: NormalizedSignal,
        radar_counts: dict[str, int],
        cam_person_counts: dict[str, int],
        pet_counts: dict[str, int],
        sources_by_area: dict[str, set[str]],
    ) -> None:
        area_id = sig.area_id
        if area_id is None:
            return
        count = max(1, sig.count)
        if sig.kind == EvidenceKind.RADAR_PRESENCE:
            # Multiple overlapping radars covering the same area corroborate, not sum.
            radar_counts[area_id] = max(radar_counts.get(area_id, 0), count)
            sources_by_area.setdefault(area_id, set()).add(sig.source_id)
        elif sig.kind == EvidenceKind.CAMERA_PERSON:
            cam_person_counts[area_id] = max(cam_person_counts.get(area_id, 0), count)
            sources_by_area.setdefault(area_id, set()).add(sig.source_id)
        elif sig.kind == EvidenceKind.CAMERA_PET:
            pet_counts[area_id] = max(pet_counts.get(area_id, 0), count)
            sources_by_area.setdefault(area_id, set()).add(sig.source_id)
