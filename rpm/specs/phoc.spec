Name:           phoc
Version:        0.57.0
Release:        100.op9%{?dist}
Summary:        Display compositor designed for phones (OnePlus 9 Pro patches)

License:        GPL-3.0-or-later
URL:            https://gitlab.gnome.org/World/Phosh/phoc
Source0:        https://sources.phosh.mobi/releases/%{name}/%{name}-%{version}.tar.xz
Patch0:         phoc-op9.patch

BuildRequires:  gcc
BuildRequires:  meson
BuildRequires:  gettext
BuildRequires:  pkgconfig(gio-2.0)
BuildRequires:  pkgconfig(gnome-desktop-3.0)
BuildRequires:  pkgconfig(gobject-2.0)
BuildRequires:  pkgconfig(gmobile)
BuildRequires:  pkgconfig(libinput)
BuildRequires:  pkgconfig(libudev)
BuildRequires:  pkgconfig(wayland-server)
BuildRequires:  pkgconfig(wlroots-0.20)
BuildRequires:  pkgconfig(xcb)
BuildRequires:  pkgconfig(xkbcommon)
BuildRequires:  pkgconfig(pixman-1)
BuildRequires:  pkgconfig(cairo)
BuildRequires:  pkgconfig(pango)
BuildRequires:  desktop-file-utils
Requires:       wlroots%{?_isa}

%description
Phoc 0.57.0 with the OnePlus 9 Pro layout-transaction and output-mode
patches. Built against the matching patched wlroots.

%prep
%autosetup -p1 -n %{name}-%{version}

%build
# Man pages stay off: phoc's man option needs rst2man, and the default is false.
%meson -Dembed-wlroots=disabled -Dman=false -Dtests=false
%meson_build

%install
%meson_install
%find_lang %{name}

%files -f %{name}.lang
%license LICENSES/GPL-3.0-or-later.txt LICENSES/LGPL-2.1-or-later.txt LICENSES/MIT.txt
%doc README.md
%{_bindir}/phoc
%{_bindir}/phoc-outputs-states
%{_datadir}/applications/mobi.phosh.Phoc.desktop
%{_datadir}/glib-2.0/schemas/mobi.phosh.phoc.gschema.xml
%{_datadir}/icons/hicolor/symbolic/apps/mobi.phosh.Phoc.svg
%{_datadir}/phoc/

%changelog
* Mon Dec 21 2026 OnePlus 9 Pro Ultramarine port <op9@localhost> - 0.57.0-100.op9
- Fedora/Ultramarine 45 rebuild with the layout and mode patches
