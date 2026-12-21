"""Interface adapters layer for Presence Engine v1.0."""

from .base import AdapterFactory
from .bermuda_adapter import BermudaAreaAdapter, BermudaSignalAdapter
from .config_loader import LoadedConfiguration, build_default_adapter_factory, load_configuration
from .frigate_adapter import CameraGeometryResolver, FrigateEventsAdapter, FrigateFaceAdapter
from .presenter import SnapshotPresenter
from .radar_adapter import BinaryRadarAdapter, CountRadarAdapter, MultiZoneRadarAdapter
from .tracker_adapter import (
    GpsTrackerAdapter,
    PersonHomeAdapter,
    SourceHealthAdapter,
    WifiTrackerAdapter,
)

__all__ = [
    "AdapterFactory",
    "BermudaAreaAdapter",
    "BermudaSignalAdapter",
    "BinaryRadarAdapter",
    "CameraGeometryResolver",
    "CountRadarAdapter",
    "FrigateEventsAdapter",
    "FrigateFaceAdapter",
    "GpsTrackerAdapter",
    "LoadedConfiguration",
    "MultiZoneRadarAdapter",
    "PersonHomeAdapter",
    "SnapshotPresenter",
    "SourceHealthAdapter",
    "WifiTrackerAdapter",
    "build_default_adapter_factory",
    "load_configuration",
]
