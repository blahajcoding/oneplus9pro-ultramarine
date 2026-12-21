#!/bin/bash
# Build the OnePlus 9 Pro RPMs for Ultramarine/Fedora 45 aarch64.
#
#   rpm/build-rpms.sh [outdir]
#
# Run on an aarch64 Fedora/Ultramarine 45 host, or inside a fedora:45 arm64
# container. SOURCES are downloaded into the rpmbuild tree. Patches stay in
# userspace/.
set -euo pipefail
HERE=$(dirname "$(realpath "$0")")
ROOT=$(realpath "$HERE/..")
OUT=$(realpath -m "${1:-$ROOT/work/rpms}")
# Keep the rpmbuild tree off bind-mounted workspaces: qemu-user and some
# overlay filesystems return ENOSYS for tar ownership/xattr operations.
TOP=${RPMBUILD_TOP:-/tmp/op9-rpmbuild}
SPECS=$HERE/specs

mkdir -p "$OUT" "$TOP"/{BUILD,RPMS,SOURCES,SPECS,SRPMS}

need() {
	command -v "$1" >/dev/null || { echo "missing $1" >&2; exit 1; }
}
need rpmbuild
need curl
need gcc

# qemu-user GNU tar can fail with ENOSYS on extract. Keep any replacement in a
# private directory: never rewrite /usr/bin/tar on the host or the phone.
TAR_DEFINE=()
probe=$(mktemp -d)
mkdir -p "$probe/src/a"
echo ok > "$probe/src/a/b"
/usr/bin/tar -czf "$probe/t.tgz" -C "$probe/src" a
mkdir -p "$probe/out"
if ! /usr/bin/tar -xzf "$probe/t.tgz" -C "$probe/out" 2>/dev/null; then
	echo "GNU tar extract failed; using a private tar wrapper"
	need python3
	chmod +x "$HERE/pytar" "$HERE/tar-wrapper"
	WRAP=${TMPDIR:-/tmp}/op9-tar-bin
	mkdir -p "$WRAP"
	cp "$HERE/tar-wrapper" "$WRAP/tar"
	cp "$HERE/pytar" "$WRAP/pytar"
	chmod 755 "$WRAP/tar" "$WRAP/pytar"
	export PATH="$WRAP:$PATH"
	export OP9_REAL_TAR=/usr/bin/tar
	export OP9_PYTAR="$WRAP/pytar"
	# Fedora 45 %setup calls rpmuncompress, which expands %{__tar} from its own
	# macro load and ignores rpmbuild --define. A private HOME macro file is
	# what rpmuncompress actually reads.
	MACROHOME=${TMPDIR:-/tmp}/op9-rpm-home
	mkdir -p "$MACROHOME"
	printf '%%__tar %s\n' "$WRAP/tar" > "$MACROHOME/.rpmmacros"
	export HOME="$MACROHOME"
	TAR_DEFINE=(--define "__tar $WRAP/tar")
fi
rm -rf "$probe"

fetch() {
	local url=$1 dest=$2
	[ -s "$dest" ] && return
	echo "fetch $url"
	curl -fL --retry 4 --retry-delay 2 -o "$dest" "$url"
}

copy_sources() {
	local spec=$1
	cp "$SPECS/$spec" "$TOP/SPECS/$spec"
}

# Shared sources
fetch "https://gitlab.freedesktop.org/wlroots/wlroots/-/archive/0.20.2/wlroots-0.20.2.tar.gz" \
	"$TOP/SOURCES/wlroots-0.20.2.tar.gz"
fetch "https://sources.phosh.mobi/releases/phoc/phoc-0.57.0.tar.xz" \
	"$TOP/SOURCES/phoc-0.57.0.tar.xz"
fetch "https://sources.phosh.mobi/releases/phosh/phosh-0.57.0.tar.xz" \
	"$TOP/SOURCES/phosh-0.57.0.tar.xz"
fetch "https://gitlab.freedesktop.org/camera/libcamera/-/archive/v0.7.2/libcamera-v0.7.2.tar.bz2" \
	"$TOP/SOURCES/libcamera-v0.7.2.tar.bz2"
fetch "https://gitlab.freedesktop.org/hadess/iio-sensor-proxy/-/archive/3.9/iio-sensor-proxy-3.9.tar.bz2" \
	"$TOP/SOURCES/iio-sensor-proxy-3.9.tar.bz2"
