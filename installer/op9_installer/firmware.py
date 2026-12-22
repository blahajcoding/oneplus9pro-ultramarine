"""Firmware acquisition (ADB pull or local folder / payload.bin) and PIL squashing."""

from __future__ import annotations

import shutil
import sys
from dataclasses import dataclass
from pathlib import Path

from . import find_repo_root
from .runner import CancellationToken, CancelledError, LogCallback, capture_command, run_command

IMAGE_SQUASH_TARGETS = ("adsp", "cdsp", "slpi", "modem")
FIRMWARE_SQUASH_TARGETS = ("a660_zap", "ipa_fws", "vpu20_4v")
ATH11K_VARIANTS = ("WCN6855/hw2.0", "WCN6855/hw2.1")


class FirmwareError(RuntimeError):
    """Raised when required firmware blobs cannot be found or extracted."""


@dataclass(frozen=True)
class FirmwareBundle:
    vendor_boot_img: Path
    firmware_dir: Path
    image_dir: Path
    bdwlan_elf: Path
    regdb_bin: Path
    persist_registry_dir: Path | None = None


def validate_firmware_bundle(bundle: FirmwareBundle) -> tuple[list[str], list[str]]:
    """Return (missing_required, warnings) for a firmware bundle."""
    missing: list[str] = []
    warnings: list[str] = []

    if not bundle.vendor_boot_img.is_file():
        missing.append(f"vendor_boot.img ({bundle.vendor_boot_img})")

    for name in IMAGE_SQUASH_TARGETS:
        mdt = bundle.image_dir / f"{name}.mdt"
        if not mdt.is_file():
            missing.append(f"image/{name}.mdt")

    for name in FIRMWARE_SQUASH_TARGETS:
        mdt = bundle.firmware_dir / f"{name}.mdt"
        if not mdt.is_file():
            missing.append(f"firmware/{name}.mdt")

    for fname in ("a660_sqe.fw", "a660_gmu.bin"):
        if not (bundle.firmware_dir / fname).is_file():
            missing.append(f"firmware/{fname}")

    for fname in ("amss.bin", "m3.bin"):
        if not (bundle.image_dir / fname).is_file():
            missing.append(f"image/{fname}")

    if not bundle.bdwlan_elf.is_file():
        missing.append(f"bdwlan.elf ({bundle.bdwlan_elf})")
    if not bundle.regdb_bin.is_file():
        missing.append(f"regdb.bin ({bundle.regdb_bin})")

    if not (bundle.image_dir / "modem_pr").is_dir():
        warnings.append("image/modem_pr directory not found (carrier modem configs may be missing)")
    if not list(bundle.image_dir.glob("*.jsn")):
        warnings.append("No image/*.jsn service registry files found")
    if bundle.persist_registry_dir is None or not bundle.persist_registry_dir.is_dir():
        warnings.append(
            "Sensor calibration registry (/mnt/vendor/persist/sensors/registry/registry) not found; "
            "sensors will lack per-phone calibration until copied"
        )

    return missing, warnings


def _adb_cmd(serial: str | None, *args: str) -> list[str]:
    cmd = ["adb"]
    if serial:
        cmd.extend(["-s", serial])
    cmd.extend(args)
    return cmd


def _remote_test(serial: str | None, flag: str, path: str) -> bool:
    """Return True if `test <flag> <path>` succeeds in the device shell."""
    res = capture_command(
        _adb_cmd(serial, "shell", f"[ {flag} {path} ] && echo op9_yes || echo op9_no"),
        check=False,
    )
    lines = [line.strip() for line in res.stdout.splitlines() if line.strip()]
    return bool(lines) and lines[-1] == "op9_yes"


