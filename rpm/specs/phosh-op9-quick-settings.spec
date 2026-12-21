Name:           phosh-op9-quick-settings
Version:        1
Release:        1%{?dist}
Summary:        OnePlus 9 Pro quick settings for Phosh

License:        GPL-3.0-or-later
URL:            https://github.com/blahajcoding/oneplus9pro-ultramarine
Source0:        meson.build
Source1:        meson_options.txt
Source2:        op9-quick-setting.c
Source3:        quick-setting.plugin.in
%global phosh_version 0.57.0
%global _vpath_srcdir src
Source4:        https://sources.phosh.mobi/releases/phosh/phosh-%{phosh_version}.tar.xz

BuildRequires:  gcc
BuildRequires:  meson
BuildRequires:  pkgconfig(phosh-plugins)
BuildRequires:  pkgconfig(gio-2.0)
BuildRequires:  pkgconfig(gtk+-3.0)
BuildRequires:  pkgconfig(libhandy-1)
Requires:       phosh = %{phosh_version}

%description
Phosh quick settings for 360 Hz touch and Natural (sRGB) colour.
Rebuild against a matching phosh source tree when Phosh is upgraded.

%prep
mkdir -p src
cp %{SOURCE0} %{SOURCE1} %{SOURCE2} %{SOURCE3} src/
tar -xf %{SOURCE4}

%build
%meson -Dphosh_src=%{_builddir}/phosh-%{phosh_version}
%meson_build

%install
%meson_install

%files
%{_libdir}/phosh/plugins/op9-touch-rate-quick-setting.plugin
%{_libdir}/phosh/plugins/op9-natural-colour-quick-setting.plugin
%{_libdir}/phosh/plugins/libphosh-plugin-op9-touch-rate-quick-setting.so
%{_libdir}/phosh/plugins/libphosh-plugin-op9-natural-colour-quick-setting.so

%changelog
* Mon Dec 21 2026 OnePlus 9 Pro Ultramarine port <op9@localhost> - 1-1
- Package the OnePlus 9 Pro Phosh quick settings
