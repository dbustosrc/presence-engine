"""Pure configuration draft builder for graphical ConfigFlow management."""

from __future__ import annotations

from copy import deepcopy
from typing import Any

from ..adapters.config_loader import load_configuration
from ..const import CONFIG_SCHEMA_VERSION

SUPPORTED_ADAPTERS: tuple[str, ...] = (
    "binary_presence",
    "count",
    "mtr_count",
    "bermuda_area",
    "bermuda_signal",
    "wifi_tracker",
    "gps_tracker",
    "person_home",
    "frigate_events",
    "frigate_face",
    "source_health",
)


def empty_configuration() -> dict[str, Any]:
    """Return a clean baseline v1 configuration dictionary."""
    return {
        "schema_version": CONFIG_SCHEMA_VERSION,
        "areas": {},
        "adjacency": {},
        "identities": {},
        "cameras": {},
        "sources": [],
    }


def mapping_to_rows(mapping: dict[str, Any] | None) -> list[dict[str, str]]:
    """Convert a key->value dict into HA ObjectSelector list rows."""
    return [
        {"key": str(k), "value": "" if v is None else str(v)}
        for k, v in sorted((mapping or {}).items())
    ]


def rows_to_mapping(
    rows: list[dict[str, Any]] | None,
    *,
    allow_empty_as_none: bool = False,
) -> dict[str, str | None]:
    """Convert HA ObjectSelector list rows back into a clean dictionary."""
    result: dict[str, str | None] = {}
    for row in rows or ():
        if not isinstance(row, dict):
            continue
        key = str(row.get("key") or "").strip()
        val = str(row.get("value") or "").strip()
        if not key:
            continue
        if not val and allow_empty_as_none:
            result[key] = None
        elif val:
            result[key] = val
    return result


