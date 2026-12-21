# Presence Engine v1.0

Clean Architecture, decided home presence engine for Home Assistant.

Presence Engine has **one responsibility**: normalize heterogeneous indoor/home presence sensors and publish **decided, binary, non-duplicated presence facts** for Home Assistant automations. Uncertainty and scoring remain strictly internal.

## Core Principles

1. **Decided public output (internal uncertainty only):** Public entities report binary occupancy (`on`/`off`), exact integer counts, and a single decided location (`<area_id>`, `home`, or `away`) per person. Internal confidence scores and candidate breakdowns live exclusively in disabled-by-default diagnostic entities and `get_snapshot`.
2. **Strict sensor hierarchy & zero duplication:** `Face Recognition > Physical Radar / Camera > Bluetooth (Bermuda) > Wi-Fi AP (fallback only) > Home Scope (person/GPS)`. Each person appears in at most one area. Wi-Fi never overrides BLE or duplicates a person in a second room.
3. **Immediate virtual-hold clearing:** Brief sensor dropouts preserve continuity via a bounded virtual hold, which is cleared immediately when the person is detected in another area respecting hierarchy.
4. **Zero false drops to `away` / `unknown`:** Home state (`home`/`away`) is decoupled from room assignment, and brief Bermuda `unknown` blips (`12 s`) are debounced at Stage 1.
5. **Lean Recorder & CPU:**
   - Per-person and per-area entities omit global `revision` / `snapshot_id` attributes and use per-entity change suppression, emitting **zero Recorder rows** for unchanged/absent entities.
   - Burst coalescing (`200 ms`), revision-memoized presenter, event-driven one-shot deadline scheduling (zero periodic polling), and compact semantic `.storage` (`< 1 KB`).

## Clean Architecture Layers

Dependencies point strictly inward (`Domain ← Application ← Adapters ← Infrastructure`), enforced by automated AST boundary tests in `tests/test_architecture_boundaries.py`:

- `domain/` — Pure immutable models (`HomeSnapshot`, `PersonDecision`, `AreaDecision`, `NormalizedSignal`, `Topology`), `EnginePolicies`, and ports (`SensorAdapterPort`, `StateStorePort`, `LoggerPort`). Zero Home Assistant imports.
- `application/` — `PresenceEngineUseCase` orchestrating 4 focused stages:
  1. `SignalStabilizer` (BLE unknown debounce, TTL expiration, source health)
  2. `PhysicalOccupancyResolver` (pure radar + camera occupancy and pet separation)
  3. `IdentityLocationResolver` (binary `home`/`away` state machine, strict-hierarchy scoring, physical confirmation/empty-room veto, immediate virtual-hold clearing)
  4. `OccupancyReconciler` (1:1 body-to-person reconciliation and exact counts)
- `adapters/` — Independent sensor-family adapters registered via `AdapterFactory` (radar, Bermuda, Frigate, Wi-Fi, `person.*`, GPS, health), `config_loader` (compatible with existing `v0.5.x` JSON), and revision-memoized `SnapshotPresenter`.
- `infrastructure/` + root HA platforms — `HaPresenceRuntime` (200 ms coalescing + event-driven deadlines), `HaStateStoreRepository`, `StructuredJsonLogger`, `config_flow.py`, `sensor.py`, `binary_sensor.py`, `event.py`, `diagnostics.py`.

## Entities

- **Primary (recorded):**
  - `binary_sensor.presence_engine_home_occupied` (`on`/`off`, `count`, `known_people`, `occupied_areas`)
  - `binary_sensor.presence_engine_<area>_occupancy` (`on`/`off`, `count`, `occupants`, `unidentified_count`, `pet_count`, `physical_occupied`)
  - `sensor.home_presence_detection` (`<entry_id>_presence`: exact integer `total_count`, lean memoized summary)
  - `sensor.indoor_person_record_<person>` (`<entry_id>_<person>_record`: `<area_id>` / `home` / `away`, zero global revision churn)
  - `event.presence_engine_detection` (`person_arrived_home`, `person_moved_area`, `person_left_home`)
- **Diagnostic (disabled by default unless needed):**
  - `sensor.presence_engine_<person>_diagnostics` (internal score %, `candidate_scores`, `decision_reason`)
  - `sensor.presence_engine_snapshot` (full diagnostic snapshot; `comparison_mode` defaults to `false`)
  - `sensor.presence_engine_revision`
  - `binary_sensor.presence_engine_coverage_degraded`

## Services

- `presence_engine.get_snapshot` — Returns the full diagnostic snapshot payload (contract v2).
- `presence_engine.get_detection` — Returns a recent semantic detection event by `detection_id`.

## Development & Tests

```bash
PYTHONPATH=custom_components python -m unittest discover -s tests -v
python -m compileall -q custom_components tests
```
