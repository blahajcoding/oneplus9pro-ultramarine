"""Fastboot test-boot and full userdata/boot flashing with safety checks."""

from __future__ import annotations

from pathlib import Path

from .device import MIN_FLASH_BATTERY_PERCENT, DeviceInfo, detect_device
from .runner import CancellationToken, LogCallback, run_command


class FlashSafetyError(RuntimeError):
    """Raised when pre-flash device or confirmation checks fail."""


def _fastboot_cmd(serial: str | None, *args: str) -> list[str]:
    cmd = ["fastboot"]
    if serial:
        cmd.extend(["-s", serial])
    cmd.extend(args)
    return cmd


def test_boot(
    boot_img: Path | str,
    *,
    serial: str | None = None,
    log: LogCallback | None = None,
    cancel: CancellationToken | None = None,
) -> None:
    """Run 'fastboot boot <boot_img>' once without modifying device partitions."""
    img = Path(boot_img).resolve()
    if not img.is_file() or img.stat().st_size == 0:
        raise FileNotFoundError(f"Boot image missing or empty: {img}")

    if log:
        log(
            f"Testing {img.name} via 'fastboot boot' (non-destructive; sending once)..."
        )
    run_command(_fastboot_cmd(serial, "boot", str(img)), log=log, cancel=cancel, check=True)


def verify_device_for_flash(
    device: DeviceInfo,
    *,
    force_low_battery: bool = False,
) -> None:
    """Ensure the connected device is an unlocked OnePlus 9 Pro in fastboot mode."""
    if device.mode != "fastboot" or not device.connected:
        raise FlashSafetyError(
            "Device must be connected in fastboot mode before flashing."
        )
    if not device.is_lemonadep:
        raise FlashSafetyError(
            f"Connected device product '{device.product}' does not match OnePlus 9 Pro (lemonadep)."
        )
    if device.unlocked is False:
        raise FlashSafetyError(
            "Bootloader is locked. Unlock the bootloader before flashing."
        )
    if not force_low_battery and not device.battery_ok_for_flash:
        raise FlashSafetyError(
            f"Battery is too low to flash safely (minimum {MIN_FLASH_BATTERY_PERCENT}%)."
        )


def flash_device(
    boot_img: Path | str,
    root_simg: Path | str,
    *,
    slot: str = "a",
    serial: str | None = None,
    confirmed: bool = False,
    force_low_battery: bool = False,
    reboot: bool = True,
    log: LogCallback | None = None,
    cancel: CancellationToken | None = None,
) -> None:
    """Flash userdata (root.simg) and boot_<slot> (boot.img) after explicit confirmation."""
    if not confirmed:
        raise FlashSafetyError(
            "Refusing to flash without explicit confirmation (userdata will be erased)."
        )
    if slot not in ("a", "b"):
        raise ValueError(f"Invalid slot '{slot}'; expected 'a' or 'b'")

    boot = Path(boot_img).resolve()
    simg = Path(root_simg).resolve()
    if not boot.is_file() or boot.stat().st_size == 0:
        raise FileNotFoundError(f"Boot image missing or empty: {boot}")
    if not simg.is_file() or simg.stat().st_size == 0:
        raise FileNotFoundError(f"Sparse rootfs image missing or empty: {simg}")

    device = detect_device(serial=serial)
    verify_device_for_flash(device, force_low_battery=force_low_battery)
    target_serial = serial or device.serial

    if log:
        log(f"Flashing userdata ({simg.name}) on {target_serial}...")
    run_command(
        _fastboot_cmd(target_serial, "flash", "userdata", str(simg)),
        log=log,
        cancel=cancel,
        check=True,
    )

    if log:
        log(f"Flashing boot_{slot} ({boot.name})...")
    run_command(
        _fastboot_cmd(target_serial, "flash", f"boot_{slot}", str(boot)),
        log=log,
        cancel=cancel,
        check=True,
    )

    if log:
        log(f"Setting active slot to {slot}...")
    run_command(
        _fastboot_cmd(target_serial, "set_active", slot),
        log=log,
        cancel=cancel,
        check=True,
    )

    if reboot:
        if log:
            log("Rebooting device into Ultramarine Linux 45...")
        run_command(
            _fastboot_cmd(target_serial, "reboot"),
            log=log,
            cancel=cancel,
            check=True,
        )
