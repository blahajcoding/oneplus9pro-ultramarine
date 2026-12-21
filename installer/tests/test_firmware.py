"""Tests for op9_installer.firmware."""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from op9_installer.firmware import (
    FirmwareError,
    load_local_firmware,
    stage_firmware_tree,
    validate_firmware_bundle,
)


def _create_dummy_firmware_dir(root: Path) -> None:
    root.mkdir(parents=True, exist_ok=True)
    (root / "vendor_boot.img").write_bytes(b"VENDORBOOT")
    fw = root / "firmware"
    img = root / "image"
    wifi = root / "wifi"
    persist = root / "persist" / "registry"
    for d in (fw, img, wifi, persist, img / "modem_pr"):
        d.mkdir(parents=True, exist_ok=True)

    for name in ("adsp", "cdsp", "slpi", "modem"):
        (img / f"{name}.mdt").write_bytes(b"MDT")
    for name in ("a660_zap", "ipa_fws", "vpu20_4v"):
        (fw / f"{name}.mdt").write_bytes(b"MDT")

    (fw / "a660_sqe.fw").write_bytes(b"SQE")
    (fw / "a660_gmu.bin").write_bytes(b"GMU")
    (img / "amss.bin").write_bytes(b"AMSS")
    (img / "m3.bin").write_bytes(b"M3")
    (img / "adspr.jsn").write_text("{}", encoding="utf-8")
    (img / "modem_pr" / "mcfg.bin").write_bytes(b"MCFG")
    (wifi / "bdwlan.elf").write_bytes(b"BDWLAN")
    (wifi / "regdb.bin").write_bytes(b"REGDB")
    (persist / "sns_accel.json").write_text("{}", encoding="utf-8")


class TestFirmware(unittest.TestCase):
    def test_load_and_validate_local_firmware(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            _create_dummy_firmware_dir(base)
            bundle = load_local_firmware(base)
            missing, warnings = validate_firmware_bundle(bundle)
            self.assertEqual(missing, [])
            self.assertEqual(warnings, [])

    def test_incomplete_local_firmware_raises(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(FirmwareError):
                load_local_firmware(Path(tmp))

    def test_payload_bin_without_dumper_raises_helpful_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            (base / "payload.bin").write_bytes(b"CrAU")
            with mock.patch("shutil.which", return_value=None):
                with self.assertRaisesRegex(FirmwareError, "payload-dumper-go"):
                    load_local_firmware(base)

    def test_stage_firmware_tree_layout(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            src = base / "src"
            stage = base / "stage"
            _create_dummy_firmware_dir(src)
            bundle = load_local_firmware(src)

            def fake_squash(cmd, **_kwargs):
                out_mbn = Path(cmd[2])
                out_mbn.write_bytes(b"SQUASHED")

            with mock.patch("op9_installer.firmware.run_command", side_effect=fake_squash) as mock_run:
                staged = stage_firmware_tree(bundle, stage)
                self.assertEqual(mock_run.call_count, 7)

            fw_dir = staged / "usr/lib/firmware/qcom/sm8350/OnePlus/lemonade"
            for name in ("adsp", "cdsp", "slpi", "modem", "a660_zap", "ipa_fws", "vpu20_4v"):
                self.assertTrue((fw_dir / f"{name}.mbn").is_file())
            self.assertTrue((fw_dir / "adspr.jsn").is_file())
            self.assertTrue((fw_dir / "modem_pr" / "mcfg.bin").is_file())

            sqe_link = staged / "usr/lib/firmware/qcom/a660_sqe.fw"
            gmu_link = staged / "usr/lib/firmware/qcom/a660_gmu.bin"
            self.assertTrue(sqe_link.is_symlink())
            self.assertEqual(os.readlink(sqe_link), "sm8350/OnePlus/lemonade/a660_sqe.fw")
            self.assertEqual(os.readlink(gmu_link), "sm8350/OnePlus/lemonade/a660_gmu.bin")

            for variant in ("WCN6855/hw2.0", "WCN6855/hw2.1"):
                ath = staged / "usr/lib/firmware/updates/ath11k" / variant
                for fname in ("amss.bin", "m3.bin", "regdb.bin", "board.bin"):
                    self.assertTrue((ath / fname).is_file())

            sensor_ver = staged / "usr/share/qcom/sm8350/OnePlus/lemonade/sensors/registry/sns_reg_version"
            self.assertEqual(sensor_ver.read_text(encoding="utf-8"), "version=4\n")
            self.assertTrue((sensor_ver.parent / "registry" / "sns_accel.json").is_file())


if __name__ == "__main__":
    unittest.main()
