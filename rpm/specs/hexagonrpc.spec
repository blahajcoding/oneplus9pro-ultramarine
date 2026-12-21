Name:           hexagonrpc
Version:        0.5.0
Release:        100.op9%{?dist}
Summary:        FastRPC server for Qualcomm DSPs (OnePlus 9 Pro patches)

License:        GPL-3.0-or-later
URL:            https://github.com/linux-msm/hexagonrpc
# Terra 45 ships 0.5.0. The sensor registry patches apply to da7a374, which
# is after the 0.5.0 tag.
Source0:        %{url}/archive/da7a3742ab8d5273a281b70ee11f16fb2cb6a690/%{name}-da7a374.tar.gz
Source1:        hexagonrpc.sysusers
Patch0:         0001-rpcd-apps_std-support-writing-files-in-mapped-direct.patch
Patch1:         0002-rpcd-listener-fetch-input-buffers-larger-than-256-by.patch

BuildRequires:  gcc
BuildRequires:  meson
BuildRequires:  systemd-rpm-macros
Requires:       %{name}-libs%{?_isa} = %{version}-%{release}

%description
Patched hexagonrpcd so the SLPI can write its sensor registry. Also
creates the fastrpc user that Terra's package omits. The Release tag
replaces Terra's hexagonrpc 0.5.0-1.

%package libs
Summary:        FastRPC ioctl wrapper library

%description libs
libhexagonrpc from the OnePlus 9 Pro hexagonrpc build.

%prep
%autosetup -p1 -n %{name}-da7a3742ab8d5273a281b70ee11f16fb2cb6a690

%build
%meson
%meson_build

%install
%meson_install
# Upstream meson installs units under %%{_libdir}/systemd/system, which is
# /usr/lib64 on aarch64. systemd reads /usr/lib/systemd/system.
if [ -d %{buildroot}%{_libdir}/systemd/system ]; then
    install -d %{buildroot}%{_unitdir}
    mv %{buildroot}%{_libdir}/systemd/system/*.service %{buildroot}%{_unitdir}/
    rm -rf %{buildroot}%{_libdir}/systemd
fi
install -Dpm 0644 %{SOURCE1} %{buildroot}%{_sysusersdir}/hexagonrpc.conf

%files
%license COPYING
%doc README.md
%{_bindir}/hexagonrpcd
%{_libexecdir}/hexagonrpc/
%{_unitdir}/hexagonrpcd-*.service
%{_sysusersdir}/hexagonrpc.conf
%{_mandir}/man1/hexagonrpcd.1*

%files libs
%{_libdir}/libhexagonrpc.so
%{_libdir}/libhexagonrpc.so.*

%changelog
* Mon Dec 21 2026 OnePlus 9 Pro Ultramarine port <op9@localhost> - 0.5.0-100.op9
- Patched post-0.5.0 snapshot with fastrpc sysusers and corrected unit paths
