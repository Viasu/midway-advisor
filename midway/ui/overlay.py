from PySide6.QtCore import Qt, QPoint, QRectF
from PySide6.QtGui import QColor, QFont, QGuiApplication, QLinearGradient, QPainter, QPen
from PySide6.QtWidgets import QWidget, QVBoxLayout, QLabel, QFrame
from midway.capture.geometry import Display, Rect, placement
from midway.data.miluantujian_priors import localize_text, zh_item_name

TEST_CARD = {"room": 0, "test": True}


def _fmt_score(score):
    return f" {score}分" if isinstance(score, (int, float)) else ""


def badge_palette(score):
    """Carnival-noir palette matching Dota 2 Midway of Madness in-game UI."""
    if score >= 80:
        return QColor(18, 44, 34, 234), QColor(12, 28, 22, 240), "#5EC88E", "#8FF0B8"
    if score >= 60:
        return QColor(50, 36, 16, 234), QColor(32, 22, 10, 240), "#D6A84E", "#F8DA8B"
    return QColor(30, 22, 34, 228), QColor(20, 14, 24, 236), "#8A6D43", "#E8DAC2"


def draw_shop_badges(pixmap, badge_items):
    """Draw sleek, compact carnival-brass score pills right-aligned in safe card gutters.

    badge_items: iterable of dicts with keys:
        right_x (optional right-edge anchor) or x (left-edge anchor),
        y (top-left anchor aligned with the item name row),
        score (int), label (optional short tag), highlight (bool).
    """
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    font_score = QFont("Microsoft YaHei UI", 11, QFont.Weight.Bold)
    font_tag = QFont("Microsoft YaHei UI", 8, QFont.Weight.DemiBold)

    for item in badge_items:
        score = int(item["score"])
        bg_top, bg_bot, border_hex, text_hex = badge_palette(score)
        highlight = bool(item.get("highlight"))
        if highlight:
            border_hex = "#E9C46A"
            text_hex = "#FFE39A"

        score_text = f"★ {score}分" if highlight else f"{score}分"
        tag_text = (item.get("label") or "").strip()

        painter.setFont(font_score)
        fm_s = painter.fontMetrics()
        w_s = fm_s.horizontalAdvance(score_text)
        w_t = 0
        if tag_text:
            painter.setFont(font_tag)
            w_t = painter.fontMetrics().horizontalAdvance(tag_text) + 10

        pad_x, pad_y = 9, 4
        width = w_s + w_t + pad_x * 2
        height = max(fm_s.height(), 18) + pad_y * 2

        if "right_x" in item and item["right_x"] is not None:
            left_x = float(item["right_x"]) - width
        else:
            left_x = float(item.get("x", 0))
        top_y = float(item["y"])
        rect = QRectF(left_x, top_y, float(width), float(height))

        # Subtle brass outer glow for top pick
        if highlight:
            glow = rect.adjusted(-2, -2, 2, 2)
            painter.setPen(QPen(QColor(233, 196, 106, 75), 3.0))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(glow, 8, 8)

        # Soft grounded shadow
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(0, 0, 0, 115))
        painter.drawRoundedRect(rect.translated(0, 2), 6, 6)

        # Velvet gradient fill
        grad = QLinearGradient(rect.topLeft(), rect.bottomLeft())
        grad.setColorAt(0.0, bg_top)
        grad.setColorAt(1.0, bg_bot)
        painter.setBrush(grad)
        painter.setPen(QPen(QColor(border_hex), 1.6 if highlight else 1.1))
        painter.drawRoundedRect(rect, 6, 6)

        # Crisp score text
        painter.setFont(font_score)
        painter.setPen(QColor(text_hex))
        painter.drawText(
            QRectF(rect.x() + pad_x, rect.y(), w_s + 2, rect.height()),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            score_text,
        )

        # Compact inline tag (e.g. 可买) separated by a thin brass dot
        if tag_text:
            painter.setFont(font_tag)
            painter.setPen(QColor("#A8E6BF" if "买" in tag_text else "#BFB095"))
            painter.drawText(
                QRectF(rect.x() + pad_x + w_s + 6, rect.y(), w_t, rect.height()),
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                tag_text,
            )

    painter.end()
    return pixmap


