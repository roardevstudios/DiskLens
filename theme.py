"""ClearSpace theme: palettes, category colors, fonts, QSS, vector icons, size formatting."""
from __future__ import annotations

import math
import os
import tempfile

from PySide6.QtCore import QObject, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import (QBrush, QColor, QFont, QIcon, QLinearGradient,
                           QPainter, QPainterPath, QPen, QPixmap)

FONT_FAMILIES = ["Segoe UI Variable", "Segoe UI", "sans-serif"]
MONO_FAMILY = "Consolas"

# key, label, color  (strictly consistent across bars, charts, badges)
CATEGORIES = [
    ("apps", "Apps & Games", "#3B82F6"),
    ("cache", "Hidden App Caches", "#F59E0B"),
    ("video", "Videos", "#EC4899"),
    ("image", "Images", "#8B5CF6"),
    ("docs", "Documents & Archives", "#10B981"),
    ("system", "System & Protected", "#6B7280"),
    ("other", "Other / Misc", "#06B6D4"),
]
CAT_KEYS = [c[0] for c in CATEGORIES]
CAT_INDEX = {k: i for i, k in enumerate(CAT_KEYS)}
CAT_LABEL = {c[0]: c[1] for c in CATEGORIES}
CAT_COLOR = {c[0]: c[2] for c in CATEGORIES}

DARK = {
    "bg": "#121417", "card": "#1B1E23", "hover": "#23272E", "border": "#2C313A",
    "accent": "#3B82F6", "accent_hover": "#5B9BFF", "text": "#F3F4F6", "text2": "#9CA3AF",
    "nav": "#0E1013", "track": "#2A2F37", "danger": "#EF4444", "ok": "#10B981",
    "warn": "#F59E0B", "select": "#1F2A3D", "on_accent": "#FFFFFF",
}
LIGHT = {
    "bg": "#F3F4F6", "card": "#FFFFFF", "hover": "#F1F4F9", "border": "#E1E5EB",
    "accent": "#3B82F6", "accent_hover": "#2563EB", "text": "#111827", "text2": "#6B7280",
    "nav": "#FAFBFC", "track": "#E5E8ED", "danger": "#DC2626", "ok": "#059669",
    "warn": "#D97706", "select": "#E3EEFF", "on_accent": "#FFFFFF",
}


def fmt_size(n: float) -> str:
    n = float(max(n, 0))
    if n < 1024:
        return f"{int(n)} B"
    for unit in ("KB", "MB", "GB", "TB", "PB"):
        n /= 1024.0
        if n < 1024 or unit == "PB":
            if unit in ("KB",):
                return f"{n:.0f} {unit}"
            return f"{n:.2f} {unit}" if n < 100 else f"{n:.1f} {unit}"
    return f"{n:.1f} PB"


def fmt_count(n: int) -> str:
    return f"{int(n):,}"


class Theme(QObject):
    changed = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.mode = "dark"
        self.pal = dict(DARK)

    @property
    def is_dark(self) -> bool:
        return self.mode == "dark"

    def set_mode(self, mode: str) -> None:
        self.mode = mode
        self.pal = dict(DARK if mode == "dark" else LIGHT)
        self.changed.emit()

    def toggle(self) -> None:
        self.set_mode("light" if self.is_dark else "dark")

    def hex(self, key: str) -> str:
        return self.pal[key]

    def c(self, key: str) -> QColor:
        return QColor(self.pal[key])


theme = Theme()


def cat_color(key: str) -> QColor:
    return QColor(CAT_COLOR.get(key, CAT_COLOR["other"]))


# ----------------------------------------------------------------------------- icons
def _pen(color: QColor, w: float = 1.9) -> QPen:
    pen = QPen(color, w)
    pen.setCapStyle(Qt.RoundCap)
    pen.setJoinStyle(Qt.RoundJoin)
    return pen


