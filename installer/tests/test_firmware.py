"""Tests for op9_installer.firmware."""

from __future__ import annotations

import os
import sys
import io
import shlex
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from op9_installer.runner import CommandError, CommandResult
from op9_installer.firmware import (
    FirmwareError,
    pull_firmware_via_adb,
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



class FakeDevice:
    """Simulate adb for a phone booted into Android or into recovery."""

    def __init__(self, *, recovery: bool, nested_odm: bool = False, fail_mounts: bool = False) -> None:
        self.recovery = recovery
        self.nested_odm = nested_odm
        self.fail_mounts = fail_mounts
        self.commands: list[str] = []
        self.mounts: dict[str, str] = {}
        self.remote_tmp = "/tmp" if recovery else "/data/local/tmp"

    def _exists(self, path: str) -> bool:
        if path == "/data/local/tmp":
            return not self.recovery
        static = {
            "/vendor/firmware": not self.recovery,
            "/vendor/firmware_mnt/image": not self.recovery,
            "/odm/etc/wifi/bdwlan.elf": not self.recovery,
            "/odm/etc/wifi/regdb.bin": not self.recovery,
            "/mnt/vendor/persist/sensors/registry/registry": not self.recovery,
        }
        if path in static:
            return static[path]
        if path.startswith("/dev/block/"):
            return True
        for mp, kind in self.mounts.items():
            if path == mp or path.startswith(mp + "/"):
                rel = path[len(mp):].lstrip("/")
                if kind == "vendor":
                    return rel == "firmware" or rel.startswith("firmware/")
                if kind == "modem":
                    return rel == "image" or rel.startswith("image/")
                if kind == "odm":
                    prefix = "odm/etc/wifi" if self.nested_odm else "etc/wifi"
                    return rel.startswith(prefix + "/") or rel == prefix
                if kind == "persist":
                    return rel == "sensors/registry/registry"
        return False

    @staticmethod
    def _kind(dev: str) -> str:
        for kind in ("vendor", "modem", "odm", "persist"):
            if kind in dev:
                return kind
        raise AssertionError(dev)

    def _shell(self, cmd: str) -> CommandResult:
        self.commands.append(cmd)
        if cmd == "id -u":
            return CommandResult(0, "0\n", "")
        if cmd == "getprop ro.boot.slot_suffix":
            return CommandResult(0, "_a\n", "")
        parts = shlex.split(cmd)
        if cmd.startswith("[ "):
            return CommandResult(0, ("op9_yes" if self._exists(parts[2]) else "op9_no") + "\n", "")
        if parts[0] == "mount":
            if self.fail_mounts:
                return CommandResult(1, "mount: failed\n", "")
            self.mounts[parts[-1]] = self._kind(parts[-2])
            return CommandResult(0, "", "")
        if parts[0] == "umount":
            self.mounts.pop(parts[1], None)
            return CommandResult(0, "", "")
        if parts[0] == "dd":
            out = next(p[3:] for p in parts if p.startswith("of="))
            if not out.startswith(self.remote_tmp + "/"):
                return CommandResult(1, f"dd: {out}: No such file or directory\n", "")
        if parts[0] == "tar" and not self._exists(f"{parts[2]}/registry"):
            return CommandResult(1, "tar: can't change directory\n", "")
        return CommandResult(0, "", "")

    def capture(self, cmd, **_kwargs) -> CommandResult:
        assert cmd[0] == "adb"
        if cmd[1] == "shell":
            return self._shell(" ".join(cmd[2:]))
        return CommandResult(0, "", "")

    def run(self, cmd, **kwargs) -> CommandResult:
        assert cmd[0] == "adb"
        if cmd[1] == "shell":
            res = self._shell(" ".join(cmd[2:]))
            if kwargs.get("check", True) and res.returncode != 0:
                raise CommandError(cmd, res.returncode, res.stdout)
            return res
        if cmd[1] == "pull":
            remote, local = cmd[2], Path(cmd[3])
            self.commands.append(f"pull {remote}")
            base = remote[:-2] if remote.endswith("/.") else remote
            if not (base.endswith((".img", ".tar")) or self._exists(base)):
                raise CommandError(cmd, 1, f"adb: error: remote object '{remote}' does not exist")
            if remote.endswith("/."):
                local.mkdir(parents=True, exist_ok=True)
                (local / "pulled_from").write_text(base, encoding="utf-8")
            elif remote.endswith(".tar"):
                with tarfile.open(local, "w") as tf:
                    data = b"{}"
                    info = tarfile.TarInfo("registry/sns_reg_version")
                    info.size = len(data)
                    tf.addfile(info, io.BytesIO(data))
            else:
                local.write_bytes(b"IMG")
        return CommandResult(0, "", "")


class TestPullFirmwareViaAdb(unittest.TestCase):
    def _pull(self, dev: FakeDevice, dest: Path):
        with mock.patch("op9_installer.firmware.capture_command", side_effect=dev.capture), mock.patch(
            "op9_installer.firmware.run_command", side_effect=dev.run
        ):
            return pull_firmware_via_adb(dest, slot="a")

    def test_android_uses_data_local_tmp_and_existing_paths(self) -> None:
        dev = FakeDevice(recovery=False)
        with tempfile.TemporaryDirectory() as tmp:
            bundle = self._pull(dev, Path(tmp))
            self.assertTrue(bundle.vendor_boot_img.is_file())
            self.assertIsNotNone(bundle.persist_registry_dir)
            self.assertEqual((bundle.firmware_dir / "pulled_from").read_text(), "/vendor/firmware")
            self.assertEqual((bundle.image_dir / "pulled_from").read_text(), "/vendor/firmware_mnt/image")
        joined = "\n".join(dev.commands)
        self.assertIn("of=/data/local/tmp/op9_vendor_boot.img", joined)
        self.assertIn(
            "tar -C /mnt/vendor/persist/sensors/registry -cf /data/local/tmp/op9_persist_reg.tar", joined
        )
        self.assertIn("pull /odm/etc/wifi/bdwlan.elf", joined)
        self.assertFalse(any(c.startswith(("mount", "umount")) for c in dev.commands))
        self.assertNotIn("op9_mnt", joined)

    def test_recovery_falls_back_to_tmp_and_mounts_partitions_read_only(self) -> None:
        dev = FakeDevice(recovery=True)
        with tempfile.TemporaryDirectory() as tmp:
            bundle = self._pull(dev, Path(tmp))
            self.assertTrue(bundle.vendor_boot_img.is_file())
            self.assertIsNotNone(bundle.persist_registry_dir)
            self.assertTrue((bundle.persist_registry_dir / "sns_reg_version").is_file())
            self.assertEqual((bundle.firmware_dir / "pulled_from").read_text(), "/tmp/op9_mnt/vendor/firmware")
            self.assertEqual((bundle.image_dir / "pulled_from").read_text(), "/tmp/op9_mnt/modem/image")
        joined = "\n".join(dev.commands)
        self.assertNotIn("/data/local/tmp/op9", joined)
        self.assertIn("of=/tmp/op9_vendor_boot.img", joined)
        self.assertIn("mount -o ro /dev/block/mapper/vendor_a /tmp/op9_mnt/vendor", joined)
        self.assertIn("mount -t vfat -o ro /dev/block/by-name/modem_a /tmp/op9_mnt/modem", joined)
        self.assertIn("mount -o ro /dev/block/mapper/odm_a /tmp/op9_mnt/odm", joined)
        self.assertIn("mount -o ro /dev/block/by-name/persist /tmp/op9_mnt/persist", joined)
        self.assertIn("pull /tmp/op9_mnt/odm/etc/wifi/bdwlan.elf", joined)
        self.assertIn("tar -C /tmp/op9_mnt/persist/sensors/registry -cf /tmp/op9_persist_reg.tar", joined)
        for mp in ("vendor", "modem", "odm", "persist"):
            self.assertIn(f"umount /tmp/op9_mnt/{mp}", dev.commands)
        self.assertIn("rm -rf /tmp/op9_mnt", dev.commands)
        self.assertEqual(dev.mounts, {})
        self.assertGreater(
            dev.commands.index("rm -rf /tmp/op9_mnt"), dev.commands.index("umount /tmp/op9_mnt/vendor")
        )

    def test_recovery_odm_with_nested_odm_dir(self) -> None:
        dev = FakeDevice(recovery=True, nested_odm=True)
        with tempfile.TemporaryDirectory() as tmp:
            self._pull(dev, Path(tmp))
        self.assertIn("pull /tmp/op9_mnt/odm/odm/etc/wifi/regdb.bin", dev.commands)
        self.assertEqual(dev.mounts, {})

    def test_recovery_unmountable_partitions_raise_helpful_error_and_clean_up(self) -> None:
        dev = FakeDevice(recovery=True, fail_mounts=True)
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(FirmwareError, "local firmware folder / payload.bin"):
                self._pull(dev, Path(tmp))
        self.assertIn("rm -rf /tmp/op9_mnt", dev.commands)
        self.assertEqual(dev.mounts, {})


if __name__ == "__main__":
    unittest.main()
