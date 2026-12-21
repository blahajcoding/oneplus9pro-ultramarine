# RPM packaging for Ultramarine / Fedora 45

These specs replace the old Arch `PKGBUILD`s. Distro packages that already
exist on Fedora 45 or Terra 45 (`qrtr`, `rmtfs`, `tqftpserv`, `mmsd-tng`,
`fex-emu`, `libssc`) are used as-is.

| Spec | Replaces | Why a local build |
|---|---|---|
| `wlroots.spec` | Fedora `wlroots` 0.20.2 | Layer-shell revert so Phosh's home bar does not crash |
| `phoc.spec` | Fedora `phoc` 0.57.0 | Layout transactions and non-preferred modes |
| `libcamera.spec` | Fedora `libcamera*` 0.7.2 | Sensor helpers, colour, autofocus |
| `iio-sensor-proxy.spec` | Fedora `iio-sensor-proxy` 3.9 | Fedora builds without libssc; plus the SSC broadcast fix |
| `ModemManager.spec` | Fedora `ModemManager` 1.24.2 | Post-release crash fixes and GPS master-client registration |
| `hexagonrpc.spec` | Terra `hexagonrpc` 0.5.0 | Registry write patches, `fastrpc` sysusers, unit path |
| `81voltd.spec` | unpackaged | IMS data service for VoLTE |
| `op9-tools.spec` | unpackaged | `op9-slot`, `touchboost`, `alert-slider` |
| `phosh-op9-quick-settings.spec` | unpackaged | 360 Hz touch and Natural colour |

Patched packages use `Release: 100.op9` so they sort ahead of the stock
Fedora/Terra builds. The rootfs builder also runs `dnf versionlock add` on
those names. When Fedora ships a newer version, bump `Version` in the spec,
rebase the patches, rebuild, and refresh the lock.

```sh
rpm/build-rpms.sh work/rpms
# or a subset:
ONLY="op9-tools 81voltd hexagonrpc" rpm/build-rpms.sh work/rpms
```

Build on aarch64 Fedora/Ultramarine 45, or let `scripts/build-rootfs.sh`
enter a `fedora:45` arm64 container.
