"""Manual binding and optional capture for one Windows window."""
import uuid
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import Qt, QSaveFile, QIODevice, QStandardPaths, QEvent
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QPushButton, QLabel,
                               QDialog, QLineEdit, QListWidget, QMessageBox, QFileDialog, QSizePolicy)

from midway.capture.wgc import Capture
from midway.ui.overlay import TEST_CARD


class WindowPicker(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle("绑定外部窗口")
        self.resize(600, 410)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.addWidget(QLabel("选择允许查看的窗口。绑定后需另行点击「开始捕获」。"))
        search = QHBoxLayout()
        layout.addLayout(search)
        self.query = QLineEdit()
        self.query.setPlaceholderText("搜索窗口标题或 PID")
        self.query.setClearButtonEnabled(True)
        search.addWidget(self.query)
        self.query.textChanged.connect(self.filter)
        refresh = QPushButton("刷新")
        refresh.setAutoDefault(False)
        refresh.clicked.connect(self.reload)
        search.addWidget(refresh)
        self.listing = QListWidget()
        self.listing.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        layout.addWidget(self.listing)
        bottom = QHBoxLayout()
        layout.addLayout(bottom)
        self.count = QLabel()
        bottom.addWidget(self.count, 1)
        cancel = QPushButton("取消")
        cancel.clicked.connect(self.reject)
        bottom.addWidget(cancel)
        self.confirm = QPushButton("绑定所选窗口")
        self.confirm.clicked.connect(self.accept)
        self.confirm.setDefault(True)
        bottom.addWidget(self.confirm)
        self.listing.currentRowChanged.connect(lambda row: self.confirm.setEnabled(row >= 0))
        self.listing.itemDoubleClicked.connect(self.accept)
        self.reload()

    def reload(self):
        from midway.capture.windows import candidates
        try:
            self.windows = candidates()
        except OSError as error:
            self.windows = []
            QMessageBox.warning(self, "无法列出窗口", str(error))
        self.filter()

    def filter(self):
        query = self.query.text().strip().casefold()
        self.listing.clear()
        self.matches = []
        for window in self.windows:
            proc_tag = f"    ·    {window.process}" if getattr(window, "process", "") else ""
            label = f"{window.title}{proc_tag}    ·    PID {window.identity[0]} / {window.hwnd:X}"
            if query in label.casefold():
                self.matches.append(window)
                self.listing.addItem(label)
        self.count.setText(f"{len(self.matches)} 个窗口" if self.matches else "没有匹配窗口，请刷新或更换关键词")
        self.confirm.setEnabled(False)
        if query and len(self.matches) == 1:
            self.listing.setCurrentRow(0)

    def selected(self):
        row = self.listing.currentRow()
        return self.matches[row] if row >= 0 else None


def choose_target(parent):
    picker = WindowPicker(parent)
    try:
        if picker.exec() == QDialog.DialogCode.Accepted:
            return picker.selected()
    finally:
        picker.deleteLater()


def save_png(image, path):
    output = QSaveFile(str(path))
    if not output.open(QIODevice.OpenModeFlag.WriteOnly):
        raise OSError(output.errorString())
    if not image.save(output, "PNG"):
        output.cancelWriting()
        raise OSError("PNG 编码失败")
    if not output.commit():
        raise OSError(output.errorString())


class ExternalView(QWidget):
    def __init__(self, overlay):
        super().__init__()
        self.overlay = overlay
        self.target = self.worker = self.frame = None
        self.retiring = []
        self.suspended = False
        self.failure = None
        self._failure_result_key = None
        root = QVBoxLayout(self)
        root.setContentsMargins(0,0,0,0)
        bar = QHBoxLayout()
        root.addLayout(bar)
        self.name = QLabel()
        self.name.setTextFormat(Qt.TextFormat.PlainText)
        self.name.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        bar.addWidget(self.name, 1)
        self.back_manual = QPushButton("切回手动")
        self.back_manual.clicked.connect(self.manual)
        self.back_manual.hide()
        self.test = QPushButton("测试卡")
        self.test.setCheckable(True)
        self.test.clicked.connect(self.manual)
        self.capture = QPushButton("开始捕获")
        self.capture.setCheckable(True)
        self.capture.toggled.connect(self._toggle)
        self.save = QPushButton("保存截图…")
        self.save.clicked.connect(self._save)
        self.release = QPushButton("解除绑定")
        for button in [self.back_manual, self.test, self.capture, self.save, self.release]:
            bar.addWidget(button)
        self.area = QLabel()
        self.area.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.area.setTextFormat(Qt.TextFormat.PlainText)
        self.area.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
        self.area.setStyleSheet("background:#142931;color:#c9dedf;font-size:16px;border-radius:9px")
        self.area.setWordWrap(True)
        self.area.installEventFilter(self)
        root.addWidget(self.area, 1)
        self.info = QLabel()
        self.info.setTextFormat(Qt.TextFormat.PlainText)
        root.addWidget(self.info)

    def attach(self, target):
        self.detach()
        self.target = target
        self.suspended = False
        self.test.setEnabled(True)
        self.capture.setEnabled(True)
        self.name.setText(f"{target.title[:36]}   ·   PID {target.identity[0]}")
        self._toggle(False)

    def detach(self):
        self.overlay.hide()
        self.capture.setChecked(False)
        self._stop()
        self.test.setChecked(False)
        self.failure = None
        self._failure_result_key = None
        self.back_manual.hide()
        self.frame = self.target = None
        self.area.clear()
        self.info.clear()
        self.name.clear()
        self.save.setEnabled(False)

    def _stop(self):
        if self.worker:
            self.worker.stop()
            self.retiring.append(self.worker)
            self.worker = None

    def shutdown(self):
        self.detach()
        for worker in self.retiring:
            worker.thread.join()

    def _clear(self, message):
        self.frame = None
        self.save.setEnabled(False)
        self.area.setText(message)

    @staticmethod
    def _result_key(result):
        if isinstance(result, dict) and "run_id" in result and "revision" in result:
            return (result["run_id"], result["revision"])
        return None

    def manual(self):
        if self.failure:
            self._toggle(False)

    def _toggle(self, checked):
        self._stop()
        self.failure = None
        self._failure_result_key = None
        self.back_manual.hide()
        self.capture.setText("停止捕获" if checked else "开始捕获")
        self._clear("等待首帧…" if checked else
                    "已绑定，尚未捕获画面\n\n可打开手动控制台，或启用测试卡后切回目标窗口。\n"
                    "点击「开始捕获」可预览客户区，仅「保存截图」会写入文件。")

    def _save(self):
        frame = self.frame
        if not frame:
            return
        pictures = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.PicturesLocation)
        default = Path(pictures) / datetime.now().strftime("Midway-%Y%m%d-%H%M%S.png")
        path, _ = QFileDialog.getSaveFileName(self, "保存当前客户区", str(default), "PNG 图片 (*.png)")
        if path:
            try:
                save_png(frame.image, path)
            except OSError as error:
                QMessageBox.warning(self, "截图未保存", str(error))

    def _draw(self):
        if self.frame:
            scale = self.area.devicePixelRatioF()
            scaled = self.frame.image.scaled(self.area.size()*scale, Qt.AspectRatioMode.KeepAspectRatio,
                                             Qt.TransformationMode.SmoothTransformation)
            scaled.setDevicePixelRatio(scale)
            self.area.setPixmap(QPixmap.fromImage(scaled))

    def eventFilter(self, obj, event):
        if obj is self.area and event.type() in (QEvent.Type.Resize, QEvent.Type.DevicePixelRatioChange):
            self._draw()
        return super().eventFilter(obj, event)

    def _poll(self, state, result_key=None):
        if self.worker is None:
            if self.retiring:
                return
            self.worker = Capture(self.target, uuid.uuid4().hex)
            self.worker.start()
        done = not self.worker.thread.is_alive()
        update = self.worker.take()
        if done:
            failure = self.worker.error or "捕获已结束，请重新开始"
            self.capture.setChecked(False)
            self.failure = failure
            self._failure_result_key = result_key
            self.back_manual.setVisible(True)
            self._clear(failure)
            return
        if self.frame and self.frame.client.size != state.client.size:
            self._clear("等待新尺寸的画面…")
        if update:
            frame, message = update
            if frame is None:
                self._clear(message)
            elif frame.client.size == state.client.size:
                self.frame = frame
                self.save.setEnabled(True)
                self._draw()

    def refresh(self, result, enabled):
        self.retiring = [w for w in self.retiring if w.thread.is_alive()]
        if not self.target:
            return
        state = self.target.inspect()
        if not state:
            self.detach()
            self.test.setEnabled(False)
            self.capture.setEnabled(False)
            self._clear("目标窗口已关闭，已解除绑定。请选择其他窗口或返回示例。")
            return
        if not state.visible:
            self.suspended = True
            self._stop()
            self.overlay.hide()
            self._clear("目标窗口已最小化或不可见，恢复后继续")
            self.info.setText("已暂停")
            return
        if self.suspended:
            self.suspended = False
            if self.failure:
                self._clear(self.failure)
            else:
                self._toggle(self.capture.isChecked())
        result_key = self._result_key(result)
        if self.capture.isChecked():
            self._poll(state, result_key)
        if self.failure and not self.capture.isChecked():
            if result_key is not None and result_key != self._failure_result_key:
                self.manual()
        self.back_manual.setVisible(bool(self.failure))
        active = "前台" if state.focused else "失焦 · 已隐藏建议"
        status = "手动模式"
        if self.frame:
            status = f"WGC  ·  第 {self.frame.frame_id} 帧  ·  仅内存预览"
        elif self.capture.isChecked() or self.failure:
            status = "暂无可用画面"
            keep_build = not self.failure and isinstance(result, dict) and result.get("hero_build")
            if not keep_build:
                enabled = False
        self.info.setText(f"{active}   /   {state.client.width} × {state.client.height} px   /   "
                          f"{state.dpi} DPI   /   {status}")
        if self.test.isChecked():
            result = TEST_CARD
        self.overlay.external(state, result if enabled else None)
