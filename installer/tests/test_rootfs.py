"""Tests for op9_installer.rootfs."""

from __future__ import annotations

import hashlib
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from op9_installer.host import HostReport, OsReleaseInfo, ToolStatus
from op9_installer.rootfs import (
    ReleaseAsset,
    ReleaseInfo,
    _build_debugfs_script,
    _lookup_uid_gid,
    build_rootfs_locally,
    download_release_artifacts,
    inject_tree_into_ext4,
    parse_sha256sums,
    verify_sha256sums,
)
from op9_installer.runner import CommandResult


class TestRootfs(unittest.TestCase):
    def test_sha256sums_verification(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            data = b"ultramarine-45-test"
            (d / "Image").write_bytes(data)
            digest = hashlib.sha256(data).hexdigest()
            sums = d / "SHA256SUMS"
            sums.write_text(f"{digest}  Image\n", encoding="utf-8")

            parsed = parse_sha256sums(sums.read_text(encoding="utf-8"))
            self.assertEqual(parsed["Image"], digest)
            verify_sha256sums(d, sums, ["Image"])

            (d / "Image").write_bytes(b"corrupted")
            with self.assertRaisesRegex(RuntimeError, "SHA-256 mismatch"):
                verify_sha256sums(d, sums, ["Image"])

    def test_download_release_artifacts(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp)
            fake_release = ReleaseInfo(
                tag_name="v0.3",
                name="Release v0.3",
                html_url="https://example.invalid/v0.3",
                prerelease=False,
                assets=(
                    ReleaseAsset("Image", "https://example.invalid/Image", 10),
                    ReleaseAsset("initramfs.gz", "https://example.invalid/initramfs.gz", 10),
                    ReleaseAsset("root.img.zst", "https://example.invalid/root.img.zst", 10),
                    ReleaseAsset("SHA256SUMS", "https://example.invalid/SHA256SUMS", 10),
                ),
            )

            blobs = {
                "Image": b"KERNEL",
                "initramfs.gz": b"INITRAMFS",
                "root.img.zst": b"ZSTDATA",
            }
            sums_text = "".join(
                f"{hashlib.sha256(v).hexdigest()}  {k}\n" for k, v in blobs.items()
            ).encode("utf-8")

            def fake_dl(url, path, **_kwargs):
                name = Path(path).name
                Path(path).write_bytes(sums_text if name == "SHA256SUMS" else blobs[name])
                return Path(path)

            def fake_zstd(cmd, **_kwargs):
                out_path = Path(cmd[-1])
                out_path.write_bytes(b"EXT4ROOT")

            with (
                mock.patch("op9_installer.rootfs.fetch_releases", return_value=[fake_release]),
                mock.patch("op9_installer.rootfs._download_file", side_effect=fake_dl),
                mock.patch("op9_installer.rootfs.run_command", side_effect=fake_zstd),
            ):
                arts = download_release_artifacts(dest, include_rootfs=True)
                self.assertEqual(arts.tag_name, "v0.3")
                self.assertTrue(arts.kernel_image.is_file())
                self.assertTrue(arts.initramfs_gz.is_file())
                self.assertIsNotNone(arts.root_img)
                assert arts.root_img is not None
                self.assertTrue(arts.root_img.is_file())

    def test_build_rootfs_uses_distrobox_on_non_fedora(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp) / "work"
            out_img = work / "root.img"
            ubuntu = OsReleaseInfo(id="ubuntu", name="Ubuntu", version_id="24.04", pretty_name="Ubuntu 24.04")
            host = HostReport(
                os_info=ubuntu,
                arch="x86_64",
                tools={
                    "distrobox": ToolStatus("distrobox", "/usr/bin/distrobox", "build"),
                    "podman": ToolStatus("podman", "/usr/bin/podman", "build"),
                },
                qemu_binfmt_registered=True,
            )

            def fake_run_in_box(*_args, **_kwargs):
                work.mkdir(parents=True, exist_ok=True)
                out_img.write_bytes(b"EXT4")

            with (
                mock.patch("op9_installer.rootfs.detect_host", return_value=host),
                mock.patch("op9_installer.rootfs.ensure_distrobox_container") as mock_ensure,
                mock.patch("op9_installer.rootfs.run_in_distrobox", side_effect=fake_run_in_box) as mock_box,
            ):
                res = build_rootfs_locally(work)
                self.assertEqual(res, out_img.resolve())
                mock_ensure.assert_called_once()
                mock_box.assert_called_once()
                self.assertIn("CONTAINER=0", mock_box.call_args.args[1])

    def test_debugfs_script_generation_and_injection(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            stage = base / "stage"
            img = base / "root.img"
            img.write_bytes(b"IMG")

            qcom = stage / "usr/lib/firmware/qcom"
            qcom.mkdir(parents=True)
            (qcom / "a660_sqe.fw").symlink_to("sm8350/OnePlus/lemonade/a660_sqe.fw")
            sens = stage / "usr/share/qcom/sm8350/OnePlus/lemonade/sensors/registry"
            sens.mkdir(parents=True)
            (sens / "sns_reg_version").write_text("version=4\n", encoding="utf-8")

            uid, gid = _lookup_uid_gid("fastrpc:x:991:988::/:/sbin/nologin\n", "fastrpc:x:988:\n")
            self.assertEqual((uid, gid), (991, 988))

            script = _build_debugfs_script(stage, uid, gid)
            self.assertIn("symlink /usr/lib/firmware/qcom/a660_sqe.fw sm8350/OnePlus/lemonade/a660_sqe.fw", script)
            self.assertIn("set_inode_field /usr/share/qcom/sm8350/OnePlus/lemonade/sensors/registry uid 991", script)
            self.assertIn("set_inode_field /usr/share/qcom/sm8350/OnePlus/lemonade/sensors/registry gid 988", script)

            with (
                mock.patch("shutil.which", return_value="/sbin/debugfs"),
                mock.patch(
                    "op9_installer.rootfs.capture_command",
                    return_value=CommandResult(0, "fastrpc:x:991:988::/:/sbin/nologin\n", ""),
                ),
                mock.patch("op9_installer.rootfs.run_command") as mock_run,
            ):
                inject_tree_into_ext4(img, stage, method="debugfs")
                mock_run.assert_called_once()
                self.assertEqual(mock_run.call_args.args[0][0], "debugfs")


if __name__ == "__main__":
    unittest.main()
