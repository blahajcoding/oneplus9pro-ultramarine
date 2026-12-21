"""Command-line interface for the OnePlus 9 Pro Ultramarine Linux 45 installer."""

from __future__ import annotations

import argparse
import dataclasses
import json
import sys
from pathlib import Path
from typing import Sequence

from . import DEFAULT_DISTROBOX_NAME, DEFAULT_REPO, __version__
from .device import detect_device
from .firmware import load_local_firmware, pull_firmware_via_adb, stage_firmware_tree
from .flash import flash_device, test_boot
from .host import detect_host
from .rootfs import (
    build_rootfs_locally,
    convert_to_sparse,
    download_release_artifacts,
    inject_tree_into_ext4,
    pack_boot_image,
)


def _log(msg: str) -> None:
    print(msg, flush=True)


def _cmd_check(args: argparse.Namespace) -> int:
    host = detect_host()
    device = detect_device(serial=args.serial)

    if args.json:
        payload = {
            "host": {
                "os": dataclasses.asdict(host.os_info),
                "is_fedora_family": host.os_info.is_fedora_family,
                "arch": host.arch,
                "qemu_binfmt_registered": host.qemu_binfmt_registered,
                "needs_distrobox_for_build": host.needs_distrobox_for_build,
                "can_build_locally": host.can_build_locally,
                "missing_flash_tools": host.missing_flash_tools,
                "tools": {k: v.path for k, v in host.tools.items()},
            },
            "device": {
                **dataclasses.asdict(device),
                "connected": device.connected,
                "is_lemonadep": device.is_lemonadep,
                "battery_ok_for_flash": device.battery_ok_for_flash,
            },
        }
        print(json.dumps(payload, indent=2))
        return 0

    print(f"Host OS:        {host.os_info.pretty_name} ({host.arch})")
    print(f"Build strategy: {host.build_strategy_summary}")
    print(
        "Flash tools:    "
        + ("all present" if not host.missing_flash_tools else "missing: " + ", ".join(host.missing_flash_tools))
    )
    print(f"QEMU binfmt:    {'yes' if host.qemu_binfmt_registered else 'no'}")
    if device.connected:
        print(
            f"Device:         {device.serial} ({device.mode}, product={device.product}, "
            f"lemonadep={device.is_lemonadep}, unlocked={device.unlocked}, "
            f"slot={device.current_slot}, battery={device.battery_level})"
        )
    else:
        print("Device:         none detected (connect phone in ADB or fastboot mode)")
    return 0


def _cmd_download(args: argparse.Namespace) -> int:
    artifacts = download_release_artifacts(
        args.out,
        repo=args.repo,
        tag=args.tag,
        include_rootfs=not args.no_rootfs,
        include_modules=args.include_modules,
        log=_log,
    )
    print(f"Downloaded release {artifacts.tag_name}:")
    print(f"  Image:        {artifacts.kernel_image}")
    print(f"  initramfs.gz: {artifacts.initramfs_gz}")
    if artifacts.root_img:
        print(f"  root.img:     {artifacts.root_img}")
    if artifacts.modules_tar_zst:
        print(f"  modules:      {artifacts.modules_tar_zst}")
    return 0


def _cmd_build(args: argparse.Namespace) -> int:
    out_img = build_rootfs_locally(
        args.work,
        modules_dir=args.modules_dir,
        rootfs_size=args.size,
        rootfs_img=args.output,
        skip_rpms=args.skip_rpms,
        use_distrobox=args.use_distrobox,
        distrobox_name=args.distrobox_name,
        log=_log,
    )
    print(f"Built rootfs image: {out_img}")
    return 0


def _cmd_assemble(args: argparse.Namespace) -> int:
    work = Path(args.work).resolve()
    work.mkdir(parents=True, exist_ok=True)

    if args.firmware_dir:
        bundle = load_local_firmware(args.firmware_dir, extract_dir=work / "fw-extract", log=_log)
    else:
        bundle = pull_firmware_via_adb(
            work / "firmware-dump",
            serial=args.serial,
            slot=args.slot,
            log=_log,
        )

    stage = stage_firmware_tree(bundle, work / "fw-stage", log=_log)
    inject_tree_into_ext4(args.root_img, stage, method=args.inject_method, log=_log)
    boot_out = pack_boot_image(
        bundle.vendor_boot_img,
        args.kernel_image,
        args.initramfs,
        args.boot_out or (work / "op9-boot.img"),
        log=_log,
    )
    simg_out = convert_to_sparse(
        args.root_img,
        args.simg_out or (work / "root.simg"),
        log=_log,
    )
    print(f"Boot image:   {boot_out}")
    print(f"Sparse root:  {simg_out}")
    return 0


