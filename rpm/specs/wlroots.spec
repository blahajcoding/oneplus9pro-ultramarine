Name:           wlroots
Version:        0.20.2
Release:        100.op9%{?dist}
Summary:        Modular Wayland compositor library (OnePlus 9 Pro patches)

License:        MIT
URL:            https://gitlab.freedesktop.org/wlroots/wlroots
Source0:        %{url}/-/archive/%{version}/%{name}-%{version}.tar.gz
Patch0:         0001-Revert-layer-shell-error-on-0-dimension-without-anch.patch
Patch1:         0002-libinput-ignore-camera-lens-cover-switch.patch

BuildRequires:  gcc
BuildRequires:  meson
BuildRequires:  glslang
BuildRequires:  pkgconfig(hwdata)
BuildRequires:  pkgconfig(libdisplay-info)
BuildRequires:  pkgconfig(libdrm)
BuildRequires:  pkgconfig(egl)
BuildRequires:  pkgconfig(glesv2)
BuildRequires:  pkgconfig(gbm)
BuildRequires:  pkgconfig(libinput)
BuildRequires:  pkgconfig(lcms2)
BuildRequires:  pkgconfig(libliftoff)
BuildRequires:  pkgconfig(pixman-1)
BuildRequires:  pkgconfig(libseat)
BuildRequires:  pkgconfig(libudev)
BuildRequires:  pkgconfig(vulkan)
BuildRequires:  pkgconfig(wayland-client)
BuildRequires:  pkgconfig(wayland-server)
BuildRequires:  pkgconfig(wayland-protocols)
BuildRequires:  pkgconfig(xcb)
BuildRequires:  pkgconfig(xcb-errors)
BuildRequires:  pkgconfig(xcb-renderutil)
BuildRequires:  pkgconfig(xcb-icccm)
BuildRequires:  pkgconfig(xkbcommon)
BuildRequires:  pkgconfig(xwayland)
BuildRequires:  vulkan-headers

# Phosh's home bar still requests a 0-height layer surface without both
# anchors. Stock wlroots 0.20.2 rejects that and Phosh crashes.

%description
wlroots 0.20.2 with the OnePlus 9 Pro layer-shell revert. The Release tag
keeps this build ahead of Fedora's stock wlroots so a normal update cannot
replace it; dnf versionlock is applied by the rootfs builder as well.

%package devel
Summary:        Development files for %{name}
Requires:       %{name}%{?_isa} = %{version}-%{release}

%description devel
Headers and pkg-config files for the OnePlus 9 Pro wlroots build.

%prep
%autosetup -p1 -n %{name}-%{version}

%build
%meson
%meson_build

%install
%meson_install

%files
%license LICENSE
%doc README.md
%{_libdir}/libwlroots-0.20.so

%files devel
%{_includedir}/wlroots-0.20/
%{_libdir}/pkgconfig/wlroots-0.20.pc

%changelog
* Mon Dec 21 2026 OnePlus 9 Pro Ultramarine port <op9@localhost> - 0.20.2-100.op9
- Fedora/Ultramarine 45 rebuild with the Phosh layer-shell revert
