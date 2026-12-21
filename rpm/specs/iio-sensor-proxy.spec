Name:           iio-sensor-proxy
Version:        3.9
Release:        100.op9%{?dist}
Summary:        IIO sensors to D-Bus proxy (OnePlus 9 Pro SSC build)

License:        GPL-3.0-only
URL:            https://gitlab.freedesktop.org/hadess/iio-sensor-proxy
Source0:        %{url}/-/archive/%{version}/%{name}-%{version}.tar.bz2
Patch0:         iio-sensor-proxy-op9.patch

BuildRequires:  gcc
BuildRequires:  meson
BuildRequires:  pkgconfig(gio-2.0)
BuildRequires:  pkgconfig(gudev-1.0)
BuildRequires:  pkgconfig(polkit-gobject-1)
BuildRequires:  pkgconfig(libssc)
BuildRequires:  systemd-rpm-macros
Requires:       libssc%{?_isa}

%description
Fedora 45's iio-sensor-proxy is built without libssc, so it cannot see
the SM8350 SLPI sensors. This rebuild enables SSC support and applies
the OnePlus 9 Pro broadcast fix so auto-rotate and ambient light work.

%prep
%autosetup -p1 -n %{name}-%{version}

%build
%meson -Dssc-support=enabled -Dgtk-tests=false
%meson_build

%install
%meson_install

%files
%license COPYING
%doc README.md
%{_bindir}/monitor-sensor
%{_libexecdir}/iio-sensor-proxy
%{_unitdir}/iio-sensor-proxy.service
%{_udevrulesdir}/80-iio-sensor-proxy.rules
%{_datadir}/dbus-1/system.d/net.hadess.SensorProxy.conf
%{_datadir}/polkit-1/actions/net.hadess.SensorProxy.policy

%changelog
* Mon Dec 21 2026 OnePlus 9 Pro Ultramarine port <op9@localhost> - 3.9-100.op9
- Enable SSC/libssc and apply the sensor-availability broadcast fix
