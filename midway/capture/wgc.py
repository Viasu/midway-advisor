"""One explicitly selected HWND per worker. No monitor or desktop fallback."""
import multiprocessing as mp
import threading
import time
from dataclasses import dataclass

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage

from .geometry import Rect


@dataclass(frozen=True)
class Frame:
    run_id: str
    frame_id: int
    captured_ms: int
    window_id: int
    client: Rect
    dpi: int
    image: QImage


def black_frame(image):
    # A conservative rejection heuristic, not a classifier for protected content.
    sample = image.scaled(48, 32, Qt.AspectRatioMode.IgnoreAspectRatio,
                          Qt.TransformationMode.FastTransformation)
    gray = sample.convertToFormat(QImage.Format.Format_Grayscale8)
    return max(gray.constBits()) <= 5


def error_message(error):
    if isinstance(error, ImportError):
        return "缺少 WGC 组件，请安装 requirements-desktop.txt"
    if isinstance(error, PermissionError):
        return "系统拒绝窗口捕获，请使用手动或离线回放"
    if isinstance(error, ValueError):
        return str(error)
    code = getattr(error, "winerror", None)
    suffix = f"0x{code & 0xffffffff:08X}" if code is not None else type(error).__name__
    return f"WGC 捕获失败（{suffix}），请使用手动或离线回放"


class Capture:
    """One short-lived WGC process per session, one pending image on the Qt side."""
    def __init__(self, target, run_id):
        self.target = target
        self.run_id = run_id
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._pending = None
        self.error = None
        self.thread = threading.Thread(target=self._work, name="Midway-WGC")

    def start(self):
        self.thread.start()

    def stop(self):
        self._stop.set()
        with self._lock:
            self._pending = None

    def take(self):
        with self._lock:
            result, self._pending = self._pending, None
        return result

    def _send(self, frame, message=""):
        with self._lock:
            if not self._stop.is_set():
                self._pending = frame, message

    def _work(self):
        try:
            self._capture()
        except Exception as error:
            self.error = error_message(error)

    def _capture(self):
        # Some Windows builds retain handles after Close on a capture item/pool.
        # A per-session process also lets the host recover from a stalled GPU read.
        ctx = mp.get_context("spawn")
        stop = ctx.Event()
        reader, writer = ctx.Pipe(duplex=False)
        child = ctx.Process(target=_run_session, args=(self.target, stop, writer), daemon=True)
        with reader, writer:
            child.start()
            writer.close()
            try:
                while not self._stop.is_set():
                    if not reader.poll(.05):
                        if not child.is_alive():
                            break
                        continue
                    try:
                        data = reader.recv()
                    except EOFError:
                        break
                    if isinstance(data, str):
                        self._send(None, data)
                        continue
                    if data[0] is None:
                        self.error = data[1]
                        break
                    sequence, captured, client, dpi = data
                    try:
                        pixels = reader.recv_bytes(4*client.width*client.height)
                    except EOFError:
                        break
                    if len(pixels) != 4*client.width*client.height:
                        raise ValueError("捕获帧不完整")
                    image = QImage(pixels, client.width, client.height, client.width*4, QImage.Format.Format_RGB32)
                    self._send(Frame(self.run_id, sequence, captured, self.target.hwnd, client, dpi, image))
            finally:
                stop.set()
                reader.close()
                child.join(2)
                if child.is_alive():
                    child.terminate()
                    child.join()
                    self.error = "捕获进程未及时退出，已关闭"
                elif child.exitcode and not self.error:
                    self.error = "捕获进程异常退出，请重新开始"
                child.close()


def _run_session(target, stop, writer):
    import ctypes as ct

    with writer:
        try:
            # This process has no QApplication to establish per-monitor awareness.
            ct.windll.user32.SetThreadDpiAwarenessContext(ct.c_void_p(-4))
            import winrt.runtime as runtime
            runtime.init_apartment(runtime.MTA)
            try:
                _Session(target, stop, writer).capture()
            finally:
                runtime.uninit_apartment()
        except (BrokenPipeError, EOFError):
            return
        except Exception as error:
            if not stop.is_set():
                try:
                    writer.send((None, error_message(error)))
                except (BrokenPipeError, EOFError, OSError):
                    pass


