# Install guide

> **This erases the phone and can brick it.** It has only been done on one T-Mobile LE2127, and
> never from scratch in this exact order, so treat it as a detailed map, not a tested script.
> Steps 5 and 6 are the least proven: that phone reached its current layout through a different
> route (see [How this phone got here](#how-this-phone-got-here)).

**Never write to** `xbl`, `persist`, `modem`, the EFS partitions or `param`.

## Automated installer

For a guided workflow that pulls firmware over ADB (or uses a local folder), downloads a release `root.img.zst` or builds one locally (via Distrobox on non-Fedora hosts), injects firmware and sensor calibration, packs `op9-boot.img`, and runs `fastboot boot` / flashing, run:

```sh
./installer/op9-installer        # GTK4 + libadwaita GUI
./installer/op9-installer-cli    # Headless CLI
```

See [installer/README.md](../installer/README.md) for dependencies and options. The manual steps below remain the reference.

## What you need

- A OnePlus 9 Pro with an **unlocked bootloader**, running LineageOS with root, so you can copy firmware
- The stock firmware level this was tested on: the bootloader from OxygenOS 13.1.0.593, as used by LineageOS 24
- A Linux PC with `fastboot`, `mkbootimg` and `unpack_bootimg`. To build the kernel yourself instead
  of using a release, also `aarch64-linux-gnu-gcc`, `cpio`, `dtc`, `curl` and the usual kernel build tools
- To build the root filesystem: `podman` and `qemu-user-static` on an x86_64 PC, or an aarch64
  Ultramarine/Fedora 45 machine with `dnf`

## 1. Back up your phone

From rooted Android, copy **every** partition to your PC, or at the very least `persist`, `modem_a`,
`modem_b`, `modemst1`, `modemst2`, `fsg`, `fsc`, `boot_*`, `vendor_boot_*`, `dtbo_*` and `vbmeta_*`.
Keep these safe. `persist` and the EFS partitions can't be replaced.

## 2. Copy your files from Android

Android is about to be wiped, so copy these now, as root:

| From the phone | Used for |
|---|---|
| `/vendor/firmware/` | GPU, video and IPA firmware |
| `/vendor/firmware_mnt/image/` | DSP, modem and Wi-Fi firmware |
| `/odm/etc/wifi/bdwlan.elf`, `/odm/etc/wifi/regdb.bin` | Wi-Fi board data and regulatory database |
| `/mnt/vendor/persist/sensors/registry/registry/` | **Your phone's** sensor calibration |

Don't share it or post it publicly. Also keep `vendor_boot.img` from your LineageOS build.

You don't need to note down the Wi-Fi or Bluetooth address: the chip has no addresses of its own,
and `op9-addresses.service` reads both from the modem at boot, as stock does, so one kernel serves
every phone.

## 3. Get the kernel

Each release has the kernel `Image`, a `modules-*.tar.zst` tarball, the `initramfs.gz` and the two
scripts that pack a boot image, built by CI from the tagged kernel config and patches. Download
those and go on to step 4.

To build it yourself instead:

```sh
kernel/build.sh work
initramfs/busybox.sh work/busybox
initramfs/build.sh work/busybox work/initramfs.gz
```

This produces `work/build/arch/arm64/boot/Image`, modules in `work/modroot` and the initramfs.
`initramfs/busybox.sh` builds the static busybox the initramfs needs; distribution builds often
lack its `telnetd` and `udhcpd` applets (Alpine's `busybox-static`, for one). The build has no
addresses in it. `WIFI_MAC="aa bb cc dd ee ff" BT_ADDR="aa bb cc dd ee ff" kernel/build.sh work`
bakes a phone's own into the device tree instead, which is no longer needed.

The kernel is built with `CONFIG_SECURITY_SELINUX` unset. Ultramarine's default enforcing policy
would deny unlabeled firmware, modules and overlay files, so the root filesystem keeps
`SELINUX=disabled`.

## 4. Build the boot image

The bootloader rejects any image without the stock device trees attached. They're OnePlus's, so
releases don't carry them: the script takes them from your `vendor_boot.img`.

```sh
scripts/op9-boot-image.sh vendor_boot.img Image initramfs.gz op9-boot.img
```

With a kernel you built, use `work/build/arch/arm64/boot/Image` and `work/initramfs.gz`.

### Test it before flashing

```sh
fastboot boot op9-boot.img
```

This changes nothing on the phone. Send the command **once**. The bootloader takes a few seconds
to hand over, and repeating bootloader commands in a loop can change the active slot. The screen
may stay black with `fastboot boot`, which doesn't prove anything. Look for USB networking instead:

```sh
sudo ip addr add 172.16.42.2/24 dev <usb interface>
telnet 172.16.42.1
```

That shell is an **unauthenticated root shell** over USB. It's only there while the phone is in
the initramfs. If it doesn't appear, your model may need different device tree IDs. Please open an issue.

## 5. Create the root filesystem

The initramfs looks for an ext4 filesystem on the `userdata` partition. Build one on your PC:

```sh
MODULES_DIR=work/modroot/lib/modules scripts/build-rootfs.sh work
# or, from a release:
# tar -xf modules-*.tar.zst
# MODULES_DIR=lib/modules scripts/build-rootfs.sh work
```

`scripts/build-rootfs.sh` builds the local RPMs, installs Ultramarine 45, Terra 45 and the phone
packages into an aarch64 tree, copies `rootfs/`, creates the `op9` user (UID 1000), enables the
phone services, version-locks the patched packages, and writes `work/root.img`.

On an x86_64 PC it does that work inside a `fedora:45` arm64 container. The first run downloads a
few gigabytes of RPMs.

Default logins are `op9` / `op9` and `root` / `op9`. **Change both, especially before using Wi-Fi.**
Phosh runs as UID 1000. To use another account, change `User=` in `/etc/systemd/system/phosh.service`.

If you would rather assemble the tree by hand, create an 8 GB ext4 image labelled `op9root`,
bootstrap Fedora 45 aarch64 with `dnf --installroot`, install `ultramarine-release`,
`ultramarine-repos` and `terra-release`, then the packages in `scripts/rootfs-packages.txt`.
Build the local RPMs and install those on top, then lock them so a later upgrade cannot put
the unpatched distro packages back:

```sh
rpm/build-rpms.sh work/rpms
sudo dnf --installroot=/mnt/op9 install -y work/rpms/*.rpm
sudo chroot /mnt/op9 dnf versionlock add \
    wlroots phoc libcamera libcamera-ipa libcamera-tools libcamera-gstreamer \
    libcamera-v4l2 iio-sensor-proxy ModemManager ModemManager-glib \
    hexagonrpc hexagonrpc-libs 81voltd op9-tools phosh-op9-quick-settings
```

Copy `rootfs/` over the tree and install the kernel modules under `/usr/lib/modules`.

### Firmware

Rebuild the split images and place them where the kernel expects them. Mount the image first if
you used the builder:

```sh
sudo mkdir -p /mnt/op9
sudo mount -o loop work/root.img /mnt/op9

FW=/mnt/op9/usr/lib/firmware/qcom/sm8350/OnePlus/lemonade
sudo mkdir -p $FW
for n in adsp cdsp slpi modem; do
    sudo tools/pil-squash.py $FW/$n.mbn image/$n.mdt
done
for n in a660_zap ipa_fws vpu20_4v; do
    sudo tools/pil-squash.py $FW/$n.mbn firmware/$n.mdt
done
sudo cp image/*.jsn firmware/a660_sqe.fw firmware/a660_gmu.bin $FW/
sudo cp -r image/modem_pr $FW/     # carrier configs the modem reads at boot
sudo ln -s sm8350/OnePlus/lemonade/a660_sqe.fw /mnt/op9/usr/lib/firmware/qcom/a660_sqe.fw
sudo ln -s sm8350/OnePlus/lemonade/a660_gmu.bin /mnt/op9/usr/lib/firmware/qcom/a660_gmu.bin

for d in WCN6855/hw2.0 WCN6855/hw2.1; do
    W=/mnt/op9/usr/lib/firmware/updates/ath11k/$d
    sudo mkdir -p $W
    sudo cp image/amss.bin image/m3.bin regdb.bin $W/
    sudo cp bdwlan.elf $W/board.bin
done
```

Bluetooth firmware comes from Fedora's `atheros-firmware` package, which the rootfs builder installs.

### Sensor calibration

```sh
Q=/mnt/op9/usr/share/qcom/sm8350/OnePlus/lemonade/sensors/registry
sudo mkdir -p $Q
sudo cp -r <your persist copy>/registry $Q/registry
echo "version=4" | sudo tee $Q/sns_reg_version
sudo chroot /mnt/op9 chown -R fastrpc:fastrpc /usr/share/qcom/sm8350/OnePlus/lemonade/sensors/registry
```

## 6. Flash

```sh
sudo umount /mnt/op9
img2simg work/root.img root.simg
adb reboot bootloader
fastboot flash userdata root.simg     # ERASES ALL ANDROID DATA
fastboot flash boot_a op9-boot.img
fastboot set_active a
fastboot reboot
```

The "orange state" warning at boot is normal. Leave `dtbo_a` and `vbmeta_a` stock. The filesystem
is only 8 GB at this point, so grow it once booted with `resize2fs /dev/op9/userdata`.

To reach the bootloader again from Linux, run `systemctl reboot --reboot-argument=bootloader`.

## 7. First boot

Share your PC's internet over USB with `scripts/op9-nat.sh`, then log in from your PC:

```sh
ssh op9@172.16.42.1
```

The builder already enabled Phosh, NetworkManager, the modem services, `op9-slot` and the rest.
If you assembled the tree by hand:

```sh
sudo dnf install -y phosh phosh-mobile-settings stevia gnome-console gnome-control-center \
    gnome-keyring NetworkManager mesa-dri-drivers mesa-vulkan-drivers pipewire-plugin-libcamera \
    snapshot firefox iw alsa-utils atheros-firmware bluez feedbackd zram-generator \
    systemd-networkd libssc
sudo dnf install -y /path/to/rpms/*.rpm
sudo dnf versionlock add \
    wlroots phoc libcamera libcamera-ipa libcamera-tools libcamera-gstreamer \
    libcamera-v4l2 iio-sensor-proxy ModemManager ModemManager-glib \
    hexagonrpc hexagonrpc-libs 81voltd op9-tools phosh-op9-quick-settings
sudo systemctl enable phosh NetworkManager systemd-networkd bluetooth touchboost rtc-offset \
    rtc-offset-save.timer op9-boot-successful op9-addresses systemd-pstore op9-lockup-watch \
    op9-sunlight-hbm
sudo systemctl set-default graphical.target
```

The local RPMs replace the stock `phoc`, `wlroots`, `libcamera*`, `iio-sensor-proxy`,
`ModemManager` and `hexagonrpc` packages, and they provide `op9-tools` and `81voltd`.

`zram-generator` reads `/etc/systemd/zram-generator.conf` from `rootfs/` and gives the phone about
5.4 GB of compressed swap in RAM from the next boot, which doesn't wear the flash. Without any swap,
one program filling the 11 GB froze the whole phone for minutes.

`op9-addresses` gives Wi-Fi and Bluetooth the phone's own addresses, read from the modem with
`qmicli` once `rmtfs` has started it.

**Don't skip `op9-slot`.** On every boot, `op9-boot-successful` uses it to tell the bootloader
the slot booted fine. Without it, the bootloader counts down that slot's retries. After about
seven boots it marks the slot unbootable and switches to the other one, which looks like a brick.
The `op9-tools` RPM installs it in `/usr/bin`. Check with:

```sh
sudo op9-slot show     # the slot you booted should say successful=1
```

Then, logged in as `op9`, turn on the alert slider and the charging notification. The `gsettings`
lines stop that notification popping up on the home screen, and let it light the screen when
charging starts:

```sh
systemctl --user enable --now op9-alert-slider op9-charge-status
app=org.gnome.desktop.notifications.application:/org/gnome/desktop/notifications/application/op9-charge-status/
gsettings set $app application-id op9-charge-status.desktop
gsettings set $app show-banners false
gsettings set org.gnome.desktop.notifications application-children "['op9-charge-status']"
gsettings set sm.puri.phosh.notifications wakeup-screen-triggers "['urgency','category']"
gsettings set sm.puri.phosh.notifications wakeup-screen-categories "['device.added']"
```

If you use `fastfetch`, the config in `/etc/xdg/fastfetch/` from `rootfs/` shows the charger and
whether the battery is charging, which fastfetch can't tell on its own here. A config of your own in
`~/.config/fastfetch` replaces it.

## 8. Patched packages

Five programs need patches, plus `81voltd`, the device tools and the Phosh quick settings.
`rpm/build-rpms.sh` builds them. The rootfs builder installs them and locks them with
`dnf versionlock` so a later `dnf upgrade` cannot put the stock Fedora or Terra package back.

| Spec | Package | Base version | Why it's needed |
|---|---|---|---|
| `rpm/specs/wlroots.spec` | `wlroots` | 0.20.2 | Without it, wlroots rejects Phosh's home bar and Phosh crashes |
| `rpm/specs/phoc.spec` | `phoc` | 0.57.0 | Layout stalls, and display modes other than the preferred one |
| `rpm/specs/libcamera.spec` | `libcamera` | 0.7.2 | Correct white balance, sensor support and autofocus |
| `rpm/specs/hexagonrpc.spec` | `hexagonrpc` | linux-msm `da7a374` | Sensors: lets the DSP read and write its registry. Also creates the `fastrpc` user |
| `rpm/specs/iio-sensor-proxy.spec` | `iio-sensor-proxy` | 3.9 | Fedora's build has no libssc; this one enables SSC and auto-rotate |
| `rpm/specs/ModemManager.spec` | `ModemManager` | 1.24.2 | Crash fixes and GPS master-client registration |

Fedora 45 already ships `qrtr` 1.2, `rmtfs` 1.3, `tqftpserv` 1.3, `mmsd-tng` 2.6.4 and `fex-emu`.
Terra 45 ships `libssc` 0.4.4. Those are installed from the distro repos.

To rebuild one package on the phone:

```sh
sudo dnf install -y rpm-build gcc gcc-c++ meson git
ONLY="hexagonrpc" rpm/build-rpms.sh ~/rpms
sudo dnf install -y ~/rpms/hexagonrpc-*.rpm
sudo dnf versionlock add hexagonrpc
```

`phosh-op9-quick-settings` adds two Phosh quick settings: **Touch 360 Hz** and **Natural colour**.
After installing the RPM, add both to Quick Settings and restart Phosh:

```sh
gsettings set sm.puri.phosh.plugins quick-settings \
    "['op9-touch-rate-quick-setting', 'op9-natural-colour-quick-setting']"
sudo systemctl restart phosh
```

It's built against Phosh 0.57.0's source, so rebuild it with a matching phosh tarball when Phosh
is upgraded.

After `hexagonrpc` is installed, give the sensor registry to its user and start the sensors:

```sh
sudo chown -R fastrpc:fastrpc /usr/share/qcom/sm8350/OnePlus/lemonade/sensors/registry
sudo systemctl enable --now hexagonrpcd-sdsp
sudo systemctl restart iio-sensor-proxy
```

Terra's stock `hexagonrpcd-sdsp.service` waits for `/run/msm-firmware-loader/...` paths this port
does not use, and Terra's package does not create the `fastrpc` user. The local RPM and the
`rootfs/` drop-ins fix both.

## 9. Firefox hardware video decoding

Firefox needs a private patched FFmpeg library for this:

```sh
firefox/build.sh       # Cross-builds FFmpeg 9.0.2 with the patch
```

On the phone, install these in `/opt/firefox-ffmpeg/lib/`:

- `libavcodec.so.63` from the build
- `libnoffvpx.so`, built with `aarch64-linux-gnu-gcc -shared -fPIC -O2 -o libnoffvpx.so firefox/noffvpx.c`

Then put `firefox/firefox.desktop` in `~/.local/share/applications/` and `firefox/user.js` in your
Firefox profile. The library must match the phone's FFmpeg soname, so a major FFmpeg update can drop
Firefox back to software decoding until you rebuild it.

## 10. Firefox phone layout

[`mobile-config-firefox`](https://gitlab.postmarketos.org/postmarketOS/mobile-config-firefox) from
postmarketOS gives Firefox a phone interface and asks sites for their mobile versions. It isn't in
Fedora, Ultramarine or Terra 45, so take the files from Alpine's package. Check
[Alpine's package page](https://pkgs.alpinelinux.org/package/edge/community/aarch64/mobile-config-firefox)
for the current version; this was tested with 5.5.2 on Firefox 159.

```sh
curl -LO https://dl-cdn.alpinelinux.org/alpine/edge/community/aarch64/mobile-config-firefox-5.5.2-r0.apk
mkdir mcf && tar -xzf mobile-config-firefox-5.5.2-r0.apk -C mcf
```

On the phone, copy these from `mcf/usr/lib/` into the same place under `/usr/lib/`:

- `mobile-config-firefox/`
- `firefox/mobile-config-autoconfig.js`
- `firefox/defaults/pref/mobile-config-prefs.js`

The package also has `firefox/distribution/policies.json`, which is optional and was left out here.
It changes the default search engine to DuckDuckGo, removes other search engines and installs
uBlock Origin. To undo the layout, delete the three items above and restart Firefox.

## 11. Android apps (Waydroid)

The kernel config already has what Waydroid needs: binder, PSI, nftables NAT and Android's policy
routing and packet filters. Without the policy routing, Android has no internet.

```sh
sudo dnf install -y waydroid dnsmasq wtype
sudo waydroid init -s GAPPS        # or leave out -s GAPPS for no Google apps; downloads about 1.5 GB
sudo systemctl enable --now waydroid-container
```

Then open **Waydroid** from the app grid as `op9`. Android 13 takes about 20 seconds to start.
If its sound is too quiet, raise the volume inside Android's settings.

For Google Play, get the device ID and register it at
<https://www.google.com/android/uncertified>, wait a few minutes, then restart Android:

```sh
waydroid shell -- sqlite3 /data/data/com.google.android.gsf/databases/gservices.db \
    "select value from main where name = 'android_id';"
```

`rootfs/` has a **Stop Android** launcher (`/usr/local/bin/waydroid-stop`). Android keeps using
battery while it runs, even with its window closed.

SELinux is disabled on this port, so Waydroid's Fedora SELinux policy is unused.

## 12. No app loading splash

Phosh shows a splash until an app's window appears, which often outlasts the app's own startup
here. `op9-no-splash` writes copies of the launchers that skip it into
`~/.local/share/applications`, and the DNF5 actions file in `rootfs/` reruns it after installs.
Run it once as `op9`, and `op9-no-splash --undo` to remove the copies.

## 13. Modem

The rootfs builder installs Fedora's `qrtr`, `rmtfs` and `tqftpserv`, the patched ModemManager,
and `81voltd`. Fedora's `rmtfs.service` already runs `rmtfs -r -P -s`, so the modem's writes stay
in memory and the EFS partitions are only read.

```sh
sudo systemctl enable --now tqftpserv op9-sim-provision 81voltd ModemManager
sudo systemctl start rmtfs     # starts by itself on later boots
```

The modem firmware doesn't open a session for the SIM by itself (on Android the radio layer
does), so `op9-sim-provision` does it at boot, before ModemManager starts. A SIM inserted while
the phone is running needs `sudo systemctl restart op9-sim-provision ModemManager`.

Calls on carriers without 3G, such as AT&T, need VoLTE. The modem's own IMS stack handles it, but
it first asks the phone side to bring up the `ims` data connection, which Android's
`imsdatadaemon` does. `81voltd` answers that request through ModemManager, and the `rootfs/`
drop-in starts it before ModemManager so the request at power-on isn't missed. The modem picks
its carrier configuration, such as "VoLTE-ATT", from the SIM by itself.

Call audio runs inside the audio DSP, not through PipeWire. `op9-callaudio` (in `rootfs/`) opens
the DSP voice path while a call is active and takes over callaudiod's D-Bus name, so the call
screen's speaker and mute buttons work. Install the dialer and messaging apps and turn it on as
`op9`:

```sh
sudo dnf install -y calls chatty python3-gobject
systemctl --user enable --now op9-callaudio
```

`op9-callaudio` is a Python program that talks to D-Bus through `python3-gobject` and sets the
mixer with `amixer` from `alsa-utils`.

For picture messages, Fedora's `mmsd-tng` package is enough. Run
`systemctl --user enable --now mmsd-tng` as `op9`. On first run it writes
`~/.mms/modemmanager/mms`. If it can't find your carrier, stop it and set `CarrierMMSC`,
`CarrierMMSProxy` and `MMS_APN` there. For AT&T: `http://mmsc.mobile.att.net`,
`proxy.mobile.att.net:80` and `nrphone`. Sending and receiving pictures both work with these
settings.

`op9-sim-provision` opens the session for the first USIM in SIM slot 1. The second slot and eSIM
haven't been tried.

During a call, audio only goes to the earpiece or the speaker. Wired and Bluetooth headsets aren't
routed yet; see [STATUS](STATUS.md).

Add mobile data with your carrier's APN, for example AT&T's `nrphone`:

```sh
sudo nmcli connection add type gsm ifname '*' con-name 'Mobile data' apn nrphone
```

A data-only line can need its APN for the LTE attach as well, or the modem stays "searching" with
signal. AT&T's `NRBROADBAND` lines do: the modem's stored attach APN is a phone one, and the network
rejects it. The modem forgets the setting at every reboot (`rmtfs -r`), so have
NetworkManager set it each time. Allow only PAP and CHAP: those are all the modem stores, and if
NetworkManager asks for more, the setting never reads back the same and it retries forever,
power-cycling the radio each time.

```sh
sudo nmcli connection add type gsm ifname '*' con-name 'Mobile data' apn NRBROADBAND \
    gsm.initial-eps-bearer-configure yes gsm.initial-eps-bearer-apn NRBROADBAND \
    gsm.initial-eps-bearer-noauth no gsm.initial-eps-bearer-refuse-eap yes \
    gsm.initial-eps-bearer-refuse-mschap yes gsm.initial-eps-bearer-refuse-mschapv2 yes
```

To keep a profile per SIM, add `gsm.sim-id` with the SIM's ICCID (`mmcli -i 0 | grep iccid`).

`rmtfs` serves the modem's storage from the `modemst1`, `modemst2`, `fsg` and `fsc` partitions.
Keep `-r`. Check the modem with:

```sh
cat /sys/class/remoteproc/remoteproc1/state    # running
mmcli -L
```

## 14. Steam and x86 games (optional)

Steam and most PC games are x86 programs. [FEX](https://fex-emu.com) translates them to Arm64 as
they run, and the kernel hands x86 programs to it through `binfmt_misc`. Fedora 45 packages
`fex-emu`; the rootfs builder installs it.

FEX needs an x86-64 root filesystem for the libraries x86 programs load. Fetch Ubuntu 24.04 as
`op9` from a real login, over SSH or in the terminal. Under `su` it keeps root's directories and
fails to save its settings, and FEX then crashes.

```sh
cd ~ && FEXRootFSFetcher -y -x --distro-name=ubuntu --distro-version=24.04
FEXBash -c 'uname -m'     # x86_64
```

If FEX says the RootFS path is empty, write `~/.config/fex-emu/Config.json` with
`{"Config": {"RootFS": "Ubuntu_24_04"}}`.

Then Valve's Steam launcher. It goes into the x86 root filesystem, apart from its own folder, which
has to be a real one: FEX's overlay redirects file lookups but not changes of directory, and the
launcher starts with `cd /usr/lib/steam`. `steam-fex` from `rootfs/` starts it through FEX.

```sh
R=~/.local/share/fex-emu/RootFS/Ubuntu_24_04
curl -fsSLO https://repo.steampowered.com/steam/archive/stable/steam_latest.tar.gz
tar xzf steam_latest.tar.gz
make -C steam-launcher install PREFIX=/usr DESTDIR=$R
sudo cp -a $R/usr/lib/steam /usr/lib/
for s in 16 24 32 48 256; do
    install -Dm644 $R/usr/share/icons/hicolor/${s}x$s/apps/steam.png \
        ~/.local/share/icons/hicolor/${s}x$s/apps/steam.png
done
sed -e 's#/usr/bin/steam#/usr/local/bin/steam-fex#g' -e '/^PrefersNonDefaultGPU/d;/^X-KDE-RunOnDiscreteGpu/d' \
    $R/usr/share/applications/steam.desktop > ~/.local/share/applications/steam.desktop
```

Steam is then in the app grid. Its first start downloads the client, about 500 MB, and is the
heaviest part: its Chromium-based interface, emulated, runs for minutes on several cores. Closing
Steam's window leaves it running in the background, since Phosh has no tray to show it: quit it
with Steam → Exit. Most games need a controller, or a keyboard and mouse.

## 15. Everyday apps and codecs (optional)

These GNOME apps resize to the phone screen, so the same ones work in Phosh and in desktop mode:

```sh
sudo dnf install -y gnome-calculator gnome-clocks gnome-contacts gnome-calendar \
    gnome-weather gnome-maps loupe showtime decibels gnome-text-editor file-roller \
    gnome-system-monitor
```

That's a calculator, alarms and timers, contacts, calendar, weather, maps, image and video
viewers, an audio file player, a text editor, an archive manager and a system monitor. Weather
and Maps find you through Location Services in Settings.

Music and video in AAC (most `.m4a` files) and a few older formats need GStreamer's FFmpeg and
"ugly" plugins. Fedora ships `gstreamer1-plugin-libav` and `gstreamer1-plugins-ugly-free`; the
full ugly set is in RPM Fusion if you enable it.

For desktop mode, an office suite and the usual GNOME desktop tools:

```sh
sudo dnf install -y libreoffice gnome-tweaks gnome-extensions-app gnome-shell-extensions \
    baobab gnome-disk-utility
```

For anything else, add Software with Flathub:

```sh
sudo dnf install -y gnome-software flatpak
sudo flatpak remote-add --if-not-exists flathub https://dl.flathub.org/repo/flathub.flatpakrepo
```

**Reboot after installing Flatpak for the first time.** Flatpak adds its app folders to the
session at login, so until then its apps are missing from the app grid.

## 16. Desktop mode (optional)

With desktop mode, plugging in a display offers to run full GNOME on it, with the phone screen as a
keyboard and trackpad (see [STATUS](STATUS.md)). The files in `rootfs/` start it by themselves;
it needs GNOME and the Python libraries its helpers use:

```sh
sudo dnf install -y gnome-shell gnome-session mutter libgudev libadwaita gtk4 python3-gobject \
    python3-cairo
```

Nothing needs enabling: `op9-desktop` starts with the session and asks when a display is
connected, and `op9-desktop.service` brings in `op9-desktop-input`. Without `python3-cairo`, the
keyboard and trackpad still work but the phone screen stays dark. Only displays behind a USB-C to
HDMI or DisplayPort adapter work for now; docks and MST hubs don't.

## How this phone got here

The phone first ran Linux from a `linux` logical partition inside `super`, was built up over USB,
and was later copied block by block to `userdata`. The initramfs can still fall back to that
layout if `/etc/op9-linux.extents` exists. Building the filesystem on a PC, as in steps 5 and 6,
is simpler but hasn't been run on a real phone, so please report what happens.
