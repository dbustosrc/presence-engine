"""Adapters for Frigate MQTT object detections and face recognition events."""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
from datetime import datetime
from math import isfinite
from typing import Any

from ..domain.models import EvidenceKind, NormalizedSignal, SignalTier
from ..domain.policies import EnginePolicies
from .base import parse_float

PET_LABELS = frozenset({"dog", "cat"})
_MAX_TRACK_CACHE = 256


@dataclass(slots=True)
class _FrigateTrackRecord:
    """Compact detection metadata cached per Frigate event ID."""

    camera_id: str
    area_id: str | None
    floor_id: str | None
    detected_at: float
    frame_at: float
    ended_at: float | None


class CameraGeometryResolver:
    """Resolves Frigate detections into areas respecting PTZ state and track history."""

    def __init__(self, cameras_cfg: dict[str, dict[str, Any]]) -> None:
        self._cameras = cameras_cfg
        self._ptz_moving: dict[str, bool] = {}
        self._ptz_profile_area: dict[str, str | None] = {}
        self._tracks: OrderedDict[str, _FrigateTrackRecord] = OrderedDict()

    def update_entity_state(self, entity_id: str, state: str | None) -> bool:
        """Update cached PTZ movement/profile state; returns True if relevant."""
        updated = False
        text = str(state or "").strip()
        for cam_id, cfg in self._cameras.items():
            if cfg.get("movement_entity_id") == entity_id:
                moving_states = set(cfg.get("moving_states") or ())
                self._ptz_moving[cam_id] = text in moving_states
                updated = True
            if cfg.get("profile_entity_id") == entity_id:
                profile_map = cfg.get("profile_to_area") or {}
                self._ptz_profile_area[cam_id] = profile_map.get(text)
                updated = True
        return updated

    def record_track(
        self,
        event_id: str,
        camera_id: str,
        area_id: str | None,
        floor_id: str | None,
        detected_at: float,
        frame_at: float,
        ended_at: float | None,
    ) -> None:
        """Cache detection timestamps and zone area for a Frigate tracked event ID."""
        if not event_id:
            return
        prev = self._tracks.get(event_id)
        if prev is not None:
            resolved_area = area_id if area_id is not None else prev.area_id
            resolved_floor = floor_id if floor_id is not None else prev.floor_id
            rec = _FrigateTrackRecord(
                camera_id=camera_id,
                area_id=resolved_area,
                floor_id=resolved_floor,
                detected_at=min(prev.detected_at, detected_at),
                frame_at=max(prev.frame_at, frame_at),
                ended_at=ended_at if ended_at is not None else prev.ended_at,
            )
            self._tracks.move_to_end(event_id)
        else:
            rec = _FrigateTrackRecord(
                camera_id=camera_id,
                area_id=area_id,
                floor_id=floor_id,
                detected_at=detected_at,
                frame_at=frame_at,
                ended_at=ended_at,
            )
        self._tracks[event_id] = rec
        while len(self._tracks) > _MAX_TRACK_CACHE:
            self._tracks.popitem(last=False)

    def get_track(self, event_id: str) -> _FrigateTrackRecord | None:
        """Return cached Frigate event metadata for an event ID, if known."""
        if not event_id:
            return None
        return self._tracks.get(event_id)

    def resolve_area(self, camera_id: str, current_zones: list[str]) -> tuple[str | None, str | None]:
        """Resolve (area_id, floor_id) for a Frigate camera and active zones."""
        cfg = self._cameras.get(camera_id)
        if not cfg:
            return None, None
        floor_id = cfg.get("floor")
        if self._ptz_moving.get(camera_id, False):
            return None, floor_id

        zone_map: dict[str, str] = cfg.get("zone_to_area") or {}
        for zone in current_zones:
            if zone in zone_map:
                return zone_map[zone], floor_id

        if cfg.get("admission_mode") == "mapped_current_zone":
            return None, floor_id

        if cfg.get("fixed_area"):
            return str(cfg["fixed_area"]), floor_id

        return self._ptz_profile_area.get(camera_id), floor_id


class FrigateEventsAdapter:
    """Translates Frigate MQTT events into PHYSICAL person/pet signals."""

    adapter_type = "frigate_events"

    def __init__(self, geometry: CameraGeometryResolver) -> None:
        self._geometry = geometry

    def parse_entity_state(
        self,
        source_cfg: dict[str, Any],
        entity_id: str,
        state: str | None,
        attributes: dict[str, Any],
        observed_at: float,
    ) -> list[NormalizedSignal]:
        return []

    def parse_mqtt_message(
        self,
        source_cfg: dict[str, Any],
        topic: str,
        payload: dict[str, Any],
        observed_at: float,
    ) -> list[NormalizedSignal]:
        event_type = str(payload.get("type") or "").lower()
        after = payload.get("after") or payload
        if not isinstance(after, dict):
            return []

        obj_id = str(after.get("id") or "")
        camera_id = str(after.get("camera") or "")
        label = str(after.get("label") or "").lower()
        if not obj_id or not camera_id or not label:
            return []

        allowed_labels = set((source_cfg.get("options") or {}).get("labels") or ())
        if allowed_labels and label not in allowed_labels:
            return []

        is_pet = label in PET_LABELS
        if not is_pet and label != "person":
            return []

        source_id = str(source_cfg["source_id"])
        is_end = event_type == "end" or bool(after.get("end_time"))
        zones = list(after.get("current_zones") or after.get("entered_zones") or ())
        area_id, floor_id = self._geometry.resolve_area(camera_id, zones)
        score = parse_float(after.get("top_score") or after.get("score")) or 0.85
        ttl = parse_float(source_cfg.get("expires_after_seconds")) or 120.0

        detected_at = min(_parse_timestamp(after.get("start_time")) or observed_at, observed_at)
        frame_at = min(_parse_timestamp(after.get("frame_time")) or detected_at, observed_at)
        ended_at = _parse_timestamp(after.get("end_time"))
        if is_end and ended_at is None:
            ended_at = observed_at
        if not is_pet:
            self._geometry.record_track(
                obj_id, camera_id, area_id, floor_id, detected_at, frame_at, ended_at
            )

        return [
            NormalizedSignal(
                signal_key=f"frigate_obj:{camera_id}:{obj_id}",
                source_id=source_id,
                tier=SignalTier.PHYSICAL,
                kind=EvidenceKind.CAMERA_PET if is_pet else EvidenceKind.CAMERA_PERSON,
                is_active=(not is_end) and (area_id is not None),
                observed_at=frame_at,
                area_id=area_id,
                floor_id=floor_id,
                count=0 if is_end else 1,
                confidence=score if not is_end else 0.0,
                expires_at=None if is_end else observed_at + ttl,
            )
        ]