def _cmd_test_boot(args: argparse.Namespace) -> int:
    test_boot(args.boot_img, serial=args.serial, log=_log)
    return 0


def _cmd_flash(args: argparse.Namespace) -> int:
    flash_device(
        args.boot_img,
        args.root_simg,
        slot=args.slot,
        serial=args.serial,
        confirmed=args.yes_erase_userdata,
        force_low_battery=args.force_low_battery,
        reboot=not args.no_reboot,
        log=_log,
    )
    return 0


def _cmd_install(args: argparse.Namespace) -> int:
    work = Path(args.work).resolve()
    work.mkdir(parents=True, exist_ok=True)

    if args.firmware_dir:
        bundle = load_local_firmware(args.firmware_dir, extract_dir=work / "fw-extract", log=_log)
    else:
        bundle = pull_firmware_via_adb(
            work / "firmware-dump",
            serial=args.serial,
            slot=args.slot,
            log=_log,
        )

    if args.mode == "download":
        artifacts = download_release_artifacts(
            work / "release",
            repo=args.repo,
            tag=args.tag,
            include_rootfs=True,
            log=_log,
        )
        assert artifacts.root_img is not None
        kernel_img = artifacts.kernel_image
        initramfs_gz = artifacts.initramfs_gz
        root_img = artifacts.root_img
    else:
        if not args.kernel_image or not args.initramfs:
            artifacts = download_release_artifacts(
                work / "release",
                repo=args.repo,
                tag=args.tag,
                include_rootfs=False,
                include_modules=args.modules_dir is None,
                log=_log,
            )
            kernel_img = Path(args.kernel_image) if args.kernel_image else artifacts.kernel_image
            initramfs_gz = Path(args.initramfs) if args.initramfs else artifacts.initramfs_gz
        else:
            kernel_img = Path(args.kernel_image)
            initramfs_gz = Path(args.initramfs)
        root_img = build_rootfs_locally(
            work / "rootfs-build",
            modules_dir=args.modules_dir,
            rootfs_size=args.size,
            use_distrobox=args.use_distrobox,
            distrobox_name=args.distrobox_name,
            log=_log,
        )

    stage = stage_firmware_tree(bundle, work / "fw-stage", log=_log)
    inject_tree_into_ext4(root_img, stage, method=args.inject_method, log=_log)
    boot_out = pack_boot_image(
        bundle.vendor_boot_img,
        kernel_img,
        initramfs_gz,
        work / "op9-boot.img",
        log=_log,
    )
    simg_out = convert_to_sparse(root_img, work / "root.simg", log=_log)
    print(f"Prepared boot image:  {boot_out}")
    print(f"Prepared sparse root: {simg_out}")

    if args.test_boot:
        test_boot(boot_out, serial=args.serial, log=_log)
    if args.flash:
        flash_device(
            boot_out,
            simg_out,
            slot=args.slot,
            serial=args.serial,
            confirmed=args.yes_erase_userdata,
            force_low_battery=args.force_low_battery,
            log=_log,
        )
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="op9-installer-cli",
        description="Automated CLI installer for Ultramarine Linux 45 on OnePlus 9 Pro (lemonadep).",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    p_check = sub.add_parser("check", help="Check host OS, required tools, and connected device")
    p_check.add_argument("--serial", default=None, help="Specific ADB/fastboot serial")
    p_check.add_argument("--json", action="store_true", help="Output JSON")
    p_check.set_defaults(func=_cmd_check)

    p_dl = sub.add_parser("download", help="Download release kernel, initramfs, and rootfs")
    p_dl.add_argument("--repo", default=DEFAULT_REPO, help="GitHub repository (owner/name)")
    p_dl.add_argument("--tag", default=None, help="Release tag (default: latest)")
    p_dl.add_argument("--out", default="work/release", help="Destination directory")
    p_dl.add_argument("--no-rootfs", action="store_true", help="Skip downloading root.img(.zst)")
    p_dl.add_argument("--include-modules", action="store_true", help="Also download modules-*.tar.zst")
    p_dl.set_defaults(func=_cmd_download)

    p_build = sub.add_parser("build", help="Build Ultramarine 45 root.img locally (or via Distrobox)")
    p_build.add_argument("--work", default="work/rootfs-build", help="Working directory")
    p_build.add_argument("--modules-dir", default=None, help="Path to unpacked lib/modules directory")
    p_build.add_argument("--size", default="8G", help="Rootfs image size (default: 8G)")
    p_build.add_argument("--output", default=None, help="Output root.img path")
    p_build.add_argument("--skip-rpms", action="store_true", help="Reuse RPMs in <work>/rpms")
    p_build.add_argument(
        "--use-distrobox",
        choices=("auto", "always", "never"),
        default="auto",
        help="Use Fedora 45 Distrobox container (auto uses it on non-Fedora hosts)",
    )
    p_build.add_argument("--distrobox-name", default=DEFAULT_DISTROBOX_NAME)
    p_build.set_defaults(func=_cmd_build)

    p_asm = sub.add_parser("assemble", help="Inject firmware into root.img, pack boot.img, convert to root.simg")
    p_asm.add_argument("--work", default="work/assemble", help="Working directory")
    p_asm.add_argument("--firmware-dir", default=None, help="Local firmware folder (omit to pull via ADB)")
    p_asm.add_argument("--serial", default=None, help="ADB serial when pulling firmware")
    p_asm.add_argument("--slot", choices=("a", "b"), default="a", help="Slot for vendor_boot pull")
    p_asm.add_argument("--root-img", required=True, help="Path to ext4 root.img")
    p_asm.add_argument("--kernel-image", required=True, help="Path to kernel Image")
    p_asm.add_argument("--initramfs", required=True, help="Path to initramfs.gz")
    p_asm.add_argument("--boot-out", default=None, help="Output boot image path")
    p_asm.add_argument("--simg-out", default=None, help="Output sparse root.simg path")
    p_asm.add_argument("--inject-method", choices=("auto", "debugfs", "mount"), default="auto")
    p_asm.set_defaults(func=_cmd_assemble)

    p_tb = sub.add_parser("test-boot", help="Run non-destructive 'fastboot boot <boot.img>'")
    p_tb.add_argument("boot_img", help="Path to packed op9-boot.img")
    p_tb.add_argument("--serial", default=None)
    p_tb.set_defaults(func=_cmd_test_boot)

    p_fl = sub.add_parser("flash", help="Flash userdata and boot_<slot> via fastboot (ERASES DATA)")
    p_fl.add_argument("--boot-img", required=True, help="Path to op9-boot.img")
    p_fl.add_argument("--root-simg", required=True, help="Path to sparse root.simg")
    p_fl.add_argument("--slot", choices=("a", "b"), default="a")
    p_fl.add_argument("--serial", default=None)
    p_fl.add_argument(
        "--yes-erase-userdata",
        action="store_true",
        help="Confirm that userdata (all Android data) will be erased",
    )
    p_fl.add_argument("--force-low-battery", action="store_true")
    p_fl.add_argument("--no-reboot", action="store_true")
    p_fl.set_defaults(func=_cmd_flash)

    p_inst = sub.add_parser("install", help="End-to-end download/build, firmware injection, and optional flash")
    p_inst.add_argument("--mode", choices=("download", "build"), default="download")
    p_inst.add_argument("--work", default="work/install", help="Working directory")
    p_inst.add_argument("--repo", default=DEFAULT_REPO)
    p_inst.add_argument("--tag", default=None)
    p_inst.add_argument("--firmware-dir", default=None, help="Local firmware folder (omit to pull via ADB)")
    p_inst.add_argument("--modules-dir", default=None, help="Custom lib/modules directory for build mode")
    p_inst.add_argument("--kernel-image", default=None, help="Custom kernel Image for build mode")
    p_inst.add_argument("--initramfs", default=None, help="Custom initramfs.gz for build mode")
    p_inst.add_argument("--size", default="8G")
    p_inst.add_argument("--use-distrobox", choices=("auto", "always", "never"), default="auto")
    p_inst.add_argument("--distrobox-name", default=DEFAULT_DISTROBOX_NAME)
    p_inst.add_argument("--inject-method", choices=("auto", "debugfs", "mount"), default="auto")
    p_inst.add_argument("--serial", default=None)
    p_inst.add_argument("--slot", choices=("a", "b"), default="a")
    p_inst.add_argument("--test-boot", action="store_true", help="Run fastboot boot after assembly")
    p_inst.add_argument("--flash", action="store_true", help="Flash to phone after assembly")
    p_inst.add_argument("--yes-erase-userdata", action="store_true")
    p_inst.add_argument("--force-low-battery", action="store_true")
    p_inst.set_defaults(func=_cmd_install)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except KeyboardInterrupt:
        print("Interrupted.", file=sys.stderr)
        return 130
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
