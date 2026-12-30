Name:           win11-usb-maker
Version:        1.1.0
Release:        1%{?dist}
Summary:        Simple UEFI & Secure Boot Windows 11 Bootable USB Creator

License:        MIT
URL:            https://github.com/thedamartini-bit/win11-usb-maker
Source0:        %{name}-%{version}.tar.gz

BuildArch:      noarch

BuildRequires:  python3
BuildRequires:  desktop-file-utils
BuildRequires:  appstream

Requires:       python3
Requires:       python3-gobject
Requires:       gtk3
Requires:       parted
Requires:       dosfstools
Requires:       wimlib-utils
Requires:       ntfsprogs
Requires:       polkit
Requires:       util-linux
Requires:       systemd-udev
Requires:       hicolor-icon-theme
Recommends:     ntfs-3g

%description
A lightweight native desktop application for Fedora Linux to turn an official
Windows 11 ISO image into a UEFI and Secure Boot compatible bootable USB thumb
drive. Automatically verifies the ISO, hides internal system disks (including
Btrfs, LUKS, LVM, and zram devices), splits install.wim files over 4 GB via
wimlib, and cleanly flushes writes before declaring the USB drive safe to
remove.

%prep
%autosetup -n %{name}-%{version}

%build
# Pure Python application; nothing to compile.

%install
install -d -m 0755 %{buildroot}%{_bindir}
install -d -m 0755 %{buildroot}%{_datadir}/%{name}/win11_usb_maker
install -d -m 0755 %{buildroot}%{_datadir}/%{name}/data
install -d -m 0755 %{buildroot}%{_datadir}/applications
install -d -m 0755 %{buildroot}%{_datadir}/metainfo
install -d -m 0755 %{buildroot}%{_datadir}/icons/hicolor/scalable/apps
install -d -m 0755 %{buildroot}%{_datadir}/icons/hicolor/128x128/apps
install -d -m 0755 %{buildroot}%{_datadir}/polkit-1/actions

install -m 0644 win11_usb_maker/__init__.py %{buildroot}%{_datadir}/%{name}/win11_usb_maker/__init__.py
install -m 0644 win11_usb_maker/disks.py    %{buildroot}%{_datadir}/%{name}/win11_usb_maker/disks.py
install -m 0644 win11_usb_maker/app.py      %{buildroot}%{_datadir}/%{name}/win11_usb_maker/app.py
install -m 0755 win11_usb_maker/writer.py   %{buildroot}%{_datadir}/%{name}/win11_usb_maker/writer.py

install -m 0644 data/win11-usb-maker.svg    %{buildroot}%{_datadir}/%{name}/data/win11-usb-maker.svg
install -m 0644 data/win11-usb-maker.png    %{buildroot}%{_datadir}/%{name}/data/win11-usb-maker.png

install -m 0755 win11-usb-maker             %{buildroot}%{_bindir}/win11-usb-maker
install -m 0644 data/win11-usb-maker.desktop %{buildroot}%{_datadir}/applications/com.win11usbmaker.app.desktop
install -m 0644 data/com.win11usbmaker.app.metainfo.xml %{buildroot}%{_datadir}/metainfo/com.win11usbmaker.app.metainfo.xml
install -m 0644 data/win11-usb-maker.svg    %{buildroot}%{_datadir}/icons/hicolor/scalable/apps/win11-usb-maker.svg
install -m 0644 data/win11-usb-maker.png    %{buildroot}%{_datadir}/icons/hicolor/128x128/apps/win11-usb-maker.png
install -m 0644 data/com.win11usbmaker.policy %{buildroot}%{_datadir}/polkit-1/actions/com.win11usbmaker.policy

%check
%{__python3} -m unittest discover -s tests -v
desktop-file-validate %{buildroot}%{_datadir}/applications/com.win11usbmaker.app.desktop
appstreamcli validate --no-net %{buildroot}%{_datadir}/metainfo/com.win11usbmaker.app.metainfo.xml

%files
%doc README.md
%{_bindir}/win11-usb-maker
%{_datadir}/%{name}/
%{_datadir}/applications/com.win11usbmaker.app.desktop
%{_datadir}/metainfo/com.win11usbmaker.app.metainfo.xml
%{_datadir}/icons/hicolor/scalable/apps/win11-usb-maker.svg
%{_datadir}/icons/hicolor/128x128/apps/win11-usb-maker.png
%{_datadir}/polkit-1/actions/com.win11usbmaker.policy

%changelog
* Wed Dec 30 2026 Win11 USB Maker Contributors <noreply@localhost> - 1.1.0-1
- Add native Fedora Linux support, RPM packaging, Wayland/portal integration, and Btrfs/LUKS disk safety