def _draw_icon(name: str, p: QPainter, col: QColor) -> None:
    """Draw in a 24x24 coordinate space."""
    p.setPen(_pen(col))
    p.setBrush(Qt.NoBrush)
    if name == "overview":
        p.drawEllipse(QRectF(3.5, 3.5, 17, 17))
        path = QPainterPath()
        path.moveTo(12, 12)
        path.lineTo(12, 3.5)
        path.arcTo(QRectF(3.5, 3.5, 17, 17), 90, -90)
        path.closeSubpath()
        p.setBrush(QBrush(col))
        p.drawPath(path)
    elif name == "apps":
        for i, (x, y) in enumerate([(4, 4), (13, 4), (4, 13), (13, 13)]):
            if i == 1:
                p.setBrush(QBrush(col))
            else:
                p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(QRectF(x, y, 7, 7), 2, 2)
    elif name == "folder":
        path = QPainterPath()
        path.moveTo(3.5, 7)
        path.lineTo(3.5, 18)
        path.quadTo(3.5, 19.5, 5, 19.5)
        path.lineTo(19, 19.5)
        path.quadTo(20.5, 19.5, 20.5, 18)
        path.lineTo(20.5, 9)
        path.quadTo(20.5, 7.5, 19, 7.5)
        path.lineTo(11, 7.5)
        path.lineTo(9.5, 5)
        path.lineTo(5, 5)
        path.quadTo(3.5, 5, 3.5, 6.5)
        path.closeSubpath()
        p.drawPath(path)
    elif name == "files":
        for y, w in ((5.5, 16), (11, 11), (16.5, 6)):
            p.drawLine(QPointF(4, y), QPointF(4 + w, y))
    elif name == "cleanup":
        path = QPainterPath()
        path.moveTo(12, 3)
        path.lineTo(19.5, 6)
        path.lineTo(19.5, 12)
        path.quadTo(19.5, 18, 12, 21)
        path.quadTo(4.5, 18, 4.5, 12)
        path.lineTo(4.5, 6)
        path.closeSubpath()
        p.drawPath(path)
        p.drawPolyline([QPointF(8.5, 12), QPointF(11, 14.5), QPointF(15.5, 9.5)])
    elif name == "sun":
        p.drawEllipse(QRectF(7.5, 7.5, 9, 9))
        for i in range(8):
            a = math.radians(i * 45)
            p.drawLine(QPointF(12 + 7.2 * math.cos(a), 12 + 7.2 * math.sin(a)),
                       QPointF(12 + 9.6 * math.cos(a), 12 + 9.6 * math.sin(a)))
    elif name == "moon":
        outer = QPainterPath()
        outer.addEllipse(QRectF(4, 4, 16, 16))
        cut = QPainterPath()
        cut.addEllipse(QRectF(9, 1.5, 14, 14))
        p.drawPath(outer.subtracted(cut))
    elif name == "trash":
        p.drawLine(QPointF(4, 6.5), QPointF(20, 6.5))
        p.drawLine(QPointF(9.5, 6.5), QPointF(9.5, 4))
        p.drawLine(QPointF(9.5, 4), QPointF(14.5, 4))
        p.drawLine(QPointF(14.5, 4), QPointF(14.5, 6.5))
        p.drawRoundedRect(QRectF(6, 6.5, 12, 13.5), 2, 2)
    elif name == "search":
        p.drawEllipse(QRectF(4, 4, 11, 11))
        p.drawLine(QPointF(13.5, 13.5), QPointF(20, 20))
    elif name == "back":
        p.drawLine(QPointF(19, 12), QPointF(5, 12))
        p.drawPolyline([QPointF(11, 6), QPointF(5, 12), QPointF(11, 18)])
    elif name == "play":
        path = QPainterPath()
        path.moveTo(7, 4.5)
        path.lineTo(19, 12)
        path.lineTo(7, 19.5)
        path.closeSubpath()
        p.setBrush(QBrush(col))
        p.drawPath(path)
    elif name == "stop":
        p.setBrush(QBrush(col))
        p.drawRoundedRect(QRectF(5.5, 5.5, 13, 13), 2.5, 2.5)
    elif name == "shield":
        _draw_icon("cleanup", p, col)
    elif name == "drive":
        p.drawRoundedRect(QRectF(3, 9, 18, 8), 2.5, 2.5)
        p.setBrush(QBrush(col))
        p.drawEllipse(QRectF(16.2, 12, 2, 2))
    elif name == "open":
        p.drawRoundedRect(QRectF(4, 7, 12, 12), 2, 2)
        p.drawLine(QPointF(13, 11), QPointF(20, 4))
        p.drawPolyline([QPointF(14.5, 4), QPointF(20, 4), QPointF(20, 9.5)])
    elif name == "refresh":
        p.drawArc(QRectF(4.5, 4.5, 15, 15), 40 * 16, 280 * 16)
        p.drawPolyline([QPointF(17.5, 3.5), QPointF(18.2, 7.8), QPointF(13.8, 8.2)])
    elif name == "drives":
        p.drawRoundedRect(QRectF(3.5, 4.5, 17, 15), 2.5, 2.5)
        p.drawLine(QPointF(3.5, 14), QPointF(20.5, 14))
        p.drawPoint(QPointF(7.5, 17.2))
    elif name == "map":
        p.drawRoundedRect(QRectF(3.5, 3.5, 17, 17), 2.5, 2.5)
        p.drawLine(QPointF(12, 3.5), QPointF(12, 20.5))
        p.drawLine(QPointF(12, 12), QPointF(20.5, 12))
    elif name == "file":
        path = QPainterPath()
        path.moveTo(6, 3.5)
        path.lineTo(14, 3.5)
        path.lineTo(19, 8.5)
        path.lineTo(19, 20.5)
        path.lineTo(6, 20.5)
        path.closeSubpath()
        p.drawPath(path)
        p.drawPolyline([QPointF(14, 3.5), QPointF(14, 8.5), QPointF(19, 8.5)])
    elif name == "types":
        for y in (6, 12, 18):
            p.drawPoint(QPointF(5, y))
            p.drawLine(QPointF(9, y), QPointF(20, y))
    elif name == "copy":
        p.drawRoundedRect(QRectF(8.5, 8.5, 11, 11), 2, 2)
        p.drawPolyline([QPointF(5.5, 15.5), QPointF(4.5, 15.5), QPointF(4.5, 4.5), QPointF(15.5, 4.5), QPointF(15.5, 5.5)])
    elif name == "ram":
        p.drawRoundedRect(QRectF(3.5, 7, 17, 10), 2, 2)
        for x in (7.5, 11.5, 15.5):
            p.drawLine(QPointF(x, 10), QPointF(x, 14))
        for x in (6.5, 10.5, 14.5, 18.5):
            p.drawLine(QPointF(x, 17), QPointF(x, 19.5))
    elif name == "power":
        p.drawArc(QRectF(5, 5.5, 14, 14), 120 * 16, -300 * 16)
        p.drawLine(QPointF(12, 3.5), QPointF(12, 11))
    elif name == "list":
        for y in (6, 12, 18):
            p.drawLine(QPointF(4, y), QPointF(6, y))
            p.drawLine(QPointF(9, y), QPointF(20, y))
    elif name == "bolt":
        p.drawPolyline([QPointF(13.5, 3), QPointF(6, 13.5), QPointF(12, 13.5), QPointF(10.5, 21), QPointF(18, 10), QPointF(12, 10), QPointF(13.5, 3)])
    elif name == "timer":
        p.drawEllipse(QRectF(5, 6.5, 14, 14))
        p.drawLine(QPointF(12, 13.5), QPointF(12, 9.5))
        p.drawLine(QPointF(9.5, 3.5), QPointF(14.5, 3.5))
    elif name == "growth":
        p.drawPolyline([QPointF(3.5, 18), QPointF(9, 11.5), QPointF(13, 15), QPointF(20.5, 6.5)])
        p.drawLine(QPointF(3.5, 20.5), QPointF(20.5, 20.5))
    elif name == "bell":
        path = QPainterPath()
        path.moveTo(5.5, 17)
        path.lineTo(18.5, 17)
        path.quadTo(16.5, 15, 16.5, 10.5)
        path.quadTo(16.5, 5.5, 12, 5.5)
        path.quadTo(7.5, 5.5, 7.5, 10.5)
        path.quadTo(7.5, 15, 5.5, 17)
        p.drawPath(path)
        p.drawLine(QPointF(10.5, 19.8), QPointF(13.5, 19.8))
    elif name == "search2":
        p.drawEllipse(QRectF(4, 4, 11, 11))
        p.drawLine(QPointF(13.5, 13.5), QPointF(20, 20))
    elif name == "monitor":
        p.drawRoundedRect(QRectF(3.5, 5, 17, 11), 1.8, 1.8)
        p.drawLine(QPointF(9, 19.5), QPointF(15, 19.5))
        p.drawLine(QPointF(12, 16), QPointF(12, 19.5))
    elif name == "fps":
        p.drawArc(QRectF(3.5, 4.5, 17, 17), 200 * 16, 140 * 16)
        p.drawLine(QPointF(12, 14), QPointF(16.5, 9.5))
        p.drawEllipse(QRectF(11, 13, 2, 2))
    elif name == "image":
        p.drawRoundedRect(QRectF(3.5, 5, 17, 14), 2, 2)
        p.drawEllipse(QRectF(7, 8.5, 3, 3))
        path = QPainterPath()
        path.moveTo(4.5, 17)
        path.lineTo(10, 12.5)
        path.lineTo(14, 16)
        path.lineTo(16.5, 13.5)
        path.lineTo(19.5, 17)
        p.drawPath(path)
    elif name == "gear":
        p.drawEllipse(QRectF(8.5, 8.5, 7, 7))
        for k in range(8):
            ang = k * math.pi / 4
            p.drawLine(QPointF(12 + 5.8 * math.cos(ang), 12 + 5.8 * math.sin(ang)),
                       QPointF(12 + 8.4 * math.cos(ang), 12 + 8.4 * math.sin(ang)))
    elif name == "check":
        p.setPen(_pen(col, 2.6))
        p.drawPolyline([QPointF(5, 12.5), QPointF(10, 17.5), QPointF(19, 7)])


