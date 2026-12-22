"""System tray controller, programmatic icon, and global hotkey dialog."""
from __future__ import annotations

from PySide6.QtCore import QObject, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QIcon, QKeySequence, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QKeySequenceEdit,
    QLabel,
    QMenu,
    QPushButton,
    QSystemTrayIcon,
    QVBoxLayout,
)

from midway.ui.settings import DEFAULT_HOTKEY, parse_hotkey

_QT_TOKEN_MAP = {
    "win": "Meta",
    "pageup": "PgUp",
    "pagedown": "PgDown",
    "insert": "Ins",
    "delete": "Del",
}


def _to_qt_sequence(spec: str) -> QKeySequence:
    tokens = []
    for raw in spec.split("+"):
        token = raw.strip()
        if not token:
            continue
        tokens.append(_QT_TOKEN_MAP.get(token.lower(), token))
    return QKeySequence("+".join(tokens))


def make_tray_icon() -> QIcon:
    """Create a crisp programmatic 64x64 icon without external binary assets."""
    pixmap = QPixmap(64, 64)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    try:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setBrush(QColor("#101D24"))
        painter.setPen(QPen(QColor("#416166"), 3.0))
        painter.drawRoundedRect(QRectF(2.0, 2.0, 60.0, 60.0), 12.0, 12.0)

        mark = QPainterPath()
        mark.moveTo(17.0, 46.0)
        mark.lineTo(17.0, 19.0)
        mark.lineTo(32.0, 36.0)
        mark.lineTo(47.0, 19.0)
        mark.lineTo(47.0, 46.0)
        pen = QPen(
            QColor("#7DE0BF"),
            6.0,
            Qt.PenStyle.SolidLine,
            Qt.PenCapStyle.RoundCap,
            Qt.PenJoinStyle.RoundJoin,
        )
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(pen)
        painter.drawPath(mark)
    finally:
        painter.end()
    return QIcon(pixmap)


class HotkeyDialog(QDialog):
    """Dialog for recording and validating a global hide/show hotkey."""

    def __init__(self, current: str | None = DEFAULT_HOTKEY, parent=None):
        super().__init__(parent)
        self.setWindowTitle("设置全局快捷键")
        self.setModal(True)
        self.resize(440, 190)
        self.setStyleSheet("""
            QDialog { background:#0b161c; color:#edf7f8 }
            QLabel { color:#c4d7de; font-size:14px }
            QKeySequenceEdit, QLineEdit {
                background:#142931; color:#edf7f8; border:1px solid #315460;
                padding:7px; border-radius:6px; font-size:14px
            }
            QPushButton {
                background:#19333e; color:#def2f0; border:1px solid #315460;
                padding:7px 12px; border-radius:6px; font-size:14px
            }
            QPushButton:hover { background:#24515c }
        """)
        self._canonical: str | None = None
        self._last_error: str = ""

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(10)

        hint = QLabel("按下新的全局快捷键用于显隐建议（需包含 Ctrl / Alt / Shift / Win 至少一个修饰键）：")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        self.editor = QKeySequenceEdit(self)
        if hasattr(self.editor, "setMaximumSequenceLength"):
            self.editor.setMaximumSequenceLength(1)
        initial = (current or "").strip() or DEFAULT_HOTKEY
        self.editor.setKeySequence(_to_qt_sequence(initial))
        self.editor.keySequenceChanged.connect(self._on_sequence_changed)
        layout.addWidget(self.editor)

        self.error_label = QLabel()
        self.error_label.setWordWrap(True)
        self.error_label.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.error_label)

        buttons = QHBoxLayout()
        layout.addLayout(buttons)

        self.reset_button = QPushButton(f"恢复默认 ({DEFAULT_HOTKEY})")
        self.reset_button.setAutoDefault(False)
        self.reset_button.clicked.connect(self.reset_default)
        buttons.addWidget(self.reset_button)

        buttons.addStretch()

        self.cancel_button = QPushButton("取消")
        self.cancel_button.setAutoDefault(False)
        self.cancel_button.clicked.connect(self.reject)
        buttons.addWidget(self.cancel_button)

        self.confirm_button = QPushButton("确定")
        self.confirm_button.setDefault(True)
        self.confirm_button.clicked.connect(self.accept)
        buttons.addWidget(self.confirm_button)

        self._validate()

    def _raw_text(self) -> str:
        return self.editor.keySequence().toString(QKeySequence.SequenceFormat.PortableText).strip()

    def _on_sequence_changed(self, _sequence) -> None:
        self._canonical = None
        self._validate()

    def _validate(self) -> tuple[bool, str]:
        raw = self._raw_text()
        try:
            _mods, _vk, canonical = parse_hotkey(raw)
        except ValueError as error:
            message = str(error)
            self._last_error = message
            self.error_label.setStyleSheet("color:#ffd384;font-size:13px")
            self.error_label.setText(message)
            return False, message
        self._last_error = ""
        self.error_label.setStyleSheet("color:#7de0bf;font-size:13px")
        self.error_label.setText(f"当前组合键：{canonical}")
        return True, canonical

    def reset_default(self) -> None:
        self.editor.setKeySequence(_to_qt_sequence(DEFAULT_HOTKEY))
        self._validate()

    def accept(self) -> None:
        ok, value = self._validate()
        if not ok:
            return
        self._canonical = value
        super().accept()

    def hotkey_text(self) -> str:
        if self._canonical is not None:
            return self._canonical
        raw = self._raw_text()
        try:
            return parse_hotkey(raw)[2]
        except ValueError:
            return raw


