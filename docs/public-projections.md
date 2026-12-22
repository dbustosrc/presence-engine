# Public projections (Contract v2 — Presence Engine 1.x)

> **Applies to:** `Presence Engine 1.0.0` – `1.1.4+` (`CONTRACT_VERSION = 2`).
> **Legacy archive:** Projections described for `0.4.x` / `0.5.x` (`sensor.home_presence_detection` boolean `on`/`off`, count intervals `[min, max]`, `location_status`, `location_confidence`, `presences`, `display_presences`, and MQTT `device_tracker.indoor_*` bridges) are retired and no longer produced.

Every public entity is owned by the native `presence_engine` integration (not MQTT) and rendered by `SnapshotPresenter` from the same immutable `HomeSnapshot`.

## Primary Entities (Enabled & Recorded)

### 1. Whole-Home Boolean Occupancy
- **Entity:** `binary_sensor.<device_prefix>_home_occupied` (unique ID `<entry_id>_home_occupied`, e.g. `binary_sensor.services_presence_engine_home_occupied`)
- **State:** `on` when `total_count > 0` or any area is occupied; `off` otherwise.
- **Attributes:** `count` (`int`), `known_people` (`list[str]`), `occupied_areas` (`list[str]`).
- **Consumer rule:** Use this entity for boolean home/away automations (such as TV power management or house absence routines). Do **not** compare `sensor.home_presence_detection` against `'on'`/`'off'`.

### 2. General Presence Summary (Integer Count)
- **Entity:** `sensor.home_presence_detection` (unique ID `<entry_id>_presence`)
- **State:** Exact integer `total_count` (`0`, `1`, `2`, ...).
- **Attributes (memoized per revision):**
  - `is_occupied` (`bool`), `count` (`int`), `known_people` (`list[str]`), `occupied_areas` (`list[str]`)
  - `people`: `{ <person_id>: { state, is_home, area_id, source_tier } }`
  - `areas`: `{ <area_id>: { occupied, count, occupants, unidentified_count } }`

### 3. Per-Person Record Sensors
- **Entities:** One `sensor` per configured person (unique ID `<entry_id>_<person_id>_record`).
  - **Entity ID note:** Migrated entities may keep historical IDs (`sensor.indoor_person_record_<person_id>`) while newly created entities use the hub prefix (`sensor.<device_prefix>_<person_id>_record`, e.g. `sensor.services_presence_engine_daniela_ochoa_record`).
- **State:** `<area_id>` when located in a room, `home` when home without a confirmed room, or `away`.
- **Attributes (lean; deliberately omits global `revision` / `snapshot_id`):**
  - `person_id` (`str`)
  - `is_home` (`bool`)
  - `area_id` (`str | None`)
  - `floor_id` (`str | None`)
  - `source_tier` (`str`: `face`, `physical_ble`, `physical`, `physical_hold`, `ble`, `wifi`, `home_scope`, `none`)
  - `is_virtual_hold` (`bool`)
  - `last_confirmed_at` (`ISO-8601 UTC str | None`)
- **Consumer discovery rule (mandatory):** Discover personal records by integration ownership and attributes, **never** by assuming the `sensor.indoor_person_record_` prefix:
  ```jinja
  {{ integration_entities('presence_engine')
     | select('match', '^sensor\\.')
     | expand
     | selectattr('attributes.person_id', 'defined')
     | selectattr('attributes.is_home', 'defined')
     | list }}
  ```

### 4. Per-Area Binary Occupancy Sensors
- **Entities:** `binary_sensor.<device_prefix>_<area_id>_occupancy` (unique ID `<entry_id>_area_<area_id>`)
- **State:** `on` / `off`.
- **Attributes (lean; omits global `revision` / `snapshot_id`):** `area_id`, `floor_id`, `count`, `occupants`, `unidentified_count`, `pet_count`, `physical_occupied`.

### 5. Detection Event Entity & Bus Event
- **Entity:** `event.<device_prefix>_detection` (unique ID `<entry_id>_detection`) and HA bus event `presence_engine_result`.
- **Event types:** `person_arrived_home`, `person_moved_area`, `person_left_home`.
- **Payload fields:** `detection_id`, `occurred_at`, `event_type`, `person_id`, `area_id`, `floor_id`, `previous_area_id`, `source_tier`.

## Diagnostic Entities (Disabled by Default)

Enable only when troubleshooting internal scoring or source health:

- `sensor.<device_prefix>_<person_id>_diagnostics`: internal winning score (`0.0–100.0 %`), `decided_state`, `source_tier`, `is_virtual_hold`, `decision_reason`, `candidate_scores`.
- `sensor.<device_prefix>_snapshot`: full diagnostic snapshot (`comparison_mode` defaults to `false`).
- `sensor.<device_prefix>_revision`: monotonic snapshot revision counter.
- `binary_sensor.<device_prefix>_coverage_degraded`: `on` when any configured health source remains unhealthy past `source_health_debounce_s` (`15 s`).

## Services

- `presence_engine.get_snapshot`: returns the complete `contract_version: 2` diagnostic payload (including internal `candidate_scores`, `decision_reason`, `coverage_degraded`, and `degraded_sources`).
- `presence_engine.get_detection`: returns a recent `DetectionEvent` by `detection_id`.