class ConfigDraft:
    """Encapsulates validated draft mutations for areas, people, cameras, and sources."""

    def __init__(self, raw: dict[str, Any] | None = None) -> None:
        base = empty_configuration()
        if isinstance(raw, dict):
            base.update(deepcopy(raw))
        base.setdefault("areas", {})
        base.setdefault("adjacency", {})
        base.setdefault("identities", {})
        base.setdefault("cameras", {})
        base.setdefault("sources", [])
        self._data: dict[str, Any] = base

    @property
    def data(self) -> dict[str, Any]:
        """Return the mutable draft payload."""
        return self._data

    def validate(self) -> None:
        """Validate current draft against the domain configuration loader."""
        load_configuration(self._data)

    def area_ids(self) -> list[str]:
        return sorted(self._data["areas"].keys())

    def floor_ids(self) -> list[str]:
        return sorted({str(v) for v in self._data["areas"].values() if v})

    def camera_ids(self) -> list[str]:
        return sorted(self._data["cameras"].keys())

    def source_ids(self) -> list[str]:
        return [str(s["source_id"]) for s in self._data["sources"] if isinstance(s, dict) and s.get("source_id")]

    def person_ids(self) -> list[str]:
        """Return every configured person ID across identities, sources, and face maps."""
        found: set[str] = {str(v) for v in self._data["identities"].values() if v}
        for src in self._data["sources"]:
            if not isinstance(src, dict):
                continue
            if src.get("identity"):
                found.add(str(src["identity"]))
            if src.get("adapter") == "frigate_face":
                for pid in (src.get("options") or {}).get("identity_map", {}).values():
                    if pid:
                        found.add(str(pid))
        return sorted(found)

    def get_source(self, source_id: str) -> dict[str, Any] | None:
        for src in self._data["sources"]:
            if isinstance(src, dict) and src.get("source_id") == source_id:
                return src
        return None

    def get_person_profile(self, person_id: str) -> dict[str, Any]:
        """Collect all entity assignments currently linked to one person."""
        person_entities: list[str] = []
        bermuda_entities: list[str] = []
        wifi_entities: list[str] = []
        gps_entities: list[str] = []
        gps_ttl = 900
        face_names: list[str] = []

        for src in self._data["sources"]:
            if not isinstance(src, dict):
                continue
            adapter = src.get("adapter")
            if adapter == "frigate_face":
                imap = (src.get("options") or {}).get("identity_map") or {}
                face_names.extend(name for name, pid in imap.items() if pid == person_id)
                continue
            if src.get("identity") != person_id:
                continue
            eids = [str(e) for e in (src.get("entity_ids") or ()) if e]
            if adapter == "person_home":
                person_entities.extend(eids)
            elif adapter == "bermuda_area":
                bermuda_entities.extend(eids)
            elif adapter == "wifi_tracker":
                wifi_entities.extend(eids)
            elif adapter == "gps_tracker":
                gps_entities.extend(eids)
                if src.get("expires_after_seconds"):
                    gps_ttl = int(float(src["expires_after_seconds"]))

        return {
            "person_id": person_id,
            "person_entity": person_entities[0] if person_entities else None,
            "bermuda_entity": bermuda_entities[0] if bermuda_entities else None,
            "wifi_entity": wifi_entities[0] if wifi_entities else None,
            "gps_entities": sorted(set(gps_entities)),
            "gps_ttl_seconds": gps_ttl,
            "face_names": sorted(set(face_names)),
        }

    def upsert_area(self, area_id: str, floor_id: str, adjacent_areas: list[str]) -> None:
        """Create or update one physical area and its adjacency list."""
        aid = area_id.strip()
        fid = floor_id.strip()
        if not aid or not fid:
            raise ValueError("Area ID and floor are required.")
        self._data["areas"][aid] = fid
        self._data["adjacency"][aid] = sorted({str(n) for n in adjacent_areas if n and n != aid})
        self.validate()

    def remove_area(self, area_id: str) -> None:
        """Delete an area if no camera or source still references it."""
        for cid, cam in self._data["cameras"].items():
            if cam.get("fixed_area") == area_id or area_id in (cam.get("zone_to_area") or {}).values():
                raise ValueError(f"Area '{area_id}' is referenced by camera '{cid}'.")
        for src in self._data["sources"]:
            if src.get("area") == area_id:
                raise ValueError(f"Area '{area_id}' is referenced by source '{src.get('source_id')}'.")
            if area_id in ((src.get("options") or {}).get("zone_areas") or {}).values():
                raise ValueError(f"Area '{area_id}' is referenced in zone_areas of '{src.get('source_id')}'.")
        self._data["areas"].pop(area_id, None)
        self._data["adjacency"].pop(area_id, None)
        for nbrs in self._data["adjacency"].values():
            if area_id in nbrs:
                nbrs.remove(area_id)
        self.validate()

    def upsert_person(
        self,
        person_id: str,
        *,
        person_entity: str | None,
        bermuda_entity: str | None,
        wifi_entity: str | None,
        gps_entities: list[str],
        gps_ttl_seconds: int = 900,
        face_names: list[str] | None = None,
    ) -> None:
        """Create or update a person and manage their linked sensor sources cleanly."""
        pid = person_id.strip().lower().replace(" ", "_")
        if not pid:
            raise ValueError("Person ID is required.")

        area_map = {aid.replace("_", " ").title(): aid for aid in self.area_ids()}
        self._sync_single_person_source(
            pid,
            "person_home",
            f"person_{pid}",
            person_entity,
            default_opts={"ignored_source_prefixes": ["device_tracker.indoor_"]},
        )
        self._sync_single_person_source(
            pid,
            "bermuda_area",
            f"bermuda_{pid}",
            bermuda_entity,
            default_opts={"area_map": area_map, "target_id": pid},
        )
        self._sync_single_person_source(
            pid,
            "wifi_tracker",
            f"wifi_{pid}",
            wifi_entity,
            default_opts={"ap_attribute": "connected_ap", "ap_area_map": area_map, "device_id": pid},
        )
        self._sync_gps_sources(pid, [e for e in gps_entities if e], max(60, int(gps_ttl_seconds)))
        self._sync_face_names(pid, [n.strip() for n in (face_names or ()) if n and n.strip()])

        if pid not in self.person_ids():
            self._data["identities"][f"identity:{pid}"] = pid
        self.validate()

    def remove_person(self, person_id: str) -> None:
        """Remove a person's identity bindings, face mappings, and dedicated sources."""
        self._data["identities"] = {
            k: v for k, v in self._data["identities"].items() if v != person_id
        }
        self._data["sources"] = [
            s for s in self._data["sources"] if s.get("identity") != person_id
        ]
        self._sync_face_names(person_id, [])
        self.validate()

    def upsert_camera(
        self,
        camera_id: str,
        *,
        floor_id: str,
        fixed_area: str | None,
        admission_mode: str,
        zone_to_area: dict[str, str | None],
        movement_entity_id: str | None = None,
        profile_entity_id: str | None = None,
        profile_to_area: dict[str, str | None] | None = None,
    ) -> None:
        """Create or update a Frigate camera geometry entry while preserving unknown keys."""
        cid = camera_id.strip()
        if not cid or not floor_id.strip():
            raise ValueError("Camera ID and floor are required.")
        existing = deepcopy(self._data["cameras"].get(cid, {}))
        existing["floor"] = floor_id.strip()
        existing["admission_mode"] = admission_mode or "any_detection"
        if fixed_area:
            existing["fixed_area"] = fixed_area
        else:
            existing.pop("fixed_area", None)
        clean_zones = {k: v for k, v in zone_to_area.items() if v}
        if clean_zones:
            existing["zone_to_area"] = clean_zones
        else:
            existing.pop("zone_to_area", None)
        if movement_entity_id:
            existing["movement_entity_id"] = movement_entity_id
        else:
            existing.pop("movement_entity_id", None)
        if profile_entity_id:
            existing["profile_entity_id"] = profile_entity_id
        else:
            existing.pop("profile_entity_id", None)
        clean_profiles = {k: v for k, v in (profile_to_area or {}).items() if v}
        if clean_profiles:
            existing["profile_to_area"] = clean_profiles
        else:
            existing.pop("profile_to_area", None)
        self._data["cameras"][cid] = existing
        self.validate()

    def remove_camera(self, camera_id: str) -> None:
        self._data["cameras"].pop(camera_id, None)
        self.validate()

    def upsert_source(
        self,
        source_id: str,
        *,
        adapter: str,
        enabled: bool,
        area: str | None,
        floor: str | None,
        identity: str | None,
        entity_ids: list[str],
        topics: list[str],
        expires_after_seconds: float | None,
        options_updates: dict[str, Any],
    ) -> None:
        """Create or update one sensor source, preserving unedited advanced keys."""
        sid = source_id.strip()
        if not sid or adapter not in SUPPORTED_ADAPTERS:
            raise ValueError("Valid source_id and adapter are required.")
        existing = self.get_source(sid)
        target = deepcopy(existing) if existing is not None else {"source_id": sid}
        target["adapter"] = adapter
        target["enabled"] = bool(enabled)
        target["area"] = area or None
        target["floor"] = floor or (self._data["areas"].get(area) if area else None)
        target["identity"] = identity or None
        target["entity_ids"] = [e for e in entity_ids if e]
        if topics:
            target["topics"] = [t.strip() for t in topics if t and t.strip()]
        else:
            target.pop("topics", None)
        if expires_after_seconds is not None and expires_after_seconds > 0:
            target["expires_after_seconds"] = float(expires_after_seconds)
        else:
            target.pop("expires_after_seconds", None)

        opts = deepcopy(target.get("options") or {})
        for k, v in options_updates.items():
            if v in (None, "", [], {}):
                opts.pop(k, None)
            else:
                opts[k] = v
        target["options"] = opts

        if existing is not None:
            idx = self._data["sources"].index(existing)
            self._data["sources"][idx] = target
        else:
            self._data["sources"].append(target)
        self.validate()

    def remove_source(self, source_id: str) -> None:
        self._data["sources"] = [
            s for s in self._data["sources"] if s.get("source_id") != source_id
        ]
        self.validate()

    def _sync_single_person_source(
        self,
        person_id: str,
        adapter: str,
        default_source_id: str,
        entity_id: str | None,
        *,
        default_opts: dict[str, Any],
    ) -> None:
        existing = next(
            (s for s in self._data["sources"] if s.get("identity") == person_id and s.get("adapter") == adapter),
            None,
        )
        if not entity_id:
            if existing is not None:
                self._data["sources"].remove(existing)
            return
        if existing is not None:
            existing["entity_ids"] = [entity_id]
            existing["enabled"] = True
            return
        self._data["sources"].append(
            {
                "source_id": self._unique_source_id(default_source_id),
                "adapter": adapter,
                "identity": person_id,
                "enabled": True,
                "entity_ids": [entity_id],
                "options": deepcopy(default_opts),
            }
        )

    def _sync_gps_sources(self, person_id: str, entity_ids: list[str], ttl_s: int) -> None:
        existing_gps = [
            s for s in self._data["sources"] if s.get("identity") == person_id and s.get("adapter") == "gps_tracker"
        ]
        by_entity = {
            e: s for s in existing_gps for e in (s.get("entity_ids") or ())
        }
        desired = set(entity_ids)
        # Remove GPS sources no longer selected
        for src in existing_gps:
            src_eids = set(src.get("entity_ids") or ())
            if not (src_eids & desired):
                self._data["sources"].remove(src)
        # Update existing or create new GPS sources
        for eid in entity_ids:
            if eid in by_entity:
                by_entity[eid]["expires_after_seconds"] = float(ttl_s)
                by_entity[eid]["enabled"] = True
            else:
                slug = eid.split(".", 1)[-1]
                self._data["sources"].append(
                    {
                        "source_id": self._unique_source_id(f"gps_{slug}"),
                        "adapter": "gps_tracker",
                        "identity": person_id,
                        "enabled": True,
                        "entity_ids": [eid],
                        "expires_after_seconds": float(ttl_s),
                        "options": {"device_id": slug, "high_accuracy_m": 50, "medium_accuracy_m": 200},
                    }
                )

    def _sync_face_names(self, person_id: str, face_names: list[str]) -> None:
        face_src = next(
            (s for s in self._data["sources"] if s.get("adapter") == "frigate_face"),
            None,
        )
        if face_src is None:
            if not face_names:
                return
            face_src = {
                "source_id": self._unique_source_id("frigate_faces"),
                "adapter": "frigate_face",
                "enabled": True,
                "entity_ids": [],
                "topics": ["frigate/tracked_object_update"],
                "options": {"recognition_threshold": 0.9, "identity_map": {}},
            }
            self._data["sources"].append(face_src)
        imap = face_src.setdefault("options", {}).setdefault("identity_map", {})
        for name in [k for k, v in imap.items() if v == person_id]:
            del imap[name]
        for name in face_names:
            imap[name] = person_id

    def _unique_source_id(self, candidate: str) -> str:
        existing = set(self.source_ids())
        if candidate not in existing:
            return candidate
        idx = 2
        while f"{candidate}_{idx}" in existing:
            idx += 1
        return f"{candidate}_{idx}"