class _Session:
    def __init__(self, target, stop, writer):
        self.target = target
        self._stop = stop
        self.writer = writer

    def capture(self):
        from winrt.windows.graphics.capture import Direct3D11CaptureFramePool, GraphicsCaptureSession
        from winrt.windows.graphics.capture.interop import create_for_window
        from winrt.windows.graphics.directx import DirectXPixelFormat
        from winrt.windows.graphics.directx.direct3d11.interop import create_direct3d11_device

        if not GraphicsCaptureSession.is_supported():
            raise ValueError("当前系统不支持 WGC，请使用手动或离线回放")
        state = self.target.inspect()
        if not state or not state.visible or self._stop.is_set():
            return
        item = create_for_window(self.target.hwnd)
        closed = threading.Event()
        token = item.add_closed(lambda *_: closed.set())
        try:
            pixel_format = DirectXPixelFormat.B8_G8_R8_A8_UINT_NORMALIZED
            with create_direct3d11_device() as device:
                self._stream(item, closed, device, Direct3D11CaptureFramePool, pixel_format)
        finally:
            item.remove_closed(token)

    def _stream(self, item, closed, device, pool_type, pixel_format):
        sequence = 0
        invalid_since = time.monotonic()
        last_size = None
        retried = False
        while not self._stop.is_set() and not closed.is_set():
            size = item.size
            if size.width <= 0 or size.height <= 0:
                if not mp.parent_process().is_alive():
                    return
                state = self.target.inspect()
                if closed.is_set() or not state:
                    raise ValueError("目标窗口已关闭或停止共享")
                if not state.visible:
                    return
                if invalid_since is not None and time.monotonic() - invalid_since > 5:
                    raise ValueError("无可用画面，请尝试窗口模式或改用回放")
                if self._stop.wait(0.065):
                    return
                continue
            with pool_type.create_free_threaded(device, pixel_format, 2, size) as pool, \
                    pool.create_capture_session(item) as session:
                if hasattr(session, "is_cursor_capture_enabled"):
                    session.is_cursor_capture_enabled = False
                session.start_capture()
                while not self._stop.wait(0.065):
                    if not mp.parent_process().is_alive():
                        return
                    state = self.target.inspect()
                    if closed.is_set() or not state:
                        raise ValueError("目标窗口已关闭或停止共享")
                    if not state.visible:
                        return
                    now = time.monotonic()
                    if last_size != state.client.size:
                        last_size = state.client.size
                        invalid_since = now
                        retried = False
                    if invalid_since is not None and now - invalid_since > 5:
                        raise ValueError("无可用画面，请尝试窗口模式或改用回放")
                    raw = pool.try_get_next_frame()
                    if raw is None:
                        # Static windows may not repaint after Recreate discarded the
                        # only resized frame. Request one fresh session for that size.
                        if not retried and invalid_since is not None and now-invalid_since > 0.45:
                            retried = True
                            break
                        continue
                    newer = pool.try_get_next_frame()
                    if newer is not None:
                        raw.close()
                        raw = newer
                    with raw:
                        actual = raw.content_size
                        dimensions = actual.width, actual.height
                        resized = dimensions != (size.width, size.height)
                        crop = state.crop(dimensions)
                        if not resized and crop:
                            captured_ms = time.monotonic_ns() // 1_000_000
                            image = self._read(raw, crop)
                            sequence += 1
                            invalid_since = None
                            if black_frame(image):
                                self.writer.send("检测到黑帧，已收起建议。可停止捕获改用手动模式")
                            else:
                                self.writer.send((sequence, captured_ms, state.client, state.dpi))
                                self.writer.send_bytes(image.constBits())
                            continue
                    if invalid_since is None:
                        invalid_since = time.monotonic()
                    self.writer.send("等待窗口尺寸稳定…")
                    if resized and min(dimensions) > 0:
                        pool.recreate(device, pixel_format, 2, actual)
                        size = actual

    @staticmethod
    def _read(raw, crop):
        from winrt.windows.graphics.imaging import SoftwareBitmap
        with SoftwareBitmap.create_copy_from_surface_async(raw.surface).get() as bmp:
            w, h = bmp.pixel_width, bmp.pixel_height
            pixels = bytearray(w*h*4)
            bmp.copy_to_buffer(pixels)
            image = QImage(pixels, w, h, w*4, QImage.Format.Format_RGB32)
            return image.copy(crop.x, crop.y, crop.width, crop.height)
