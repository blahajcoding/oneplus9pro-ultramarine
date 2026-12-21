"""Tests for op9_installer.host."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from op9_installer.host import (
    HostReport,
    OsReleaseInfo,
    ToolStatus,
    distrobox_container_exists,
    ensure_distrobox_container,
    parse_os_release,
)
from op9_installer.runner import CommandResult


class TestHost(unittest.TestCase):
    def test_parse_os_release_ultramarine(self) -> None:
        text = '''
        NAME="Ultramarine Linux"
        VERSION="45 (Flagship)"
        ID=ultramarine
        ID_LIKE=fedora
        VERSION_ID=45
        PRETTY_NAME="Ultramarine Linux 45 (Flagship)"
        '''
        info = parse_os_release(text)
        self.assertEqual(info.id, "ultramarine")
        self.assertEqual(info.version_id, "45")
        self.assertTrue(info.is_fedora_family)

    def test_parse_os_release_ubuntu(self) -> None:
        text = '''
        NAME="Ubuntu"
        ID=ubuntu
        ID_LIKE=debian
        VERSION_ID="24.04"
        PRETTY_NAME="Ubuntu 24.04 LTS"
        '''
        info = parse_os_release(text)
        self.assertEqual(info.id, "ubuntu")
        self.assertFalse(info.is_fedora_family)

    def test_host_report_build_strategy(self) -> None:
        ubuntu = OsReleaseInfo(id="ubuntu", name="Ubuntu", version_id="24.04", pretty_name="Ubuntu 24.04")
        tools = {
            "distrobox": ToolStatus("distrobox", "/usr/bin/distrobox", "build"),
            "podman": ToolStatus("podman", "/usr/bin/podman", "build"),
        }
        report = HostReport(os_info=ubuntu, arch="x86_64", tools=tools, qemu_binfmt_registered=True)
        self.assertTrue(report.needs_distrobox_for_build)
        self.assertTrue(report.can_build_locally)
        self.assertIn("Distrobox", report.build_strategy_summary)

        fedora = OsReleaseInfo(id="fedora", name="Fedora", version_id="45", pretty_name="Fedora 45")
        fed_report = HostReport(os_info=fedora, arch="x86_64", tools=tools, qemu_binfmt_registered=True)
        self.assertFalse(fed_report.needs_distrobox_for_build)
        self.assertTrue(fed_report.can_build_locally)

    def test_distrobox_container_exists(self) -> None:
        out = "ID           | NAME            | STATUS | IMAGE\n123456789abc | op9-fedora45    | Up     | registry.fedoraproject.org/fedora:45\n"
        with (
            mock.patch("shutil.which", return_value="/usr/bin/distrobox"),
            mock.patch("op9_installer.host.capture_command", return_value=CommandResult(0, out, "")),
        ):
            self.assertTrue(distrobox_container_exists("op9-fedora45"))
            self.assertFalse(distrobox_container_exists("other-box"))

    def test_ensure_distrobox_creates_arm64_on_x86_64(self) -> None:
        ubuntu = OsReleaseInfo(id="ubuntu", name="Ubuntu", version_id="24.04", pretty_name="Ubuntu 24.04")
        tools = {
            "distrobox": ToolStatus("distrobox", "/usr/bin/distrobox", "build"),
            "podman": ToolStatus("podman", "/usr/bin/podman", "build"),
        }
        report = HostReport(os_info=ubuntu, arch="x86_64", tools=tools, qemu_binfmt_registered=True)
        with (
            mock.patch("op9_installer.host.distrobox_container_exists", return_value=False),
            mock.patch("op9_installer.host.run_command") as mock_run,
        ):
            ensure_distrobox_container(host=report)
            self.assertEqual(mock_run.call_count, 2)
            create_cmd = mock_run.call_args_list[0].args[0]
            self.assertIn("--additional-flags", create_cmd)
            self.assertIn("--arch arm64", create_cmd)

    def test_ensure_distrobox_requires_qemu_binfmt_on_x86_64(self) -> None:
        ubuntu = OsReleaseInfo(id="ubuntu", name="Ubuntu", version_id="24.04", pretty_name="Ubuntu 24.04")
        tools = {
            "distrobox": ToolStatus("distrobox", "/usr/bin/distrobox", "build"),
            "podman": ToolStatus("podman", "/usr/bin/podman", "build"),
        }
        report = HostReport(os_info=ubuntu, arch="x86_64", tools=tools, qemu_binfmt_registered=False)
        with self.assertRaisesRegex(RuntimeError, "binfmt_misc"):
            ensure_distrobox_container(host=report)


if __name__ == "__main__":
    unittest.main()
