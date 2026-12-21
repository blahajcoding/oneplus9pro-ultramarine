"""Tests for op9_installer.cli."""

from __future__ import annotations

import io
import json
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from op9_installer.cli import main
from op9_installer.device import DeviceInfo
from op9_installer.host import HostReport, OsReleaseInfo


class TestCli(unittest.TestCase):
    def test_check_json(self) -> None:
        host = HostReport(
            os_info=OsReleaseInfo(id="fedora", name="Fedora", version_id="45", pretty_name="Fedora 45"),
            arch="x86_64",
            tools={},
            qemu_binfmt_registered=True,
        )
        dev = DeviceInfo(mode="none")
        buf = io.StringIO()
        with (
            mock.patch("op9_installer.cli.detect_host", return_value=host),
            mock.patch("op9_installer.cli.detect_device", return_value=dev),
            redirect_stdout(buf),
        ):
            rc = main(["check", "--json"])
        self.assertEqual(rc, 0)
        payload = json.loads(buf.getvalue())
        self.assertEqual(payload["host"]["os"]["id"], "fedora")
        self.assertFalse(payload["device"]["connected"])

    def test_flash_without_confirmation_returns_nonzero(self) -> None:
        rc = main(["flash", "--boot-img", "/tmp/a", "--root-simg", "/tmp/b"])
        self.assertEqual(rc, 1)


if __name__ == "__main__":
    unittest.main()
