"""Configuration loader and validator compatible with existing v0.5.x config entries."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from ..domain.models import AreaDefinition, Topology
from ..domain.policies import EnginePolicies
from .base import AdapterFactory
from .bermuda_adapter import BermudaAreaAdapter, BermudaSignalAdapter
from .frigate_adapter import CameraGeometryResolver, FrigateEventsAdapter, FrigateFaceAdapter
from .radar_adapter import BinaryRadarAdapter, CountRadarAdapter, MultiZoneRadarAdapter
from .tracker_adapter import (
    GpsTrackerAdapter,
    PersonHomeAdapter,
    SourceHealthAdapter,
    WifiTrackerAdapter,
)

RETIRED_ADAPTERS = frozenset({"auxiliary_activity", "ptz_context"})


@dataclass(frozen=True, slots=True)
class LoadedConfiguration:
    """Validated runtime configuration ready for the Clean Architecture core."""

    raw: dict[str, Any]
    topology: Topology
    cameras: dict[str, dict[str, Any]]
    enabled_sources: tuple[dict[str, Any], ...]
    entity_to_sources: dict[str, tuple[dict[str, Any], ...]]
    topic_to_sources: dict[str, tuple[dict[str, Any], ...]]
    ptz_entity_ids: frozenset[str]


def build_default_adapter_factory(
    cameras: dict[str, dict[str, Any]],
    policies: EnginePolicies,
) -> tuple[AdapterFactory, CameraGeometryResolver]:
    """Instantiate and register all v1.0 sensor-family adapters."""
    geometry = CameraGeometryResolver(cameras)
    factory = AdapterFactory()
    factory.register(BinaryRadarAdapter())
    factory.register(CountRadarAdapter())
    factory.register(MultiZoneRadarAdapter())
    factory.register(BermudaAreaAdapter())
    factory.register(BermudaSignalAdapter())
    factory.register(FrigateEventsAdapter(geometry))
    factory.register(FrigateFaceAdapter(geometry, policies))
    factory.register(WifiTrackerAdapter())
    factory.register(PersonHomeAdapter())
    factory.register(GpsTrackerAdapter())
    factory.register(SourceHealthAdapter())
    return factory, geometry


def load_configuration(raw: dict[str, Any] | None) -> LoadedConfiguration:
    """Parse and validate a Presence Engine configuration dictionary."""
    cfg = dict(raw or {})
    areas_raw = cfg.get("areas") or {}
    adjacency_raw = cfg.get("adjacency") or {}
    cameras_raw = dict(cfg.get("cameras") or {})
    identities_raw = cfg.get("identities") or {}
    sources_raw = list(cfg.get("sources") or ())

    if not isinstance(areas_raw, dict):
        raise ValueError("configuration.areas must be a mapping of area_id to floor_id")
    if not isinstance(sources_raw, list):
        raise ValueError("configuration.sources must be a list")

    enabled_sources: list[dict[str, Any]] = []
    radar_monitored: set[str] = set()
    gps_entities: set[str] = set()
    people_set: set[str] = {str(v) for v in identities_raw.values() if v}

    entity_map: dict[str, list[dict[str, Any]]] = {}
    topic_map: dict[str, list[dict[str, Any]]] = {}

    for src in sources_raw:
        if not isinstance(src, dict) or not src.get("enabled", True):
            continue
        adapter_name = str(src.get("adapter") or "")
        if not adapter_name or adapter_name in RETIRED_ADAPTERS:
            continue
        enabled_sources.append(src)
        if src.get("identity"):
            people_set.add(str(src["identity"]))
        if adapter_name == "gps_tracker":
            for eid in src.get("entity_ids") or ():
                if isinstance(eid, str) and eid:
                    gps_entities.add(eid)
        _collect_source_metadata(src, adapter_name, radar_monitored, people_set)
        for eid in _subscribed_entities_for_source(src, adapter_name):
            entity_map.setdefault(eid, []).append(src)
        for topic in src.get("topics") or ():
            if isinstance(topic, str) and topic:
                topic_map.setdefault(topic, []).append(src)

    areas: dict[str, AreaDefinition] = {}
    for area_id, floor_id in areas_raw.items():
        adj = frozenset(str(n) for n in (adjacency_raw.get(area_id) or ()) if n in areas_raw)
        areas[str(area_id)] = AreaDefinition(
            area_id=str(area_id),
            floor_id=str(floor_id or "default"),
            adjacent_areas=adj,
        )

    ptz_entities = _extract_ptz_entities(cameras_raw)
    camera_monitored = _extract_camera_areas(cameras_raw)
    topology = Topology(
        areas=areas,
        known_people=tuple(sorted(people_set)),
        radar_monitored_areas=frozenset(radar_monitored & set(areas.keys())),
        camera_monitored_areas=frozenset(camera_monitored & set(areas.keys())),
        gps_entity_ids=frozenset(gps_entities),
    )

    return LoadedConfiguration(
        raw=cfg,
        topology=topology,
        cameras=cameras_raw,
        enabled_sources=tuple(enabled_sources),
        entity_to_sources={k: tuple(v) for k, v in entity_map.items()},
        topic_to_sources={k: tuple(v) for k, v in topic_map.items()},
        ptz_entity_ids=ptz_entities,
    )


def _collect_source_metadata(
    src: dict[str, Any],
    adapter_name: str,
    radar_monitored: set[str],
    people_set: set[str],
) -> None:
    options = src.get("options") or {}
    if adapter_name in ("binary_presence", "count") and src.get("area"):
        radar_monitored.add(str(src["area"]))
    elif adapter_name == "mtr_count":
        for area_id in (options.get("zone_areas") or {}).values():
            if area_id:
                radar_monitored.add(str(area_id))
    elif adapter_name == "frigate_face":
        for pid in (options.get("identity_map") or {}).values():
            if pid:
                people_set.add(str(pid))


def _subscribed_entities_for_source(src: dict[str, Any], adapter_name: str) -> list[str]:
    """Subscribe only to decision-relevant entities (skip noisy raw radar X/Y channels)."""
    options = src.get("options") or {}
    if adapter_name == "mtr_count":
        zone_areas = options.get("zone_areas") or {}
        return [eid for eid in zone_areas.keys() if isinstance(eid, str) and eid]

    radar_channels = set((options.get("radar_channels") or {}).keys())
    return [
        eid
        for eid in (src.get("entity_ids") or ())
        if isinstance(eid, str) and eid and eid not in radar_channels
    ]


def _extract_ptz_entities(cameras: dict[str, dict[str, Any]]) -> frozenset[str]:
    ids: set[str] = set()
    for cfg in cameras.values():
        for key in ("movement_entity_id", "profile_entity_id"):
            val = cfg.get(key)
            if isinstance(val, str) and val:
                ids.add(val)
    return frozenset(ids)


def _extract_camera_areas(cameras: dict[str, dict[str, Any]]) -> set[str]:
    areas: set[str] = set()
    for cfg in cameras.values():
        if not isinstance(cfg, dict):
            continue
        fixed = cfg.get("fixed_area")
        if isinstance(fixed, str) and fixed:
            areas.add(fixed)
        for mapping_key in ("zone_to_area", "profile_to_area"):
            mapping = cfg.get(mapping_key) or {}
            if isinstance(mapping, dict):
                for val in mapping.values():
                    if isinstance(val, str) and val:
                        areas.add(val)
    return areas
