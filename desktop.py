"""Offline replay and explicitly selected external window preview."""
import json
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import webbrowser
from http.server import ThreadingHTTPServer
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, Signal, QEvent
from PySide6.QtGui import QPixmap, QShortcut, QKeySequence
from PySide6.QtWidgets import (QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QStackedWidget,
                               QPushButton, QComboBox, QLabel, QFileDialog, QSizePolicy, QDialog, QMessageBox,
                               QPlainTextEdit, QDialogButtonBox, QFormLayout)

import app
from midway.capture.offline import frames
from midway.service import Run
from midway.ui.overlay import Overlay
from midway.ui.external import ExternalView, choose_target
from midway.ui.hotkey import GlobalHotkey
from midway.ui.settings import Settings, load_settings, save_settings
from midway.ui.tray import HotkeyDialog, TrayController, make_tray_icon
from midway.ui.vision_review import VisionReview


def demo():
    events = json.loads((app.ROOT / "tests/replays/manual.json").read_text("utf8"))
    run = Run(app.state)
    for revision, event in enumerate(events, 1):
        if event.get("new_run"):
            run = Run(app.state)
        run.submit(dict(event, revision=revision))
        yield run.result, 2300


DEFAULT_VISION_PROFILE = app.ROOT / "midway" / "vision" / "profiles" / "zh_cn_1440p" / "profile.json"