def pull_firmware_via_adb(
    dest_dir: Path | str,
    *,
    serial: str | None = None,
    slot: str | None = None,
    log: LogCallback | None = None,
    cancel: CancellationToken | None = None,
) -> FirmwareBundle:
    """Pull vendor_boot, firmware, Wi-Fi board files, and persist sensor registry over ADB."""
    dest = Path(dest_dir).resolve()
    firmware_dir = dest / "firmware"
    image_dir = dest / "image"
    wifi_dir = dest / "wifi"
    persist_dir = dest / "persist"
    for d in (firmware_dir, image_dir, wifi_dir, persist_dir):
        d.mkdir(parents=True, exist_ok=True)

    # Try enabling adb root if not already uid 0.
    uid_res = capture_command(_adb_cmd(serial, "shell", "id -u"), check=False)
    is_root = uid_res.returncode == 0 and uid_res.stdout.strip() == "0"
    if not is_root:
        if log:
            log("Attempting 'adb root' to access firmware and persist partitions...")
        run_command(_adb_cmd(serial, "root"), log=log, cancel=cancel, check=False)
        uid_res = capture_command(_adb_cmd(serial, "shell", "id -u"), check=False)
        is_root = uid_res.returncode == 0 and uid_res.stdout.strip() == "0"

    def _run_device_root(shell_cmd: str) -> None:
        if is_root:
            run_command(_adb_cmd(serial, "shell", shell_cmd), log=log, cancel=cancel, check=True)
        else:
            run_command(
                _adb_cmd(serial, "shell", "su", "-c", shell_cmd),
                log=log,
                cancel=cancel,
                check=True,
            )

    if slot is None:
        slot_res = capture_command(
            _adb_cmd(serial, "shell", "getprop ro.boot.slot_suffix"),
            check=False,
        )
        raw_slot = slot_res.stdout.strip().lstrip("_").lower()
        slot = raw_slot if raw_slot in ("a", "b") else "a"

    # Recovery (e.g. LineageOS recovery) has no /data/local/tmp because /data is not
    # mounted; fall back to the tmpfs at /tmp there.
    remote_tmp = "/data/local/tmp" if _remote_test(serial, "-d", "/data/local/tmp") else "/tmp"
    if remote_tmp != "/data/local/tmp" and log:
        log("Remote /data/local/tmp not present (recovery?); using /tmp for temporary files.")
    mnt_root = f"{remote_tmp}/op9_mnt"
    temp_mounts: list[str] = []
    touched_mnt_root = False

    def _run_device_root_best_effort(shell_cmd: str) -> None:
        if is_root:
            capture_command(_adb_cmd(serial, "shell", shell_cmd), check=False)
        else:
            capture_command(_adb_cmd(serial, "shell", "su", "-c", shell_cmd), check=False)

    def _mount_ro(
        mountpoint: str,
        devices: tuple[str, ...],
        probe: str,
        *alt_probes: str,
        vfat: bool = False,
    ) -> bool:
        """Read-only mount the first available device whose mounted tree contains a probe path."""
        for dev in devices:
            if not _remote_test(serial, "-e", dev):
                continue
            nonlocal touched_mnt_root
            touched_mnt_root = True
            _run_device_root_best_effort(f"mkdir -p {mountpoint}")
            mount_cmds = [f"mount -t vfat -o ro {dev} {mountpoint}"] if vfat else []
            mount_cmds.append(f"mount -o ro {dev} {mountpoint}")
            for mount_cmd in mount_cmds:
                try:
                    _run_device_root(mount_cmd)
                except CancelledError:
                    raise
                except Exception:
                    continue
                temp_mounts.append(mountpoint)
                if any(
                    _remote_test(serial, "-e", f"{mountpoint}/{p}") for p in (probe, *alt_probes)
                ):
                    if log:
                        log(f"Mounted {dev} read-only at {mountpoint}")
                    return True
                # Mounted, but not the content we expected; undo and try the next device.
                _run_device_root_best_effort(f"umount {mountpoint}")
                temp_mounts.remove(mountpoint)
                break
        return False

    def _missing_error(what: str) -> FirmwareError:
        return FirmwareError(
            f"Could not find {what} on the device, even after trying to mount the partition "
            f"read-only under {mnt_root}. Boot into Android with USB debugging enabled, mount "
            "Vendor/ODM (and persist) in recovery, or provide a local firmware folder / payload.bin."
        )

    try:
        vendor_boot_local = dest / "vendor_boot.img"
        remote_vb = f"{remote_tmp}/op9_vendor_boot.img"
        if log:
            log(f"Dumping vendor_boot_{slot} from device...")
        try:
            _run_device_root(
                f"dd if=/dev/block/by-name/vendor_boot_{slot} of={remote_vb} bs=4096 && chmod 0644 {remote_vb}"
            )
            run_command(
                _adb_cmd(serial, "pull", remote_vb, str(vendor_boot_local)),
                log=log,
                cancel=cancel,
                check=True,
            )
        finally:
            capture_command(_adb_cmd(serial, "shell", f"rm -f {remote_vb}"), check=False)

        # /vendor/firmware (vendor partition)
        if _remote_test(serial, "-d", "/vendor/firmware"):
            remote_firmware = "/vendor/firmware"
        else:
            vendor_mnt = f"{mnt_root}/vendor"
            if log:
                log("/vendor/firmware not present; mounting the vendor partition read-only...")
            if not _mount_ro(
                vendor_mnt,
                (f"/dev/block/mapper/vendor_{slot}", f"/dev/block/by-name/vendor_{slot}"),
                "firmware",
            ):
                raise _missing_error("/vendor/firmware")
            remote_firmware = f"{vendor_mnt}/firmware"

        # /vendor/firmware_mnt/image (modem partition, FAT)
        if _remote_test(serial, "-d", "/vendor/firmware_mnt/image"):
            remote_image = "/vendor/firmware_mnt/image"
        else:
            modem_mnt = f"{mnt_root}/modem"
            if log:
                log("/vendor/firmware_mnt/image not present; mounting the modem partition read-only...")
            if not _mount_ro(
                modem_mnt,
                (f"/dev/block/by-name/modem_{slot}",),
                "image",
                vfat=True,
            ):
                raise _missing_error("/vendor/firmware_mnt/image")
            remote_image = f"{modem_mnt}/image"

        if log:
            log(f"Pulling {remote_firmware}/ and {remote_image}/...")
        run_command(
            _adb_cmd(serial, "pull", f"{remote_firmware}/.", str(firmware_dir)),
            log=log,
            cancel=cancel,
            check=True,
        )
        run_command(
            _adb_cmd(serial, "pull", f"{remote_image}/.", str(image_dir)),
            log=log,
            cancel=cancel,
            check=True,
        )

        # Wi-Fi board data (odm partition)
        remote_wifi: str | None = None
        for candidate in ("/odm/etc/wifi", "/vendor/odm/etc/wifi"):
            if _remote_test(serial, "-f", f"{candidate}/bdwlan.elf"):
                remote_wifi = candidate
                break
        if remote_wifi is None:
            odm_mnt = f"{mnt_root}/odm"
            if log:
                log("/odm/etc/wifi not present; mounting the odm partition read-only...")
            if _mount_ro(
                odm_mnt,
                (f"/dev/block/mapper/odm_{slot}", f"/dev/block/by-name/odm_{slot}"),
                "etc/wifi/bdwlan.elf",
                "odm/etc/wifi/bdwlan.elf",
            ):
                if _remote_test(serial, "-f", f"{odm_mnt}/etc/wifi/bdwlan.elf"):
                    remote_wifi = f"{odm_mnt}/etc/wifi"
                else:
                    remote_wifi = f"{odm_mnt}/odm/etc/wifi"
            else:
                raise _missing_error("/odm/etc/wifi/bdwlan.elf")

        if log:
            log(f"Pulling Wi-Fi board data ({remote_wifi}/bdwlan.elf, regdb.bin)...")
        bdwlan_local = wifi_dir / "bdwlan.elf"
        regdb_local = wifi_dir / "regdb.bin"
        run_command(
            _adb_cmd(serial, "pull", f"{remote_wifi}/bdwlan.elf", str(bdwlan_local)),
            log=log,
            cancel=cancel,
            check=True,
        )
        run_command(
            _adb_cmd(serial, "pull", f"{remote_wifi}/regdb.bin", str(regdb_local)),
            log=log,
            cancel=cancel,
            check=True,
        )

        # Sensor calibration registry (persist partition), optional.
        remote_registry_parent: str | None = None
        for candidate in (
            "/mnt/vendor/persist/sensors/registry",
            "/persist/sensors/registry",
        ):
            if _remote_test(serial, "-d", f"{candidate}/registry"):
                remote_registry_parent = candidate
                break
        if remote_registry_parent is None:
            persist_mnt = f"{mnt_root}/persist"
            if log:
                log("Persist sensor registry not visible; mounting the persist partition read-only...")
            if _mount_ro(
                persist_mnt,
                ("/dev/block/by-name/persist",),
                "sensors/registry/registry",
            ):
                remote_registry_parent = f"{persist_mnt}/sensors/registry"

        if log:
            log("Pulling sensor calibration (/mnt/vendor/persist/sensors/registry/registry)...")
        persist_reg_local = persist_dir / "registry"
        remote_tar = f"{remote_tmp}/op9_persist_reg.tar"
        local_tar = persist_dir / "registry.tar"
        persist_ok = False
        if remote_registry_parent is None:
            if log:
                log(
                    "Warning: could not find the persist sensor registry on the device "
                    "(/mnt/vendor/persist, /persist, or the persist partition)"
                )
        else:
            try:
                _run_device_root(
                    f"tar -C {remote_registry_parent} -cf {remote_tar} registry && chmod 0644 {remote_tar}"
                )
                run_command(
                    _adb_cmd(serial, "pull", remote_tar, str(local_tar)),
                    log=log,
                    cancel=cancel,
                    check=True,
                )
                shutil.unpack_archive(str(local_tar), str(persist_dir))
                local_tar.unlink(missing_ok=True)
                persist_ok = persist_reg_local.is_dir()
            except CancelledError:
                raise
            except Exception as exc:
                if log:
                    log(f"Warning: could not pull persist sensor registry ({exc})")
            finally:
                capture_command(_adb_cmd(serial, "shell", f"rm -f {remote_tar}"), check=False)
    finally:
        # Unmount any partitions we mounted read-only and drop the temp mount root.
        for mountpoint in reversed(temp_mounts):
            _run_device_root_best_effort(f"umount {mountpoint}")
        if touched_mnt_root:
            _run_device_root_best_effort(f"rm -rf {mnt_root}")

    return FirmwareBundle(
        vendor_boot_img=vendor_boot_local,
        firmware_dir=firmware_dir,
        image_dir=image_dir,
        bdwlan_elf=bdwlan_local,
        regdb_bin=regdb_local,
        persist_registry_dir=persist_reg_local if persist_ok else None,
    )


