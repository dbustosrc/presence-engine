"""Tests for HaPresenceRuntime coalescing, event-driven deadlines, and lean storage."""

from __future__ import annotations

import json
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock

from presence_engine.const import CONF_CONFIGURATION, EVENT_RESULT
from presence_engine.infrastructure.logging import StructuredJsonLogger
from presence_engine.infrastructure.runtime import HaPresenceRuntime


class _FakeHandle:
    def __init__(self, callback_fn) -> None:
        self.callback_fn = callback_fn
        self.cancelled = False

    def cancel(self) -> None:
        self.cancelled = True


class _FakeLoop:
    def __init__(self) -> None:
        self.scheduled: list[tuple[float, _FakeHandle]] = []

    def call_later(self, delay: float, fn) -> _FakeHandle:
        h = _FakeHandle(fn)
        self.scheduled.append((delay, h))
        return h


RUNTIME_CFG = {
    "schema_version": 1,
    "areas": {"office": "second_floor", "kitchen": "first_floor"},
    "adjacency": {"office": [], "kitchen": []},
    "identities": {"person:david": "david", "person:nelly": "nelly"},
    "cameras": {},
    "sources": [
        {
            "source_id": "ble_david",
            "adapter": "bermuda_area",
            "identity": "david",
            "entity_ids": ["sensor.david_area"],
            "options": {"area_map": {"Office": "office", "Kitchen": "kitchen"}},
        }
    ],
}


class RuntimeAndStorageTests(unittest.IsolatedAsyncioTestCase):
    """Verify burst coalescing, event-driven deadlines, and semantic-only persistence."""

    async def test_burst_coalescing_and_semantic_only_persistence(self) -> None:
        loop = _FakeLoop()
        bus = SimpleNamespace(async_fire=Mock(), async_listen_once=Mock(return_value=Mock()))
        states = SimpleNamespace(get=Mock(return_value=None))
        hass = SimpleNamespace(loop=loop, bus=bus, states=states)
        entry = SimpleNamespace(entry_id="e1", data={CONF_CONFIGURATION: RUNTIME_CFG}, options={})
        store = SimpleNamespace(
            async_load=AsyncMock(return_value=None),
            schedule_save=Mock(),
            async_save_now=AsyncMock(),
        )
        runtime = HaPresenceRuntime(hass=hass, entry=entry, store=store)

        snapshots = []
        runtime.add_snapshot_listener(snapshots.append)

        # Simulate rapid 3-event burst within the 200ms coalescing window
        for area_name in ("Office", "Office", "Kitchen"):
            ev = SimpleNamespace(
                data={
                    "entity_id": "sensor.david_area",
                    "new_state": SimpleNamespace(state=area_name, attributes={}),
                }
            )
            runtime._on_state_change(ev)

        # Only ONE coalescing timer should be scheduled for the entire burst
        self.assertEqual(len(loop.scheduled), 1)
        self.assertAlmostEqual(loop.scheduled[0][0], 0.20, places=2)

        # Flush coalesced batch -> single evaluation, single save, single arrival event
        loop.scheduled[0][1].callback_fn()
        self.assertEqual(len(snapshots), 1)
        self.assertEqual(snapshots[0].people["david"].state, "kitchen")
        self.assertEqual(store.schedule_save.call_count, 1)
        self.assertEqual(bus.async_fire.call_count, 1)
        self.assertEqual(bus.async_fire.call_args.args[0], EVENT_RESULT)

        # Duplicate identical Kitchen state produces ZERO semantic updates & ZERO saves
        dup_ev = SimpleNamespace(
            data={
                "entity_id": "sensor.david_area",
                "new_state": SimpleNamespace(state="Kitchen", attributes={}),
            }
        )
        runtime._on_state_change(dup_ev)
        loop.scheduled[-1][1].callback_fn()
        self.assertEqual(len(snapshots), 1)
        self.assertEqual(store.schedule_save.call_count, 1)

        await runtime.async_stop()
        self.assertEqual(store.async_save_now.call_count, 1)

    def test_structured_json_logger_emits_valid_json_with_i18n_key(self) -> None:
        slogger = StructuredJsonLogger("test.presence_engine.logger")
        with self.assertLogs("test.presence_engine.logger", level="INFO") as captured:
            slogger.info("log.runtime.started", "entry_123", {"areas": 8})
        raw_msg = captured.records[0].getMessage()
        parsed = json.loads(raw_msg)
        self.assertEqual(parsed["messageKey"], "log.runtime.started")
        self.assertEqual(parsed["requestId"], "entry_123")
        self.assertEqual(parsed["service"], "presence_engine")
        self.assertEqual(parsed["level"], "INFO")
        self.assertEqual(parsed["context"]["areas"], 8)


if __name__ == "__main__":
    unittest.main()
