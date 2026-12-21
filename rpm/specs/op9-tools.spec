Name:           op9-tools
Version:        1
Release:        1%{?dist}
Summary:        OnePlus 9 Pro helper tools (slot flags, touch boost, alert slider)

License:        GPL-2.0-only
URL:            https://github.com/blahajcoding/oneplus9pro-ultramarine
Source0:        op9-slot.c
Source1:        touchboost.c
Source2:        alert-slider.c

BuildRequires:  gcc

%description
Device helpers used by the rootfs overlay:
op9-slot marks the A/B boot slot successful, touchboost raises CPU
minimum clocks while the touchscreen is in use, and alert-slider maps
the hardware alert slider onto feedbackd.

%prep
cp %{SOURCE0} %{SOURCE1} %{SOURCE2} .

%build
%{__cc} %{optflags} %{build_cflags} -o op9-slot op9-slot.c
%{__cc} %{optflags} %{build_cflags} -o touchboost touchboost.c
%{__cc} %{optflags} %{build_cflags} -o alert-slider alert-slider.c

%install
install -Dpm 0755 op9-slot %{buildroot}%{_bindir}/op9-slot
install -Dpm 0755 touchboost %{buildroot}%{_bindir}/touchboost
install -Dpm 0755 alert-slider %{buildroot}%{_bindir}/alert-slider

%files
%{_bindir}/op9-slot
%{_bindir}/touchboost
%{_bindir}/alert-slider

%changelog
* Mon Dec 21 2026 OnePlus 9 Pro Ultramarine port <op9@localhost> - 1-1
- Package the device helper tools
