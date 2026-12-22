"""Windows global hotkey registration and Qt native event dispatch."""
from __future__ import annotations

import ctypes as ct
import sys
from typing import Protocol

from PySide6.QtCore import QAbstractNativeEventFilter, QCoreApplication, QObject, Signal

from midway.ui.settings import parse_hotkey

if sys.platform == "win32":
    from ctypes import wintypes as wt
else:
    wt = None

MOD_NOREPEAT = 0x4000
WM_HOTKEY = 0x0312
ERROR_HOTKEY_ALREADY_REGISTERED = 1409

_HOTKEY_ID_START = 0x4D57  # "MW"
_HOTKEY_ID_MAX = 0xBFFF
_next_hotkey_id = _HOTKEY_ID_START

_WINDOWS_MSG_TYPES = (b"windows_generic_MSG", b"windows_dispatcher_MSG")


def _allocate_hotkey_id() -> int:
    global _next_hotkey_id
    allocated = _next_hotkey_id
    _next_hotkey_id = _HOTKEY_ID_START if allocated >= _HOTKEY_ID_MAX else allocated + 1
    return allocated


class HotkeyBackend(Protocol):
    def register(self, hotkey_id: int, modifiers: int, vk: int) -> tuple[bool, int]: ...
    def unregister(self, hotkey_id: int) -> bool: ...


class Win32HotkeyBackend:
    """Default Win32 RegisterHotKey / UnregisterHotKey backend."""

    def __init__(self) -> None:
        if sys.platform != "win32" or wt is None:
            raise RuntimeError("Win32HotkeyBackend is only available on Windows")
        user32 = ct.WinDLL("user32", use_last_error=True)
        register_fn = user32.RegisterHotKey
        register_fn.argtypes = [wt.HWND, ct.c_int, wt.UINT, wt.UINT]
        register_fn.restype = wt.BOOL

        unregister_fn = user32.UnregisterHotKey
        unregister_fn.argtypes = [wt.HWND, ct.c_int]
        unregister_fn.restype = wt.BOOL

        self._user32 = user32
        self._register = register_fn
        self._unregister = unregister_fn

    def register(self, hotkey_id: int, modifiers: int, vk: int) -> tuple[bool, int]:
        ct.set_last_error(0)
        ok = bool(self._register(None, hotkey_id, modifiers | MOD_NOREPEAT, vk))
        if ok:
            return True, 0
        return False, int(ct.get_last_error())

    def unregister(self, hotkey_id: int) -> bool:
        return bool(self._unregister(None, hotkey_id))


class _WinHotkeyEventFilter(QAbstractNativeEventFilter):
    def __init__(self, owner: GlobalHotkey) -> None:
        super().__init__()
        self._owner = owner

    def nativeEventFilter(self, eventType, message):
        if wt is None or message is None:
            return False, 0
        etype = eventType.encode("ascii", "ignore") if isinstance(eventType, str) else bytes(eventType)
        if etype not in _WINDOWS_MSG_TYPES:
            return False, 0
        try:
            addr = int(message)
        except (TypeError, ValueError):
            return False, 0
        if not addr:
            return False, 0
        msg = wt.MSG.from_address(addr)
        if msg.message == WM_HOTKEY and self._owner.handle_wm_hotkey(int(msg.wParam)):
            return True, 0
        return False, 0


class GlobalHotkey(QObject):
    """Manages one thread-level Windows global hotkey and emits ``triggered``."""

    triggered = Signal()

    def __init__(
        self,
        parent: QObject | None = None,
        *,
        backend: HotkeyBackend | None = None,
        app: QCoreApplication | None = None,
    ) -> None:
        super().__init__(parent)
        self._backend: HotkeyBackend | None = backend
        self._app: QCoreApplication | None = app
        self._installed_app: QCoreApplication | None = None
        self._filter: _WinHotkeyEventFilter | None = None

        self._hotkey_id: int | None = None
        self._spec: str | None = None
        self._active: bool = False
        self._last_error: str = ""

        self._install_filter()

    @property
    def spec(self) -> str | None:
        return self._spec

    @property
    def active(self) -> bool:
        return self._active

    @property
    def last_error(self) -> str:
        return self._last_error

    def _get_backend(self) -> HotkeyBackend | None:
        if self._backend is not None:
            return self._backend
        if sys.platform != "win32":
            return None
        self._backend = Win32HotkeyBackend()
        return self._backend

    def _install_filter(self) -> None:
        if self._filter is not None and self._installed_app is not None:
            return
        app = self._app or QCoreApplication.instance()
        if app is None:
            return
        if self._filter is None:
            self._filter = _WinHotkeyEventFilter(self)
        app.installNativeEventFilter(self._filter)
        self._installed_app = app

    def _remove_filter(self) -> None:
        if self._filter is not None and self._installed_app is not None:
            try:
                self._installed_app.removeNativeEventFilter(self._filter)
            except RuntimeError:
                pass
        self._installed_app = None
        self._filter = None

    def handle_wm_hotkey(self, hotkey_id: int) -> bool:
        """Dispatch a WM_HOTKEY notification for the currently active hotkey ID."""
        if self._active and self._hotkey_id is not None and hotkey_id == self._hotkey_id:
            self.triggered.emit()
            return True
        return False

    def register(self, spec: str) -> tuple[bool, str]:
        """Parse and register a new global hotkey.

        On failure, any previously active hotkey remains registered and active.
        """
        try:
            modifiers, vk, canonical = parse_hotkey(spec)
        except ValueError as err:
            msg = str(err)
            if not self._active:
                self._last_error = msg
            return False, msg

        if self._active and self._spec == canonical:
            return True, f"已启用全局快捷键 {canonical}"

        backend = self._get_backend()
        if backend is None:
            msg = "当前平台不支持全局快捷键，请使用窗口内快捷键或托盘控制"
            if not self._active:
                self._last_error = msg
            return False, msg

        new_id = _allocate_hotkey_id()
        ok, winerror = backend.register(new_id, modifiers, vk)
        if ok:
            self._install_filter()
            old_id = self._hotkey_id if self._active else None
            self._hotkey_id = new_id
            self._spec = canonical
            self._active = True
            self._last_error = ""
            if old_id is not None:
                backend.unregister(old_id)
            return True, f"已启用全局快捷键 {canonical}"

        if winerror == ERROR_HOTKEY_ALREADY_REGISTERED:
            msg = f"全局快捷键 {canonical} 已被其他程序占用，可改键或从托盘控制/退出"
        else:
            msg = f"全局快捷键 {canonical} 注册失败（错误码 {winerror}），可改键或从托盘控制/退出"
        if not self._active:
            self._last_error = msg
        return False, msg

    def unregister(self) -> None:
        """Idempotently unregister any active hotkey and detach the native event filter."""
        if self._active and self._hotkey_id is not None:
            hotkey_id = self._hotkey_id
            backend = self._get_backend()
            if backend is not None:
                backend.unregister(hotkey_id)
        self._active = False
        self._hotkey_id = None
        self._spec = None
        self._remove_filter()