_icon_cache: dict[tuple, QIcon] = {}


def icon(name: str, color: str | QColor, size: int = 20) -> QIcon:
    col = QColor(color)
    key = (name, col.name(), size)
    if key in _icon_cache:
        return _icon_cache[key]
    ratio = 2
    pm = QPixmap(size * ratio, size * ratio)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.scale(size * ratio / 24.0, size * ratio / 24.0)
    _draw_icon(name, p, col)
    p.end()
    pm.setDevicePixelRatio(ratio)
    ic = QIcon(pm)
    _icon_cache[key] = ic
    return ic


def logo_icon(size: int = 64) -> QIcon:
    pm = QPixmap(size, size)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    g = QLinearGradient(0, 0, size, size)
    g.setColorAt(0, QColor("#60A5FA"))
    g.setColorAt(1, QColor("#2563EB"))
    p.setBrush(QBrush(g))
    p.setPen(Qt.NoPen)
    p.drawRoundedRect(QRectF(0, 0, size, size), size * 0.26, size * 0.26)
    m = size * 0.22
    r = QRectF(m, m, size - 2 * m, size - 2 * m)
    pen = QPen(QColor("#FFFFFF"), size * 0.13)
    pen.setCapStyle(Qt.RoundCap)
    p.setPen(pen)
    p.setBrush(Qt.NoBrush)
    p.drawArc(r, 90 * 16, -250 * 16)
    pen2 = QPen(QColor(255, 255, 255, 110), size * 0.13)
    pen2.setCapStyle(Qt.RoundCap)
    p.setPen(pen2)
    p.drawArc(r, -160 * 16, -110 * 16)
    p.end()
    return QIcon(pm)


