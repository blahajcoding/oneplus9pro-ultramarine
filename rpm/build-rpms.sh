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

# qemu-user GNU tar can fail with ENOSYS on extract. Prefer a Python extractor
# when a trivial unpack fails.
TAR_DEFINE=()
if ! tar --version >/dev/null 2>&1; then
	:
fi
probe=$(mktemp -d)
mkdir -p "$probe/src/a"
echo ok > "$probe/src/a/b"
tar -czf "$probe/t.tgz" -C "$probe/src" a
mkdir -p "$probe/out"
if ! tar -xzf "$probe/t.tgz" -C "$probe/out" 2>/dev/null; then
	echo "GNU tar extract failed; installing rpm/tar-wrapper"
	need python3
	chmod +x "$HERE/pytar" "$HERE/tar-wrapper"
	if [ -w /usr/bin/tar ] || [ "$(id -u)" = 0 ]; then
		[ -e /usr/bin/tar.gnu ] || cp -a /usr/bin/tar /usr/bin/tar.gnu
		cp "$HERE/tar-wrapper" /usr/bin/tar
		cp "$HERE/pytar" /usr/bin/pytar
		chmod 755 /usr/bin/tar /usr/bin/pytar
	else
		mkdir -p "$HERE/.bin"
		cp "$HERE/tar-wrapper" "$HERE/.bin/tar"
		chmod 755 "$HERE/.bin/tar"
		export PATH="$HERE/.bin:$PATH"
	fi
	TAR_DEFINE=(--define "__tar $HERE/tar-wrapper")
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
	echo "===== building $spec ====="
	rpmbuild -ba --define "_topdir $TOP" "${TAR_DEFINE[@]}" "$TOP/SPECS/$spec"
done

find "$TOP/RPMS" -name '*.rpm' ! -name '*debug*' -exec cp -a {} "$OUT/" \;
echo "RPMs in $OUT"
ls -l "$OUT"