def _find_first(base: Path, candidates: tuple[str, ...]) -> Path | None:
    for rel in candidates:
        p = base / rel
        if p.exists():
            return p
    return None


def load_local_firmware(
    source_dir: Path | str,
    *,
    extract_dir: Path | str | None = None,
    log: LogCallback | None = None,
    cancel: CancellationToken | None = None,
) -> FirmwareBundle:
    """Resolve an already-extracted local firmware folder (or assist with payload.bin)."""
    src = Path(source_dir).resolve()
    if not src.exists():
        raise FirmwareError(f"Firmware path does not exist: {src}")

    # Optional payload.bin helper if user points at an OTA payload dump or file.
    payload_file = src if (src.is_file() and src.name == "payload.bin") else (src / "payload.bin")
    if payload_file.is_file():
        dumper = shutil.which("payload-dumper-go")
        if not dumper:
            raise FirmwareError(
                "Found payload.bin, but 'payload-dumper-go' is not installed. "
                "Install payload-dumper-go or extract vendor_boot.img, /vendor/firmware, "
                "/vendor/firmware_mnt/image, /odm/etc/wifi/{bdwlan.elf,regdb.bin}, and "
                "/mnt/vendor/persist/sensors/registry/registry into a local folder."
            )
        out = Path(extract_dir).resolve() if extract_dir else (payload_file.parent / "extracted")
        out.mkdir(parents=True, exist_ok=True)
        if log:
            log(f"Extracting vendor_boot from {payload_file} with payload-dumper-go...")
        run_command(
            [dumper, "-p", "vendor_boot", "-o", str(out), str(payload_file)],
            log=log,
            cancel=cancel,
            check=True,
        )
        if not (src / "firmware").is_dir() and not (out / "firmware").is_dir():
            raise FirmwareError(
                f"Extracted vendor_boot.img to {out}. Because payload.bin contains raw ext4/erofs "
                "vendor/odm images and does not include your phone's /mnt/vendor/persist sensor "
                "calibration, please also provide the extracted firmware/, image/, wifi/ "
                "(bdwlan.elf, regdb.bin), and persist/registry directories, or use ADB pull."
            )
        src = out if (out / "firmware").is_dir() else src

    vendor_boot = _find_first(src, ("vendor_boot.img", "vendor_boot_a.img", "vendor_boot_b.img"))
    firmware_dir = _find_first(src, ("firmware", "vendor/firmware"))
    image_dir = _find_first(src, ("image", "firmware_mnt/image", "vendor/firmware_mnt/image"))
    bdwlan = _find_first(src, ("wifi/bdwlan.elf", "bdwlan.elf", "odm/etc/wifi/bdwlan.elf"))
    regdb = _find_first(src, ("wifi/regdb.bin", "regdb.bin", "odm/etc/wifi/regdb.bin"))
    persist_reg = _find_first(
        src,
        (
            "persist/registry",
            "persist/sensors/registry/registry",
            "registry",
        ),
    )

    bundle = FirmwareBundle(
        vendor_boot_img=vendor_boot or (src / "vendor_boot.img"),
        firmware_dir=firmware_dir or (src / "firmware"),
        image_dir=image_dir or (src / "image"),
        bdwlan_elf=bdwlan or (src / "bdwlan.elf"),
        regdb_bin=regdb or (src / "regdb.bin"),
        persist_registry_dir=persist_reg if (persist_reg and persist_reg.is_dir()) else None,
    )
    missing, warnings = validate_firmware_bundle(bundle)
    if log:
        for w in warnings:
            log(f"Warning: {w}")
    if missing:
        raise FirmwareError(
            "Incomplete local firmware folder. Missing required files: " + ", ".join(missing)
        )
    return bundle


