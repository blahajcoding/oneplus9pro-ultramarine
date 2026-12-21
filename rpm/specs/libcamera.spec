Name:           libcamera
Version:        0.7.2
Release:        100.op9%{?dist}
Summary:        Camera support library for Linux (OnePlus 9 Pro patches)

License:        Apache-2.0 AND CC0-1.0 AND GPL-2.0-or-later AND LGPL-2.1-or-later AND BSD-2-Clause AND MIT
URL:            https://libcamera.org/
Source0:        https://gitlab.freedesktop.org/camera/libcamera/-/archive/v%{version}/%{name}-v%{version}.tar.bz2
Patch0:         0001-libcamera-software_isp-debayer_egl-centre-the-scaled.patch
Patch1:         0002-libipa-camera_sensor_helper-add-OnePlus-9-Pro-sensor.patch
Patch2:         0003-ipa-simple-add-contrast-detection-auto-focus.patch

BuildRequires:  gcc
BuildRequires:  gcc-c++
BuildRequires:  meson
BuildRequires:  openssl
BuildRequires:  python3-jinja2
BuildRequires:  python3-ply
BuildRequires:  python3-pyyaml
BuildRequires:  python3-devel
BuildRequires:  pkgconfig(glib-2.0)
BuildRequires:  pkgconfig(gnutls)
BuildRequires:  pkgconfig(libdrm)
BuildRequires:  pkgconfig(libelf)
BuildRequires:  pkgconfig(libunwind)
BuildRequires:  pkgconfig(libyaml-0.1)
BuildRequires:  pkgconfig(libyuv)
BuildRequires:  pkgconfig(libudev)
BuildRequires:  pkgconfig(egl)
BuildRequires:  pkgconfig(glesv2)
BuildRequires:  pkgconfig(gbm)
BuildRequires:  pkgconfig(gstreamer-1.0)
BuildRequires:  pkgconfig(gstreamer-video-1.0)
BuildRequires:  pkgconfig(gstreamer-allocators-1.0)
BuildRequires:  systemd-devel

# Keep the IPA modules from being stripped after they are signed.
%global __os_install_post %{__os_install_post} \
    /usr/lib/rpm/check-rpaths || true

%description
libcamera 0.7.2 with OnePlus 9 Pro sensor helpers, software-ISP colour
and contrast-detection autofocus. Replaces Fedora's libcamera packages.

%package ipa
Summary:        Image processing algorithms for libcamera (OnePlus 9 Pro)
Requires:       %{name}%{?_isa} = %{version}-%{release}

%description ipa
Signed IPA modules for the OnePlus 9 Pro libcamera build.

%package devel
Summary:        Development files for libcamera
Requires:       %{name}%{?_isa} = %{version}-%{release}

%description devel
Headers and pkg-config files for the OnePlus 9 Pro libcamera build.

%package tools
Summary:        Tools for libcamera
Requires:       %{name}%{?_isa} = %{version}-%{release}

%description tools
Command-line tools from the OnePlus 9 Pro libcamera build.

%package gstreamer
Summary:        GStreamer plugin for libcamera
Requires:       %{name}%{?_isa} = %{version}-%{release}

%description gstreamer
GStreamer libcamerasrc from the OnePlus 9 Pro libcamera build.

%prep
%autosetup -p1 -n %{name}-v%{version}
printf '%%s\n' '%{version}' > .tarball-version

%build
%meson \
    -Dpipelines=simple,uvcvideo \
    -Dipas=simple \
    -Dv4l2=enabled \
    -Dwerror=false \
    -Dtracing=disabled \
    -Dtest=false \
    -Ddocumentation=disabled \
    -Dgstreamer=enabled \
    -Dpycamera=disabled \
    -Dcam=enabled \
    -Dqcam=disabled \
    -Dlc-compliance=disabled
%meson_build

%install
%meson_install
# Fedora ships libcamera-bug-report in libcamera-tools; keep it.

%files
%license LICENSES/LGPL-2.1-or-later.txt
%{_libdir}/libcamera.so.0.7*
%{_libdir}/libcamera-base.so.0.7*
%{_libdir}/udev/rules.d/70-libcamera.rules

%files ipa
%{_libdir}/libcamera/
%{_datadir}/libcamera/

%files devel
%{_includedir}/libcamera/
%{_libdir}/libcamera.so
%{_libdir}/libcamera-base.so
%{_libdir}/pkgconfig/libcamera.pc
%{_libdir}/pkgconfig/libcamera-base.pc

%files tools
%{_bindir}/cam
%{_bindir}/libcamera-bug-report

%files gstreamer
%{_libdir}/gstreamer-1.0/libgstlibcamera.so

%changelog
* Mon Dec 21 2026 OnePlus 9 Pro Ultramarine port <op9@localhost> - 0.7.2-100.op9
- Fedora/Ultramarine 45 rebuild with the camera sensor, colour and AF patches