_check_png: str | None = None


def _check_image_path() -> str:
    global _check_png
    if _check_png and os.path.exists(_check_png):
        return _check_png
    pm = QPixmap(36, 36)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.scale(1.5, 1.5)
    _draw_icon("check", p, QColor("#FFFFFF"))
    p.end()
    path = os.path.join(tempfile.gettempdir(), "clearspace_check.png")
    pm.save(path, "PNG")
    _check_png = path.replace("\\", "/")
    return _check_png


def app_font() -> QFont:
    f = QFont()
    f.setFamilies(FONT_FAMILIES)
    f.setPixelSize(13)
    return f


def mono_font(px: int = 12) -> QFont:
    f = QFont(MONO_FAMILY)
    f.setStyleHint(QFont.Monospace)
    f.setPixelSize(px)
    return f


def build_qss(pal: dict) -> str:
    chk = _check_image_path()
    q = """
* { font-family: "Segoe UI Variable", "Segoe UI", sans-serif; font-size: 13px; color: %(text)s; outline: 0; }
QMainWindow, QWidget#Root { background: %(bg)s; }
QWidget#Page, QWidget#PageInner, QScrollArea, QScrollArea > QWidget > QWidget { background: transparent; }
QScrollArea { border: none; }
QLabel { background: transparent; }
QLabel[role="title"] { font-size: 22px; font-weight: 700; }
QLabel[role="section"] { font-size: 15px; font-weight: 600; }
QLabel[role="muted"] { color: %(text2)s; }
QLabel[role="mono"] { font-family: Consolas, monospace; font-size: 12px; }
QLabel[role="monomuted"] { font-family: Consolas, monospace; font-size: 12px; color: %(text2)s; }
QLabel[role="big"] { font-size: 28px; font-weight: 700; }
QLabel[role="badge"] { border-radius: 6px; padding: 2px 8px; font-size: 11px; font-weight: 600; }

QFrame#NavRail { background: %(nav)s; border-right: 1px solid %(border)s; }
QFrame#TopBar { background: %(nav)s; border-bottom: 1px solid %(border)s; }
QFrame#Card { background: %(card)s; border: 1px solid %(border)s; border-radius: 12px; }
QFrame#Row { background: %(card)s; border: 1px solid %(border)s; border-radius: 12px; }
QFrame#Row:hover { background: %(hover)s; }
QFrame#SubCard { background: %(bg)s; border: 1px solid %(border)s; border-radius: 10px; }
QFrame#Divider { background: %(border)s; max-height: 1px; min-height: 1px; border: none; }
QFrame#EmptyState { background: transparent; border: none; }

QPushButton { background: %(card)s; border: 1px solid %(border)s; border-radius: 8px; padding: 7px 14px; font-weight: 600; min-height: 18px; }
QPushButton:hover { background: %(hover)s; }
QPushButton:pressed { background: %(track)s; }
QPushButton:disabled { color: %(text2)s; background: transparent; }
QPushButton:focus-visible { border: 2px solid %(accent)s; }
QPushButton[variant="primary"] { background: %(accent)s; border: 1px solid %(accent)s; color: %(on_accent)s; }
QPushButton[variant="primary"]:hover { background: %(accent_hover)s; border-color: %(accent_hover)s; }
QPushButton[variant="primary"]:disabled { background: %(track)s; border-color: %(track)s; color: %(text2)s; }
QPushButton[variant="danger"] { background: %(danger)s; border: 1px solid %(danger)s; color: #FFFFFF; }
QPushButton[variant="danger"]:hover { background: %(danger)s; border-color: %(text)s; }
QPushButton[variant="ghost"] { background: transparent; border: 1px solid transparent; }
QPushButton[variant="ghost"]:hover { background: %(hover)s; }
QPushButton[variant="small"] { padding: 4px 10px; font-size: 12px; border-radius: 7px; min-height: 16px; }
QPushButton[variant="pill"] { border-radius: 15px; padding: 5px 14px; font-weight: 500; }
QPushButton[variant="pill"]:checked { background: %(accent)s; border-color: %(accent)s; color: %(on_accent)s; }
QPushButton[variant="crumb"] { background: transparent; border: none; padding: 4px 8px; font-weight: 500; border-radius: 6px; }
QPushButton[variant="crumb"]:hover { background: %(hover)s; }
QPushButton[variant="crumb"]:checked { font-weight: 700; }

QPushButton#NavBtn { background: transparent; border: none; border-radius: 10px; text-align: left; padding: 10px 12px; font-size: 13px; font-weight: 600; color: %(text2)s; min-height: 20px; }
QPushButton#NavBtn:hover { background: %(hover)s; color: %(text)s; }
QPushButton#NavBtn:checked { background: %(select)s; color: %(accent)s; }
QPushButton#NavBtn:focus-visible { border: 2px solid %(accent)s; }

QLineEdit { background: %(bg)s; border: 1px solid %(border)s; border-radius: 8px; padding: 7px 10px; selection-background-color: %(accent)s; selection-color: #FFFFFF; }
QLineEdit:focus { border: 1px solid %(accent)s; }
QComboBox { background: %(card)s; border: 1px solid %(border)s; border-radius: 8px; padding: 6px 10px; min-height: 18px; }
QComboBox:hover { background: %(hover)s; }
QComboBox:focus { border: 1px solid %(accent)s; }
QComboBox::drop-down { border: none; width: 22px; }
QComboBox QAbstractItemView { background: %(card)s; border: 1px solid %(border)s; selection-background-color: %(select)s; selection-color: %(text)s; padding: 4px; outline: 0; }

QCheckBox { spacing: 10px; background: transparent; }
QCheckBox::indicator { width: 18px; height: 18px; border-radius: 5px; border: 1.5px solid %(text2)s; background: transparent; }
QCheckBox::indicator:hover { border-color: %(accent)s; }
QCheckBox::indicator:checked { background: %(accent)s; border-color: %(accent)s; image: url(%(chk)s); }
QCheckBox:focus-visible { color: %(accent)s; }

QProgressBar { background: %(track)s; border: none; border-radius: 4px; max-height: 8px; min-height: 8px; text-align: center; }
QProgressBar::chunk { background: %(accent)s; border-radius: 4px; }

QScrollBar:vertical { background: transparent; width: 10px; margin: 2px; }
QScrollBar::handle:vertical { background: %(track)s; border-radius: 4px; min-height: 30px; }
QScrollBar::handle:vertical:hover { background: %(text2)s; }
QScrollBar:horizontal { background: transparent; height: 10px; margin: 2px; }
QScrollBar::handle:horizontal { background: %(track)s; border-radius: 4px; min-width: 30px; }
QScrollBar::handle:horizontal:hover { background: %(text2)s; }
QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page { background: none; border: none; width: 0; height: 0; }

QTableWidget, QTableView { background: transparent; border: none; gridline-color: transparent; selection-background-color: %(select)s; selection-color: %(text)s; alternate-background-color: transparent; }
QTableWidget::item { padding: 4px 8px; border-bottom: 1px solid %(border)s; }
QTableWidget::item:hover { background: %(hover)s; }
QTableWidget::item:selected { background: %(select)s; color: %(text)s; }
QHeaderView { background: transparent; }
QHeaderView::section { background: transparent; color: %(text2)s; border: none; border-bottom: 1px solid %(border)s; padding: 8px; font-weight: 600; font-size: 12px; }
QTableCornerButton::section { background: transparent; border: none; }

QLabel[role="navhead"] { color: %(text2)s; font-size: 11px; font-weight: 600; padding: 12px 12px 3px 12px; }
QFrame#DriveCard { background: %(card)s; border: 1px solid %(border)s; border-radius: 12px; }
QFrame#DriveCard:hover { background: %(hover)s; }
QFrame#DriveCard[selected="true"] { border: 1.5px solid %(accent)s; }
QFrame#Popup { background: %(card)s; border: 1px solid %(border)s; border-radius: 12px; }
QListWidget { background: transparent; border: none; outline: 0; }
QListWidget::item { padding: 6px 8px; border-radius: 8px; }
QListWidget::item:selected, QListWidget::item:hover { background: %(select)s; color: %(text)s; }
QSpinBox { background: %(bg)s; border: 1px solid %(border)s; border-radius: 8px; padding: 6px 8px; min-width: 80px; }
QSpinBox:focus { border: 1px solid %(accent)s; }
QTreeWidget { background: transparent; border: none; selection-background-color: %(select)s; selection-color: %(text)s; }
QTreeWidget::item:hover { background: %(hover)s; }
QTreeView::indicator { width: 16px; height: 16px; border-radius: 4px; border: 1.5px solid %(text2)s; }
QTreeView::indicator:checked { background: %(accent)s; border-color: %(accent)s; image: url(%(chk)s); }
QFrame#PurposeCard { background: %(card)s; border: 1px solid %(border)s; border-radius: 12px; }
QFrame#PurposeCard:hover { background: %(hover)s; border: 1px solid %(accent)s; }
QToolTip { background: %(card)s; color: %(text)s; border: 1px solid %(border)s; padding: 6px 8px; border-radius: 6px; }
QDialog, QMessageBox { background: %(card)s; }
QMessageBox QLabel { color: %(text)s; }
QMenu { background: %(card)s; border: 1px solid %(border)s; border-radius: 8px; padding: 4px; }
QMenu::item { padding: 6px 18px; border-radius: 6px; }
QMenu::item:selected { background: %(select)s; }
"""
    return q % {**pal, "chk": chk}