def lines(result):
    if result is TEST_CARD:
        return "窗口定位测试", "鼠标穿透 · 失焦隐藏", "打开手动控制台可切换到本局建议", "测试卡 · 不使用游戏数据"
    advice = result["advice"]
    title = f"{result['hero']} · R{result['room']}"
    action = localize_text(advice["action"])
    detail = localize_text(advice["reason"])
    target_scores = result.get("target_scores") or {}
    if advice["scene"] == "hero":
        build_info = result.get("build") or {}
        active_route = build_info.get("active_route") or {}
        route_name = active_route.get("name") or ""
        if route_name:
            action = f"推荐 Build · {route_name}"
            detail = f"开局纪念品：{detail}"
        items = (build_info.get("adjusted_targets") or result["targets"])[:4]
        detail += "\n核心成装\n" + " / ".join(f"{zh_item_name(name)}{_fmt_score(target_scores.get(name))}" for name in items)
        components = list(active_route.get("key_components") or ())[:3]
        if components:
            detail += "\n过渡组件\n" + " / ".join(zh_item_name(name) for name in components)
        skills = list(build_info.get("adjusted_skills") or active_route.get("skill_focus") or result.get("skills") or ())[:4]
        if skills:
            detail += "\n加点/技能\n" + " → ".join(skills)
    elif advice["scene"] == "shop":
        if advice["target_id"]:
            choice = next((row for row in result["choices"] if row["slot_id"] == advice["target_id"]), None)
            if choice:
                title += f" · {zh_item_name(choice['entity_id'])}{_fmt_score(choice.get('score'))}"
        ranked = [
            f"{zh_item_name(row['entity_id'])}{_fmt_score(row.get('score'))} · {row['decision'].split('，')[0]}"
            for row in sorted(result.get("choices", ()), key=lambda r: -(r.get("score") or 0))[:4]
        ]
        if ranked:
            detail += "\n货架评分\n" + "\n".join(ranked)
    elif advice["target_id"]:
        choice = next((row for row in result["choices"] if row["slot_id"] == advice["target_id"]), None)
        if choice:
            title += f" · {zh_item_name(choice['entity_id'])}{_fmt_score(choice.get('score'))}"
    if advice["cost"] is not None:
        action += f" · {advice['cost']} 金"
    if not advice["target_id"] and advice["balance"] is not None:
        action += f" · 余 {advice['balance']} 金"
    if result.get("auto_vision"):
        source = "自动识别英雄"
    elif result.get("hero_build"):
        source = "英雄 Build 推荐"
    elif result.get("reviewed_vision"):
        source = "已核对识别画面"
    else:
        source = "手动输入"
    return title, action, detail, f"{source}   /   修订 {result['revision']}   ·   货架 {result['shop_revision']}"


class Overlay(QWidget):
    def __init__(self, parent=None):
        flag = Qt.WindowType
        if parent is None:
            super().__init__(None, flag.Tool | flag.FramelessWindowHint | flag.WindowStaysOnTopHint |
                             flag.WindowTransparentForInput | flag.WindowDoesNotAcceptFocus)
            self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
            self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        else:
            super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        card = QWidget()
        card.setObjectName("card")
        card.setStyleSheet(
            "#card {"
            " background: qlineargradient(x1:0,y1:0,x2:0,y2:1, stop:0 rgba(30,21,34,232), stop:1 rgba(18,13,22,238));"
            " border: 1.5px solid #9F7C42;"
            " border-radius: 10px;"
            "}"
        )
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(card)
        content = QVBoxLayout(card)
        self.content = content
        content.setContentsMargins(15, 12, 15, 12)
        content.setSpacing(7)
        self.labels = []
        styles = [
            (14, "#F0CA73", "font-weight:700;"),
            (13, "#7FE2A8", "font-weight:600;"),
            (12, "#EFE3CC", "font-weight:400;"),
            (11, "#9E8D74", "font-weight:400;"),
        ]
        for idx, (size, color, extra) in enumerate(styles):
            if idx == 2:
                sep = QFrame()
                sep.setFrameShape(QFrame.Shape.HLine)
                sep.setStyleSheet("color:rgba(159,124,66,95);background:rgba(159,124,66,95);max-height:1px;border:none;")
                content.addWidget(sep)
            label = QLabel()
            label.setWordWrap(True)
            label.setTextFormat(Qt.TextFormat.PlainText)
            label.setStyleSheet(f"font-family:'Microsoft YaHei UI';font-size:{size}px;color:{color};{extra}")
            content.addWidget(label)
            self.labels.append(label)
        self.previous = None

    def _layout(self, result):
        if result is not self.previous:
            self.previous = result
            for label, value in zip(self.labels, lines(result)):
                label.setText(value)
        width = 300 if result["room"] == 0 else 258
        self.ensurePolished()
        # Hidden layouts can retain the previous advice's size until the next show.
        left, top, right, bottom = self.content.getContentsMargins()
        height = top + bottom + self.content.spacing() * max(0, self.content.count() - 1) + 1
        height += sum(label.heightForWidth(width-left-right) for label in self.labels)
        if (self.width(), self.height()) != (width, height):
            self.setFixedSize(width, height)
        return width, height

    def external(self, state, result):
        if not result or not state.visible or not state.focused:
            self.hide()
            return
        size = self._layout(result)
        screens = QGuiApplication.screens()
        displays = []
        for screen in screens:
            g, ratio = screen.geometry(), screen.devicePixelRatio()
            displays.append(Display(Rect(g.x(), g.y(), round(g.width()*ratio),
                                         round(g.height()*ratio)), ratio))
        pos = placement(state.client, displays, size)
        if pos is None:
            self.hide()
            return
        index, x, y = pos
        if self.screen() != screens[index]:
            self.hide()
            self.setScreen(screens[index])
            self.setGeometry(x, y, *size)
        elif self.pos() != QPoint(x,y):
            self.move(x,y)
        if not self.isVisible():
            self.show()

    def present(self, result):
        if not result:
            self.hide()
            return
        self._layout(result)
        area = self.parentWidget()
        window = area.window()
        # The replay card is clipped and stacked with its preview by Qt.
        if (not window.isActiveWindow() or not area.isVisible() or window.isMinimized()
                or self.width()+24 > area.width() or self.height()+24 > area.height()):
            self.hide()
            return
        target_pos = QPoint(area.width()-self.width()-12, 12)
        if self.pos() != target_pos:
            self.move(target_pos)
        if not self.isVisible():
            self.raise_()
            self.show()