fetch "https://gitlab.freedesktop.org/mobile-broadband/ModemManager/-/archive/1.24.2/ModemManager-1.24.2.tar.bz2" \
	"$TOP/SOURCES/ModemManager-1.24.2.tar.bz2"
fetch "https://github.com/linux-msm/hexagonrpc/archive/da7a3742ab8d5273a281b70ee11f16fb2cb6a690/hexagonrpc-da7a374.tar.gz" \
	"$TOP/SOURCES/hexagonrpc-da7a374.tar.gz"
fetch "https://gitlab.nura.eco/modem/81voltd/-/archive/a7794dd6c8ac216a97dc5a931edab2dfc46eca2a/81voltd-a7794dd.tar.bz2" \
	"$TOP/SOURCES/81voltd-a7794dd.tar.bz2"

cp "$ROOT/userspace/wlroots/"*.patch "$TOP/SOURCES/"
cp "$ROOT/userspace/phoc/phoc-op9.patch" "$TOP/SOURCES/"
cp "$ROOT/userspace/libcamera/"*.patch "$TOP/SOURCES/"
cp "$ROOT/userspace/iio-sensor-proxy/iio-sensor-proxy-op9.patch" "$TOP/SOURCES/"
cp "$ROOT/userspace/modemmanager/"*.patch "$TOP/SOURCES/"
cp "$ROOT/userspace/hexagonrpc/"*.patch "$TOP/SOURCES/"
cp "$ROOT/userspace/hexagonrpc/hexagonrpc.sysusers" "$TOP/SOURCES/"
cp "$ROOT/tools/op9-slot.c" "$ROOT/tools/touchboost.c" "$ROOT/tools/alert-slider.c" "$TOP/SOURCES/"
cp "$ROOT/userspace/phosh-op9-quick-settings/meson.build" \
	"$ROOT/userspace/phosh-op9-quick-settings/meson_options.txt" \
	"$ROOT/userspace/phosh-op9-quick-settings/op9-quick-setting.c" \
	"$ROOT/userspace/phosh-op9-quick-settings/quick-setting.plugin.in" \
	"$TOP/SOURCES/"

# Build order: libraries first, then packages that need them.
ORDER=(
	wlroots.spec
	phoc.spec
	libcamera.spec
	hexagonrpc.spec
	iio-sensor-proxy.spec
	ModemManager.spec
	81voltd.spec
	op9-tools.spec
	phosh-op9-quick-settings.spec
)

ONLY=${ONLY:-}
for spec in "${ORDER[@]}"; do
	if [ -n "$ONLY" ] && [[ " $ONLY " != *" ${spec%.spec} "* ]]; then
		continue
	fi
	copy_sources "$spec"
	# Install this spec's BuildRequires from the enabled repos (Fedora, Terra).
	if [ "${AUTO_BUILDDEP:-1}" = 1 ] && [ "$(id -u)" = 0 ] && command -v dnf >/dev/null; then
		dnf -y builddep "$TOP/SPECS/$spec"
	fi
	echo "===== building $spec ====="
	rpmbuild -ba --define "_topdir $TOP" "${TAR_DEFINE[@]}" "$TOP/SPECS/$spec"
	# Later specs in ORDER build against libraries built here, so install the
	# freshly built packages instead of letting builddep pull the distro's:
	# phoc needs pkgconfig(wlroots-0.20), 81voltd needs pkgconfig(mm-glib).
	case "$spec" in
		wlroots.spec | ModemManager.spec)
			if [ "${INSTALL_BUILT_DEVEL:-1}" = 1 ] && [ "$(id -u)" = 0 ] && command -v dnf >/dev/null; then
				mapfile -t built < <(find "$TOP/RPMS" -name "${spec%.spec}-*.rpm" ! -name '*debug*' | sort)
				[ "${#built[@]}" -gt 0 ] || { echo "no RPMs built for $spec" >&2; exit 1; }
				dnf -y install --allowerasing "${built[@]}"
			fi
			;;
	esac
done

find "$TOP/RPMS" -name '*.rpm' ! -name '*debug*' -exec cp -a {} "$OUT/" \;
echo "RPMs in $OUT"
ls -l "$OUT"
