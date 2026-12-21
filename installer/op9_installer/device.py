"""OnePlus 9 Pro (lemonadep) detection and verification over ADB and Fastboot."""

from __future__ import annotations

import re
import shutil
import time
from dataclasses import dataclass

from .runner import CancellationToken, LogCallback, capture_command, run_command

SUPPORTED_PRODUCTS = frozenset(
    {
        "lemonadep",
        "oneplus9pro",
        "oneplus9pro_eea",
        "oneplus9pro_ind",
        "oneplus9pro_tmo",
        "le2120",
        "le2121",
        "le2123",
        "le2125",
        "le2127",
    }
)

MIN_FLASH_BATTERY_PERCENT = 30
WARN_BATTERY_PERCENT = 50


@dataclass(frozen=True)
class DeviceInfo:
    mode: str  # "fastboot", "adb", or "none"
    serial: str | None = None
    product: str | None = None
    model: str | None = None
    unlocked: bool | None = None
    current_slot: str | None = None
    battery_level: int | None = None
    battery_soc_ok: bool | None = None
    adb_root: bool | None = None

    @property
    def connected(self) -> bool:
        return self.mode in ("adb", "fastboot") and self.serial is not None

    @property
    def is_lemonadep(self) -> bool:
        if not self.product:
            return False
        p = self.product.strip().lower()
        return p.startswith("lemonadep") or p in SUPPORTED_PRODUCTS

    @property
    def battery_ok_for_flash(self) -> bool:
        if self.battery_level is not None:
            return self.battery_level >= MIN_FLASH_BATTERY_PERCENT
        if self.battery_soc_ok is not None:
            return self.battery_soc_ok
        return True  # unknown; caller should warn rather than hard-block


def parse_fastboot_devices(output: str) -> list[str]:
    serials: list[str] = []
    for line in output.splitlines():
        parts = line.strip().split()
        if len(parts) >= 2 and parts[1] == "fastboot":
            serials.append(parts[0])
    return serials


def parse_adb_devices(output: str) -> list[tuple[str, str]]:
    devices: list[tuple[str, str]] = []
    for line in output.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("List of devices"):
            continue
        parts = stripped.split()
        if len(parts) >= 2:
            devices.append((parts[0], parts[1]))
    return devices


def parse_fastboot_getvar(output: str, var: str) -> str | None:
    pattern = re.compile(rf"^\s*{re.escape(var)}\s*:\s*(.+?)\s*$", re.IGNORECASE | re.MULTILINE)
    match = pattern.search(output)
    if match:
        return match.group(1).strip()
    return None


def parse_adb_battery_level(dumpsys_output: str) -> int | None:
    match = re.search(r"^\s*level:\s*(\d+)\s*$", dumpsys_output, re.MULTILINE)
    if match:
        return int(match.group(1))
    return None


def _fastboot_getvar(var: str, serial: str | None = None) -> str | None:
    cmd = ["fastboot"]
    if serial:
        cmd.extend(["-s", serial])
    cmd.extend(["getvar", var])
    res = capture_command(cmd, timeout=10.0, check=False)
    return parse_fastboot_getvar(res.combined, var)


def _adb_shell(shell_cmd: str, serial: str | None = None) -> str | None:
    cmd = ["adb"]
    if serial:
        cmd.extend(["-s", serial])
    cmd.extend(["shell", shell_cmd])
    res = capture_command(cmd, timeout=10.0, check=False)
    if res.returncode != 0:
        return None
    return res.stdout.strip()


def _normalize_slot(raw: str | None) -> str | None:
    if not raw:
        return None
    cleaned = raw.strip().lstrip("_").lower()
    if cleaned in ("a", "b"):
        return cleaned
    return None


def detect_device(serial: str | None = None) -> DeviceInfo:
    """Detect a connected OnePlus 9 Pro in fastboot or adb mode."""
    # Check fastboot first so bootloader state takes precedence.
    fb_res = capture_command(["fastboot", "devices"], timeout=10.0, check=False) if shutil.which("fastboot") else None
    if fb_res is not None and fb_res.returncode == 0:
        fb_serials = parse_fastboot_devices(fb_res.stdout)
        chosen = serial if (serial and serial in fb_serials) else (fb_serials[0] if fb_serials else None)
        if chosen:
            product = _fastboot_getvar("product", chosen)
            unlocked_raw = _fastboot_getvar("unlocked", chosen)
            slot_raw = _fastboot_getvar("current-slot", chosen)
            soc_ok_raw = _fastboot_getvar("battery-soc-ok", chosen)
            unlocked = None if unlocked_raw is None else unlocked_raw.lower() in ("yes", "true", "1")
            soc_ok = None if soc_ok_raw is None else soc_ok_raw.lower() in ("yes", "true", "1")
            return DeviceInfo(
                mode="fastboot",
                serial=chosen,
                product=product,
                model=product,
                unlocked=unlocked,
                current_slot=_normalize_slot(slot_raw),
                battery_soc_ok=soc_ok,
            )

    adb_res = capture_command(["adb", "devices"], timeout=10.0, check=False) if shutil.which("adb") else None
    if adb_res is not None and adb_res.returncode == 0:
        adb_list = [(s, state) for s, state in parse_adb_devices(adb_res.stdout) if state in ("device", "recovery")]
        chosen = None
        if serial:
            for s, _ in adb_list:
                if s == serial:
                    chosen = s
                    break
        elif adb_list:
            chosen = adb_list[0][0]

        if chosen:
            product = _adb_shell("getprop ro.product.device", chosen)
            model = _adb_shell("getprop ro.product.model", chosen)
            slot_raw = _adb_shell("getprop ro.boot.slot_suffix", chosen)
            unlocked_raw = _adb_shell("getprop ro.boot.flash.locked", chosen)
            unlocked = None if unlocked_raw is None else (unlocked_raw.strip() == "0")
            battery_raw = _adb_shell("dumpsys battery", chosen)
            battery_level = parse_adb_battery_level(battery_raw) if battery_raw else None
            uid_raw = _adb_shell("id -u", chosen)
            adb_root = (uid_raw == "0") if uid_raw is not None else None
            return DeviceInfo(
                mode="adb",
                serial=chosen,
                product=product,
                model=model,
                unlocked=unlocked,
                current_slot=_normalize_slot(slot_raw),
                battery_level=battery_level,
                adb_root=adb_root,
            )

    return DeviceInfo(mode="none")


def reboot_to_bootloader(
    *,
    serial: str | None = None,
    wait_seconds: float = 30.0,
    log: LogCallback | None = None,
    cancel: CancellationToken | None = None,
) -> DeviceInfo:
    """Reboot an ADB-connected phone into fastboot and wait for it to appear."""
    cmd = ["adb"]
    if serial:
        cmd.extend(["-s", serial])
    cmd.extend(["reboot", "bootloader"])
    run_command(cmd, log=log, cancel=cancel, check=True)

    deadline = time.monotonic() + wait_seconds
    while time.monotonic() < deadline:
        if cancel is not None:
            cancel.raise_if_cancelled()
        info = detect_device(serial=serial)
        if info.mode == "fastboot":
            if log:
                log(f"Device {info.serial} is now in fastboot mode.")
            return info
        time.sleep(1.0)

    raise TimeoutError("Timed out waiting for device to enter fastboot mode")
