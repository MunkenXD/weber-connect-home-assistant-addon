from __future__ import annotations

import asyncio
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "weber_connect_ble" / "app"
sys.path.insert(0, str(APP))

import weber_panel as panel  # noqa: E402
import weber_status_bridge as bridge  # noqa: E402


COMPANION_ID = "00112233445566778899aabbccddeeff"
ADDRESS = "AA:BB:CC:DD:EE:FF"
IN_PROGRESS = "[org.bluez.Error.InProgress] Operation already in progress"


class FakeDBusError(Exception):
    def __init__(self, dbus_error: str, text: str) -> None:
        super().__init__(text)
        self.dbus_error = dbus_error


class BleakDeviceNotFoundError(Exception):
    """Same class name as bleak.exc.BleakDeviceNotFoundError."""


def status_result() -> dict:
    return {"connected": True, "latest_status": {"probes": []}}


class BlueZErrorDetectionTests(unittest.TestCase):
    def test_detects_in_progress_by_dbus_error(self) -> None:
        exc = FakeDBusError("org.bluez.Error.InProgress", "Operation already in progress")
        self.assertTrue(bridge.is_bluez_in_progress(exc))

    def test_detects_in_progress_by_message(self) -> None:
        self.assertTrue(bridge.is_bluez_in_progress(RuntimeError(IN_PROGRESS)))

    def test_other_errors_are_not_in_progress(self) -> None:
        self.assertFalse(bridge.is_bluez_in_progress(TimeoutError("timed out")))

    def test_detects_device_not_found(self) -> None:
        self.assertTrue(bridge.is_device_not_found(BleakDeviceNotFoundError()))
        self.assertFalse(bridge.is_device_not_found(RuntimeError("x")))


class PanelRecoveryTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.controller = panel.HubController(data_dir=Path(self._tmp.name), mqtt=None)
        self.controller.summary = {
            "companion_id": COMPANION_ID,
            "hub": {"display_name": "Weber Connect Hub", "ble_address": ADDRESS},
        }
        self.controller.settings["address"] = ADDRESS
        self.find_hub = mock.AsyncMock(return_value=object())
        self.reset = mock.AsyncMock(return_value=True)
        self.power_cycle = mock.AsyncMock(return_value=False)
        for target, value in (
            ("find_hub", self.find_hub),
            ("reset_bluez_session", self.reset),
            ("power_cycle_adapter", self.power_cycle),
            ("POWER_CYCLE_SETTLE_SECONDS", 0),
            ("build_state", mock.Mock(return_value={})),
            ("write_json_atomic", mock.Mock()),
        ):
            patcher = mock.patch.object(panel, target, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = mock.patch.object(panel, "IN_PROGRESS_RETRY_DELAY", 0)
        patcher.start()
        self.addCleanup(patcher.stop)

    def run_cycle(self, read: mock.AsyncMock) -> None:
        with mock.patch.object(panel, "read_status_once", read):
            asyncio.run(self.controller._read_cycle())

    def test_hub_device_is_reused_between_reads(self) -> None:
        read = mock.AsyncMock(return_value=status_result())
        self.run_cycle(read)
        self.run_cycle(read)
        self.assertEqual(self.find_hub.await_count, 1)
        self.assertTrue(self.controller.last_read_ok)

    def test_in_progress_resets_session_and_retries(self) -> None:
        read = mock.AsyncMock(side_effect=[RuntimeError(IN_PROGRESS), status_result()])
        self.run_cycle(read)
        self.reset.assert_awaited_once()
        self.assertEqual(read.await_count, 2)
        self.assertTrue(self.controller.last_read_ok)
        self.assertEqual(self.controller._in_progress_failures, 0)
        self.assertIsNone(self.controller.fatal_error)

    def test_in_progress_during_scan_is_recovered(self) -> None:
        self.find_hub.side_effect = [RuntimeError(IN_PROGRESS), object()]
        read = mock.AsyncMock(return_value=status_result())
        self.run_cycle(read)
        self.reset.assert_awaited_once()
        self.assertTrue(self.controller.last_read_ok)

    def test_device_not_found_triggers_new_scan(self) -> None:
        read = mock.AsyncMock(side_effect=[BleakDeviceNotFoundError(), status_result()])
        self.run_cycle(read)
        self.assertFalse(self.controller.last_read_ok)
        self.run_cycle(read)
        self.assertEqual(self.find_hub.await_count, 2)
        self.assertTrue(self.controller.last_read_ok)

    def test_persistent_in_progress_requests_restart(self) -> None:
        read = mock.AsyncMock(side_effect=RuntimeError(IN_PROGRESS))
        for _ in range(panel.IN_PROGRESS_EXIT_AFTER - 1):
            self.run_cycle(read)
            self.assertIsNone(self.controller.fatal_error)
        self.run_cycle(read)
        self.assertIsNotNone(self.controller.fatal_error)
        self.assertFalse(self.controller.last_read_ok)

    def test_stuck_adapter_is_power_cycled(self) -> None:
        self.power_cycle.return_value = True
        read = mock.AsyncMock(
            side_effect=[RuntimeError(IN_PROGRESS), RuntimeError(IN_PROGRESS), status_result()]
        )
        self.run_cycle(read)
        self.power_cycle.assert_awaited_once()
        self.assertTrue(self.controller.last_read_ok)
        self.assertEqual(self.controller._in_progress_failures, 0)

    def test_power_cycle_is_rate_limited(self) -> None:
        self.power_cycle.return_value = True
        read = mock.AsyncMock(side_effect=RuntimeError(IN_PROGRESS))
        for _ in range(3):
            self.run_cycle(read)
        self.power_cycle.assert_awaited_once()
        self.assertFalse(self.controller.last_read_ok)

    def test_no_restart_while_power_cycling_works(self) -> None:
        self.power_cycle.return_value = True
        read = mock.AsyncMock(side_effect=RuntimeError(IN_PROGRESS))
        for _ in range(panel.IN_PROGRESS_EXIT_AFTER + 2):
            self.run_cycle(read)
        self.assertIsNone(self.controller.fatal_error)

    def test_run_stops_after_fatal_error(self) -> None:
        read = mock.AsyncMock(side_effect=RuntimeError(IN_PROGRESS))
        self.controller._in_progress_failures = panel.IN_PROGRESS_EXIT_AFTER
        with mock.patch.object(panel, "read_status_once", read):
            asyncio.run(asyncio.wait_for(self.controller.run(), timeout=5))
        self.assertIsNotNone(self.controller.fatal_error)

    def test_other_errors_do_not_reset(self) -> None:
        read = mock.AsyncMock(side_effect=TimeoutError("timed out"))
        self.run_cycle(read)
        self.reset.assert_not_awaited()
        self.assertFalse(self.controller.last_read_ok)


if __name__ == "__main__":
    unittest.main()