class TrayController(QObject):
    """Manages the system tray icon and menu without assuming a live tray backend."""

    toggle_window_requested = Signal()
    toggle_advice_requested = Signal(bool)
    open_console_requested = Signal()
    configure_hotkey_requested = Signal()
    quit_requested = Signal()

    def __init__(self, parent=None, *, icon: QIcon | None = None):
        super().__init__(parent)
        self.icon = icon if icon is not None else make_tray_icon()
        self.menu = QMenu()
        self._tooltip = "Midway Advisor"
        self._is_shutdown = False

        self.action_toggle_window = self.menu.addAction("显示 / 隐藏主窗口")
        self.action_toggle_window.triggered.connect(self.toggle_window_requested.emit)

        self.action_advice = self.menu.addAction("显示建议")
        self.action_advice.setCheckable(True)
        self.action_advice.setChecked(True)
        self.action_advice.toggled.connect(self.toggle_advice_requested.emit)

        self.action_console = self.menu.addAction("打开手动控制台")
        self.action_console.triggered.connect(self.open_console_requested.emit)

        self.action_hotkey = self.menu.addAction("设置全局快捷键…")
        self.action_hotkey.triggered.connect(self.configure_hotkey_requested.emit)

        self.menu.addSeparator()

        self.action_quit = self.menu.addAction("退出 Midway Advisor")
        self.action_quit.triggered.connect(self.quit_requested.emit)

        self.available = QSystemTrayIcon.isSystemTrayAvailable()
        self.tray: QSystemTrayIcon | None = None
        if self.available:
            self.tray = QSystemTrayIcon(self.icon, self)
            self.tray.setContextMenu(self.menu)
            self.tray.setToolTip(self._tooltip)
            self.tray.activated.connect(self._on_activated)
            self.tray.show()

    @property
    def tooltip(self) -> str:
        return self._tooltip

    @property
    def is_shutdown(self) -> bool:
        return self._is_shutdown

    def _on_activated(self, reason) -> None:
        if reason in (
            QSystemTrayIcon.ActivationReason.Trigger,
            QSystemTrayIcon.ActivationReason.DoubleClick,
        ):
            self.toggle_window_requested.emit()

    def set_advice_enabled(self, enabled: bool) -> None:
        state = bool(enabled)
        if self.action_advice.isChecked() == state:
            return
        blocked = self.action_advice.blockSignals(True)
        try:
            self.action_advice.setChecked(state)
        finally:
            self.action_advice.blockSignals(blocked)

    def set_hotkey_status(self, spec: str | None, active: bool, error: str = "") -> None:
        if active and spec:
            self.action_hotkey.setText(f"设置全局快捷键… ({spec})")
            tooltip = f"Midway Advisor\n全局快捷键：{spec}（显示/隐藏建议）"
        else:
            suffix = f"（{spec} 不可用）" if spec else "（未启用）"
            self.action_hotkey.setText(f"设置全局快捷键… {suffix}")
            detail = error.strip() if error else "全局快捷键未启用，仍可通过托盘控制或退出"
            if "托盘" not in detail:
                detail = f"{detail}（仍可通过托盘控制或退出）"
            tooltip = f"Midway Advisor\n{detail}"
        self._tooltip = tooltip
        if self.tray is not None:
            self.tray.setToolTip(tooltip)

    def shutdown(self) -> None:
        if self._is_shutdown:
            return
        self._is_shutdown = True
        if self.tray is not None:
            self.tray.hide()
            self.tray.setContextMenu(None)
