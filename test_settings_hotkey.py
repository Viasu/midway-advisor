"""Unit tests for midway.ui.settings and midway.ui.hotkey."""
from __future__ import annotations

import ctypes as ct
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QByteArray
from PySide6.QtWidgets import QApplication

from midway.ui.hotkey import (
    ERROR_HOTKEY_ALREADY_REGISTERED,
    MOD_NOREPEAT,
    WM_HOTKEY,
    GlobalHotkey,
    Win32HotkeyBackend,
)
from midway.ui.settings import (
    DEFAULT_HOTKEY,
    MOD_ALT,
    MOD_CONTROL,
    MOD_SHIFT,
    MOD_WIN,
    Settings,
    default_settings_path,
    load_settings,
    parse_hotkey,
    save_settings,
)

_qt_app = QApplication.instance() or QApplication([])


class FakeHotkeyBackend:
    """In-memory mock backend for deterministic GlobalHotkey tests."""

    def __init__(self, fail_map: dict[tuple[int, int], int] | None = None) -> None:
        self.fail_map: dict[tuple[int, int], int] = dict(fail_map or {})
        self.registered: dict[int, tuple[int, int]] = {}
        self.register_calls: list[tuple[int, int, int]] = []
        self.unregister_calls: list[int] = []

    def register(self, hotkey_id: int, modifiers: int, vk: int) -> tuple[bool, int]:
        self.register_calls.append((hotkey_id, modifiers, vk))
        combo = (modifiers, vk)
        if combo in self.fail_map:
            return False, self.fail_map[combo]
        if combo in self.registered.values():
            return False, ERROR_HOTKEY_ALREADY_REGISTERED
        self.registered[hotkey_id] = combo
        return True, 0

    def unregister(self, hotkey_id: int) -> bool:
        self.unregister_calls.append(hotkey_id)
        return self.registered.pop(hotkey_id, None) is not None


class SpyApp:
    """Minimal app stub to observe native event filter install/remove calls."""

    def __init__(self) -> None:
        self.installed: list[object] = []
        self.removed: list[object] = []

    def installNativeEventFilter(self, flt: object) -> None:
        self.installed.append(flt)

    def removeNativeEventFilter(self, flt: object) -> None:
        self.removed.append(flt)


class SettingsPathTests(unittest.TestCase):
    def test_env_override_takes_precedence(self) -> None:
        with mock.patch.dict(os.environ, {"MIDWAY_CONFIG_PATH": "C:/custom/midway.json"}, clear=False):
            self.assertEqual(default_settings_path(), Path("C:/custom/midway.json"))

    def test_blank_env_override_falls_back(self) -> None:
        with mock.patch.dict(os.environ, {"MIDWAY_CONFIG_PATH": "   ", "APPDATA": "C:/AppData"}, clear=False):
            with mock.patch.object(sys, "platform", "win32"):
                self.assertEqual(default_settings_path(), Path("C:/AppData") / "MidwayAdvisor" / "settings.json")

    def test_win32_without_appdata_uses_home_fallback(self) -> None:
        env = {k: v for k, v in os.environ.items() if k not in ("MIDWAY_CONFIG_PATH", "APPDATA")}
        with mock.patch.dict(os.environ, env, clear=True):
            with mock.patch.object(sys, "platform", "win32"):
                expected = Path.home() / "AppData" / "Roaming" / "MidwayAdvisor" / "settings.json"
                self.assertEqual(default_settings_path(), expected)

    def test_non_win32_uses_dot_config(self) -> None:
        env = {k: v for k, v in os.environ.items() if k != "MIDWAY_CONFIG_PATH"}
        with mock.patch.dict(os.environ, env, clear=True):
            with mock.patch.object(sys, "platform", "linux"):
                expected = Path.home() / ".config" / "MidwayAdvisor" / "settings.json"
                self.assertEqual(default_settings_path(), expected)


