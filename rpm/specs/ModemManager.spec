Name:           ModemManager
Version:        1.24.2
Release:        100.op9%{?dist}
Summary:        Mobile broadband modem management service (OnePlus 9 Pro patches)

License:        GPL-2.0-or-later AND LGPL-2.1-or-later
URL:            https://www.freedesktop.org/wiki/Software/ModemManager/
Source0:        https://gitlab.freedesktop.org/mobile-broadband/ModemManager/-/archive/%{version}/%{name}-%{version}.tar.bz2
Patch0:         0001-shared-qmi-register-as-LOC-master-client-before-star.patch
Patch1:         0002-netlink-fix-use-after-free-calling-completion_fn-on-transaction-completion.patch
Patch2:         0003-base-manager-fix-cleanup-of-multiplexed-bearers.patch

BuildRequires:  gcc
BuildRequires:  meson
BuildRequires:  vala
BuildRequires:  gobject-introspection-devel
BuildRequires:  gtk-doc
BuildRequires:  pkgconfig(glib-2.0)
BuildRequires:  pkgconfig(gudev-1.0)
BuildRequires:  pkgconfig(mm-glib)
BuildRequires:  pkgconfig(qmi-glib) >= 1.36.0
BuildRequires:  pkgconfig(mbim-glib) >= 1.32.0
BuildRequires:  pkgconfig(qrtr-glib)
BuildRequires:  pkgconfig(libsystemd)
BuildRequires:  pkgconfig(polkit-gobject-1)
BuildRequires:  systemd-rpm-macros
BuildRequires:  pkgconfig(bash-completion)
BuildRequires:  gettext
BuildRequires:  libxslt
Requires:       %{name}-glib%{?_isa} = %{version}-%{release}
Requires:       libqmi-utils
Requires:       libmbim-utils

%description
ModemManager 1.24.2 with the two post-release crash fixes this phone
needs on its multiplexed QMI data link, plus the LOC master-client
registration that starts GPS. Fedora 45 still ships unpatched 1.24.2.

The Fibocom cherry-pick from the Arch packaging is omitted: it does not
apply to 1.24.2 and this phone's modem is the SM8350 QMI device.

%package glib
Summary:        ModemManager library (OnePlus 9 Pro build)
License:        LGPL-2.1-or-later

%description glib
libmm-glib from the OnePlus 9 Pro ModemManager build.

%package glib-devel
Summary:        Development files for ModemManager-glib
Requires:       %{name}-glib%{?_isa} = %{version}-%{release}

%description glib-devel
Headers and pkg-config files for the OnePlus 9 Pro libmm-glib.

%prep
%autosetup -p1 -n %{name}-%{version}

%build
%meson \
    -Ddbus_policy_dir=%{_datadir}/dbus-1/system.d \
    -Dgtk_doc=false \
    -Dpolkit=permissive \
    -Dvapi=true \
    -Dintrospection=true
%meson_build

%install
%meson_install

%files
%license COPYING
%doc README.md
%{_bindir}/ModemManager
%{_bindir}/mmcli
%{_unitdir}/ModemManager.service
%{_udevrulesdir}/*mm*.rules
%{_libdir}/ModemManager/
%{_datadir}/dbus-1/system.d/org.freedesktop.ModemManager1.conf
%{_datadir}/dbus-1/system-services/org.freedesktop.ModemManager1.service
%{_datadir}/polkit-1/actions/org.freedesktop.ModemManager1.policy
%{_datadir}/ModemManager/
%{_datadir}/bash-completion/completions/mmcli
%{_mandir}/man1/mmcli.1*
%{_mandir}/man8/ModemManager.8*
%{_datadir}/icons/hicolor/22x22/apps/ModemManager.png
%{_datadir}/locale/*/LC_MESSAGES/ModemManager.mo

%files glib
%license COPYING.LIB
%{_libdir}/libmm-glib.so.*
%{_libdir}/girepository-1.0/ModemManager-1.0.typelib

%files glib-devel
%{_includedir}/ModemManager/
%{_includedir}/libmm-glib/
%{_datadir}/dbus-1/interfaces/org.freedesktop.ModemManager1*.xml
%{_libdir}/libmm-glib.so
%{_libdir}/pkgconfig/ModemManager.pc
%{_libdir}/pkgconfig/mm-glib.pc
%{_datadir}/gir-1.0/ModemManager-1.0.gir
%{_datadir}/vala/vapi/libmm-glib.*

%changelog
* Mon Dec 21 2026 OnePlus 9 Pro Ultramarine port <op9@localhost> - 1.24.2-100.op9
- Fedora/Ultramarine 45 rebuild with GPS and multiplexed-bearer crash fixes
