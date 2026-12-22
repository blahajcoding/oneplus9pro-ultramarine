"""GTK4 + libadwaita wizard GUI for the OnePlus 9 Pro Ultramarine Linux 45 installer."""

from __future__ import annotations

import dataclasses
import sys
import threading
from pathlib import Path
from typing import Any, Callable

from . import DEFAULT_DISTROBOX_NAME, DEFAULT_REPO
from .device import DeviceInfo, detect_device, reboot_to_bootloader
from .firmware import (
    FirmwareBundle,
    load_local_firmware,
    pull_firmware_via_adb,
    stage_firmware_tree,
)
from .flash import flash_device, test_boot
from .host import HostReport, detect_host
from .rootfs import (
    ReleaseInfo,
    build_rootfs_locally,
    convert_to_sparse,
    download_release_artifacts,
    fetch_releases,
    inject_tree_into_ext4,
    pack_boot_image,
)
from .runner import CancellationToken, CancelledError

try:
    import gi

    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")
    from gi.repository import Adw, Gio, GLib, Gtk
except (ImportError, ValueError) as _gi_err:  # pragma: no cover - GUI runtime check
    gi = None  # type: ignore[assignment]
    Adw = Gio = GLib = Gtk = None  # type: ignore[assignment]
    _GI_IMPORT_ERROR: Exception | None = _gi_err
else:
    _GI_IMPORT_ERROR = None


@dataclasses.dataclass
class InstallerState:
    work_dir: Path = dataclasses.field(default_factory=lambda: Path.home() / ".cache" / "op9-ultramarine-installer")
    host: HostReport | None = None
    device: DeviceInfo | None = None
    firmware_source: str = "adb"  # "adb" | "local"
    local_firmware_dir: Path | None = None
    rootfs_mode: str = "download"  # "download" | "build"
    releases: list[ReleaseInfo] = dataclasses.field(default_factory=list)
    selected_tag: str | None = None
    rootfs_size: str = "8G"
    custom_modules_dir: Path | None = None
    custom_kernel_image: Path | None = None
    custom_initramfs: Path | None = None
    target_slot: str = "a"
    prepared_boot_img: Path | None = None
    prepared_root_simg: Path | None = None


def _run_in_thread(
    fn: Callable[[], object],
    on_success: Callable[[object], None],
    on_error: Callable[[Exception], None],
) -> threading.Thread:
    def _worker() -> None:
        try:
            result = fn()
        except Exception as exc:
            GLib.idle_add(lambda e=exc: (on_error(e), False)[1])
        else:
            GLib.idle_add(lambda r=result: (on_success(r), False)[1])

    thread = threading.Thread(target=_worker, daemon=True)
    thread.start()
    return thread


def _status_icon(ok: bool, warning: bool = False) -> Gtk.Image:
    if ok:
        img = Gtk.Image.new_from_icon_name("emblem-ok-symbolic")
        img.add_css_class("success")
    elif warning:
        img = Gtk.Image.new_from_icon_name("dialog-warning-symbolic")
        img.add_css_class("warning")
    else:
        img = Gtk.Image.new_from_icon_name("dialog-error-symbolic")
        img.add_css_class("error")
    return img


def _plain_row(row_type: Any, **kwargs: Any) -> Any:
    """Create an Adw preference row that treats titles/subtitles as plain text.

    Adw rows interpret titles and subtitles as Pango markup by default, so an
    unescaped '&' makes the label render blank.
    """
    # Pass use-markup at construction so the title is never parsed as markup.
    return row_type(use_markup=False, **kwargs)


def _make_nav_page(title: str, content: Gtk.Widget, header_end: Gtk.Widget | None = None) -> Adw.NavigationPage:
    toolbar = Adw.ToolbarView()
    header = Adw.HeaderBar()
    if header_end is not None:
        header.pack_end(header_end)
    toolbar.add_top_bar(header)
    toolbar.set_content(content)
    return Adw.NavigationPage.new(toolbar, title)


_BaseWindow = Adw.ApplicationWindow if Adw is not None else object
_BaseApplication = Adw.Application if Adw is not None else object


