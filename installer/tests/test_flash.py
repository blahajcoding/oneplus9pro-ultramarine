"""Tests for op9_installer.flash."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from op9_installer.device import DeviceInfo
from op9_installer.flash import FlashSafetyError, flash_device, test_boot, verify_device_for_flash


class TestFlash(unittest.TestCase):
    def test_test_boot_requires_existing_file(self) -> None:
        with self.assertRaises(FileNotFoundError):
            test_boot("/nonexistent/op9-boot.img")

    def test_test_boot_invokes_fastboot_once(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            boot = Path(tmp) / "op9-boot.img"
            boot.write_bytes(b"ANDROID!")
            with mock.patch("op9_installer.flash.run_command") as mock_run:
                test_boot(boot, serial="abc123")
                mock_run.assert_called_once()
                self.assertEqual(mock_run.call_args.args[0], ["fastboot", "-s", "abc123", "boot", str(boot.resolve())])

    def test_verify_device_safety_checks(self) -> None:
        with self.assertRaises(FlashSafetyError):
            verify_device_for_flash(DeviceInfo(mode="adb", serial="1", product="lemonadep", unlocked=True))
        with self.assertRaises(FlashSafetyError):
            verify_device_for_flash(DeviceInfo(mode="fastboot", serial="1", product="oriole", unlocked=True))
        with self.assertRaises(FlashSafetyError):
            verify_device_for_flash(DeviceInfo(mode="fastboot", serial="1", product="lemonadep", unlocked=False))
        with self.assertRaises(FlashSafetyError):
            verify_device_for_flash(
                DeviceInfo(mode="fastboot", serial="1", product="lemonadep", unlocked=True, battery_soc_ok=False)
            )
        # Valid unlocked lemonadep in fastboot passes.
        verify_device_for_flash(
            DeviceInfo(mode="fastboot", serial="1", product="lemonadep", unlocked=True, battery_soc_ok=True)
        )

    def test_flash_requires_confirmation_and_runs_sequence(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            boot = Path(tmp) / "op9-boot.img"
            simg = Path(tmp) / "root.simg"
            boot.write_bytes(b"BOOT")
            simg.write_bytes(b"SIMG")

            with self.assertRaises(FlashSafetyError):
                flash_device(boot, simg, confirmed=False)

            dev = DeviceInfo(mode="fastboot", serial="deadbeef", product="lemonadep", unlocked=True, current_slot="a")
            with (
                mock.patch("op9_installer.flash.detect_device", return_value=dev),
                mock.patch("op9_installer.flash.run_command") as mock_run,
            ):
                flash_device(boot, simg, slot="a", confirmed=True)
                cmds = [call.args[0] for call in mock_run.call_args_list]
                self.assertEqual(
                    cmds,
                    [
                        ["fastboot", "-s", "deadbeef", "flash", "userdata", str(simg.resolve())],
                        ["fastboot", "-s", "deadbeef", "flash", "boot_a", str(boot.resolve())],
                        ["fastboot", "-s", "deadbeef", "set_active", "a"],
                        ["fastboot", "-s", "deadbeef", "reboot"],
                    ],
                )


if __name__ == "__main__":
    unittest.main()
