"""Read-only Win32 queries for explicitly selected top-level windows."""
import ctypes as ct
import os
from ctypes import wintypes as wt
from dataclasses import dataclass

from .geometry import Rect, WindowState

user = ct.WinDLL("user32")
dwm = ct.WinDLL("dwmapi")
kernel = ct.WinDLL("kernel32")
_EnumProc = ct.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000


def _api(lib, name, result, *arguments):
    fn = getattr(lib, name)
    fn.argtypes = arguments
    fn.restype = result
    return fn


_enum = _api(user, "EnumWindows", wt.BOOL, _EnumProc, wt.LPARAM)
_owner = _api(user, "GetWindowThreadProcessId", wt.DWORD, wt.HWND, ct.POINTER(wt.DWORD))
_visible = _api(user, "IsWindowVisible", wt.BOOL, wt.HWND)
_iconic = _api(user, "IsIconic", wt.BOOL, wt.HWND)
_text = _api(user, "GetWindowTextW", ct.c_int, wt.HWND, wt.LPWSTR, ct.c_int)
_class = _api(user, "GetClassNameW", ct.c_int, wt.HWND, wt.LPWSTR, ct.c_int)
_client = _api(user, "GetClientRect", wt.BOOL, wt.HWND, ct.POINTER(wt.RECT))
_outer = _api(user, "GetWindowRect", wt.BOOL, wt.HWND, ct.POINTER(wt.RECT))
_screen = _api(user, "ClientToScreen", wt.BOOL, wt.HWND, ct.POINTER(wt.POINT))
_dpi = _api(user, "GetDpiForWindow", wt.UINT, wt.HWND)
foreground = _api(user, "GetForegroundWindow", wt.HWND)
_attribute = _api(dwm, "DwmGetWindowAttribute", ct.c_long, wt.HWND, wt.DWORD, ct.c_void_p, wt.DWORD)
_open_process = _api(kernel, "OpenProcess", wt.HANDLE, wt.DWORD, wt.BOOL, wt.DWORD)
_query_image_name = _api(
    kernel, "QueryFullProcessImageNameW", wt.BOOL, wt.HANDLE, wt.DWORD, wt.LPWSTR, ct.POINTER(wt.DWORD)
)
_close_handle = _api(kernel, "CloseHandle", wt.BOOL, wt.HANDLE)


def process_name(pid: int) -> str:
    """Return the lowercase executable basename for *pid*, or empty string on error."""
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
        return ""
    handle = _open_process(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return ""
    try:
        size = wt.DWORD(1024)
        buf = ct.create_unicode_buffer(size.value)
        if not _query_image_name(handle, 0, buf, ct.byref(size)):
            return ""
        raw = buf.value.replace("/", "\\").strip()
        if not raw:
            return ""
        return raw.rsplit("\\", 1)[-1].casefold()
    except OSError:
        return ""
    finally:
        _close_handle(handle)


def _cloaked(hwnd):
    value = wt.DWORD()
    return _attribute(hwnd, 14, ct.byref(value), ct.sizeof(value)) == 0 and bool(value.value)


def _rect(native):
    return Rect(native.left, native.top, native.right-native.left, native.bottom-native.top)


def _identity(hwnd):
    pid = wt.DWORD()
    thread = _owner(hwnd, ct.byref(pid))
    name = ct.create_unicode_buffer(256)
    if not thread or not _class(hwnd, name, len(name)):
        return None
    return pid.value, thread, name.value


@dataclass(frozen=True)
class Target:
    hwnd: int
    identity: tuple[int, int, str]
    title: str
    process: str = ""

    def inspect(self):
        """None means destroyed/replaced. A hidden window stays bound, with no pixels."""
        hwnd = self.hwnd
        if _identity(hwnd) != self.identity:
            return None
        dpi = _dpi(hwnd) or 96
        empty = Rect(0, 0, 0, 0)
        hidden = WindowState(empty, empty, empty, dpi, False, False)
        if _iconic(hwnd) or not _visible(hwnd) or _cloaked(hwnd):
            return hidden
        raw, outer, frame = wt.RECT(), wt.RECT(), wt.RECT()
        if not _client(hwnd, ct.byref(raw)) or not _outer(hwnd, ct.byref(outer)):
            return hidden
        a, b = wt.POINT(raw.left, raw.top), wt.POINT(raw.right, raw.bottom)
        if not _screen(hwnd, ct.byref(a)) or not _screen(hwnd, ct.byref(b)):
            return hidden
        client = Rect(min(a.x,b.x), min(a.y,b.y), abs(b.x-a.x), abs(b.y-a.y))
        if client.width == 0 or client.height == 0:
            return hidden
        # DWMWA_EXTENDED_FRAME_BOUNDS is in physical desktop pixels.
        if _attribute(hwnd, 9, ct.byref(frame), ct.sizeof(frame)) != 0:
            frame = outer
        return WindowState(client, _rect(frame), _rect(outer), dpi, hwnd == foreground(), True)


def candidates():
    targets = []

    @_EnumProc
    def visit(hwnd, _):
        if not _visible(hwnd) or _cloaked(hwnd):
            return True
        identity = _identity(hwnd)
        if not identity or identity[0] == os.getpid() or identity[2] in ("Progman", "WorkerW", "Shell_TrayWnd"):
            return True
        title = ct.create_unicode_buffer(512)
        if _text(hwnd, title, len(title)) and title.value.strip():
            targets.append(Target(hwnd, identity, title.value.strip(), process_name(identity[0])))
        return True

    if not _enum(visit, 0):
        raise OSError("无法枚举窗口")
    return targets


def is_dota2_target(target) -> bool:
    """Return True if *target* belongs to the ``dota2.exe`` process."""
    raw = (getattr(target, "process", "") or "").replace("/", "\\").strip()
    return raw.rsplit("\\", 1)[-1].casefold() == "dota2.exe"


def find_dota2_target(targets=None) -> Target | None:
    """Find the best matching Dota 2 window, preferring the largest visible client area."""
    if targets is None:
        try:
            targets = candidates()
        except OSError:
            return None
    matches = [t for t in targets if is_dota2_target(t)]
    if not matches:
        return None

    def rank(target):
        state = target.inspect()
        visible_area = state.client.width * state.client.height if (state and state.visible) else 0
        title_hit = "dota 2" in (getattr(target, "title", "") or "").casefold()
        return (visible_area, title_hit)

    return max(matches, key=rank)
