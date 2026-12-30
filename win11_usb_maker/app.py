#!/usr/bin/python3
"""Native GTK 3 desktop application for creating bootable Windows 11 USB sticks on Fedora & Linux."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import threading
from pathlib import Path

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("GdkPixbuf", "2.0")
from gi.repository import Gdk, GdkPixbuf, Gio, GLib, Gtk, Pango  # noqa: E402

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from win11_usb_maker import (  # noqa: E402
    APP_ID,
    APP_NAME,
    __version__,
    format_install_hint,
    get_distro_name,
    is_wayland_session,
)
from win11_usb_maker.disks import UsbDrive, format_bytes, list_usb_drives  # noqa: E402


APP_CSS = b"""
.win11-title {
    font-size: 16pt;
    font-weight: 700;
}
.win11-subtitle {
    font-size: 9.5pt;
    opacity: 0.72;
}
.win11-field-label {
    font-weight: 600;
    font-size: 10pt;
}
.win11-hint {
    font-size: 8.8pt;
    opacity: 0.75;
}
.win11-warning {
    font-size: 8.8pt;
    color: #d97706;
}
.win11-primary-btn {
    font-weight: 700;
    font-size: 10.5pt;
    padding: 10px 18px;
}
.win11-status-stage {
    font-weight: 600;
    font-size: 9.8pt;
}
.win11-log-view {
    font-family: monospace;
    font-size: 8.5pt;
}
"""


def _find_icon_path() -> str | None:
    here = Path(__file__).resolve().parent.parent
    candidates = [
        here / "data" / "win11-usb-maker.png",
        here / "data" / "win11-usb-maker.svg",
        Path("/usr/share/icons/hicolor/128x128/apps/win11-usb-maker.png"),
        Path("/usr/share/icons/hicolor/scalable/apps/win11-usb-maker.svg"),
        Path("/usr/share/win11-usb-maker/data/win11-usb-maker.png"),
        Path("/usr/share/win11-usb-maker/data/win11-usb-maker.svg"),
        Path("/usr/local/share/icons/hicolor/128x128/apps/win11-usb-maker.png"),
        Path("/usr/local/share/icons/hicolor/scalable/apps/win11-usb-maker.svg"),
        Path("/usr/local/share/win11-usb-maker/data/win11-usb-maker.png"),
    ]
    for path in candidates:
        if path.is_file():
            return str(path)
    return None


def _find_writer_script() -> str:
    return str(Path(__file__).resolve().parent / "writer.py")


class Win11UsbWindow(Gtk.ApplicationWindow):
    def __init__(self, app: Gtk.Application, initial_iso: str | None = None) -> None:
        super().__init__(application=app, title=APP_NAME)
        self.set_default_size(500, -1)
        self.set_resizable(False)
        if not is_wayland_session():
            self.set_position(Gtk.WindowPosition.CENTER)

        self._selected_iso: str | None = None
        self._selected_iso_size: int = 0
        self._last_iso_dir: str | None = (
            str(Path.home() / "Downloads") if (Path.home() / "Downloads").is_dir() else str(Path.home())
        )
        self._drives: list[UsbDrive] = []
        self._worker_proc: subprocess.Popen[str] | None = None
        self._is_running: bool = False
        self._cancelling: bool = False
        self._poll_source_id: int | None = None

        self._load_css()
        self._load_window_icon()
        self._build_ui()

        self.connect("delete-event", self._on_delete_event)

        if initial_iso and os.path.isfile(initial_iso):
            self._set_selected_iso(os.path.abspath(initial_iso))

        # Initial drive scan + gentle auto-refresh when idle
        self._refresh_drives(preserve_selection=False)
        self._poll_source_id = GLib.timeout_add(2500, self._on_auto_refresh_tick)

    def _load_css(self) -> None:
        provider = Gtk.CssProvider()
        provider.load_from_data(APP_CSS)
        screen = Gdk.Screen.get_default()
        if screen is not None:
            Gtk.StyleContext.add_provider_for_screen(
                screen,
                provider,
                Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION,
            )

    def _load_window_icon(self) -> None:
        self.set_icon_name("win11-usb-maker")
        icon_path = _find_icon_path()
        if icon_path:
            try:
                pixbuf = GdkPixbuf.Pixbuf.new_from_file_at_scale(icon_path, 64, 64, True)
                self.set_icon(pixbuf)
            except GLib.Error:
                pass

    def _build_ui(self) -> None:
        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16)
        root.set_border_width(22)
        self.add(root)

        # --- Header ---
        header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=14)
        icon_path = _find_icon_path()
        if icon_path:
            try:
                pix = GdkPixbuf.Pixbuf.new_from_file_at_scale(icon_path, 48, 48, True)
                header.pack_start(Gtk.Image.new_from_pixbuf(pix), False, False, 0)
            except GLib.Error:
                header.pack_start(
                    Gtk.Image.new_from_icon_name("drive-removable-media-usb", Gtk.IconSize.DIALOG),
                    False,
                    False,
                    0,
                )
        else:
            header.pack_start(
                Gtk.Image.new_from_icon_name("drive-removable-media-usb", Gtk.IconSize.DIALOG),
                False,
                False,
                0,
            )

        title_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        title_box.set_valign(Gtk.Align.CENTER)
        title_lbl = Gtk.Label(label=APP_NAME, xalign=0)
        title_lbl.get_style_context().add_class("win11-title")
        subtitle_lbl = Gtk.Label(
            label="Turn a Windows 11 ISO image into a bootable USB drive",
            xalign=0,
        )
        subtitle_lbl.get_style_context().add_class("win11-subtitle")
        title_box.pack_start(title_lbl, False, False, 0)
        title_box.pack_start(subtitle_lbl, False, False, 0)
        header.pack_start(title_box, True, True, 0)
        root.pack_start(header, False, False, 0)

        root.pack_start(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL), False, False, 0)

        # --- Field 1: Windows 11 ISO (uses XDG Desktop Portal via FileChooserNative) ---
        iso_section = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        iso_lbl = Gtk.Label(label="1. Windows 11 ISO Image", xalign=0)
        iso_lbl.get_style_context().add_class("win11-field-label")
        iso_section.pack_start(iso_lbl, False, False, 0)

        self._iso_btn = Gtk.Button()
        iso_btn_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        iso_btn_box.pack_start(
            Gtk.Image.new_from_icon_name("document-open-symbolic", Gtk.IconSize.BUTTON),
            False,
            False,
            0,
        )
        self._iso_btn_lbl = Gtk.Label(label="Choose Windows 11 ISO Image…", xalign=0)
        self._iso_btn_lbl.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
        iso_btn_box.pack_start(self._iso_btn_lbl, True, True, 0)
        self._iso_btn.add(iso_btn_box)
        self._iso_btn.connect("clicked", self._on_choose_iso_clicked)
        iso_section.pack_start(self._iso_btn, False, False, 0)

        self._iso_info_lbl = Gtk.Label(
            label="Choose the Windows 11 .iso file you downloaded from Microsoft.",
            xalign=0,
        )
        self._iso_info_lbl.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
        self._iso_info_lbl.get_style_context().add_class("win11-hint")
        iso_section.pack_start(self._iso_info_lbl, False, False, 0)
        root.pack_start(iso_section, False, False, 0)

        # --- Field 2: USB Thumb Drive ---
        usb_section = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        usb_lbl = Gtk.Label(label="2. USB Thumb Drive", xalign=0)
        usb_lbl.get_style_context().add_class("win11-field-label")
        usb_section.pack_start(usb_lbl, False, False, 0)

        usb_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self._usb_combo = Gtk.ComboBoxText()
        self._usb_combo.set_hexpand(True)
        self._usb_combo.connect("changed", self._on_usb_changed)
        usb_row.pack_start(self._usb_combo, True, True, 0)

        self._refresh_btn = Gtk.Button.new_from_icon_name("view-refresh-symbolic", Gtk.IconSize.BUTTON)
        self._refresh_btn.set_tooltip_text("Refresh USB drives")
        self._refresh_btn.connect("clicked", lambda _btn: self._refresh_drives(preserve_selection=True))
        usb_row.pack_start(self._refresh_btn, False, False, 0)
        usb_section.pack_start(usb_row, False, False, 0)

        self._usb_info_lbl = Gtk.Label(
            label="Plug in an 8 GB+ USB thumb drive. System disks are hidden for safety.",
            xalign=0,
        )
        self._usb_info_lbl.set_line_wrap(True)
        self._usb_info_lbl.set_max_width_chars(56)
        self._usb_info_lbl.get_style_context().add_class("win11-hint")
        usb_section.pack_start(self._usb_info_lbl, False, False, 0)
        root.pack_start(usb_section, False, False, 0)

        # --- Action Button ---
        self._action_btn = Gtk.Button(label="Make Bootable Windows USB")
        self._action_btn.get_style_context().add_class("suggested-action")
        self._action_btn.get_style_context().add_class("win11-primary-btn")
        self._action_btn.set_sensitive(False)
        self._action_btn.connect("clicked", self._on_action_clicked)
        root.pack_start(self._action_btn, False, False, 4)

        # --- Progress Panel (shown while working / after completion) ---
        self._progress_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self._progress_box.set_no_show_all(True)

        self._stage_lbl = Gtk.Label(label="", xalign=0)
        self._stage_lbl.get_style_context().add_class("win11-status-stage")
        self._progress_box.pack_start(self._stage_lbl, False, False, 0)

        self._progress_bar = Gtk.ProgressBar()
        self._progress_bar.set_show_text(True)
        self._progress_box.pack_start(self._progress_bar, False, False, 0)

        self._detail_lbl = Gtk.Label(label="", xalign=0)
        self._detail_lbl.set_ellipsize(Pango.EllipsizeMode.END)
        self._detail_lbl.get_style_context().add_class("win11-hint")
        self._progress_box.pack_start(self._detail_lbl, False, False, 0)

        self._log_expander = Gtk.Expander(label="Details")
        scroll = Gtk.ScrolledWindow()
        scroll.set_min_content_height(110)
        scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        self._log_view = Gtk.TextView()
        self._log_view.set_editable(False)
        self._log_view.set_cursor_visible(False)
        self._log_view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        self._log_view.get_style_context().add_class("win11-log-view")
        self._log_buf = self._log_view.get_buffer()
        scroll.add(self._log_view)
        self._log_expander.add(scroll)
        self._progress_box.pack_start(self._log_expander, False, False, 0)

        root.pack_start(self._progress_box, False, False, 0)

    def _selected_drive(self) -> UsbDrive | None:
        idx = self._usb_combo.get_active()
        if idx < 0 or idx >= len(self._drives):
            return None
        return self._drives[idx]

    def _on_auto_refresh_tick(self) -> bool:
        if not self._is_running:
            self._refresh_drives(preserve_selection=True, only_if_changed=True)
        return True

    def _refresh_drives(self, preserve_selection: bool = True, only_if_changed: bool = False) -> None:
        prev_path = self._selected_drive().path if preserve_selection and self._selected_drive() else None
        try:
            detected = list_usb_drives()
        except Exception as exc:
            self._usb_info_lbl.set_text(f"Could not scan USB drives: {exc}")
            return

        if only_if_changed and detected == self._drives:
            return

        self._drives = detected
        self._usb_combo.remove_all()

        if not self._drives:
            self._usb_combo.append_text("No USB drive detected — plug in a thumb drive")
            self._usb_combo.set_active(0)
            self._usb_combo.set_sensitive(False)
        else:
            self._usb_combo.set_sensitive(not self._is_running)
            active_idx = 0
            for idx, drv in enumerate(self._drives):
                self._usb_combo.append_text(drv.display_label)
                if prev_path and drv.path == prev_path:
                    active_idx = idx
            self._usb_combo.set_active(active_idx)

        self._update_ready_state()

    def _on_choose_iso_clicked(self, _btn: Gtk.Button) -> None:
        # Gtk.FileChooserNative uses xdg-desktop-portal on Fedora (native KDE Dolphin
        # or GNOME file picker) and falls back cleanly to GTK3's chooser elsewhere.
        chooser = Gtk.FileChooserNative.new(
            "Select Windows 11 ISO Image",
            self,
            Gtk.FileChooserAction.OPEN,
            "_Open",
            "_Cancel",
        )
        iso_filter = Gtk.FileFilter()
        iso_filter.set_name("Windows ISO Images (*.iso)")
        iso_filter.add_pattern("*.iso")
        iso_filter.add_pattern("*.ISO")
        iso_filter.add_mime_type("application/x-cd-image")
        chooser.add_filter(iso_filter)

        all_filter = Gtk.FileFilter()
        all_filter.set_name("All Files")
        all_filter.add_pattern("*")
        chooser.add_filter(all_filter)

        if self._last_iso_dir and os.path.isdir(self._last_iso_dir):
            chooser.set_current_folder(self._last_iso_dir)

        response = chooser.run()
        selected = chooser.get_filename() if response == Gtk.ResponseType.ACCEPT else None
        chooser.destroy()

        if selected:
            self._set_selected_iso(selected)

    def _set_selected_iso(self, path: str | None) -> None:
        if path and os.path.isfile(path):
            self._selected_iso = path
            self._selected_iso_size = os.path.getsize(path)
            self._last_iso_dir = os.path.dirname(path)
            name = os.path.basename(path)
            self._iso_btn_lbl.set_text(name)
            self._iso_info_lbl.set_text(f"{path}  •  {format_bytes(self._selected_iso_size)}")
        else:
            self._selected_iso = None
            self._selected_iso_size = 0
            self._iso_btn_lbl.set_text("Choose Windows 11 ISO Image…")
            self._iso_info_lbl.set_text("Choose the Windows 11 .iso file you downloaded from Microsoft.")
        self._update_ready_state()

    def _on_usb_changed(self, _combo: Gtk.ComboBoxText) -> None:
        self._update_ready_state()

    def _update_ready_state(self) -> None:
        if self._is_running:
            return

        drive = self._selected_drive()
        ctx = self._usb_info_lbl.get_style_context()
        ctx.remove_class("win11-warning")
        ctx.add_class("win11-hint")

        if drive is None:
            self._usb_info_lbl.set_text(
                "Plug in an 8 GB+ USB thumb drive. System disks are hidden for safety."
            )
            self._action_btn.set_sensitive(False)
            return

        if self._selected_iso and self._selected_iso_size > 0:
            needed = self._selected_iso_size + (128 * 1024 * 1024)
            if drive.size_bytes < needed:
                ctx.remove_class("win11-hint")
                ctx.add_class("win11-warning")
                self._usb_info_lbl.set_text(
                    f"This USB drive ({format_bytes(drive.size_bytes)}) is smaller than the ISO "
                    f"({format_bytes(self._selected_iso_size)}). Please insert a larger drive."
                )
                self._action_btn.set_sensitive(False)
                return

        self._usb_info_lbl.set_text(
            f"All existing files on {drive.friendly_name} ({drive.path}) will be permanently erased."
        )
        self._action_btn.set_sensitive(self._selected_iso is not None)

    def _on_action_clicked(self, _btn: Gtk.Button) -> None:
        if self._is_running:
            self._request_cancel()
            return

        drive = self._selected_drive()
        if not self._selected_iso or drive is None:
            return

        # Safety confirmation dialog before erasing the USB drive
        dialog = Gtk.MessageDialog(
            transient_for=self,
            flags=Gtk.DialogFlags.MODAL,
            message_type=Gtk.MessageType.WARNING,
            buttons=Gtk.ButtonsType.NONE,
            text=f"Erase {drive.friendly_name}?",
        )
        dialog.format_secondary_text(
            f"Everything currently stored on {drive.display_label} will be permanently deleted "
            f"and replaced with a bootable Windows 11 installer.\n\n"
            f"ISO: {os.path.basename(self._selected_iso)} ({format_bytes(self._selected_iso_size)})"
        )
        dialog.add_button("Cancel", Gtk.ResponseType.CANCEL)
        erase_btn = dialog.add_button("Erase & Create USB", Gtk.ResponseType.OK)
        erase_btn.get_style_context().add_class("destructive-action")
        dialog.set_default_response(Gtk.ResponseType.CANCEL)

        response = dialog.run()
        dialog.destroy()
        if response != Gtk.ResponseType.OK:
            return

        self._start_write(self._selected_iso, drive)

    def _start_write(self, iso_path: str, drive: UsbDrive) -> None:
        self._is_running = True
        self._cancelling = False

        self._iso_btn.set_sensitive(False)
        self._usb_combo.set_sensitive(False)
        self._refresh_btn.set_sensitive(False)

        ctx = self._action_btn.get_style_context()
        ctx.remove_class("suggested-action")
        ctx.add_class("destructive-action")
        self._action_btn.set_label("Cancel")
        self._action_btn.set_sensitive(True)

        self._log_buf.set_text("")
        self._progress_bar.set_fraction(0.0)
        self._progress_bar.set_text("0%")
        self._stage_lbl.set_text("Waiting for administrator permission…")
        self._detail_lbl.set_text(f"Enter your {get_distro_name()} password when prompted.")
        self._progress_box.set_no_show_all(False)
        self._progress_box.show_all()

        writer_script = _find_writer_script()
        python_bin = "/usr/bin/python3" if os.path.isfile("/usr/bin/python3") else sys.executable

        if os.access(writer_script, os.X_OK):
            helper_cmd = [writer_script, "--iso", iso_path, "--device", drive.path]
        else:
            helper_cmd = [python_bin, writer_script, "--iso", iso_path, "--device", drive.path]

        if os.geteuid() == 0:
            cmd = helper_cmd
        else:
            pkexec_bin = shutil.which("pkexec")
            if not pkexec_bin:
                self._finish_with_error(
                    "pkexec (PolicyKit) was not found. "
                    f"Install it with: {format_install_hint('polkit')}"
                )
                return
            cmd = [pkexec_bin, *helper_cmd]

        self._append_log(f"Starting writer for {drive.display_label}")
        thread = threading.Thread(target=self._run_worker_thread, args=(cmd,), daemon=True)
        thread.start()

    def _run_worker_thread(self, cmd: list[str]) -> None:
        final_event: dict | None = None
        stderr_lines: list[str] = []

        try:
            proc = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                bufsize=1,
            )
            self._worker_proc = proc

            def _drain_stderr() -> None:
                assert proc.stderr is not None
                for line in proc.stderr:
                    cleaned = line.strip()
                    if cleaned:
                        stderr_lines.append(cleaned)
                        GLib.idle_add(self._append_log, cleaned)

            err_thread = threading.Thread(target=_drain_stderr, daemon=True)
            err_thread.start()

            assert proc.stdout is not None
            for raw_line in proc.stdout:
                line = raw_line.strip()
                if not line:
                    continue
                try:
                    event = json.loads(line)
                except json.JSONDecodeError:
                    GLib.idle_add(self._append_log, line)
                    continue

                ev_type = event.get("type")
                if ev_type == "progress":
                    GLib.idle_add(
                        self._on_progress,
                        float(event.get("percent", 0.0)),
                        str(event.get("stage", "")),
                        str(event.get("detail", "")),
                    )
                elif ev_type == "log":
                    GLib.idle_add(self._append_log, str(event.get("message", "")))
                elif ev_type in ("done", "error", "cancelled"):
                    final_event = event

            rc = proc.wait()
            err_thread.join(timeout=2.0)
        except Exception as exc:
            GLib.idle_add(self._finish_with_error, f"Failed to launch writer: {exc}")
            return
        finally:
            self._worker_proc = None

        if final_event is not None:
            ev_type = final_event.get("type")
            msg = str(final_event.get("message", ""))
            if ev_type == "done":
                GLib.idle_add(self._finish_with_success, msg)
            elif ev_type == "cancelled":
                GLib.idle_add(self._finish_cancelled, msg)
            else:
                GLib.idle_add(self._finish_with_error, msg or "Failed to create bootable USB.")
            return

        # Handle pkexec auth dismissal (exit 126 = dismissed, 127 = auth failed/not authorized)
        if rc == 126:
            GLib.idle_add(self._finish_cancelled, "Authentication was cancelled.")
        elif rc == 127:
            GLib.idle_add(
                self._finish_with_error,
                "Administrator authentication failed. Please try again and enter your password.",
            )
        elif rc == 0:
            GLib.idle_add(
                self._finish_with_success,
                "Your bootable Windows 11 USB drive is ready! You can safely unplug it now.",
            )
        else:
            tail = " — ".join(stderr_lines[-3:]) if stderr_lines else f"exit code {rc}"
            GLib.idle_add(self._finish_with_error, f"USB creation failed: {tail}")

    def _request_cancel(self) -> None:
        if self._cancelling:
            return
        self._cancelling = True
        self._action_btn.set_sensitive(False)
        self._action_btn.set_label("Cancelling…")
        self._stage_lbl.set_text("Cancelling and cleaning up…")
        proc = self._worker_proc
        if proc is not None and proc.poll() is None:
            try:
                if proc.stdin:
                    proc.stdin.write("cancel\n")
                    proc.stdin.flush()
            except OSError:
                pass
            if os.geteuid() == 0:
                try:
                    proc.terminate()
                except OSError:
                    pass

    def _on_progress(self, percent: float, stage: str, detail: str) -> bool:
        self._progress_bar.set_fraction(max(0.0, min(1.0, percent / 100.0)))
        self._progress_bar.set_text(f"{int(round(percent))}%")
        if stage:
            self._stage_lbl.set_text(stage)
        self._detail_lbl.set_text(detail)
        return False

    def _append_log(self, line: str) -> bool:
        end_iter = self._log_buf.get_end_iter()
        self._log_buf.insert(end_iter, f"{line}\n")
        mark = self._log_buf.create_mark(None, self._log_buf.get_end_iter(), False)
        self._log_view.scroll_to_mark(mark, 0.0, False, 0.0, 0.0)
        return False

    def _restore_idle_ui(self) -> None:
        self._is_running = False
        self._cancelling = False
        self._iso_btn.set_sensitive(True)
        self._refresh_btn.set_sensitive(True)

        ctx = self._action_btn.get_style_context()
        ctx.remove_class("destructive-action")
        ctx.add_class("suggested-action")
        self._action_btn.set_label("Make Bootable Windows USB")

        self._refresh_drives(preserve_selection=True, only_if_changed=False)
        self._update_ready_state()

    def _finish_with_success(self, message: str) -> bool:
        self._progress_bar.set_fraction(1.0)
        self._progress_bar.set_text("100%")
        self._stage_lbl.set_text("Done! Bootable Windows 11 USB is ready.")
        self._detail_lbl.set_text("You can safely unplug the USB thumb drive now.")
        self._restore_idle_ui()

        dialog = Gtk.MessageDialog(
            transient_for=self,
            flags=Gtk.DialogFlags.MODAL,
            message_type=Gtk.MessageType.INFO,
            buttons=Gtk.ButtonsType.OK,
            text="Bootable Windows 11 USB Ready",
        )
        dialog.format_secondary_text(
            f"{message}\n\nPlug the USB stick into your PC and select it from your boot menu (UEFI)."
        )
        dialog.run()
        dialog.destroy()
        return False

    def _finish_cancelled(self, message: str) -> bool:
        self._stage_lbl.set_text("Cancelled")
        self._detail_lbl.set_text(message or "Operation cancelled.")
        self._progress_bar.set_fraction(0.0)
        self._progress_bar.set_text("Cancelled")
        self._restore_idle_ui()
        return False

    def _finish_with_error(self, message: str) -> bool:
        self._stage_lbl.set_text("Something went wrong")
        self._detail_lbl.set_text(message)
        self._log_expander.set_expanded(True)
        self._restore_idle_ui()

        dialog = Gtk.MessageDialog(
            transient_for=self,
            flags=Gtk.DialogFlags.MODAL,
            message_type=Gtk.MessageType.ERROR,
            buttons=Gtk.ButtonsType.OK,
            text="Could Not Create Bootable USB",
        )
        dialog.format_secondary_text(message)
        dialog.run()
        dialog.destroy()
        return False

    def _on_delete_event(self, _win: Gtk.Widget, _event: Gdk.Event) -> bool:
        if not self._is_running:
            return False

        dialog = Gtk.MessageDialog(
            transient_for=self,
            flags=Gtk.DialogFlags.MODAL,
            message_type=Gtk.MessageType.WARNING,
            buttons=Gtk.ButtonsType.YES_NO,
            text="USB Creation In Progress",
        )
        dialog.format_secondary_text(
            "Closing now will stop creating the bootable USB drive. Do you want to cancel and quit?"
        )
        resp = dialog.run()
        dialog.destroy()
        if resp == Gtk.ResponseType.YES:
            self._request_cancel()
            return False
        return True


class Win11UsbApp(Gtk.Application):
    def __init__(self, initial_iso: str | None = None) -> None:
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.NON_UNIQUE)
        self._initial_iso = initial_iso
        self._window: Win11UsbWindow | None = None

    def do_activate(self) -> None:
        if self._window is None:
            self._window = Win11UsbWindow(self, initial_iso=self._initial_iso)
        self._window.show_all()
        self._window.present()


def main(argv: list[str] | None = None) -> int:
    raw_argv = list(sys.argv[1:] if argv is None else argv[1:])
    parser = argparse.ArgumentParser(
        prog="win11-usb-maker",
        description="Create a UEFI & Secure Boot compatible Windows 11 USB drive.",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"{APP_NAME} {__version__}",
    )
    parser.add_argument(
        "iso",
        nargs="?",
        default=None,
        help="Optional path to a Windows 11 .iso file to pre-select.",
    )
    parsed, gtk_remaining = parser.parse_known_args(raw_argv)

    GLib.set_prgname(APP_ID)
    GLib.set_application_name(APP_NAME)
    app = Win11UsbApp(initial_iso=parsed.iso)
    return app.run([sys.argv[0], *gtk_remaining])


if __name__ == "__main__":
    raise SystemExit(main())
