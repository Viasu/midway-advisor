"""Automated offscreen tests for system tray, hotkey dialog, and desktop integration."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QSystemTrayIcon

from desktop import Preview
from midway.ui.settings import DEFAULT_HOTKEY, Settings, load_settings, save_settings
from midway.ui.tray import HotkeyDialog, TrayController, make_tray_icon

qt = QApplication.instance() or QApplication([])


class FakeHotkeyBackend:
    def __init__(self, *, fail_vks=None, fail_all=False, error_code=1409):
        self.fail_vks = set(fail_vks or ())
        self.fail_all = fail_all
        self.error_code = error_code
        self.registered: dict[int, tuple[int, int]] = {}
        self.register_calls: list[tuple[int, int, int]] = []
        self.unregister_calls: list[int] = []

    def register(self, hotkey_id: int, modifiers: int, vk: int) -> tuple[bool, int]:
        self.register_calls.append((hotkey_id, modifiers, vk))
        if self.fail_all or vk in self.fail_vks:
            return False, self.error_code
        self.registered[hotkey_id] = (modifiers, vk)
        return True, 0

    def unregister(self, hotkey_id: int) -> bool:
        self.unregister_calls.append(hotkey_id)
        self.registered.pop(hotkey_id, None)
        return True


class TrayUnitTests(unittest.TestCase):
    def test_make_tray_icon_non_null(self):
        icon = make_tray_icon()
        self.assertFalse(icon.isNull())
        pixmap = icon.pixmap(64, 64)
        self.assertFalse(pixmap.isNull())
        self.assertEqual((pixmap.width(), pixmap.height()), (64, 64))
        image = pixmap.toImage()
        self.assertGreater(image.pixelColor(32, 32).alpha(), 0)

    def test_hotkey_dialog_validation_and_reset(self):
        dialog = HotkeyDialog(DEFAULT_HOTKEY)
        self.addCleanup(dialog.deleteLater)
        self.assertEqual(dialog.hotkey_text(), DEFAULT_HOTKEY)

        # Single key without modifier must be rejected.
        dialog.editor.setKeySequence(QKeySequence("H"))
        dialog.accept()
        self.assertEqual(dialog.result(), QDialog.DialogCode.Rejected)
        self.assertTrue(dialog.error_label.text())

        # Empty shortcut must also be rejected.
        dialog.editor.setKeySequence(QKeySequence())
        dialog.accept()
        self.assertEqual(dialog.result(), QDialog.DialogCode.Rejected)
        self.assertTrue(dialog.error_label.text())

        # Reset to default restores DEFAULT_HOTKEY and accepts cleanly.
        dialog.reset_button.click()
        self.assertEqual(dialog.hotkey_text(), DEFAULT_HOTKEY)

        # Valid custom combo is accepted and normalized.
        dialog.editor.setKeySequence(QKeySequence("Alt+Ctrl+F9"))
        dialog.accept()
        self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted)
        self.assertEqual(dialog.hotkey_text(), "Ctrl+Alt+F9")

    def test_hotkey_dialog_special_tokens_round_trip(self):
        cases = [
            ("Win+Shift+H", "Shift+Win+H"),
            ("Ctrl+Alt+PageUp", "Ctrl+Alt+PageUp"),
            ("Ctrl+Alt+PageDown", "Ctrl+Alt+PageDown"),
            ("Ctrl+Alt+Insert", "Ctrl+Alt+Insert"),
            ("Ctrl+Alt+Delete", "Ctrl+Alt+Delete"),
        ]
        for initial, expected in cases:
            with self.subTest(initial=initial):
                dialog = HotkeyDialog(initial)
                self.addCleanup(dialog.deleteLater)
                self.assertFalse(dialog.editor.keySequence().isEmpty())
                self.assertEqual(dialog._last_error, "")
                self.assertEqual(dialog.hotkey_text(), expected)
                dialog.accept()
                self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted)
                self.assertEqual(dialog.hotkey_text(), expected)

    def test_tray_controller_signals_and_no_signal_loop(self):
        tray = TrayController()
        self.addCleanup(tray.shutdown)

        advice_events = []
        toggle_window_events = []
        tray.toggle_advice_requested.connect(advice_events.append)
        tray.toggle_window_requested.connect(lambda: toggle_window_events.append(True))

        # Programmatic sync must not emit toggle_advice_requested.
        tray.set_advice_enabled(False)
        self.assertFalse(tray.action_advice.isChecked())
        self.assertEqual(advice_events, [])

        # User menu toggle emits once.
        tray.action_advice.trigger()
        self.assertTrue(tray.action_advice.isChecked())
        self.assertEqual(advice_events, [True])

        # Trigger / DoubleClick emit toggle_window_requested; Context does not.
        tray._on_activated(QSystemTrayIcon.ActivationReason.Trigger)
        tray._on_activated(QSystemTrayIcon.ActivationReason.DoubleClick)
        tray._on_activated(QSystemTrayIcon.ActivationReason.Context)
        self.assertEqual(len(toggle_window_events), 2)

        # Status updates reflect active and failure states.
        tray.set_hotkey_status("Ctrl+Alt+H", True)
        self.assertIn("Ctrl+Alt+H", tray.action_hotkey.text())
        self.assertIn("Ctrl+Alt+H", tray.tooltip)

        tray.set_hotkey_status("Ctrl+Alt+H", False, "已被占用")
        self.assertIn("不可用", tray.action_hotkey.text())
        self.assertIn("托盘", tray.tooltip)

        tray.shutdown()
        self.assertTrue(tray.is_shutdown)
        tray.shutdown()  # Idempotent.


class DesktopTrayIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmpdir.cleanup)
        self.settings_path = Path(self.tmpdir.name) / "settings.json"

    def _make_preview(self, backend):
        window = Preview("", settings_path=self.settings_path, hotkey_backend=backend)
        active_patch = patch.object(
            window,
            "isActiveWindow",
            side_effect=lambda: window.isVisible() and not window.isMinimized(),
        )
        active_patch.start()
        self.addCleanup(active_patch.stop)
        if qt.platformName() == "windows":
            fg_patch = patch(
                "midway.capture.windows.foreground",
                side_effect=lambda: int(window.winId()) if (window.isVisible() and not window.isMinimized()) else 0,
            )
            fg_patch.start()
            self.addCleanup(fg_patch.stop)
        window.show()
        window.activateWindow()
        window.refresh()
        QTest.qWait(60)
        self.addCleanup(window.close)
        return window

    def test_startup_registers_saved_hotkey_and_toggles_overlay(self):
        save_settings(Settings(toggle_hotkey="Ctrl+Shift+F8"), self.settings_path)
        backend = FakeHotkeyBackend()
        w = self._make_preview(backend)

        self.assertTrue(w.hotkey.active)
        self.assertEqual(w.hotkey.spec, "Ctrl+Shift+F8")
        self.assertEqual(len(backend.registered), 1)
        self.assertIn("Ctrl+Shift+F8", w.hotkey_button.text())
        self.assertFalse(w.hotkey_notice.isVisible())
        self.assertTrue(w.enabled.isChecked())
        self.assertTrue(w.tray.action_advice.isChecked())
        self.assertTrue(w.replay_overlay.isVisible())

        hotkey_id = next(iter(backend.registered))
        self.assertTrue(w.hotkey.handle_wm_hotkey(hotkey_id))
        QTest.qWait(40)
        self.assertFalse(w.enabled.isChecked())
        self.assertFalse(w.tray.action_advice.isChecked())
        self.assertFalse(w.replay_overlay.isVisible())

        self.assertTrue(w.hotkey.handle_wm_hotkey(hotkey_id))
        QTest.qWait(40)
        self.assertTrue(w.enabled.isChecked())
        self.assertTrue(w.tray.action_advice.isChecked())
        self.assertTrue(w.replay_overlay.isVisible())

    def test_remap_persists_and_failed_remap_preserves_previous(self):
        # 0x4B = VK for 'K'
        backend = FakeHotkeyBackend(fail_vks={0x4B}, error_code=1409)
        w = self._make_preview(backend)
        self.assertEqual(w.hotkey.spec, DEFAULT_HOTKEY)
        initial_id = next(iter(backend.registered))

        # Remap via configure_hotkey (with mocked dialog) to Ctrl+Shift+J -> succeeds and persists.
        with patch.object(HotkeyDialog, "exec", return_value=QDialog.DialogCode.Accepted), \
             patch.object(HotkeyDialog, "hotkey_text", return_value="Ctrl+Shift+J"):
            self.assertTrue(w.configure_hotkey())

        self.assertTrue(w.hotkey.active)
        self.assertEqual(w.hotkey.spec, "Ctrl+Shift+J")
        self.assertIn(initial_id, backend.unregister_calls)
        self.assertEqual(load_settings(self.settings_path).toggle_hotkey, "Ctrl+Shift+J")
        active_id = next(iter(backend.registered))

        # Failed remap to Ctrl+Alt+K -> warns, does NOT save, keeps Ctrl+Shift+J active!
        with patch.object(HotkeyDialog, "exec", return_value=QDialog.DialogCode.Accepted), \
             patch.object(HotkeyDialog, "hotkey_text", return_value="Ctrl+Alt+K"), \
             patch("desktop.QMessageBox.warning") as mock_warn:
            self.assertFalse(w.configure_hotkey())
            self.assertEqual(mock_warn.call_count, 1)

        self.assertTrue(w.hotkey.active)
        self.assertEqual(w.hotkey.spec, "Ctrl+Shift+J")
        self.assertEqual(load_settings(self.settings_path).toggle_hotkey, "Ctrl+Shift+J")
        self.assertIn(active_id, backend.registered)
        self.assertTrue(w.hotkey_notice.isVisible())
        # Old active hotkey still works.
        self.assertTrue(w.hotkey.handle_wm_hotkey(active_id))
        self.assertFalse(w.enabled.isChecked())

        # New Preview instance loads persisted Ctrl+Shift+J.
        w.close()
        backend2 = FakeHotkeyBackend()
        w2 = self._make_preview(backend2)
        self.assertTrue(w2.hotkey.active)
        self.assertEqual(w2.hotkey.spec, "Ctrl+Shift+J")

        # When hidden to tray, dialogs/warnings must not attach to the hidden parent window.
        w2.hide()
        seen_parents = []
        orig_init = HotkeyDialog.__init__

        def capture_init(dlg, current=DEFAULT_HOTKEY, parent=None):
            seen_parents.append(parent)
            orig_init(dlg, current, parent)

        backend2.fail_vks.add(0x4B)
        with patch.object(HotkeyDialog, "__init__", capture_init), \
             patch.object(HotkeyDialog, "exec", return_value=QDialog.DialogCode.Accepted), \
             patch.object(HotkeyDialog, "hotkey_text", return_value="Ctrl+Alt+K"), \
             patch("desktop.QMessageBox.warning") as mock_warn:
            self.assertFalse(w2.configure_hotkey())
            self.assertEqual(seen_parents, [None])
            self.assertEqual(mock_warn.call_count, 1)
            self.assertIsNone(mock_warn.call_args.args[0])

    def test_startup_hotkey_failure_allows_tray_control_and_clean_exit(self):
        backend = FakeHotkeyBackend(fail_all=True, error_code=1409)
        w = self._make_preview(backend)

        self.assertFalse(w.hotkey.active)
        self.assertEqual(len(backend.registered), 0)
        self.assertTrue(w.hotkey_notice.isVisible())
        self.assertIn("占用", w.hotkey_notice.text())
        self.assertIn("失败", w.hotkey_button.text())
        self.assertIn("托盘", w.tray.tooltip)

        # Advice toggle still works via tray even when hotkey failed.
        w.tray.action_advice.trigger()
        QTest.qWait(40)
        self.assertFalse(w.enabled.isChecked())
        self.assertFalse(w.replay_overlay.isVisible())

        w.tray.action_advice.trigger()
        QTest.qWait(40)
        self.assertTrue(w.enabled.isChecked())
        self.assertTrue(w.replay_overlay.isVisible())

        # Hide main window via tray, then quit via tray while hidden.
        w.tray.action_toggle_window.trigger()
        QTest.qWait(40)
        self.assertFalse(w.isVisible())

        with patch.object(QApplication, "quit") as mock_quit, \
             patch.object(w.hotkey, "unregister", wraps=w.hotkey.unregister) as mock_unreg, \
             patch.object(w.tray, "shutdown", wraps=w.tray.shutdown) as mock_shutdown:
            w.tray.action_quit.trigger()
            QTest.qWait(40)
            self.assertGreaterEqual(mock_quit.call_count, 1)
            self.assertGreaterEqual(mock_unreg.call_count, 1)
            self.assertGreaterEqual(mock_shutdown.call_count, 1)

        self.assertTrue(w.tray.is_shutdown)

    def test_tray_window_toggle_and_bidirectional_advice_sync(self):
        backend = FakeHotkeyBackend()
        w = self._make_preview(backend)

        # Tray toggle hides then restores Preview.
        self.assertTrue(w.isVisible())
        w.tray.action_toggle_window.trigger()
        QTest.qWait(40)
        self.assertFalse(w.isVisible())

        w.tray.action_toggle_window.trigger()
        QTest.qWait(40)
        self.assertTrue(w.isVisible())

        # Bidirectional sync: Preview.enabled -> tray.action_advice
        w.enabled.click()
        self.assertFalse(w.enabled.isChecked())
        self.assertFalse(w.tray.action_advice.isChecked())
        self.assertFalse(w.replay_overlay.isVisible())

        # tray.action_advice -> Preview.enabled
        w.tray.action_advice.trigger()
        self.assertTrue(w.enabled.isChecked())
        self.assertTrue(w.tray.action_advice.isChecked())
        self.assertTrue(w.replay_overlay.isVisible())

        # Local H shortcut inside window remains registered and toggles both.
        h_shortcuts = [s for s in w.findChildren(QShortcut) if s.key() == QKeySequence("H")]
        self.assertEqual(len(h_shortcuts), 1)
        h_shortcuts[0].activated.emit()
        self.assertFalse(w.enabled.isChecked())
        self.assertFalse(w.tray.action_advice.isChecked())
        self.assertFalse(w.replay_overlay.isVisible())
        h_shortcuts[0].activated.emit()
        self.assertTrue(w.enabled.isChecked())
        self.assertTrue(w.tray.action_advice.isChecked())
        self.assertTrue(w.replay_overlay.isVisible())


if __name__ == "__main__":
    unittest.main()
