"""Firmware acquisition (ADB pull or local folder / payload.bin) and PIL squashing."""

from __future__ import annotations

import shutil
import sys
from dataclasses import dataclass
from pathlib import Path

from . import find_repo_root
from .runner import CancellationToken, LogCallback, capture_command, run_command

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

    vendor_boot_local = dest / "vendor_boot.img"
    remote_vb = "/data/local/tmp/op9_vendor_boot.img"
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

    if log:
        log("Pulling /vendor/firmware/ and /vendor/firmware_mnt/image/...")
    run_command(
        _adb_cmd(serial, "pull", "/vendor/firmware/.", str(firmware_dir)),
        log=log,
        cancel=cancel,
        check=True,
    )
    run_command(
        _adb_cmd(serial, "pull", "/vendor/firmware_mnt/image/.", str(image_dir)),
        log=log,
        cancel=cancel,
        check=True,
    )

    if log:
        log("Pulling Wi-Fi board data (/odm/etc/wifi/bdwlan.elf, regdb.bin)...")
    bdwlan_local = wifi_dir / "bdwlan.elf"
    regdb_local = wifi_dir / "regdb.bin"
    run_command(
        _adb_cmd(serial, "pull", "/odm/etc/wifi/bdwlan.elf", str(bdwlan_local)),
        log=log,
        cancel=cancel,
        check=True,
    )
    run_command(
        _adb_cmd(serial, "pull", "/odm/etc/wifi/regdb.bin", str(regdb_local)),
        log=log,
        cancel=cancel,
        check=True,
    )

    if log:
        log("Pulling sensor calibration (/mnt/vendor/persist/sensors/registry/registry)...")
    persist_reg_local = persist_dir / "registry"
    remote_tar = "/data/local/tmp/op9_persist_reg.tar"
    local_tar = persist_dir / "registry.tar"
    persist_ok = False
    try:
        _run_device_root(
            f"tar -C /mnt/vendor/persist/sensors/registry -cf {remote_tar} registry && chmod 0644 {remote_tar}"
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
    except Exception as exc:
        if log:
            log(f"Warning: could not pull persist sensor registry ({exc})")
    finally:
        capture_command(_adb_cmd(serial, "shell", f"rm -f {remote_tar}"), check=False)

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
