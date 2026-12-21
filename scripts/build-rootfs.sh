#!/bin/bash
# Build an Ultramarine Linux 45 / Fedora 45 aarch64 ext4 root filesystem for
# the OnePlus 9 Pro.
#
#   scripts/build-rootfs.sh [workdir]
#
# Environment:
#   ROOTFS_SIZE=8G          image size
#   ROOTFS_IMG=             output image (default: <workdir>/root.img)
#   MODULES_DIR=            unpacked kernel modules (the lib/modules tree)
#   SKIP_RPMS=1             reuse RPMs already in <workdir>/rpms
#   CONTAINER=auto|1|0      build inside fedora:45 arm64 (default: auto)
#
# Firmware and per-phone sensor calibration are copied afterwards; see
# docs/INSTALL.md. Needs dnf on aarch64 Fedora/Ultramarine, or podman plus
# qemu-user-static on another architecture. Creating the image needs sudo
# for mkfs and the loop mount.
set -euo pipefail
HERE=$(dirname "$(realpath "$0")")
ROOT=$(realpath "$HERE/..")
WORK=$(realpath -m "${1:-$ROOT/work}")
SIZE=${ROOTFS_SIZE:-8G}
IMG=$(realpath -m "${ROOTFS_IMG:-$WORK/root.img}")
MNT=$WORK/mnt
ROOTDIR=$WORK/rootdir
RPMS=$WORK/rpms
ARCH=$(uname -m)
CONTAINER=${CONTAINER:-auto}
if [ "$CONTAINER" = auto ]; then
	if [ "$ARCH" = aarch64 ] && command -v dnf >/dev/null; then
		CONTAINER=0
	else
		CONTAINER=1
	fi
fi

mkdir -p "$WORK" "$RPMS" "$MNT"
# Start from an empty tree so a re-run cannot keep stale packages or users.
rm -rf "$ROOTDIR"
mkdir -p "$ROOTDIR"

in_container() {
	command -v podman >/dev/null || { echo "podman is required to build on $ARCH" >&2; exit 1; }
	podman run --rm --network=host --privileged --arch arm64 \
		-v "$ROOT:/src:Z" -v "$WORK:/work:Z" -w /src \
		-e CONTAINER=0 -e SKIP_RPMS="${SKIP_RPMS:-0}" \
		-e ROOTFS_SIZE="$SIZE" -e ROOTFS_IMG="/work/$(basename "$IMG")" \
		-e MODULES_DIR="${MODULES_DIR:+/work/modules}" \
		docker.io/library/fedora:45 \
		bash -lc "$1"
}

if [ "$CONTAINER" = 1 ]; then
	if [ -n "${MODULES_DIR:-}" ]; then
		mkdir -p "$WORK/modules"
		cp -a "$MODULES_DIR/." "$WORK/modules/"
	fi
	in_container 'dnf -y install dnf5 rpm && scripts/build-rootfs.sh /work'
	exit 0
fi

command -v dnf >/dev/null || { echo "dnf is required inside the aarch64 build environment" >&2; exit 1; }

if [ "${SKIP_RPMS:-0}" != 1 ]; then
	dnf -y --repofrompath=terra,https://repos.fyralabs.com/terra45 \
		--setopt=terra.gpgcheck=0 \
		install terra-release
	dnf -y install rpm-build gcc gcc-c++ meson ninja-build git curl tar xz bzip2 \
		systemd-rpm-macros pkgconf-pkg-config \
		wayland-devel wayland-protocols-devel libdrm-devel libinput-devel hwdata-devel \
		libxkbcommon-devel libdisplay-info-devel libliftoff-devel pixman-devel \
		libseat-devel systemd-devel vulkan-loader-devel vulkan-headers glslang \
		lcms2-devel xcb-util-errors-devel xcb-util-renderutil-devel \
		xcb-util-wm-devel gnome-desktop3-devel gmobile-devel libxcb-devel \
		cairo-devel pango-devel glib2-devel openssl gnutls-devel libyaml-devel \
		libyuv-devel elfutils-devel libevent-devel libjpeg-turbo-devel libtiff-devel SDL2-devel \
		python3-jinja2 python3-ply python3-pyyaml python3-devel \
		gstreamer1-devel gstreamer1-plugins-base-devel libssc-devel \
		ModemManager-glib-devel libqmi-devel libmbim-devel libqrtr-glib-devel \
		vala gobject-introspection-devel polkit-devel phosh-devel gtk3-devel \
		libhandy-devel
	"$ROOT/rpm/build-rpms.sh" "$RPMS"
fi