class FrigateFaceAdapter:
    """Translates Frigate face recognition MQTT updates into FACE-tier signals."""

    adapter_type = "frigate_face"

    def __init__(self, geometry: CameraGeometryResolver, policies: EnginePolicies) -> None:
        self._geometry = geometry
        self._policies = policies

    def parse_entity_state(
        self,
        source_cfg: dict[str, Any],
        entity_id: str,
        state: str | None,
        attributes: dict[str, Any],
        observed_at: float,
    ) -> list[NormalizedSignal]:
        return []

    def parse_mqtt_message(
        self,
        source_cfg: dict[str, Any],
        topic: str,
        payload: dict[str, Any],
        observed_at: float,
    ) -> list[NormalizedSignal]:
        msg_type = str(payload.get("type") or "").strip().lower()
        if msg_type and msg_type != "face":
            return []

        camera_id = str(payload.get("camera") or "")
        name = str(payload.get("name") or payload.get("sub_label") or "").strip()
        if not camera_id or not name:
            return []

        options = source_cfg.get("options") or {}
        threshold = parse_float(options.get("recognition_threshold")) or 0.85
        score = parse_float(payload.get("score"))
        if score is not None and score < threshold:
            return []

        identity_map: dict[str, str] = options.get("identity_map") or {}
        person_id = _resolve_face_identity(name, identity_map)
        if not person_id:
            return []

        event_id = str(payload.get("id") or "").strip()
        track = self._geometry.get_track(event_id) if event_id else None
        zones = list(payload.get("current_zones") or payload.get("zones") or ())
        if zones:
            area_id, floor_id = self._geometry.resolve_area(camera_id, zones)
        elif track is not None and track.area_id is not None:
            area_id, floor_id = track.area_id, track.floor_id
        else:
            area_id, floor_id = self._geometry.resolve_area(camera_id, [])
        if not area_id:
            return []

        detection_ts = _resolve_detection_timestamp(payload, track, event_id, observed_at)
        expires_at = detection_ts + self._policies.face_hold_s
        if expires_at <= observed_at:
            return []

        source_id = str(source_cfg["source_id"])
        return [
            NormalizedSignal(
                signal_key=f"face:{person_id}",
                source_id=source_id,
                tier=SignalTier.FACE,
                kind=EvidenceKind.FACE_RECOGNITION,
                is_active=True,
                observed_at=detection_ts,
                area_id=area_id,
                floor_id=floor_id,
                person_id=person_id,
                confidence=min(1.0, score if score is not None else 0.95),
                expires_at=expires_at,
                metadata={
                    "event_id": event_id,
                    "recognized_at": observed_at,
                    "track_ended": bool(track is not None and track.ended_at is not None),
                },
            )
        ]


def _resolve_detection_timestamp(
    payload: dict[str, Any],
    track: _FrigateTrackRecord | None,
    event_id: str,
    observed_at: float,
) -> float:
    """Resolve the camera detection timestamp (not late recognition arrival time)."""
    for key in ("detected_at", "frame_time", "start_time"):
        ts = _parse_timestamp(payload.get(key))
        if ts is not None:
            return min(ts, observed_at)
    if track is not None:
        return min(track.frame_at, observed_at)
    id_ts = _timestamp_from_event_id(event_id, observed_at)
    if id_ts is not None:
        return min(id_ts, observed_at)
    payload_ts = _parse_timestamp(payload.get("timestamp"))
    if payload_ts is not None:
        return min(payload_ts, observed_at)
    return observed_at


def _parse_timestamp(value: Any) -> float | None:
    """Parse epoch seconds or ISO-8601 timestamp safely."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        fval = float(value)
        return fval if isfinite(fval) and fval > 0.0 else None
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            fval = float(text)
            if isfinite(fval) and fval > 0.0:
                return fval
        except ValueError:
            pass
        try:
            return datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()
        except ValueError:
            return None
    return None


def _timestamp_from_event_id(event_id: str, observed_at: float) -> float | None:
    """Extract detection epoch from standard Frigate IDs (`<epoch>-<suffix>`)."""
    if "-" not in event_id:
        return None
    prefix = event_id.split("-", 1)[0]
    ts = _parse_timestamp(prefix)
    if ts is None:
        return None
    if (observed_at - 86400.0) <= ts <= (observed_at + 60.0):
        return ts
    return None


def _resolve_face_identity(raw_name: str, identity_map: dict[str, str]) -> str | None:
    if raw_name in identity_map:
        return identity_map[raw_name]
    low = raw_name.lower()
    for key, pid in identity_map.items():
        if key.lower() == low:
            return pid
    return None
