"""Stage 4: 1:1 Occupancy reconciler (exact integer counts, zero duplicates)."""

from __future__ import annotations

from ...domain.models import (
    AreaDecision,
    HomeSnapshot,
    PersonDecision,
    PhysicalAreaState,
    Topology,
)


class OccupancyReconciler:
    """Reconciles known people 1:1 against physical bodies to produce decided counts."""

    def __init__(self, topology: Topology) -> None:
        self._topology = topology

    def reconcile(
        self,
        revision: int,
        now: float,
        physical: dict[str, PhysicalAreaState],
        people: dict[str, PersonDecision],
        degraded_sources: tuple[str, ...],
    ) -> HomeSnapshot:
        """Produce an immutable, binary/decided HomeSnapshot."""
        occupants_by_area: dict[str, list[str]] = {aid: [] for aid in self._topology.areas}
        known_home: list[str] = []

        for pid, decision in sorted(people.items()):
            if decision.is_home:
                known_home.append(pid)
                if decision.area_id in occupants_by_area:
                    occupants_by_area[decision.area_id].append(pid)

        area_decisions: dict[str, AreaDecision] = {}
        occupied_areas: list[str] = []
        area_count_sum = 0

        for area_id, area_def in sorted(self._topology.areas.items()):
            phys = physical.get(area_id)
            occupants = tuple(occupants_by_area[area_id])
            known_count = len(occupants)
            physical_count = phys.body_count if phys is not None else 0
            unidentified_count = max(0, physical_count - known_count)
            total_area_count = max(known_count, physical_count)
            is_occupied = total_area_count > 0
            if is_occupied:
                occupied_areas.append(area_id)
                area_count_sum += total_area_count

            area_decisions[area_id] = AreaDecision(
                area_id=area_id,
                floor_id=area_def.floor_id,
                is_occupied=is_occupied,
                count=total_area_count,
                occupants=occupants,
                unidentified_count=unidentified_count,
                pet_count=phys.pet_count if phys is not None else 0,
                physical_occupied=phys.is_occupied if phys is not None else False,
            )

        total_home_count = max(len(known_home), area_count_sum)
        is_home_occupied = total_home_count > 0 or bool(occupied_areas)

        return HomeSnapshot(
            revision=revision,
            updated_at=now,
            is_occupied=is_home_occupied,
            total_count=total_home_count,
            known_people_home=tuple(known_home),
            occupied_areas=tuple(occupied_areas),
            people=people,
            areas=area_decisions,
            coverage_degraded=bool(degraded_sources),
            degraded_sources=degraded_sources,
        )
