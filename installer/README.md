# Ultramarine Linux 45 Installer (OnePlus 9 Pro)

A GTK4 + libadwaita wizard and matching headless CLI for installing Ultramarine
Linux 45 / Fedora 45 aarch64 onto the OnePlus 9 Pro (`lemonadep`).

## Features

- **Host environment check:** detects Fedora / Ultramarine vs non-Fedora Linux
  hosts and verifies `adb`, `fastboot`, `img2simg`, `mkbootimg`,
  `unpack_bootimg`, `zstd`, `debugfs`, `distrobox`, and `podman`.
- **Two rootfs modes:**
  - **Download from GitHub Releases:** downloads `Image`, `initramfs.gz`, and
    `root.img.zst` (verifying `SHA256SUMS` when present) and decompresses it.
  - **Build locally:** runs `scripts/build-rootfs.sh` directly on Fedora /
    Ultramarine, or automatically spins up a Fedora 45 Distrobox container
    (`op9-fedora45` from `registry.fedoraproject.org/fedora:45`) on non-Fedora
    Linux hosts.
- **Firmware & sensor calibration:** pulls `vendor_boot`, `/vendor/firmware`,
  `/vendor/firmware_mnt/image`, `/odm/etc/wifi/{bdwlan.elf,regdb.bin}`, and
  `/mnt/vendor/persist/sensors/registry/registry` over rooted ADB, or loads them
  from a local folder, squashes split PIL images via `tools/pil-squash.py`,
  and injects them into `root.img` (using rootless `debugfs` when available,
  or `pkexec`/`sudo` loop-mount with guaranteed unmount cleanup).
- **Safe flashing:** supports non-destructive `fastboot boot` testing before
  flashing `userdata` and `boot_<slot>`, gated behind an explicit confirmation
  dialog (GUI) or `--yes-erase-userdata` flag (CLI).

## Dependencies

### Fedora / Ultramarine
```sh
sudo dnf install python3-gobject gtk4 libadwaita android-tools e2fsprogs zstd podman qemu-user-static
```

### Ubuntu / Debian / Arch (non-Fedora)
Install `python3-gi`, `gir1.2-gtk-4.0`, `gir1.2-adw-1`, `android-tools` /
`adb` + `fastboot` + `img2simg` + `mkbootimg`, `e2fsprogs`, and `zstd`.
To use **Build locally**, also install `distrobox`, `podman` (or `docker`),
and `qemu-user-static` (on x86_64 hosts).

## Usage

### GUI (GTK4 + libadwaita)
```sh
./installer/op9-installer
```

### CLI
```sh
./installer/op9-installer-cli check
./installer/op9-installer-cli download --out work/release
./installer/op9-installer-cli build --work work/rootfs-build
./installer/op9-installer-cli assemble --root-img work/release/root.img \
    --kernel-image work/release/Image --initramfs work/release/initramfs.gz \
    --firmware-dir /path/to/firmware-dump
./installer/op9-installer-cli test-boot work/assemble/op9-boot.img
./installer/op9-installer-cli flash --boot-img work/assemble/op9-boot.img \
    --root-simg work/assemble/root.simg --yes-erase-userdata
```

## Running Tests
```sh
python3 -m unittest discover -s installer/tests -v
```