# Bootstrap a minimal tree, switch it to Ultramarine + Terra, then install
# the phone package set and the local RPMs.
dnf -y --installroot="$ROOTDIR" --releasever=45 \
	--setopt=install_weak_deps=False \
	install fedora-release-container filesystem dnf5
dnf -y --installroot="$ROOTDIR" --releasever=45 \
	--repofrompath=um45,https://repos.fyralabs.com/um45 \
	--repofrompath=terra,https://repos.fyralabs.com/terra45 \
	--setopt=um45.gpgcheck=0 \
	--setopt=terra.gpgcheck=0 \
	install --allowerasing ultramarine-release ultramarine-repos terra-release

mapfile -t pkgs < <(grep -vE '^(#|$)' "$HERE/rootfs-packages.txt")
dnf -y --installroot="$ROOTDIR" --releasever=45 \
	--setopt=install_weak_deps=False \
	install "${pkgs[@]}" "$RPMS/"*.rpm

# Overlay, modules, users, services
cp -a "$ROOT/rootfs/." "$ROOTDIR/"
if [ -n "${MODULES_DIR:-}" ]; then
	mkdir -p "$ROOTDIR/usr/lib/modules"
	cp -a "$MODULES_DIR/." "$ROOTDIR/usr/lib/modules/"
fi

# Phone user: UID 1000, matching User= in phosh.service
if ! grep -q '^op9:' "$ROOTDIR/etc/passwd"; then
	chroot "$ROOTDIR" useradd -m -u 1000 -G wheel -s /bin/bash op9
	echo 'op9:op9' | chroot "$ROOTDIR" chpasswd
	echo 'root:op9' | chroot "$ROOTDIR" chpasswd
fi

install -d "$ROOTDIR/etc/ssh/sshd_config.d"
cat > "$ROOTDIR/etc/ssh/sshd_config.d/op9-usb.conf" <<'EOF'
# First-boot USB login. Change the passwords, then tighten this if you want.
PasswordAuthentication yes
KbdInteractiveAuthentication yes
EOF

cat > "$ROOTDIR/etc/fstab" <<'EOF'
LABEL=op9root / ext4 defaults 0 1
EOF
echo oneplus9pro > "$ROOTDIR/etc/hostname"

# SELinux is not in the custom kernel. Keep userspace from expecting labels.
install -d "$ROOTDIR/etc/selinux"
cat > "$ROOTDIR/etc/selinux/config" <<'EOF'
SELINUX=disabled
SELINUXTYPE=targeted
EOF

# Patched packages must not be replaced by a later Fedora/Terra update.
chroot "$ROOTDIR" dnf -y versionlock add \
	wlroots phoc libcamera libcamera-ipa libcamera-tools libcamera-gstreamer \
	libcamera-v4l2 iio-sensor-proxy ModemManager ModemManager-glib \
	hexagonrpc hexagonrpc-libs 81voltd op9-tools phosh-op9-quick-settings

enable_unit() {
	chroot "$ROOTDIR" systemctl enable "$1" || echo "warning: could not enable $1" >&2
}
for u in sshd NetworkManager systemd-networkd bluetooth phosh \
	touchboost rtc-offset rtc-offset-save.timer op9-boot-successful \
	op9-addresses systemd-pstore op9-lockup-watch op9-sunlight-hbm \
	tqftpserv rmtfs op9-sim-provision 81voltd ModemManager \
	hexagonrpcd-sdsp iio-sensor-proxy; do
	enable_unit "$u"
done
chroot "$ROOTDIR" systemctl set-default graphical.target
chroot "$ROOTDIR" systemctl --global enable op9-alert-slider.service op9-charge-status.service \
	op9-callaudio.service mmsd-tng.service || true

# Sensor registry, once the user copies it in, must be writable by fastrpc
if [ -d "$ROOTDIR/usr/share/qcom/sm8350/OnePlus/lemonade/sensors/registry" ]; then
	chroot "$ROOTDIR" chown -R fastrpc:fastrpc \
		/usr/share/qcom/sm8350/OnePlus/lemonade/sensors/registry || true
fi

# Image
rm -f "$IMG"
truncate -s "$SIZE" "$IMG"
mkfs.ext4 -F -L op9root "$IMG"
if [ "$(id -u)" -eq 0 ]; then
	mount -o loop "$IMG" "$MNT"
	cp -a "$ROOTDIR/." "$MNT/"
	umount "$MNT"
else
	sudo mount -o loop "$IMG" "$MNT"
	sudo cp -a "$ROOTDIR/." "$MNT/"
	sudo umount "$MNT"
fi
echo "Root filesystem image: $IMG"