class ParseHotkeyTests(unittest.TestCase):
    def test_default_and_canonical_order(self) -> None:
        mods, vk, canonical = parse_hotkey(DEFAULT_HOTKEY)
        self.assertEqual(mods, MOD_CONTROL | MOD_ALT)
        self.assertEqual(mods & MOD_NOREPEAT, 0)
        self.assertEqual(vk, ord("H"))
        self.assertEqual(canonical, "Ctrl+Alt+H")

        mods2, vk2, canonical2 = parse_hotkey("meta + shift + alt + control + a")
        self.assertEqual(mods2, MOD_CONTROL | MOD_ALT | MOD_SHIFT | MOD_WIN)
        self.assertEqual(vk2, ord("A"))
        self.assertEqual(canonical2, "Ctrl+Alt+Shift+Win+A")

    def test_letters_digits_function_and_special_keys(self) -> None:
        cases = [
            ("ctrl + shift + f9", MOD_CONTROL | MOD_SHIFT, 0x78, "Ctrl+Shift+F9"),
            ("Alt+Space", MOD_ALT, 0x20, "Alt+Space"),
            ("Ctrl+Alt+1", MOD_CONTROL | MOD_ALT, ord("1"), "Ctrl+Alt+1"),
            ("Win+0", MOD_WIN, ord("0"), "Win+0"),
            ("Shift+F1", MOD_SHIFT, 0x70, "Shift+F1"),
            ("Ctrl+F12", MOD_CONTROL, 0x7B, "Ctrl+F12"),
            ("Alt+Tab", MOD_ALT, 0x09, "Alt+Tab"),
            ("Ctrl+Insert", MOD_CONTROL, 0x2D, "Ctrl+Insert"),
            ("Ctrl+Ins", MOD_CONTROL, 0x2D, "Ctrl+Insert"),
            ("Ctrl+Delete", MOD_CONTROL, 0x2E, "Ctrl+Delete"),
            ("Ctrl+Del", MOD_CONTROL, 0x2E, "Ctrl+Delete"),
            ("Alt+Home", MOD_ALT, 0x24, "Alt+Home"),
            ("Alt+End", MOD_ALT, 0x23, "Alt+End"),
            ("Ctrl+PgUp", MOD_CONTROL, 0x21, "Ctrl+PageUp"),
            ("Ctrl+PageUp", MOD_CONTROL, 0x21, "Ctrl+PageUp"),
            ("Ctrl+PgDown", MOD_CONTROL, 0x22, "Ctrl+PageDown"),
            ("Ctrl+PageDown", MOD_CONTROL, 0x22, "Ctrl+PageDown"),
            ("Ctrl+Up", MOD_CONTROL, 0x26, "Ctrl+Up"),
            ("Ctrl+Down", MOD_CONTROL, 0x28, "Ctrl+Down"),
            ("Ctrl+Left", MOD_CONTROL, 0x25, "Ctrl+Left"),
            ("Ctrl+Right", MOD_CONTROL, 0x27, "Ctrl+Right"),
            ("Alt+z", MOD_ALT, ord("Z"), "Alt+Z"),
        ]
        for spec, expected_mods, expected_vk, expected_canon in cases:
            with self.subTest(spec=spec):
                mods, vk, canon = parse_hotkey(spec)
                self.assertEqual((mods, vk, canon), (expected_mods, expected_vk, expected_canon))
                self.assertEqual(mods & MOD_NOREPEAT, 0)

    def test_invalid_hotkeys_raise_value_error(self) -> None:
        invalid_specs = [
            "",
            "   ",
            "H",
            "F9",
            "Space",
            "Ctrl",
            "Ctrl+Alt",
            "Ctrl+Shift+Win",
            "Ctrl+A+B",
            "Ctrl+UnknownKey",
            "Ctrl++H",
            "Ctrl+",
            "+H",
            "Ctrl+F13",
            "Ctrl+F0",
            None,
            123,
        ]
        for bad in invalid_specs:
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError) as ctx:
                    parse_hotkey(bad)  # type: ignore[arg-type]
                self.assertTrue(str(ctx.exception).strip())


