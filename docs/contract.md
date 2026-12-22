# Domain contract v2 (Presence Engine 1.x)

> **Status:** Active (`CONTRACT_VERSION = 2`, implemented in `1.0.0` through `1.1.4`).
> **Historical note:** The previous `v0.5.x` interval/confidence projection contract (`contract v1`) is retired. Consumers must **not** expect removed `v0.5.x` attributes (`revision`, `snapshot_id`, `location_status`, `location_confidence`, `classification`, `presences`, `display_presences`) or retired `device_tracker.indoor_*` entities.

Presence Engine has a single responsibility: normalize heterogeneous home/indoor presence sensors and publish **decided, binary, non-duplicated presence facts** for Home Assistant consumers. Uncertainty and scoring remain strictly internal.

## Clean Architecture Layers

Dependencies point strictly inward (`Domain ← Application ← Adapters ← Infrastructure`), enforced by AST tests in `tests/test_architecture_boundaries.py`:

1. **Domain (`domain/`):** Immutable models (`NormalizedSignal`, `PhysicalAreaState`, `PersonDecision`, `AreaDecision`, `DetectionEvent`, `HomeSnapshot`, `Topology`), `EnginePolicies`, and ports. Zero Home Assistant dependencies.
2. **Application (`application/`):** `PresenceEngineUseCase` orchestrating 4 deterministic stages:
   - **Stage 1 — `SignalStabilizer`:** TTL expiration, `12 s` Bermuda `unknown` debounce, and `15 s` source-health dropout debounce.
   - **Stage 2 — `PhysicalOccupancyResolver`:** Binary physical occupancy and integer body/pet counts computed solely from radars and cameras.
   - **Stage 3 — `IdentityLocationResolver`:** Decoupled binary `home`/`away` state machine and strict-hierarchy room assignment (`Face > Physical > BLE > Wi-Fi fallback > HomeScope`).
   - **Stage 4 — `OccupancyReconciler`:** 1:1 reconciliation of known people against physical bodies into exact integer counts per area and whole home.
3. **Adapters (`adapters/`):** Sensor-family adapters (`AdapterFactory`), `config_loader`, and revision-memoized `SnapshotPresenter`.
4. **Infrastructure (`infrastructure/` + HA platforms):** `HaPresenceRuntime` (`200 ms` burst coalescing, event-driven one-shot deadline timer, zero periodic polling), compact `.storage` repository (schema v2), structured JSON logging, and graphical ConfigFlow/OptionsFlow.

## Core Semantic Invariants

1. **Decided public output:** Public entities expose binary occupancy (`on`/`off`), exact integer counts, and a single decided state per known person (`<area_id>`, `home`, or `away`).
2. **Strict hierarchy and zero duplication:**
   - Tier 1 (`FACE`): Frigate face recognition, correlated by `event_id` against `frigate/events` (`frame_time`/`start_time`) so late-arriving recognition results never rewind a newer room confirmation (`v1.1.2`), and physically invalidated when the face room empties and the person relocates (`v1.1.1`).
   - Tier 2 (`PHYSICAL`): mmWave radars and cameras. Confirm BLE, veto empty radar-monitored rooms, protect an active radar-occupied room against brief uncorroborated BLE blips (`v1.1.1`/`v1.1.3`), and preserve body occupancy when a phone is powered off (`v1.0.1`).
   - Tier 3 (`BLE`): Bermuda area and distance signals with `12 s` `unknown` debounce.
   - Tier 4 (`WIFI`): Strictly fallback when no Face, Physical, or BLE evidence exists; never overrides or duplicates BLE.
   - Tier 5 (`HOME_SCOPE`): `person.*` and GPS trackers with causal departure freshness (`expires_after_seconds`, `departed_at`) so frozen pre-departure GPS fixes do not resurrect `home` (`v1.0.1`).
3. **Virtual hold and unmonitored rooms:**
   - Physically monitored rooms (`radar_monitored_areas ∪ camera_monitored_areas`) hold their last confirmed room for `virtual_hold_ttl_s` (`180 s`).
   - Truly unmonitored rooms (no radar and no camera, e.g. bedrooms) retain `is_virtual_hold = true` and `last_area_id` when a phone disconnects without an explicit GPS `not_home`, avoiding false drops to `home` or `away` (`v1.1.4`).
   - Any valid relocation immediately clears `virtual_hold` (`0 s`).
4. **Detection events (`DetectionEvent`):**
   - Semantic transitions emit `person_arrived_home`, `person_moved_area`, or `person_left_home` on both the HA `event` entity and the `presence_engine_result` bus event with: `detection_id`, `occurred_at`, `event_type`, `person_id`, `area_id`, `floor_id`, `previous_area_id`, `source_tier`.
   - Consumers requiring event chronology must use event `occurred_at` (or camera/Frigate detection clocks), not `last_confirmed_at` (which represents latest confirmation clock, not transition/arrival time).
5. **Recorder & storage efficiency:**
   - Per-person and per-area entities intentionally omit global `revision` and `snapshot_id` attributes and suppress no-op HA state writes, producing zero Recorder rows for unchanged/absent entities.
   - `.storage` stores only compact semantic continuity (`revision` + per-person memory including `last_area_id`), not raw telemetry series.
