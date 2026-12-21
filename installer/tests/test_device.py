"""Tests for op9_installer.device."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from op9_installer.device import (
    DeviceInfo,
    detect_device,
    parse_adb_battery_level,
    parse_adb_devices,
    parse_fastboot_devices,
    parse_fastboot_getvar,
)
from op9_installer.runner import CommandResult


class TestDevice(unittest.TestCase):
    def test_parsers(self) -> None:
        self.assertEqual(parse_fastboot_devices("a1b2c3d4\tfastboot\n"), ["a1b2c3d4"])
        self.assertEqual(
            parse_adb_devices("List of devices attached\n12345\tdevice\n67890\trecovery\n"),
            [("12345", "device"), ("67890", "recovery")],
        )
        self.assertEqual(
            parse_fastboot_getvar("product: lemonadep\nFinished. Total time: 0.001s", "product"),
            "lemonadep",
        )
        self.assertEqual(parse_adb_battery_level("Current Battery Service state:\n  level: 78\n"), 78)

    def test_detect_fastboot_device(self) -> None:
        def fake_capture(cmd, **_kwargs):
            if cmd[:2] == ["fastboot", "devices"]:
                return CommandResult(0, "deadbeef\tfastboot\n", "")
            if "getvar" in cmd:
                var = cmd[-1]
                mapping = {
                    "product": "product: lemonadep\n",
                    "unlocked": "unlocked: yes\n",
                    "current-slot": "current-slot: a\n",
                    "battery-soc-ok": "battery-soc-ok: yes\n",
                }
                return CommandResult(0, "", mapping[var])
            return CommandResult(1, "", "")

        with (
            mock.patch("shutil.which", return_value="/usr/bin/tool"),
            mock.patch("op9_installer.device.capture_command", side_effect=fake_capture),
        ):
            info = detect_device()
            self.assertEqual(info.mode, "fastboot")
            self.assertEqual(info.serial, "deadbeef")
            self.assertTrue(info.is_lemonadep)
            self.assertTrue(info.unlocked)
            self.assertEqual(info.current_slot, "a")
            self.assertTrue(info.battery_ok_for_flash)

    def test_detect_adb_device(self) -> None:
        def fake_capture(cmd, **_kwargs):
            if cmd[:2] == ["fastboot", "devices"]:
                return CommandResult(0, "", "")
            if cmd[:2] == ["adb", "devices"]:
                return CommandResult(0, "List of devices attached\nabc123\tdevice\n", "")
            if "shell" in cmd:
                scmd = cmd[-1]
                mapping = {
                    "getprop ro.product.device": "OnePlus9Pro",
                    "getprop ro.product.model": "LE2127",
                    "getprop ro.boot.slot_suffix": "_b",
                    "getprop ro.boot.flash.locked": "0",
                    "dumpsys battery": "  level: 64\n",
                    "id -u": "0",
                }
                return CommandResult(0, mapping[scmd], "")
            return CommandResult(1, "", "")

        with (
            mock.patch("shutil.which", return_value="/usr/bin/tool"),
            mock.patch("op9_installer.device.capture_command", side_effect=fake_capture),
        ):
            info = detect_device()
            self.assertEqual(info.mode, "adb")
            self.assertTrue(info.is_lemonadep)
            self.assertTrue(info.unlocked)
            self.assertEqual(info.current_slot, "b")
            self.assertEqual(info.battery_level, 64)
            self.assertTrue(info.adb_root)

    def test_low_battery_check(self) -> None:
        dev = DeviceInfo(mode="adb", serial="x", product="lemonadep", battery_level=15)
        self.assertFalse(dev.battery_ok_for_flash)


if __name__ == "__main__":
    unittest.main()
