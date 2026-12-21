"""Core Presence Engine v1.0 orchestrator coordinating the 4 pipeline stages."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from typing import Any

from ..domain.models import DetectionEvent, HomeSnapshot, NormalizedSignal, Topology
from ..domain.policies import EnginePolicies
from .stages.identity_location import IdentityLocationResolver
from .stages.physical_occupancy import PhysicalOccupancyResolver
from .stages.reconciler import OccupancyReconciler
from .stages.stabilizer import SignalStabilizer


@dataclass(frozen=True, slots=True)
class EvaluationResult:
    """Result of one pipeline evaluation cycle."""

    snapshot: HomeSnapshot
    semantic_changed: bool
    events: tuple[DetectionEvent, ...]


class PresenceEngineUseCase:
    """Pure application orchestrator: ingest signals, evaluate 4 stages, emit changes."""

    def __init__(
        self,
        topology: Topology,
        policies: EnginePolicies | None = None,
        max_detections: int = 200,
    ) -> None:
        self._topology = topology
        self._policies = policies or EnginePolicies()
        self._stabilizer = SignalStabilizer(self._policies)
        self._physical = PhysicalOccupancyResolver(topology)
        self._identity = IdentityLocationResolver(topology, self._policies)
        self._reconciler = OccupancyReconciler(topology)
        self._revision = 0
        self._last_snapshot: HomeSnapshot | None = None
        self._last_semantic_key: tuple[Any, ...] | None = None
        self._detections: deque[DetectionEvent] = deque(maxlen=max(10, max_detections))
        self._detection_seq = 0

    @property
    def snapshot(self) -> HomeSnapshot:
        """Return the latest coherent snapshot (evaluates empty snapshot if needed)."""
        if self._last_snapshot is None:
            return self.evaluate(0.0).snapshot
        return self._last_snapshot

    @property
    def topology(self) -> Topology:
        """Return the active immutable house topology."""
        return self._topology

    def ingest_and_evaluate(
        self,
        signals: list[NormalizedSignal],
        now: float,
    ) -> EvaluationResult:
        """Ingest normalized signals and run the 4-stage pipeline."""
        if signals:
            self._stabilizer.ingest(signals, now)
        return self.evaluate(now)

    def evaluate(self, now: float) -> EvaluationResult:
        """Execute all 4 stages and increment revision only on semantic change."""
        active = self._stabilizer.active_signals(now)
        degraded = self._stabilizer.degraded_sources(now)
        physical = self._physical.resolve(active, now)
        people = self._identity.resolve(active, physical, now)

        candidate = self._reconciler.reconcile(
            revision=self._revision + 1,
            now=now,
            physical=physical,
            people=people,
            degraded_sources=degraded,
        )
        new_key = candidate.semantic_key()
        if self._last_semantic_key is not None and new_key == self._last_semantic_key:
            assert self._last_snapshot is not None
            return EvaluationResult(
                snapshot=self._last_snapshot,
                semantic_changed=False,
                events=(),
            )

        events = self._diff_events(self._last_snapshot, candidate, now)
        for ev in events:
            self._detections.append(ev)

        self._revision += 1
        self._last_snapshot = candidate
        self._last_semantic_key = new_key
        return EvaluationResult(
            snapshot=candidate,
            semantic_changed=True,
            events=tuple(events),
        )

    def get_detection(self, detection_id: str) -> DetectionEvent | None:
        """Return a recent detection event by its stable ID."""
        for ev in reversed(self._detections):
            if ev.detection_id == detection_id:
                return ev
        return None

    def recent_detections(self) -> tuple[DetectionEvent, ...]:
        """Return bounded recent semantic detection events."""
        return tuple(self._detections)

    def next_deadline(self, now: float) -> float | None:
        """Return the earliest future event-driven re-evaluation timestamp."""
        candidates = [
            ts
            for ts in (
                self._stabilizer.next_deadline(now),
                self._identity.next_deadline(now),
            )
            if ts is not None and ts > now
        ]
        return min(candidates) if candidates else None

    def dump_state(self) -> dict[str, Any]:
        """Serialize compact semantic state (only continuity + revision, no raw series)."""
        return {
            "version": 2,
            "revision": self._revision,
            "people": self._identity.dump_memory(),
        }

    def restore_state(self, payload: dict[str, Any] | None) -> None:
        """Restore compact persisted state from disk safely."""
        if not isinstance(payload, dict):
            return
        rev = payload.get("revision")
        if isinstance(rev, int) and rev >= 0:
            self._revision = rev
        people = payload.get("people")
        if isinstance(people, dict):
            self._identity.restore_memory(people)

    def _diff_events(
        self,
        previous: HomeSnapshot | None,
        current: HomeSnapshot,
        now: float,
    ) -> list[DetectionEvent]:
        events: list[DetectionEvent] = []
        prev_people = previous.people if previous is not None else {}
        for pid, cur in sorted(current.people.items()):
            old = prev_people.get(pid)
            old_state = old.state if old is not None else None
            if old_state == cur.state:
                continue
            # Never emit a spurious departure event on startup for people already away.
            if old_state is None and not cur.is_home:
                continue
            self._detection_seq += 1
            event_type = self._classify_person_event(old_state, cur.state, cur.is_home)
            events.append(
                DetectionEvent(
                    detection_id=f"det_{current.revision}_{self._detection_seq}",
                    occurred_at=now,
                    event_type=event_type,
                    person_id=pid,
                    area_id=cur.area_id,
                    floor_id=cur.floor_id,
                    previous_area_id=old.area_id if old is not None else None,
                    source_tier=cur.source_tier,
                )
            )
        return events

    def _classify_person_event(
        self,
        old_state: str | None,
        new_state: str,
        is_home: bool,
    ) -> str:
        if not is_home:
            return "person_left_home"
        if old_state in (None, "away"):
            return "person_arrived_home"
        return "person_moved_area"