class Preview(QMainWindow):
    bound = Signal(object)
    closed = Signal()

    def __init__(self, url, *, settings_path: Path | None = None, hotkey_backend=None,
                 auto_detect: bool | None = None, dota_finder=None,
                 vision_profile_path: Path | None = None):
        super().__init__()
        self.url = url
        self.settings_path = Path(settings_path) if settings_path is not None else None
        self.settings = load_settings(self.settings_path)
        self._dota_finder = dota_finder
        self._vision_profile_path = Path(vision_profile_path) if vision_profile_path is not None else DEFAULT_VISION_PROFILE
        if auto_detect is not None:
            self._auto_detect_enabled = bool(auto_detect)
        elif dota_finder is not None or bool(url):
            self._auto_detect_enabled = bool(self.settings.auto_attach_dota2)
        else:
            self._auto_detect_enabled = False
        self.auto_build_result = None
        self._auto_hero_id = None
        self._ignored_dota_hwnd = None
        self._auto_vision_attempted = False
        self.app_icon = make_tray_icon()
        self.setWindowIcon(self.app_icon)
        self.setWindowTitle("Midway Advisor · 回放与窗口捕获")
        self.resize(1080, 680)
        self.setStyleSheet("""
            QMainWindow, QWidget#base, WindowPicker {background:#0b161c}
            QLineEdit,QListWidget,QPlainTextEdit {background:#142931;color:#edf7f8;border:1px solid #315460;
                padding:7px;border-radius:6px;font-size:14px}
            QListWidget::item {padding:6px}
            QListWidget::item:selected {background:#225461;color:#adffe6}
            QLabel {color:#c4d7de;font-size:14px}
            QLabel#hotkey_notice {background:#332315;color:#ffd384;border:1px solid #6e4b2a;
                padding:6px 10px;border-radius:6px;font-size:13px}
            QPushButton,QComboBox {background:#19333e;color:#def2f0;border:1px solid #315460;
                padding:7px 12px;border-radius:6px;font-size:14px}
            QPushButton:hover {background:#24515c}
            QPushButton:checked {color:#7de0bf;border-color:#7de0bf}
            QPushButton:disabled {background:#12252e;color:#839da5;border-color:#243f49}
        """)
        base = QWidget()
        base.setObjectName("base")
        self.setCentralWidget(base)
        root = QVBoxLayout(base)
        root.setContentsMargins(16, 14, 16, 14)
        top, bottom = QHBoxLayout(), QHBoxLayout()
        root.addLayout(top)
        self.vision = VisionReview()
        self.reviewed_result = None
        self._vision_demo = None
        vision_bar = QHBoxLayout()
        root.addLayout(vision_bar)
        self.vision_status = QLabel("识别未启用")
        self.vision_status.setWordWrap(True)
        vision_bar.addWidget(self.vision_status, 1)
        self.hero_selector = QComboBox()
        self.hero_selector.setObjectName("hero_selector")
        self.hero_selector.addItem("选择英雄 · Build 推荐", None)
        for hero_key, hero_info in app.CAT.items():
            self.hero_selector.addItem(hero_info[0], hero_key)
        self.hero_selector.currentIndexChanged.connect(self._on_hero_selected)
        vision_bar.addWidget(self.hero_selector)
        self.vision_config = QPushButton("选择识别配置")
        self.vision_config.clicked.connect(self.configure_vision)
        vision_bar.addWidget(self.vision_config)
        if sys.platform == "win32":
            self.vision_demo_button = QPushButton("OCR 合成示例")
            self.vision_demo_button.clicked.connect(self.open_vision_demo)
            vision_bar.addWidget(self.vision_demo_button)
        self.vision_review = QPushButton("核对识别并生成建议")
        self.vision_review.setEnabled(False)
        self.vision_review.clicked.connect(self.review_vision)
        vision_bar.addWidget(self.vision_review)
        self.vision_stop = QPushButton("停用识别")
        self.vision_stop.clicked.connect(self.disable_vision)
        self.vision_stop.setEnabled(False)
        vision_bar.addWidget(self.vision_stop)
        self.hotkey_notice = QLabel()
        self.hotkey_notice.setObjectName("hotkey_notice")
        self.hotkey_notice.setWordWrap(True)
        self.hotkey_notice.setTextFormat(Qt.TextFormat.PlainText)
        self.hotkey_notice.hide()
        root.addWidget(self.hotkey_notice)
        self.area = QLabel()
        self.area.setObjectName("playbackPreview")
        self.area.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.area.setTextFormat(Qt.TextFormat.PlainText)
        self.area.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
        self.area.setStyleSheet("#playbackPreview {background:#172b34;color:#c9dedf;font-size:20px;border-radius:9px}")
        self.pages = QStackedWidget()
        root.addWidget(self.pages, 1)
        self.playback = QWidget()
        layout = QVBoxLayout(self.playback)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.area, 1)
        layout.addLayout(bottom)
        self.info = QLabel()
        layout.addWidget(self.info)
        self.replay_overlay = Overlay(self.area)
        # A Win32 owned tool is forcibly hidden when its controller is minimized.
        # Keep the card independent and close it explicitly in closeEvent.
        self.overlay = Overlay()
        self.external = ExternalView(self.overlay)
        self.external.release.clicked.connect(self.release_external)
        self.pages.addWidget(self.playback)
        self.pages.addWidget(self.external)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.advance)
        self.monitor = QTimer(self)
        self.monitor.timeout.connect(self.refresh)
        self.monitor.start(40)
        self.bound.connect(self.bind)
        self.reader = self.run = self.picture = self.sample = self.path = None
        self.index = 0
        self.duration = 1000
        self.playing = False
        self.ended = False

        def button(bar, text, slot):
            item = QPushButton(text)
            item.clicked.connect(slot)
            bar.addWidget(item)
            return item

        button(top, "示例对局", lambda: self.load(None))
        button(top, "截图目录", self.folder)
        button(top, "打开录屏", self.video)
        if sys.platform == "win32":
            button(top, "绑定外部窗口", self.choose)
        if sys.platform == "win32" or dota_finder is not None:
            self.auto_dota = QPushButton("自动监测 Dota 2")
            self.auto_dota.setObjectName("auto_dota")
            self.auto_dota.setCheckable(True)
            self.auto_dota.setChecked(self._auto_detect_enabled)
            self.auto_dota.toggled.connect(self.set_auto_detect)
            top.addWidget(self.auto_dota)
        top.addStretch()
        self.hotkey_button = button(top, f"快捷键: {self.settings.toggle_hotkey}", self.configure_hotkey)
        button(top, "打开手动控制台", self.open_console)
        self.enabled = QPushButton("显示建议")
        self.enabled.setCheckable(True)
        self.enabled.setChecked(True)
        self.enabled.toggled.connect(self._on_enabled_toggled)
        top.addWidget(self.enabled)
        self.play = button(bottom, "播放", self.toggle)
        button(bottom, "下一帧", self.step)
        button(bottom, "回到开头", lambda: self.load(self.path))
        self.speed = QComboBox()
        self.speed.addItems(["0.25×", "0.5×", "1×", "1.5×", "2×", "4×"])
        self.speed.setCurrentIndex(2)
        self.speed.currentIndexChanged.connect(self.retime)
        bottom.addWidget(self.speed)
        bottom.addStretch()
        bottom.addWidget(QLabel("空格 播放 / 暂停    → 逐帧    H 显隐"))
        for key, callback in [("Space", self.toggle), ("Right", self.step), ("H", self.enabled.click)]:
            QShortcut(QKeySequence(key), self, activated=callback)

        self.tray = TrayController(self, icon=self.app_icon)
        self.tray.set_advice_enabled(self.enabled.isChecked())
        self.tray.toggle_window_requested.connect(self.toggle_window)
        self.tray.toggle_advice_requested.connect(self.set_advice_enabled)
        self.tray.open_console_requested.connect(self.open_console)
        self.tray.configure_hotkey_requested.connect(self.configure_hotkey)
        self.tray.quit_requested.connect(self.quit_app)

        self.hotkey = GlobalHotkey(self, backend=hotkey_backend)
        self.hotkey.triggered.connect(self.toggle_advice)
        ok, message = self.hotkey.register(self.settings.toggle_hotkey)
        self._sync_hotkey_ui(ok, message)

        self.load(None)

        self.dota_watcher = QTimer(self)
        self.dota_watcher.setInterval(1500)
        self.dota_watcher.timeout.connect(self.check_dota2_process)
        if sys.platform == "win32" or dota_finder is not None:
            self.dota_watcher.start()
            if self._auto_detect_enabled:
                QTimer.singleShot(250, self.check_dota2_process)

    def open_console(self):
        if self.url:
            webbrowser.open(self.url)

    def _on_enabled_toggled(self, checked):
        if hasattr(self, "tray"):
            self.tray.set_advice_enabled(checked)
        self.refresh()

    def set_advice_enabled(self, enabled):
        state = bool(enabled)
        if self.enabled.isChecked() != state:
            self.enabled.setChecked(state)
        else:
            if hasattr(self, "tray"):
                self.tray.set_advice_enabled(state)
            self.refresh()

    def toggle_advice(self):
        self.set_advice_enabled(not self.enabled.isChecked())

    def toggle_window(self):
        if self.isVisible() and not self.isMinimized():
            self.hide()
            self.refresh()
        else:
            self.showNormal()
            self.raise_()
            self.activateWindow()
            self.refresh()

    def _sync_hotkey_ui(self, ok, message=""):
        if self.hotkey.active and self.hotkey.spec:
            self.hotkey_button.setText(f"快捷键: {self.hotkey.spec}")
            self.hotkey_button.setToolTip(f"全局显示/隐藏建议快捷键：{self.hotkey.spec}（点击修改）")
            self.hotkey_notice.clear()
            self.hotkey_notice.hide()
            self.tray.set_hotkey_status(self.hotkey.spec, True, "")
        else:
            notice = message or self.hotkey.last_error or "全局快捷键注册失败，仍可通过窗口内 H 键或系统托盘控制/退出"
            self.hotkey_button.setText("快捷键失败 · 改键")
            self.hotkey_button.setToolTip(notice)
            self.hotkey_notice.setText(notice)
            self.hotkey_notice.show()
            self.tray.set_hotkey_status(self.settings.toggle_hotkey, False, notice)

    def apply_hotkey(self, new_spec, *, show_warning=False):
        dialog_parent = self if self.isVisible() else None
        ok, message = self.hotkey.register(new_spec)
        if ok:
            canonical = self.hotkey.spec or new_spec
            self.settings = Settings(toggle_hotkey=canonical, auto_attach_dota2=self.settings.auto_attach_dota2)
            try:
                save_settings(self.settings, self.settings_path)
            except OSError as error:
                warn = f"快捷键 {canonical} 已生效，但保存配置失败：{error}"
                self._sync_hotkey_ui(True, "")
                self.hotkey_notice.setText(warn)
                self.hotkey_notice.show()
                if show_warning:
                    QMessageBox.warning(dialog_parent, "保存设置失败", warn)
                return True, warn
            self._sync_hotkey_ui(True, message)
            return True, message

        if self.hotkey.active and self.hotkey.spec:
            warning = f"{message}（已保留原快捷键 {self.hotkey.spec}）"
            self._sync_hotkey_ui(True, "")
            self.hotkey_notice.setText(warning)
            self.hotkey_notice.show()
            if show_warning:
                QMessageBox.warning(dialog_parent, "全局快捷键设置失败", warning)
            return False, warning

        self._sync_hotkey_ui(False, message)
        if show_warning:
            QMessageBox.warning(dialog_parent, "全局快捷键设置失败", message)
        return False, message

    def configure_hotkey(self):
        current = self.hotkey.spec or self.settings.toggle_hotkey
        dialog_parent = self if self.isVisible() else None
        dialog = HotkeyDialog(current, dialog_parent)
        dialog.setWindowIcon(self.app_icon)
        try:
            if dialog.exec() != QDialog.DialogCode.Accepted:
                return False
            new_spec = dialog.hotkey_text()
        finally:
            dialog.deleteLater()
        ok, _ = self.apply_hotkey(new_spec, show_warning=True)
        return ok

    def quit_app(self):
        self.close()
        qt_app = QApplication.instance()
        if qt_app is not None:
            qt_app.quit()

    def choose(self):
        self.pause()
        target = choose_target(self)
        if target:
            self.attach(target)

    def set_auto_detect(self, enabled):
        state = bool(enabled)
        self._auto_detect_enabled = state
        self.settings = Settings(toggle_hotkey=self.settings.toggle_hotkey, auto_attach_dota2=state)
        try:
            save_settings(self.settings, self.settings_path)
        except OSError:
            pass
        if hasattr(self, "auto_dota") and self.auto_dota.isChecked() != state:
            blocked = self.auto_dota.blockSignals(True)
            try:
                self.auto_dota.setChecked(state)
            finally:
                self.auto_dota.blockSignals(blocked)
        if state:
            self._ignored_dota_hwnd = None
            self.check_dota2_process()

    def release_external(self):
        if self.external.target is not None:
            self._ignored_dota_hwnd = self.external.target.hwnd
        self.load(None)

    def _ensure_default_vision_pipeline(self):
        if self.vision.pipeline is not None or self._auto_vision_attempted:
            return
        self._auto_vision_attempted = True
        if not self._vision_profile_path.is_file():
            self.vision_status.setText("已绑定 Dota 2 · 未找到默认识别配置，可手动选择英雄查看 Build")
            return
        try:
            from midway.vision.ocr_pipeline import OCRPipeline, load_profile
            pipeline = OCRPipeline(load_profile(self._vision_profile_path))
        except (OSError, ValueError, RuntimeError) as error:
            self.vision_status.setText(f"默认识别配置加载失败：{error}")
            return
        self.set_vision_pipeline(pipeline)

    def auto_attach_dota2(self, target):
        self.attach(target)
        self._ensure_default_vision_pipeline()
        if not self.external.capture.isChecked():
            self.external.capture.setChecked(True)
        self.external.name.setText(f"[自动识别 Dota 2] {target.title[:30]}   ·   PID {target.identity[0]}")
        self.refresh()

    def check_dota2_process(self):
        if not self._auto_detect_enabled:
            return
        if self.pages.currentWidget() is self.external and self.external.target is not None:
            return
        if self.path is not None:
            return
        if self._dota_finder is not None:
            target = self._dota_finder()
        elif sys.platform == "win32":
            from midway.capture.windows import find_dota2_target
            target = find_dota2_target()
        else:
            target = None
        if target is None:
            self._ignored_dota_hwnd = None
            return
        if target.hwnd == self._ignored_dota_hwnd:
            return
        self.auto_attach_dota2(target)

    def _sync_hero_selector(self, hero_id):
        if not hasattr(self, "hero_selector"):
            return
        index = self.hero_selector.findData(hero_id)
        target_index = max(0, index)
        if self.hero_selector.currentIndex() == target_index:
            return
        blocked = self.hero_selector.blockSignals(True)
        try:
            self.hero_selector.setCurrentIndex(target_index)
        finally:
            self.hero_selector.blockSignals(blocked)

    def _on_hero_selected(self, _index):
        hero_id = self.hero_selector.currentData()
        self.apply_hero_build(hero_id, source="hero_build")

    def apply_hero_build(self, hero_id: str | None, *, source: str = "hero_build"):
        if not hero_id or hero_id not in app.CAT:
            self.auto_build_result = None
            self._auto_hero_id = None
            self._sync_hero_selector(None)
            self.refresh()
            return None
        run = Run(app.state)
        result = run.submit({"hero": hero_id, "room": 0, "difficulty": 5, "revision": 1})
        result["hero_build"] = True
        if source == "auto_vision":
            result["auto_vision"] = True
        self.auto_build_result = result
        self._auto_hero_id = hero_id
        self._sync_hero_selector(hero_id)
        self.refresh()
        return result

    def attach(self, target):
        self.pause()
        self.vision.reset()
        self.reviewed_result = None
        self.reader.close()
        if self._vision_demo:
            self._vision_demo.cleanup()
            self._vision_demo = None
        self.run = self.sample = self.path = self.picture = None
        self.area.clear()
        self.external.attach(target)
        self.pages.setCurrentWidget(self.external)
        self.refresh()

    def folder(self):
        self.pause()
        selected = QFileDialog.getExistingDirectory(self, "选择截图目录")
        if selected:
            self.load(Path(selected))

    def video(self):
        self.pause()
        selected, _ = QFileDialog.getOpenFileName(self, "选择本地录屏", "", "视频 (*.mp4 *.mkv *.webm *.mov *.avi)")
        if selected:
            self.load(Path(selected))

    def bind(self, run):
        self.disable_vision()
        self.external.test.setChecked(False)
        self.external.manual()
        if self.path is None:
            self.pause()
        self.run = run
        self.refresh()

    def load(self, path):
        self.pause()
        self.vision.reset()
        self.reviewed_result = None
        self.external.detach()
        self.pages.setCurrentWidget(self.playback)
        if self.reader:
            self.reader.close()
        if self._vision_demo and path != Path(self._vision_demo.name)/"frames":
            self._vision_demo.cleanup()
            self._vision_demo = None
        self.path = path
        self.reader = frames(path) if path else demo()
        self.index = 0
        self.ended = False
        self.picture = self.sample = self.run = None
        self.area.clear()
        self.advance()

    def pause(self):
        self.playing = False
        self.timer.stop()
        self.play.setText("播放")

    def toggle(self):
        if self.pages.currentWidget() is self.external:
            return
        if self.playing:
            self.pause()
        else:
            if self.ended:
                self.load(self.path)
            if not self.ended:
                self.playing = True
                self.play.setText("暂停")
                self.schedule()

    def step(self):
        if self.pages.currentWidget() is self.external:
            return
        self.pause()
        if not self.ended:
            self.advance()

    def schedule(self, elapsed=0):
        interval = self.duration / float(self.speed.currentText()[:-1])
        self.timer.start(max(1, round(interval-elapsed)))

    def retime(self):
        if self.timer.isActive():
            self.schedule()

    def advance(self):
        started = time.monotonic()
        self.reviewed_result = None
        try:
            value, self.duration = next(self.reader)
        except StopIteration:
            self.ended = True
            self.pause()
            if not self.index:
                self.area.setText("没有可解码的画面")
            self.refresh()
            return
        except Exception as error:
            self.ended = True
            self.pause()
            self.picture = self.sample = self.run = None
            self.area.setText(f"读取失败\n{error}")
            self.refresh()
            return
        self.index += 1
        if self.path:
            self.picture = QPixmap.fromImage(value)
            self.scale_picture()
        else:
            self.run = None
            self.sample = value
            self.area.setText(["选人  /  狙击手", "R6  ·  1,900 金\n弩炮  1,800 金",
                               "R13  ·  缺一命\n复活  800 金    弩炮  1,800 金",
                               "战斗中  ·  收起建议", "新局  /  莉娜"][self.index-1])
        self.refresh()
        if self.playing:
            self.schedule((time.monotonic()-started)*1000)

    def scale_picture(self):
        if self.picture:
            self.area.setPixmap(self.picture.scaled(self.area.size(), Qt.AspectRatioMode.KeepAspectRatio,
                                                    Qt.TransformationMode.SmoothTransformation))

    def configure_vision(self):
        selected, _ = QFileDialog.getOpenFileName(self, "选择本地 OCR 识别配置", "", "JSON (*.json)")
        if not selected:
            return
        try:
            from midway.vision.ocr_pipeline import OCRPipeline, load_profile
            pipeline = OCRPipeline(load_profile(selected))
        except (OSError, ValueError, RuntimeError) as error:
            QMessageBox.warning(self, "识别配置无法加载", str(error))
            return
        self.set_vision_pipeline(pipeline)

    def open_vision_demo(self):
        from midway.vision.ocr_live_check import create_fixture
        from midway.vision.ocr_pipeline import OCRPipeline, load_profile

        folder = tempfile.TemporaryDirectory(prefix="midway-vision-demo-")
        root = Path(folder.name)
        try:
            image, profile = create_fixture(root)
            replay = root / "frames"
            replay.mkdir()
            for number in range(1, 4):
                shutil.copyfile(image, replay / f"{number:03}.png")
            pipeline = OCRPipeline(load_profile(profile))
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
            folder.cleanup()
            QMessageBox.warning(self, "合成示例无法创建", str(error))
            return
        self.disable_vision()
        self.load(replay)
        self._vision_demo = folder
        self.set_vision_pipeline(pipeline)

    def set_vision_pipeline(self, pipeline):
        self.vision.configure(pipeline)
        self.run = None
        self.reviewed_result = None
        self.vision_stop.setEnabled(True)
        self.refresh()

    def disable_vision(self):
        self.vision.disable()
        self.reviewed_result = None
        self.vision_review.setEnabled(False)
        self.vision_stop.setEnabled(False)
        self.vision_status.setText(self.vision.summary())

    def _refresh_vision(self):
        self.vision.poll()
        if self.vision.pipeline is not None:
            if self.pages.currentWidget() is self.external:
                frame = self.external.frame
                if frame:
                    self.vision.feed(frame.image, frame.run_id, frame.frame_id)
                elif self.vision.stream is not None:
                    self.vision.reset()
            elif self.path and self.picture:
                self.vision.feed(self.picture.toImage(), str(self.path), self.index)
        if self.vision.hero and self.vision.hero in app.CAT and self.vision.hero != self._auto_hero_id and self.run is None:
            self.apply_hero_build(self.vision.hero, source="auto_vision")
        result = self.vision.result
        stale_replay = bool(result and self.path and result[1] != self.index)
        status = "正在识别当前画面" if stale_replay else self.vision.summary()
        self.vision_status.setText(status)
        self.vision_review.setEnabled(bool(result and not stale_replay and result[0].scene not in {"unknown", "combat", "summary"}))

    def review_vision(self):
        self.pause()
        try:
            data, evidence = self.vision.draft()
            if self.path and evidence["source"] != self.index:
                raise ValueError("请等待当前画面的识别结果")
        except ValueError as error:
            QMessageBox.warning(self, "暂时无法核对", str(error))
            return
        image = self.vision.result_image
        stream, source = self.vision.stream, evidence["source"]
        dialog = QDialog(self)
        dialog.setWindowTitle("核对 OCR 识别结果")
        dialog.resize(780, 680)
        layout = QVBoxLayout(dialog)
        label = QLabel(f"画面 {source} · {evidence['scene']}，请核对截图及 JSON。空值须补全或保持未知，确认后生成该画面的建议。")
        label.setWordWrap(True)
        layout.addWidget(label)
        if evidence.get("shop_group_summary"):
            group_summary = QLabel(evidence["shop_group_summary"])
            group_summary.setTextFormat(Qt.TextFormat.PlainText)
            group_summary.setWordWrap(True)
            layout.addWidget(group_summary)
        preview = QLabel()
        if image is not None:
            preview.setPixmap(QPixmap.fromImage(image).scaled(740, 270, Qt.AspectRatioMode.KeepAspectRatio))
        layout.addWidget(preview)
        form = QFormLayout()
        layout.addLayout(form)
        choices = {}
        for key, label_text, rows in (
                ("hero", "英雄", [(key, item[0]) for key, item in app.CAT.items()]),
                ("room", "回合", [(room, f"R{room}") for room in range(17)]),
                ("difficulty", "难度", [(difficulty, str(difficulty)) for difficulty in range(1, 7)])):
            select = QComboBox()
            select.setObjectName(f"vision_{key}")
            select.addItem("待核对", None)
            for value, name in rows:
                select.addItem(name, value)
            index = select.findData(data.pop(key, None))
            select.setCurrentIndex(max(0, index))
            choices[key] = select
            form.addRow(label_text, select)
        layout.addWidget(QLabel("金币、货位、装备及其他状态（可编辑 JSON）"))
        editor = QPlainTextEdit(json.dumps(data, ensure_ascii=False, indent=2))
        layout.addWidget(editor)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("确认并生成建议")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        confirmed = []

        def confirm():
            try:
                manual = json.loads(editor.toPlainText())
                if not isinstance(manual, dict):
                    raise ValueError("核对状态必须为 JSON 对象")
                manual.update({key: select.currentData() for key, select in choices.items()})
                confirmed.append(self.generate_review_advice(manual))
            except (ValueError, KeyError, TypeError) as error:
                QMessageBox.warning(dialog, "请检查输入", str(error))
                return
            dialog.accept()

        buttons.accepted.connect(confirm)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        result = confirmed[0]
        if self.path and not self.playing and stream == str(self.path) and source == self.index:
            self.reviewed_result = result
            self.refresh()
        else:
            advice = result["advice"]
            QMessageBox.information(self, f"画面 {source} 的核对建议", advice["action"] + "\n" + advice["reason"])

    @staticmethod
    def generate_review_advice(data):
        if not isinstance(data, dict) or data.get("hero") is None or data.get("room") is None or data.get("difficulty") is None:
            raise ValueError("请明确核对英雄、回合和难度")
        run = Run(app.state)
        result = run.submit(dict(data, revision=1, shop_revision=1))
        result["reviewed_vision"] = True
        return result

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "picture"):
            self.scale_picture()

    def changeEvent(self, event):
        if (event.type() == QEvent.Type.ActivationChange and not self.isActiveWindow()
                and hasattr(self, "replay_overlay")):
            self.replay_overlay.hide()
        super().changeEvent(event)

    def refresh(self):
        auto_result = self.auto_build_result
        suppress_auto = bool(
            auto_result is not None
            and self.vision.result
            and self.vision.result[0].scene in {"combat", "summary"}
        )
        result = self.reviewed_result or (None if suppress_auto else (auto_result or self.sample))
        mode = "示例轨迹" if not self.path else ("本地媒体 · OCR 核对" if self.vision.pipeline else "本地媒体 · 未启用识别")
        if self._vision_demo and self.path == Path(self._vision_demo.name)/"frames":
            mode = "合成 OCR 示例 · 手动核对"
        closed = False
        if self.run:
            with self.run.changed:
                closed, result = self.run.closed, self.run.result
            if closed:
                result = None
                mode = "手动控制台 · 已断开"
            else:
                if result and (result.get("hide_overlay") or result["advice"]["expires_ms"] <= time.monotonic()*1000):
                    result = None
                mode = "手动控制台" if result else "手动控制台 · 已收起"
        if self.pages.currentWidget() is self.external:
            self.external.refresh(result, self.enabled.isChecked())
            self._refresh_vision()
            return
        if self.run and not self.path:
            if closed:
                self.area.setText("手动控制台已关闭\n可重新打开控制台，或点击「示例对局」继续回放")
            else:
                self.area.setText("手动校正预览\n切回控制台修改输入，返回此窗口查看建议")
        suffix = " · 已结束" if self.ended else ""
        self.info.setText(f"{mode}    /    第 {self.index} 帧{suffix}")
        self.replay_overlay.present(result if self.enabled.isChecked() else None)
        self._refresh_vision()

    def closeEvent(self, event):
        if hasattr(self, "dota_watcher"):
            self.dota_watcher.stop()
        self.monitor.stop()
        self.pause()
        self.vision.close()
        self.hotkey.unregister()
        self.tray.shutdown()
        self.external.shutdown()
        if self.reader:
            self.reader.close()
        if self._vision_demo:
            self._vision_demo.cleanup()
            self._vision_demo = None
        self.overlay.close()
        super().closeEvent(event)
        self.closed.emit()


def main():
    qt = QApplication(sys.argv)
    qt.setWindowIcon(make_tray_icon())
    qt.setQuitOnLastWindowClosed(False)
    with ThreadingHTTPServer(("127.0.0.1", 0), app.Handler) as server:
        server.desktop_key = secrets.token_hex(16)
        window = Preview(f"http://127.0.0.1:{server.server_port}/#desktop={server.desktop_key}")
        window.closed.connect(qt.quit)
        server.bind_run = window.bound.emit
        threading.Thread(target=server.serve_forever, daemon=True).start()
        window.show()
        print(f"Midway Advisor desktop ready · http://127.0.0.1:{server.server_port}/", flush=True)
        try:
            return qt.exec()
        finally:
            window.hotkey.unregister()
            window.tray.shutdown()
            server.shutdown()


if __name__ == "__main__":
    sys.exit(main())