class SettingsPersistenceTests(unittest.TestCase):
    def test_save_and_load_round_trip_normalizes_and_creates_parents(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "nested" / "dir" / "settings.json"
            saved_path = save_settings(Settings(toggle_hotkey="shift + ctrl + f9"), target)
            self.assertEqual(saved_path, target)
            self.assertTrue(target.exists())

            raw = json.loads(target.read_text(encoding="utf-8"))
            self.assertEqual(raw, {"toggle_hotkey": "Ctrl+Shift+F9"})

            loaded = load_settings(target)
            self.assertEqual(loaded, Settings(toggle_hotkey="Ctrl+Shift+F9"))

            # No leftover temporary files
            siblings = [p.name for p in target.parent.iterdir()]
            self.assertEqual(siblings, ["settings.json"])

    def test_save_invalid_hotkey_raises_without_touching_file(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "settings.json"
            with self.assertRaises(ValueError):
                save_settings(Settings(toggle_hotkey="H"), target)
            self.assertFalse(target.exists())

    def test_save_cleans_up_temp_file_on_replace_failure(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "settings.json"
            save_settings(Settings(toggle_hotkey="Ctrl+Alt+H"), target)

            with mock.patch("os.replace", side_effect=OSError("disk error")):
                with self.assertRaises(OSError):
                    save_settings(Settings(toggle_hotkey="Ctrl+Shift+F8"), target)

            siblings = [p.name for p in target.parent.iterdir()]
            self.assertEqual(siblings, ["settings.json"])
            self.assertEqual(load_settings(target), Settings(toggle_hotkey="Ctrl+Alt+H"))

    def test_load_recovers_cleanly_from_missing_corrupt_and_invalid_files(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            # Missing file
            self.assertEqual(load_settings(base / "missing.json"), Settings())

            # Unreadable path (a directory instead of a file)
            self.assertEqual(load_settings(base), Settings())

            # Corrupt JSON
            corrupt = base / "corrupt.json"
            corrupt.write_text("{not valid json", encoding="utf-8")
            self.assertEqual(load_settings(corrupt), Settings())

            # Invalid UTF-8 bytes
            bad_utf8 = base / "bad_utf8.json"
            bad_utf8.write_bytes(b"\xff\xfe\x00\x01")
            self.assertEqual(load_settings(bad_utf8), Settings())

            # Non-dict JSON payloads
            for name, content in [("list.json", '["Ctrl+Alt+H"]'), ("null.json", "null"), ("int.json", "42")]:
                p = base / name
                p.write_text(content, encoding="utf-8")
                self.assertEqual(load_settings(p), Settings())

            # Invalid toggle_hotkey values
            for name, payload in [
                ("missing_key.json", {}),
                ("non_str.json", {"toggle_hotkey": 123}),
                ("single_key.json", {"toggle_hotkey": "H"}),
                ("unknown.json", {"toggle_hotkey": "Ctrl+Bogus"}),
            ]:
                p = base / name
                p.write_text(json.dumps(payload), encoding="utf-8")
                self.assertEqual(load_settings(p), Settings())


class GlobalHotkeyTests(unittest.TestCase):
    def test_register_trigger_remap_and_unregister(self) -> None:
        backend = FakeHotkeyBackend()
        spy_app = SpyApp()
        hk = GlobalHotkey(backend=backend, app=spy_app)
        self.addCleanup(hk.unregister)

        self.assertEqual(len(spy_app.installed), 1)
        self.assertFalse(hk.active)
        self.assertIsNone(hk.spec)
        self.assertEqual(hk.last_error, "")

        hits: list[int] = []
        hk.triggered.connect(lambda: hits.append(1))

        ok, msg = hk.register("alt + ctrl + h")
        self.assertTrue(ok)
        self.assertEqual(msg, "已启用全局快捷键 Ctrl+Alt+H")
        self.assertTrue(hk.active)
        self.assertEqual(hk.spec, "Ctrl+Alt+H")
        self.assertEqual(hk.last_error, "")
        self.assertEqual(len(backend.register_calls), 1)
        first_id, mods, vk = backend.register_calls[0]
        self.assertGreaterEqual(first_id, 0x4D57)
        self.assertEqual(mods, MOD_CONTROL | MOD_ALT)
        self.assertEqual(vk, ord("H"))

        # Re-registering same canonical combo is a no-op
        ok_same, msg_same = hk.register("Ctrl+Alt+H")
        self.assertTrue(ok_same)
        self.assertEqual(msg_same, "已启用全局快捷键 Ctrl+Alt+H")
        self.assertEqual(len(backend.register_calls), 1)

        # Dispatch matching and non-matching WM_HOTKEY
        self.assertFalse(hk.handle_wm_hotkey(first_id + 999))
        self.assertEqual(len(hits), 0)
        self.assertTrue(hk.handle_wm_hotkey(first_id))
        self.assertEqual(len(hits), 1)

        # Remapping registers new ID first, then unregisters old ID
        ok_new, msg_new = hk.register("Ctrl+Shift+F9")
        self.assertTrue(ok_new)
        self.assertEqual(msg_new, "已启用全局快捷键 Ctrl+Shift+F9")
        self.assertEqual(hk.spec, "Ctrl+Shift+F9")
        self.assertEqual(len(backend.register_calls), 2)
        second_id = backend.register_calls[1][0]
        self.assertNotEqual(second_id, first_id)
        self.assertEqual(backend.unregister_calls, [first_id])
        self.assertFalse(hk.handle_wm_hotkey(first_id))
        self.assertTrue(hk.handle_wm_hotkey(second_id))
        self.assertEqual(len(hits), 2)

        # Unregister is idempotent and removes native event filter
        hk.unregister()
        hk.unregister()
        self.assertFalse(hk.active)
        self.assertIsNone(hk.spec)
        self.assertEqual(backend.unregister_calls, [first_id, second_id])
        self.assertEqual(len(spy_app.removed), 1)
        self.assertFalse(hk.handle_wm_hotkey(second_id))

        # Re-registering after unregister re-installs the filter
        ok_again, _ = hk.register("Alt+Space")
        self.assertTrue(ok_again)
        self.assertEqual(len(spy_app.installed), 2)

    def test_registration_failures_and_preservation_of_active_hotkey(self) -> None:
        backend = FakeHotkeyBackend(
            fail_map={
                (MOD_CONTROL | MOD_ALT, ord("H")): ERROR_HOTKEY_ALREADY_REGISTERED,
                (MOD_CONTROL | MOD_SHIFT, 0x78): 5,
            }
        )
        hk = GlobalHotkey(backend=backend, app=SpyApp())
        self.addCleanup(hk.unregister)

        # Error 1409 when inactive sets last_error
        ok, msg = hk.register("Ctrl+Alt+H")
        self.assertFalse(ok)
        self.assertEqual(msg, "全局快捷键 Ctrl+Alt+H 已被其他程序占用，可改键或从托盘控制/退出")
        self.assertEqual(hk.last_error, msg)
        self.assertFalse(hk.active)
        self.assertIsNone(hk.spec)

        # Generic error code when inactive updates last_error
        ok2, msg2 = hk.register("Ctrl+Shift+F9")
        self.assertFalse(ok2)
        self.assertEqual(msg2, "全局快捷键 Ctrl+Shift+F9 注册失败（错误码 5），可改键或从托盘控制/退出")
        self.assertEqual(hk.last_error, msg2)

        # Invalid spec when inactive updates last_error
        ok_bad, msg_bad = hk.register("H")
        self.assertFalse(ok_bad)
        self.assertEqual(hk.last_error, msg_bad)

        # Valid registration succeeds and clears last_error
        ok3, msg3 = hk.register("Ctrl+Alt+F8")
        self.assertTrue(ok3)
        self.assertEqual(msg3, "已启用全局快捷键 Ctrl+Alt+F8")
        self.assertTrue(hk.active)
        self.assertEqual(hk.spec, "Ctrl+Alt+F8")
        self.assertEqual(hk.last_error, "")
        active_id = backend.register_calls[-1][0]

        # Failed remap (1409) keeps existing active hotkey intact and does not pollute last_error
        ok4, msg4 = hk.register("Ctrl+Alt+H")
        self.assertFalse(ok4)
        self.assertIn("已被其他程序占用", msg4)
        self.assertTrue(hk.active)
        self.assertEqual(hk.spec, "Ctrl+Alt+F8")
        self.assertEqual(hk.last_error, "")
        self.assertIn(active_id, backend.registered)

        # Invalid spec while active keeps existing active hotkey intact and last_error empty
        ok5, _ = hk.register("invalid_key_only")
        self.assertFalse(ok5)
        self.assertTrue(hk.active)
        self.assertEqual(hk.spec, "Ctrl+Alt+F8")
        self.assertEqual(hk.last_error, "")

    def test_non_win32_without_backend_returns_clear_error(self) -> None:
        with mock.patch.object(sys, "platform", "linux"):
            hk = GlobalHotkey(backend=None, app=SpyApp())
            self.addCleanup(hk.unregister)
            ok, msg = hk.register("Ctrl+Alt+H")
            self.assertFalse(ok)
            self.assertEqual(msg, "当前平台不支持全局快捷键，请使用窗口内快捷键或托盘控制")
            self.assertEqual(hk.last_error, msg)
            self.assertFalse(hk.active)

    @unittest.skipUnless(sys.platform == "win32", "Windows-only native MSG dispatch check")
    def test_native_event_filter_handles_shiboken_voidptr_msg(self) -> None:
        from ctypes import wintypes as wt
        import shiboken6

        backend = FakeHotkeyBackend()
        spy_app = SpyApp()
        hk = GlobalHotkey(backend=backend, app=spy_app)
        self.addCleanup(hk.unregister)

        ok, _ = hk.register("Ctrl+Alt+H")
        self.assertTrue(ok)
        hotkey_id = backend.register_calls[0][0]
        flt = spy_app.installed[0]

        hits: list[int] = []
        hk.triggered.connect(lambda: hits.append(1))

        msg = wt.MSG()
        msg.message = WM_HOTKEY
        msg.wParam = hotkey_id
        void_ptr = shiboken6.VoidPtr(ct.addressof(msg))

        handled, result = flt.nativeEventFilter(QByteArray(b"windows_generic_MSG"), void_ptr)
        self.assertTrue(handled)
        self.assertEqual(result, 0)
        self.assertEqual(len(hits), 1)

        handled2, result2 = flt.nativeEventFilter(QByteArray(b"windows_dispatcher_MSG"), void_ptr)
        self.assertTrue(handled2)
        self.assertEqual(result2, 0)
        self.assertEqual(len(hits), 2)

        # Unrelated event type or message ID is ignored
        self.assertEqual(flt.nativeEventFilter(QByteArray(b"xcb_generic_event_t"), void_ptr), (False, 0))
        msg.message = 0x0001
        self.assertEqual(flt.nativeEventFilter(QByteArray(b"windows_generic_MSG"), void_ptr), (False, 0))
        msg.message = WM_HOTKEY
        msg.wParam = hotkey_id + 1
        self.assertEqual(flt.nativeEventFilter(QByteArray(b"windows_generic_MSG"), void_ptr), (False, 0))
        self.assertEqual(flt.nativeEventFilter(QByteArray(b"windows_generic_MSG"), None), (False, 0))
        self.assertEqual(flt.nativeEventFilter(QByteArray(b"windows_generic_MSG"), shiboken6.VoidPtr(0)), (False, 0))
        self.assertEqual(len(hits), 2)

    @unittest.skipUnless(sys.platform == "win32", "Windows-only Win32 backend check")
    def test_win32_backend_declarations_and_norepeat_flag(self) -> None:
        from ctypes import wintypes as wt

        backend = Win32HotkeyBackend()
        self.assertEqual(list(backend._register.argtypes), [wt.HWND, ct.c_int, wt.UINT, wt.UINT])
        self.assertEqual(backend._register.restype, wt.BOOL)
        self.assertEqual(list(backend._unregister.argtypes), [wt.HWND, ct.c_int])
        self.assertEqual(backend._unregister.restype, wt.BOOL)

        captured: list[tuple[object, int, int, int]] = []

        def fake_register(hwnd, hotkey_id, mods, vk):
            captured.append((hwnd, hotkey_id, mods, vk))
            return 1

        backend._register = fake_register
        ok, err = backend.register(0x4D57, MOD_CONTROL | MOD_ALT, ord("H"))
        self.assertEqual((ok, err), (True, 0))
        self.assertEqual(captured, [(None, 0x4D57, MOD_CONTROL | MOD_ALT | MOD_NOREPEAT, ord("H"))])

        def fake_register_conflict(hwnd, hotkey_id, mods, vk):
            ct.set_last_error(ERROR_HOTKEY_ALREADY_REGISTERED)
            return 0

        backend._register = fake_register_conflict
        self.assertEqual(
            backend.register(0x4D58, MOD_CONTROL | MOD_ALT, ord("H")),
            (False, ERROR_HOTKEY_ALREADY_REGISTERED),
        )

        unreg_calls: list[tuple[object, int]] = []
        backend._unregister = lambda hwnd, hotkey_id: (unreg_calls.append((hwnd, hotkey_id)) or 1)
        self.assertTrue(backend.unregister(0x4D57))
        self.assertEqual(unreg_calls, [(None, 0x4D57)])

    @unittest.skipUnless(sys.platform == "win32", "Windows-only live Win32 RegisterHotKey smoke test")
    def test_win32_live_register_conflict_and_unregister(self) -> None:
        hk1 = GlobalHotkey()
        hk2 = GlobalHotkey()
        self.addCleanup(hk1.unregister)
        self.addCleanup(hk2.unregister)

        # Try a couple of unlikely-to-be-occupied combos so CI/dev desktops stay reliable
        chosen = None
        last_msg = ""
        for candidate in ("Ctrl+Alt+Shift+F12", "Ctrl+Alt+Shift+F11", "Ctrl+Alt+Shift+F10"):
            ok, last_msg = hk1.register(candidate)
            if ok:
                chosen = candidate
                break
        if chosen is None:
            self.skipTest(f"Live Win32 RegisterHotKey unavailable in this session: {last_msg}")

        self.assertTrue(hk1.active)
        self.assertEqual(hk1.spec, chosen)

        # Second registration of the same live combo must fail with 1409 (already registered)
        ok_dup, msg_dup = hk2.register(chosen)
        self.assertFalse(ok_dup)
        self.assertIn("已被其他程序占用", msg_dup)

        # Clean unregister frees the combo so hk2 can register it
        hk1.unregister()
        self.assertFalse(hk1.active)
        ok_reacquire, _ = hk2.register(chosen)
        self.assertTrue(ok_reacquire)
        hk2.unregister()
        self.assertFalse(hk2.active)


if __name__ == "__main__":
    unittest.main()
