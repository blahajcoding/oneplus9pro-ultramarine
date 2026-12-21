Name:           81voltd
Version:        1.2.0
Release:        28.op9%{?dist}
Summary:        IMS Data service for VoLTE on Qualcomm modems over QMI/QRTR

License:        GPL-2.0-or-later
URL:            https://gitlab.nura.eco/modem/81voltd
# Same snapshot the Arch packaging used: 1.2.0 plus later IMS fixes.
Source0:        %{url}/-/archive/a7794dd6c8ac216a97dc5a931edab2dfc46eca2a/%{name}-a7794dd.tar.bz2

BuildRequires:  gcc
BuildRequires:  meson
BuildRequires:  pkgconfig(mm-glib)
BuildRequires:  pkgconfig(qmi-glib)
BuildRequires:  pkgconfig(qrtr)
BuildRequires:  systemd-rpm-macros
Requires:       ModemManager
Requires:       qrtr-libs

%description
The SM8350 modem's IMS stack asks the phone to bring up the IMS data
connection. 81voltd answers that request through ModemManager. It is
not packaged in Fedora, Ultramarine or Terra 45.

%prep
%autosetup -n %{name}-a7794dd6c8ac216a97dc5a931edab2dfc46eca2a

%build
%meson
%meson_build

%install
%meson_install
# OpenRC script is unused on Ultramarine/Fedora.
rm -rf %{buildroot}%{_sysconfdir}/init.d

%files
%license LICENSE
%doc README.md
%{_bindir}/81voltd
%{_unitdir}/81voltd.service
%{_mandir}/man1/81voltd.1*

%changelog
* Mon Dec 21 2026 OnePlus 9 Pro Ultramarine port <op9@localhost> - 1.2.0-28.op9
- Package 81voltd for Fedora/Ultramarine 45