def stage_firmware_tree(
    bundle: FirmwareBundle,
    stage_root: Path | str,
    *,
    repo_root: Path | str | None = None,
    log: LogCallback | None = None,
    cancel: CancellationToken | None = None,
) -> Path:
    """Squash PIL firmware and stage the exact rootfs firmware/sensor tree matching docs/INSTALL.md."""
    missing, warnings = validate_firmware_bundle(bundle)
    if missing:
        raise FirmwareError("Cannot stage firmware; missing: " + ", ".join(missing))
    if log:
        for w in warnings:
            log(f"Warning: {w}")

    repo = Path(repo_root).resolve() if repo_root else find_repo_root()
    pil_squash = repo / "tools" / "pil-squash.py"
    if not pil_squash.is_file():
        raise FileNotFoundError(f"pil-squash.py not found at {pil_squash}")

    stage = Path(stage_root).resolve()
    if stage.exists():
        shutil.rmtree(stage)

    fw_dest = stage / "usr" / "lib" / "firmware" / "qcom" / "sm8350" / "OnePlus" / "lemonade"
    fw_dest.mkdir(parents=True, exist_ok=True)

    for name in IMAGE_SQUASH_TARGETS:
        mdt = bundle.image_dir / f"{name}.mdt"
        out_mbn = fw_dest / f"{name}.mbn"
        run_command(
            [sys.executable, str(pil_squash), str(out_mbn), str(mdt)],
            log=log,
            cancel=cancel,
            check=True,
        )

    for name in FIRMWARE_SQUASH_TARGETS:
        mdt = bundle.firmware_dir / f"{name}.mdt"
        out_mbn = fw_dest / f"{name}.mbn"
        run_command(
            [sys.executable, str(pil_squash), str(out_mbn), str(mdt)],
            log=log,
            cancel=cancel,
            check=True,
        )

    for jsn in sorted(bundle.image_dir.glob("*.jsn")):
        shutil.copy2(jsn, fw_dest / jsn.name)

    shutil.copy2(bundle.firmware_dir / "a660_sqe.fw", fw_dest / "a660_sqe.fw")
    shutil.copy2(bundle.firmware_dir / "a660_gmu.bin", fw_dest / "a660_gmu.bin")

    modem_pr = bundle.image_dir / "modem_pr"
    if modem_pr.is_dir():
        shutil.copytree(modem_pr, fw_dest / "modem_pr", dirs_exist_ok=True)

    qcom_dir = stage / "usr" / "lib" / "firmware" / "qcom"
    for link_name in ("a660_sqe.fw", "a660_gmu.bin"):
        link_path = qcom_dir / link_name
        if link_path.exists() or link_path.is_symlink():
            link_path.unlink()
        link_path.symlink_to(f"sm8350/OnePlus/lemonade/{link_name}")

    for variant in ATH11K_VARIANTS:
        ath_dest = stage / "usr" / "lib" / "firmware" / "updates" / "ath11k" / variant
        ath_dest.mkdir(parents=True, exist_ok=True)
        shutil.copy2(bundle.image_dir / "amss.bin", ath_dest / "amss.bin")
        shutil.copy2(bundle.image_dir / "m3.bin", ath_dest / "m3.bin")
        shutil.copy2(bundle.regdb_bin, ath_dest / "regdb.bin")
        shutil.copy2(bundle.bdwlan_elf, ath_dest / "board.bin")

    if bundle.persist_registry_dir and bundle.persist_registry_dir.is_dir():
        sensor_dest = (
            stage
            / "usr"
            / "share"
            / "qcom"
            / "sm8350"
            / "OnePlus"
            / "lemonade"
            / "sensors"
            / "registry"
        )
        sensor_dest.mkdir(parents=True, exist_ok=True)
        shutil.copytree(
            bundle.persist_registry_dir,
            sensor_dest / "registry",
            dirs_exist_ok=True,
        )
        (sensor_dest / "sns_reg_version").write_text("version=4\n", encoding="utf-8")

    if log:
        log(f"Staged firmware tree at {stage}")
    return stage