class InstallerWindow(_BaseWindow):  # type: ignore[misc]  # pragma: no cover - requires display
    def __init__(self, app: Adw.Application) -> None:
        super().__init__(
            application=app,
            title="Ultramarine Linux 45 Installer",
            default_width=780,
            default_height=700,
        )
        self.state = InstallerState()
        self._cancel_token: CancellationToken | None = None
        self._busy = False

        self.nav = Adw.NavigationView()
        self.set_content(self.nav)

        self.welcome_page = self._build_welcome_page()
        self.device_page = self._build_device_page()
        self.rootfs_page = self._build_rootfs_page()
        self.execute_page = self._build_execute_page()

        self.nav.add(self.welcome_page)
        self._refresh_host()

    # ------------------------------------------------------------------
    # Page 1: Welcome & Host Check
    # ------------------------------------------------------------------
    def _build_welcome_page(self) -> Adw.NavigationPage:
        refresh_btn = Gtk.Button.new_from_icon_name("view-refresh-symbolic")
        refresh_btn.set_tooltip_text("Re-check host environment")
        refresh_btn.connect("clicked", lambda *_: self._refresh_host())

        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16)
        box.set_margin_top(16)
        box.set_margin_bottom(24)
        box.set_margin_start(24)
        box.set_margin_end(24)

        status = Adw.StatusPage(
            icon_name="phone-symbolic",
            title="Ultramarine Linux 45 for OnePlus 9 Pro",
            description=(
                "Install native Ultramarine Linux 45 (Fedora 45 aarch64) on lemonadep. "
                "Installing erases Android and userdata — back up persist, modem, and EFS first."
            ),
        )
        box.append(status)

        prefs = Adw.PreferencesPage()
        self.host_env_group = Adw.PreferencesGroup(title="Host Environment")
        self.os_row = _plain_row(Adw.ActionRow, title="Operating System", subtitle="Checking...")
        self.strategy_row = _plain_row(Adw.ActionRow, title="Local Rootfs Strategy", subtitle="Checking...")
        self.host_env_group.add(self.os_row)
        self.host_env_group.add(self.strategy_row)
        prefs.add(self.host_env_group)

        self.tools_group = Adw.PreferencesGroup(
            title="Host Tools",
            description="Required tools for flashing, boot packing, and optional local/Distrobox builds.",
        )
        self._tool_rows: list[Adw.ActionRow] = []
        prefs.add(self.tools_group)
        box.append(prefs)

        footer = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        footer.set_halign(Gtk.Align.END)
        self.welcome_next_btn = Gtk.Button(label="Continue")
        self.welcome_next_btn.add_css_class("suggested-action")
        self.welcome_next_btn.add_css_class("pill")
        self.welcome_next_btn.connect("clicked", lambda *_: self._open_device_page())
        footer.append(self.welcome_next_btn)
        box.append(footer)

        scroll.set_child(box)
        return _make_nav_page("Welcome", scroll, header_end=refresh_btn)

    def _refresh_host(self) -> None:
        host = detect_host()
        self.state.host = host
        self.os_row.set_subtitle(f"{host.os_info.pretty_name} ({host.arch})")
        self.strategy_row.set_subtitle(host.build_strategy_summary)

        for row in self._tool_rows:
            self.tools_group.remove(row)
        self._tool_rows.clear()

        display_tools = (
            ("adb", "Android Debug Bridge (ADB pull & reboot)", True),
            ("fastboot", "Fastboot (test boot & flashing)", True),
            ("img2simg", "Android sparse image converter", True),
            ("mkbootimg", "Android boot image packer", True),
            ("unpack_bootimg", "Vendor boot DTB extractor", True),
            ("zstd", "Zstandard decompressor for release rootfs", True),
            ("debugfs", "Rootless ext4 firmware injector (optional if pkexec/sudo available)", False),
            ("distrobox", f"Distrobox (spins up {DEFAULT_DISTROBOX_NAME} on non-Fedora)", False),
            ("podman", "Podman container runtime", False),
        )
        for name, desc, required in display_tools:
            status = host.tools.get(name)
            ok = bool(status and status.available)
            row = _plain_row(Adw.ActionRow,
                title=name,
                subtitle=(status.path if ok and status else f"Not found — {desc}"),
            )
            row.add_suffix(_status_icon(ok, warning=not required))
            self.tools_group.add(row)
            self._tool_rows.append(row)

    def _open_device_page(self) -> None:
        self.nav.push(self.device_page)
        self._refresh_device()

    # ------------------------------------------------------------------
    # Page 2: Device & Firmware
    # ------------------------------------------------------------------
    def _build_device_page(self) -> Adw.NavigationPage:
        refresh_btn = Gtk.Button.new_from_icon_name("view-refresh-symbolic")
        refresh_btn.set_tooltip_text("Re-scan ADB and fastboot devices")
        refresh_btn.connect("clicked", lambda *_: self._refresh_device())

        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16)
        box.set_margin_top(16)
        box.set_margin_bottom(24)
        box.set_margin_start(24)
        box.set_margin_end(24)

        prefs = Adw.PreferencesPage()

        dev_group = Adw.PreferencesGroup(
            title="Connected OnePlus 9 Pro",
            description="Connect your phone in rooted ADB mode (to pull firmware) or fastboot mode.",
        )
        self.dev_status_row = _plain_row(Adw.ActionRow, title="Device", subtitle="Scanning...")
        self.dev_boot_row = _plain_row(Adw.ActionRow, title="Bootloader & Slot", subtitle="—")
        self.dev_batt_row = _plain_row(Adw.ActionRow, title="Battery", subtitle="—")

        reboot_btn = Gtk.Button(label="Reboot to Bootloader")
        reboot_btn.set_valign(Gtk.Align.CENTER)
        reboot_btn.connect("clicked", lambda *_: self._on_reboot_bootloader())
        self.dev_status_row.add_suffix(reboot_btn)

        dev_group.add(self.dev_status_row)
        dev_group.add(self.dev_boot_row)
        dev_group.add(self.dev_batt_row)
        prefs.add(dev_group)

        fw_group = Adw.PreferencesGroup(
            title="Device Firmware &amp; Sensor Calibration",
            description=(
                "Releases never ship proprietary blobs. Pull them from rooted LineageOS/recovery "
                "over ADB or select a local firmware folder."
            ),
        )
        self.fw_source_row = _plain_row(Adw.ComboRow,
            title="Firmware Source",
            subtitle="Choose how to provide vendor_boot.img, DSP/modem/GPU/Wi-Fi blobs, and persist registry",
        )
        self.fw_source_row.set_model(
            Gtk.StringList.new(["Pull from connected phone (ADB)", "Local firmware folder"])
        )
        self.fw_source_row.connect("notify::selected", self._on_fw_source_changed)
        fw_group.add(self.fw_source_row)

        self.fw_folder_row = _plain_row(Adw.ActionRow,
            title="Local Firmware Folder",
            subtitle="Not selected",
        )
        fw_pick_btn = Gtk.Button(label="Choose Folder…")
        fw_pick_btn.set_valign(Gtk.Align.CENTER)
        fw_pick_btn.connect("clicked", lambda *_: self._pick_folder("Select Firmware Folder", self._set_local_firmware_dir))
        self.fw_folder_row.add_suffix(fw_pick_btn)
        self.fw_folder_row.set_visible(False)
        fw_group.add(self.fw_folder_row)

        self.fw_validation_row = _plain_row(Adw.ActionRow,
            title="Status",
            subtitle="Ready to pull firmware over ADB during preparation.",
        )
        fw_group.add(self.fw_validation_row)
        prefs.add(fw_group)
        box.append(prefs)

        footer = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        footer.set_halign(Gtk.Align.END)
        next_btn = Gtk.Button(label="Continue")
        next_btn.add_css_class("suggested-action")
        next_btn.add_css_class("pill")
        next_btn.connect("clicked", lambda *_: self._open_rootfs_page())
        footer.append(next_btn)
        box.append(footer)

        scroll.set_child(box)
        return _make_nav_page("Device & Firmware", scroll, header_end=refresh_btn)

    def _refresh_device(self) -> None:
        self.dev_status_row.set_subtitle("Scanning ADB and fastboot…")

        def _done(dev: object) -> None:
            assert isinstance(dev, DeviceInfo)
            self.state.device = dev
            if not dev.connected:
                self.dev_status_row.set_subtitle("No device detected")
                self.dev_boot_row.set_subtitle("Connect phone via USB with ADB or in fastboot mode")
                self.dev_batt_row.set_subtitle("—")
                return
            tag = "OnePlus 9 Pro (lemonadep)" if dev.is_lemonadep else f"Unrecognized ({dev.product})"
            self.dev_status_row.set_subtitle(f"{dev.serial} — {dev.mode.upper()} — {tag}")
            unlocked_str = "Unlocked" if dev.unlocked else ("LOCKED" if dev.unlocked is False else "Unknown")
            slot_str = dev.current_slot or "a"
            self.state.target_slot = slot_str
            self.dev_boot_row.set_subtitle(f"Bootloader: {unlocked_str} · Active slot: {slot_str}")
            if dev.battery_level is not None:
                self.dev_batt_row.set_subtitle(f"{dev.battery_level}%")
            elif dev.battery_soc_ok is not None:
                self.dev_batt_row.set_subtitle("OK" if dev.battery_soc_ok else "LOW")
            else:
                self.dev_batt_row.set_subtitle("Unknown")

        _run_in_thread(
            detect_device,
            _done,
            lambda err: self.dev_status_row.set_subtitle(f"Detection failed: {err}"),
        )

    def _on_reboot_bootloader(self) -> None:
        self.dev_status_row.set_subtitle("Rebooting device to bootloader…")
        _run_in_thread(
            lambda: reboot_to_bootloader(serial=self.state.device.serial if self.state.device else None),
            lambda _: self._refresh_device(),
            lambda err: self.dev_status_row.set_subtitle(f"Reboot failed: {err}"),
        )

    def _on_fw_source_changed(self, combo: Adw.ComboRow, _pspec: object) -> None:
        is_local = combo.get_selected() == 1
        self.state.firmware_source = "local" if is_local else "adb"
        self.fw_folder_row.set_visible(is_local)
        if not is_local:
            self.fw_validation_row.set_subtitle("Will pull vendor_boot, firmware, Wi-Fi blobs, and persist over ADB.")
        elif self.state.local_firmware_dir:
            self._set_local_firmware_dir(self.state.local_firmware_dir)
        else:
            self.fw_validation_row.set_subtitle("Select a folder containing vendor_boot.img, firmware/, image/, and wifi/.")

    def _set_local_firmware_dir(self, path: Path) -> None:
        self.state.local_firmware_dir = path
        self.fw_folder_row.set_subtitle(str(path))
        try:
            load_local_firmware(path)
        except Exception as exc:
            self.fw_validation_row.set_subtitle(f"Incomplete: {exc}")
        else:
            self.fw_validation_row.set_subtitle("Valid local firmware bundle detected.")

    def _open_rootfs_page(self) -> None:
        self.nav.push(self.rootfs_page)
        self._update_build_strategy_row()
        if not self.state.releases:
            self._refresh_releases()

    # ------------------------------------------------------------------
    # Page 3: Rootfs Source (Download vs Build Locally)
    # ------------------------------------------------------------------
    def _build_rootfs_page(self) -> Adw.NavigationPage:
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16)
        box.set_margin_top(16)
        box.set_margin_bottom(24)
        box.set_margin_start(24)
        box.set_margin_end(24)

        prefs = Adw.PreferencesPage()

        mode_group = Adw.PreferencesGroup(
            title="Ultramarine Linux 45 Root Filesystem",
            description="Download a prebuilt release image or build a fresh rootfs locally.",
        )
        self.rootfs_mode_row = _plain_row(Adw.ComboRow, title="Rootfs Source")
        self.rootfs_mode_row.set_model(
            Gtk.StringList.new(["Download from GitHub Releases", "Build locally (native or Distrobox)"])
        )
        self.rootfs_mode_row.connect("notify::selected", self._on_rootfs_mode_changed)
        mode_group.add(self.rootfs_mode_row)
        prefs.add(mode_group)

        # Download options group
        self.download_group = Adw.PreferencesGroup(
            title="GitHub Release",
            description=f"Repository: {DEFAULT_REPO}",
        )
        self.release_combo = _plain_row(Adw.ComboRow, title="Release Tag", subtitle="Auto-selects latest release")
        self.release_combo.set_model(Gtk.StringList.new(["Latest release"]))
        self.release_combo.connect("notify::selected", self._on_release_selected)
        refresh_rel_btn = Gtk.Button.new_from_icon_name("view-refresh-symbolic")
        refresh_rel_btn.set_valign(Gtk.Align.CENTER)
        refresh_rel_btn.set_tooltip_text("Refresh GitHub Releases")
        refresh_rel_btn.connect("clicked", lambda *_: self._refresh_releases())
        self.release_combo.add_suffix(refresh_rel_btn)
        self.download_group.add(self.release_combo)
        prefs.add(self.download_group)

        # Local build options group
        self.build_group = Adw.PreferencesGroup(
            title="Local Build Settings",
            description="Uses scripts/build-rootfs.sh natively on Fedora/Ultramarine or inside Distrobox on other distros.",
        )
        self.build_env_row = _plain_row(Adw.ActionRow, title="Build Environment", subtitle="Checking…")
        self.build_group.add(self.build_env_row)

        self.size_combo = _plain_row(Adw.ComboRow, title="Rootfs Image Size")
        self.size_combo.set_model(Gtk.StringList.new(["8G", "10G", "12G", "16G"]))
        self.size_combo.connect("notify::selected", self._on_size_selected)
        self.build_group.add(self.size_combo)

        self.modules_row = _plain_row(Adw.ActionRow,
            title="Custom Kernel Modules (optional)",
            subtitle="Leave empty to use release modules",
        )
        mod_btn = Gtk.Button(label="Choose Folder…")
        mod_btn.set_valign(Gtk.Align.CENTER)
        mod_btn.connect("clicked", lambda *_: self._pick_folder("Select lib/modules Folder", self._set_modules_dir))
        self.modules_row.add_suffix(mod_btn)
        self.build_group.add(self.modules_row)

        self.kernel_row = _plain_row(Adw.ActionRow,
            title="Custom Kernel Image (optional)",
            subtitle="Leave empty to fetch Image from latest release",
        )
        k_btn = Gtk.Button(label="Choose File…")
        k_btn.set_valign(Gtk.Align.CENTER)
        k_btn.connect("clicked", lambda *_: self._pick_file("Select Kernel Image", self._set_kernel_image))
        self.kernel_row.add_suffix(k_btn)
        self.build_group.add(self.kernel_row)

        self.initramfs_row = _plain_row(Adw.ActionRow,
            title="Custom initramfs.gz (optional)",
            subtitle="Leave empty to fetch initramfs.gz from latest release",
        )
        i_btn = Gtk.Button(label="Choose File…")
        i_btn.set_valign(Gtk.Align.CENTER)
        i_btn.connect("clicked", lambda *_: self._pick_file("Select initramfs.gz", self._set_initramfs))
        self.initramfs_row.add_suffix(i_btn)
        self.build_group.add(self.initramfs_row)

        self.build_group.set_visible(False)
        prefs.add(self.build_group)

        box.append(prefs)

        footer = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        footer.set_halign(Gtk.Align.END)
        next_btn = Gtk.Button(label="Continue to Build & Flash")
        next_btn.add_css_class("suggested-action")
        next_btn.add_css_class("pill")
        next_btn.connect("clicked", lambda *_: self.nav.push(self.execute_page))
        footer.append(next_btn)
        box.append(footer)

        scroll.set_child(box)
        return _make_nav_page("Rootfs Source", scroll)

    def _update_build_strategy_row(self) -> None:
        host = self.state.host or detect_host()
        self.build_env_row.set_subtitle(host.build_strategy_summary)

    def _on_rootfs_mode_changed(self, combo: Adw.ComboRow, _pspec: object) -> None:
        is_build = combo.get_selected() == 1
        self.state.rootfs_mode = "build" if is_build else "download"
        self.download_group.set_visible(not is_build)
        self.build_group.set_visible(is_build)

    def _on_size_selected(self, combo: Adw.ComboRow, _pspec: object) -> None:
        sizes = ("8G", "10G", "12G", "16G")
        idx = combo.get_selected()
        if 0 <= idx < len(sizes):
            self.state.rootfs_size = sizes[idx]

    def _on_release_selected(self, combo: Adw.ComboRow, _pspec: object) -> None:
        idx = combo.get_selected()
        if idx == 0 or not self.state.releases:
            self.state.selected_tag = None
        elif 1 <= idx <= len(self.state.releases):
            self.state.selected_tag = self.state.releases[idx - 1].tag_name

    def _refresh_releases(self) -> None:
        self.release_combo.set_subtitle("Fetching releases from GitHub…")

        def _done(rels: object) -> None:
            assert isinstance(rels, list)
            self.state.releases = rels
            labels = ["Latest release"] + [f"{r.tag_name} — {r.name}" for r in rels]
            self.release_combo.set_model(Gtk.StringList.new(labels))
            self.release_combo.set_subtitle(
                f"Found {len(rels)} release(s)" if rels else "No releases published yet — use Build locally"
            )

        _run_in_thread(
            lambda: fetch_releases(DEFAULT_REPO),
            _done,
            lambda err: self.release_combo.set_subtitle(f"Could not fetch releases: {err}"),
        )

    def _set_modules_dir(self, path: Path) -> None:
        self.state.custom_modules_dir = path
        self.modules_row.set_subtitle(str(path))

    def _set_kernel_image(self, path: Path) -> None:
        self.state.custom_kernel_image = path
        self.kernel_row.set_subtitle(str(path))

    def _set_initramfs(self, path: Path) -> None:
        self.state.custom_initramfs = path
        self.initramfs_row.set_subtitle(str(path))

    # ------------------------------------------------------------------
    # Page 4: Build, Assemble & Flash
    # ------------------------------------------------------------------
    def _build_execute_page(self) -> Adw.NavigationPage:
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16)
        box.set_margin_top(16)
        box.set_margin_bottom(24)
        box.set_margin_start(24)
        box.set_margin_end(24)

        self.progress_bar = Gtk.ProgressBar()
        self.progress_bar.set_show_text(True)
        self.progress_bar.set_text("Ready to prepare images")
        box.append(self.progress_bar)

        steps_group = Adw.PreferencesGroup(title="Installation Steps")
        self.step_rows: dict[str, Adw.ActionRow] = {}
        self.step_icons: dict[str, Gtk.Image] = {}
        for key, label in (
            ("firmware", "1. Acquire & squash device firmware"),
            ("rootfs", "2. Download or build Ultramarine 45 rootfs"),
            ("inject", "3. Inject firmware & sensor calibration into root.img"),
            ("pack", "4. Pack op9-boot.img & convert root.simg"),
            ("flash", "5. Test boot or flash to OnePlus 9 Pro"),
        ):
            row = _plain_row(Adw.ActionRow, title=label, subtitle="Pending")
            icon = Gtk.Image.new_from_icon_name("content-loading-symbolic")
            row.add_suffix(icon)
            steps_group.add(row)
            self.step_rows[key] = row
            self.step_icons[key] = icon
        box.append(steps_group)

        self.log_buffer = Gtk.TextBuffer()
        self.log_view = Gtk.TextView.new_with_buffer(self.log_buffer)
        self.log_view.set_editable(False)
        self.log_view.set_cursor_visible(False)
        self.log_view.set_monospace(True)
        self.log_view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)

        log_scroll = Gtk.ScrolledWindow()
        log_scroll.set_min_content_height(220)
        log_scroll.set_child(self.log_view)

        expander = Gtk.Expander(label="Live output log")
        expander.set_expanded(True)
        expander.set_child(log_scroll)
        box.append(expander)

        actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        actions.set_halign(Gtk.Align.END)

        self.cancel_btn = Gtk.Button(label="Cancel")
        self.cancel_btn.set_sensitive(False)
        self.cancel_btn.connect("clicked", lambda *_: self._cancel_active())

        self.prepare_btn = Gtk.Button(label="Build & Prepare")
        self.prepare_btn.add_css_class("suggested-action")
        self.prepare_btn.connect("clicked", lambda *_: self._start_prepare())

        self.test_boot_btn = Gtk.Button(label="Test Boot (fastboot boot)")
        self.test_boot_btn.set_sensitive(False)
        self.test_boot_btn.connect("clicked", lambda *_: self._start_test_boot())

        self.flash_btn = Gtk.Button(label="Flash to Phone")
        self.flash_btn.add_css_class("destructive-action")
        self.flash_btn.set_sensitive(False)
        self.flash_btn.connect("clicked", lambda *_: self._confirm_and_flash())

        for btn in (self.cancel_btn, self.prepare_btn, self.test_boot_btn, self.flash_btn):
            actions.append(btn)
        box.append(actions)

        scroll.set_child(box)
        return _make_nav_page("Build & Flash", scroll)

    def _append_log(self, line: str) -> None:
        def _ui() -> bool:
            end = self.log_buffer.get_end_iter()
            self.log_buffer.insert(end, line + "\n")
            mark = self.log_buffer.create_mark(None, self.log_buffer.get_end_iter(), False)
            self.log_view.scroll_to_mark(mark, 0.0, False, 0.0, 0.0)
            return False

        GLib.idle_add(_ui)

    def _set_progress(self, frac: float | None, text: str) -> None:
        def _ui() -> bool:
            if frac is None:
                self.progress_bar.pulse()
            else:
                self.progress_bar.set_fraction(max(0.0, min(1.0, frac)))
            self.progress_bar.set_text(text)
            return False

        GLib.idle_add(_ui)

    def _set_step(self, key: str, subtitle: str, state: str = "running") -> None:
        def _ui() -> bool:
            self.step_rows[key].set_subtitle(subtitle)
            icon = self.step_icons[key]
            for cls in ("success", "warning", "error"):
                icon.remove_css_class(cls)
            if state == "done":
                icon.set_from_icon_name("emblem-ok-symbolic")
                icon.add_css_class("success")
            elif state == "error":
                icon.set_from_icon_name("dialog-error-symbolic")
                icon.add_css_class("error")
            else:
                icon.set_from_icon_name("emblem-synchronizing-symbolic")
            return False

        GLib.idle_add(_ui)

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        self.cancel_btn.set_sensitive(busy)
        self.prepare_btn.set_sensitive(not busy)
        has_images = bool(self.state.prepared_boot_img and self.state.prepared_root_simg)
        self.test_boot_btn.set_sensitive((not busy) and has_images)
        self.flash_btn.set_sensitive((not busy) and has_images)

    def _cancel_active(self) -> None:
        if self._cancel_token is not None:
            self._append_log("Cancelling operation…")
            self._cancel_token.cancel()

    def _start_prepare(self) -> None:
        self._cancel_token = CancellationToken()
        self._set_busy(True)
        token = self._cancel_token

        def _work() -> tuple[Path, Path]:
            work = self.state.work_dir
            work.mkdir(parents=True, exist_ok=True)

            # Step 1: Firmware
            self._set_step("firmware", "Acquiring firmware…")
            self._set_progress(0.1, "Acquiring device firmware")
            if self.state.firmware_source == "local":
                if not self.state.local_firmware_dir:
                    raise RuntimeError("No local firmware folder selected")
                bundle: FirmwareBundle = load_local_firmware(
                    self.state.local_firmware_dir,
                    extract_dir=work / "fw-extract",
                    log=self._append_log,
                    cancel=token,
                )
            else:
                bundle = pull_firmware_via_adb(
                    work / "firmware-dump",
                    serial=self.state.device.serial if self.state.device else None,
                    slot=self.state.target_slot,
                    log=self._append_log,
                    cancel=token,
                )
            stage = stage_firmware_tree(
                bundle,
                work / "fw-stage",
                log=self._append_log,
                cancel=token,
            )
            self._set_step("firmware", "Firmware squashed and staged", "done")

            # Step 2: Rootfs
            self._set_step("rootfs", f"Running {self.state.rootfs_mode} mode…")
            self._set_progress(0.35, "Obtaining Ultramarine 45 rootfs")
            if self.state.rootfs_mode == "download":
                artifacts = download_release_artifacts(
                    work / "release",
                    repo=DEFAULT_REPO,
                    tag=self.state.selected_tag,
                    include_rootfs=True,
                    log=self._append_log,
                    progress=self._set_progress,
                    cancel=token,
                )
                assert artifacts.root_img is not None
                kernel_img = artifacts.kernel_image
                initramfs_gz = artifacts.initramfs_gz
                root_img = artifacts.root_img
            else:
                kernel_img = self.state.custom_kernel_image
                initramfs_gz = self.state.custom_initramfs
                if kernel_img is None or initramfs_gz is None:
                    artifacts = download_release_artifacts(
                        work / "release",
                        repo=DEFAULT_REPO,
                        tag=self.state.selected_tag,
                        include_rootfs=False,
                        include_modules=self.state.custom_modules_dir is None,
                        log=self._append_log,
                        progress=self._set_progress,
                        cancel=token,
                    )
                    kernel_img = kernel_img or artifacts.kernel_image
                    initramfs_gz = initramfs_gz or artifacts.initramfs_gz
                root_img = build_rootfs_locally(
                    work / "rootfs-build",
                    modules_dir=self.state.custom_modules_dir,
                    rootfs_size=self.state.rootfs_size,
                    use_distrobox="auto",
                    log=self._append_log,
                    cancel=token,
                )
            self._set_step("rootfs", f"Rootfs ready: {root_img.name}", "done")

            # Step 3: Inject
            self._set_step("inject", "Injecting firmware into root.img…")
            self._set_progress(0.75, "Injecting firmware into ext4 image")
            inject_tree_into_ext4(root_img, stage, method="auto", log=self._append_log, cancel=token)
            self._set_step("inject", "Firmware and sensor calibration injected", "done")

            # Step 4: Pack boot.img & root.simg
            self._set_step("pack", "Packing op9-boot.img and converting root.simg…")
            self._set_progress(0.9, "Packing boot.img and sparse root.simg")
            boot_out = pack_boot_image(
                bundle.vendor_boot_img,
                kernel_img,
                initramfs_gz,
                work / "op9-boot.img",
                log=self._append_log,
                cancel=token,
            )
            simg_out = convert_to_sparse(root_img, work / "root.simg", log=self._append_log, cancel=token)
            self._set_step("pack", f"Ready: {boot_out.name}, {simg_out.name}", "done")
            self._set_progress(1.0, "Images ready — run Test Boot or Flash to Phone")
            return boot_out, simg_out

        def _done(result: object) -> None:
            boot_out, simg_out = result  # type: ignore[misc]
            self.state.prepared_boot_img = boot_out
            self.state.prepared_root_simg = simg_out
            self._set_busy(False)

        def _err(exc: Exception) -> None:
            msg = "Cancelled" if isinstance(exc, CancelledError) else f"Failed: {exc}"
            self._append_log(msg)
            self._set_progress(0.0, msg)
            self._set_busy(False)

        _run_in_thread(_work, _done, _err)

    def _start_test_boot(self) -> None:
        assert self.state.prepared_boot_img is not None
        self._cancel_token = CancellationToken()
        self._set_busy(True)
        self._set_step("flash", "Running fastboot boot (non-destructive)…")
        boot_img = self.state.prepared_boot_img
        serial = self.state.device.serial if self.state.device else None
        token = self._cancel_token

        _run_in_thread(
            lambda: test_boot(boot_img, serial=serial, log=self._append_log, cancel=token),
            lambda _: (
                self._set_step("flash", "Test boot sent — check USB 172.16.42.1", "done"),
                self._set_busy(False),
            ),
            lambda err: (
                self._append_log(f"Test boot failed: {err}"),
                self._set_step("flash", f"Test boot failed: {err}", "error"),
                self._set_busy(False),
            ),
        )

    def _confirm_and_flash(self) -> None:
        dialog = Adw.AlertDialog.new(
            "Erase Android and Flash Ultramarine Linux 45?",
            (
                "This will permanently erase the userdata partition (all Android apps and data) "
                f"and flash boot_{self.state.target_slot} on your OnePlus 9 Pro. "
                "Make sure you have backed up persist, modem, and EFS partitions."
            ),
        )
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("flash", "Erase & Flash")
        dialog.set_response_appearance("flash", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_default_response("cancel")
        dialog.set_close_response("cancel")
        dialog.connect("response", self._on_flash_dialog_response)
        dialog.present(self)

    def _on_flash_dialog_response(self, _dialog: Adw.AlertDialog, response: str) -> None:
        if response != "flash":
            return
        assert self.state.prepared_boot_img is not None
        assert self.state.prepared_root_simg is not None
        self._cancel_token = CancellationToken()
        self._set_busy(True)
        self._set_step("flash", f"Flashing userdata and boot_{self.state.target_slot}…")
        self._set_progress(None, "Flashing OnePlus 9 Pro…")
        token = self._cancel_token
        boot_img = self.state.prepared_boot_img
        root_simg = self.state.prepared_root_simg
        slot = self.state.target_slot
        serial = self.state.device.serial if self.state.device else None

        _run_in_thread(
            lambda: flash_device(
                boot_img,
                root_simg,
                slot=slot,
                serial=serial,
                confirmed=True,
                log=self._append_log,
                cancel=token,
            ),
            lambda _: (
                self._set_step("flash", "Flashed and rebooting into Ultramarine Linux 45!", "done"),
                self._set_progress(1.0, "Flash complete"),
                self._set_busy(False),
            ),
            lambda err: (
                self._append_log(f"Flash failed: {err}"),
                self._set_step("flash", f"Flash failed: {err}", "error"),
                self._set_progress(0.0, f"Flash failed: {err}"),
                self._set_busy(False),
            ),
        )

    # ------------------------------------------------------------------
    # File / Folder Dialog helpers
    # ------------------------------------------------------------------
    def _pick_folder(self, title: str, callback: Callable[[Path], None]) -> None:
        dialog = Gtk.FileDialog(title=title)

        def _on_done(src: Gtk.FileDialog, res: Gio.AsyncResult) -> None:
            try:
                folder = src.select_folder_finish(res)
            except GLib.Error:
                return
            if folder and folder.get_path():
                callback(Path(folder.get_path()))

        dialog.select_folder(self, None, _on_done)

    def _pick_file(self, title: str, callback: Callable[[Path], None]) -> None:
        dialog = Gtk.FileDialog(title=title)

        def _on_done(src: Gtk.FileDialog, res: Gio.AsyncResult) -> None:
            try:
                file_obj = src.open_finish(res)
            except GLib.Error:
                return
            if file_obj and file_obj.get_path():
                callback(Path(file_obj.get_path()))

        dialog.open(self, None, _on_done)


class InstallerApplication(_BaseApplication):  # type: ignore[misc]  # pragma: no cover - requires display
    def __init__(self) -> None:
        super().__init__(
            application_id="org.ultramarine.OnePlus9ProInstaller",
            flags=Gio.ApplicationFlags.DEFAULT_FLAGS,
        )

    def do_activate(self) -> None:
        win = self.props.active_window
        if win is None:
            win = InstallerWindow(self)
        win.present()


def main(argv: list[str] | None = None) -> int:
    if _GI_IMPORT_ERROR is not None:
        print(
            "GTK4 / libadwaita (PyGObject) is not available in this Python environment.\n"
            f"Details: {_GI_IMPORT_ERROR}\n"
            "Install python3-gobject, gtk4, and libadwaita (or use 'op9-installer-cli').",
            file=sys.stderr,
        )
        return 1
    app = InstallerApplication()
    return int(app.run(argv if argv is not None else sys.argv))


if __name__ == "__main__":
    raise SystemExit(main())
