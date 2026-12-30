"""ClearSpace UI: shared widgets, nav rail, top bar and the five screens."""
from __future__ import annotations

import datetime
import math
import os
import subprocess
from typing import Callable, Optional

from PySide6.QtCore import (QEasingCurve, QEvent, QFileInfo, QSettings, QVariantAnimation, QPoint, QPointF, QRect, QRectF, QSize, Qt, QTimer,
                            Signal)
from PySide6.QtGui import (QBrush, QColor, QCursor, QFont, QFontMetrics, QIcon, QPainter,
                           QPainterPath, QPen, QPixmap)
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QButtonGroup, QCheckBox, QComboBox,
                               QFileIconProvider, QFrame, QHBoxLayout, QHeaderView, QLabel, QLayout,
                               QLineEdit, QListWidget, QListWidgetItem, QMessageBox, QProgressBar, QProgressDialog, QPushButton,
                               QScrollArea, QSizePolicy, QStackedWidget, QTableWidget,
                               QTableWidgetItem, QToolTip, QVBoxLayout, QWidget)

import cleaner
from app_detector import InstalledApp
import charts
from charts import animate
from system_tools import ActivityLog
from scanner import DriveInfo, Node, ScanResult
from theme import (CAT_COLOR, CAT_KEYS, CAT_LABEL, CATEGORIES, cat_color, fmt_count, fmt_size, icon,
                   logo_icon, mono_font, theme)

PAD = 16
_icon_provider = QFileIconProvider()


# =============================================================================== helpers
def repolish(w: QWidget) -> None:
    w.style().unpolish(w)
    w.style().polish(w)
    w.update()


def clear_layout(layout) -> None:
    """Remove and destroy every item; widgets are hidden first so nothing lingers on screen."""
    while layout.count():
        it = layout.takeAt(0)
        w = it.widget()
        if w is not None:
            w.hide()
            w.setParent(None)
            w.deleteLater()
        elif it.layout() is not None:
            clear_layout(it.layout())


def lbl(text: str = "", role: str = "", wrap: bool = False) -> QLabel:
    l = QLabel(text)
    if role:
        l.setProperty("role", role)
    l.setWordWrap(wrap)
    return l


def btn(text: str = "", variant: str = "", ic: Optional[QIcon] = None, tip: str = "") -> QPushButton:
    b = QPushButton(text)
    if variant:
        b.setProperty("variant", variant)
    if ic is not None:
        b.setIcon(ic)
        b.setIconSize(QSize(16, 16))
    if tip:
        b.setToolTip(tip)
    b.setCursor(Qt.PointingHandCursor)
    return b


def make_card(margins: int = PAD, spacing: int = 12) -> tuple[QFrame, QVBoxLayout]:
    f = QFrame()
    f.setObjectName("Card")
    lay = QVBoxLayout(f)
    lay.setContentsMargins(margins, margins, margins, margins)
    lay.setSpacing(spacing)
    return f, lay


def divider() -> QFrame:
    d = QFrame()
    d.setObjectName("Divider")
    d.setFixedHeight(1)
    return d


def dot_icon(color: str, size: int = 12) -> QIcon:
    pm = QPixmap(size * 2, size * 2)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.setBrush(QColor(color))
    p.setPen(Qt.NoPen)
    p.drawEllipse(QRectF(size * 0.4, size * 0.4, size * 1.2, size * 1.2))
    p.end()
    pm.setDevicePixelRatio(2)
    return QIcon(pm)


def badge(cat: str) -> QLabel:
    col = QColor(CAT_COLOR.get(cat, CAT_COLOR["other"]))
    l = QLabel(CAT_LABEL.get(cat, "Other"))
    l.setProperty("role", "badge")
    bg = QColor(col)
    bg.setAlpha(46)
    l.setStyleSheet("QLabel{background:rgba(%d,%d,%d,%d);color:%s;}" % (bg.red(), bg.green(), bg.blue(),
                                                                       bg.alpha(), col.name()))
    l.setAlignment(Qt.AlignCenter)
    return l


def short_badge_text(cat: str) -> str:
    return {"apps": "Apps", "cache": "Cache", "video": "Video", "image": "Image", "docs": "Docs",
            "system": "System", "other": "Other"}.get(cat, "Other")


def type_badge(cat: str) -> QLabel:
    l = badge(cat)
    l.setText(short_badge_text(cat))
    return l


def path_icon(path: str, is_dir: bool = False) -> QIcon:
    if not path:
        return icon("apps", theme.hex("text2"), 22)
    p = path
    if p.lower().endswith(".ico") and os.path.isfile(p):
        ic = QIcon(p)
        if not ic.isNull():
            return ic
    if os.path.exists(p):
        ic = _icon_provider.icon(QFileInfo(p))
        if not ic.isNull():
            return ic
    return icon("folder" if is_dir else "apps", theme.hex("text2"), 22)


def open_in_explorer(path: str) -> None:
    if os.path.isdir(path):
        os.startfile(path)
    else:
        subprocess.Popen('explorer /select,"%s"' % os.path.normpath(path))


def confirm(parent: QWidget, title: str, text: str, info: str = "", ok_text: str = "Move to Recycle Bin",
            danger: bool = True) -> bool:
    box = QMessageBox(parent)
    box.setIcon(QMessageBox.Warning if danger else QMessageBox.Question)
    box.setWindowTitle(title)
    box.setText(text)
    if info:
        box.setInformativeText(info)
    ok = box.addButton(ok_text, QMessageBox.AcceptRole)
    cancel = box.addButton("Cancel", QMessageBox.RejectRole)
    ok.setProperty("variant", "danger" if danger else "primary")
    box.setDefaultButton(cancel)
    box.setEscapeButton(cancel)
    box.exec()
    return box.clickedButton() is ok


def inform(parent: QWidget, title: str, text: str, info: str = "", warning: bool = False) -> None:
    box = QMessageBox(parent)
    box.setIcon(QMessageBox.Warning if warning else QMessageBox.Information)
    box.setWindowTitle(title)
    box.setText(text)
    if info:
        box.setInformativeText(info)
    box.addButton("OK", QMessageBox.AcceptRole).setProperty("variant", "primary")
    box.exec()


def warn_blocked(parent: QWidget, blocked: list[tuple[str, str]]) -> None:
    lines = "\n".join("%s\n    %s" % (p, r) for p, r in blocked[:8])
    more = "\n... and %d more" % (len(blocked) - 8) if len(blocked) > 8 else ""
    inform(parent, "Protected items blocked",
           "ClearSpace refused to remove %d protected item(s)." % len(blocked), lines + more, warning=True)


def trash_with_progress(parent: QWidget, paths: list[str], sizes: dict[str, int],
                        on_done: Callable[[cleaner.TrashResult], None], empty_bin: bool = False,
                        label: str = "Moving items to the Recycle Bin...") -> bool:
    """Checks the protection blocklist up front, then trashes on a worker thread."""
    blocked = [(p, cleaner.protection_reason(p)) for p in paths if cleaner.protection_reason(p)]
    if blocked:
        warn_blocked(parent, blocked)
        paths = [p for p in paths if not cleaner.protection_reason(p)]
        if not paths and not empty_bin:
            return False
    worker = cleaner.TrashWorker(paths, sizes, empty_bin=empty_bin, parent=parent)
    dlg = QProgressDialog(label, "", 0, 0, parent)
    dlg.setWindowTitle("ClearSpace")
    dlg.setCancelButton(None)
    dlg.setWindowModality(Qt.WindowModal)
    dlg.setMinimumDuration(250)
    dlg.setMinimumWidth(420)

    def on_progress(done: int, total: int, cur: str) -> None:
        if total > 0:
            dlg.setMaximum(total)
            dlg.setValue(done)
        if cur:
            dlg.setLabelText("%s\n%s" % (label, os.path.basename(cur)))

    def finished(res: cleaner.TrashResult) -> None:
        if res.trashed:
            ActivityLog.log("Recycle: " + label.rstrip(".").lower(),
                            "%d item%s, e.g. %s" % (len(res.trashed), "" if len(res.trashed) == 1 else "s",
                                                    res.trashed[0]),
                            res.bytes_trashed or sum(sizes.values()))
        for p, why in res.failed[:5]:
            ActivityLog.log("Recycle failed", "%s: %s" % (p, why), 0, ok=False)
        if res.recycle_emptied:
            ActivityLog.log("Recycle Bin emptied", "")
        dlg.close()
        dlg.deleteLater()
        worker.deleteLater()
        if res.blocked:
            warn_blocked(parent, res.blocked)
        on_done(res)

    worker.progress.connect(on_progress)
    worker.finished_trash.connect(finished)
    worker.start()
    return True


# =============================================================================== layouts / base widgets
class FlowLayout(QLayout):
    def __init__(self, parent=None, hspacing: int = 8, vspacing: int = 8) -> None:
        super().__init__(parent)
        self._items: list = []
        self._h, self._v = hspacing, vspacing

    def addItem(self, item) -> None:
        self._items.append(item)

    def count(self) -> int:
        return len(self._items)

    def itemAt(self, i: int):
        return self._items[i] if 0 <= i < len(self._items) else None

    def takeAt(self, i: int):
        return self._items.pop(i) if 0 <= i < len(self._items) else None

    def expandingDirections(self):
        return Qt.Orientation(0)

    def hasHeightForWidth(self) -> bool:
        return True

    def heightForWidth(self, w: int) -> int:
        return self._layout(QRect(0, 0, w, 0), True)

    def setGeometry(self, r: QRect) -> None:
        super().setGeometry(r)
        self._layout(r, False)

    def sizeHint(self) -> QSize:
        return self.minimumSize()

    def minimumSize(self) -> QSize:
        s = QSize()
        for it in self._items:
            s = s.expandedTo(it.minimumSize())
        return s

    def _layout(self, rect: QRect, test: bool) -> int:
        x, y, lh = rect.x(), rect.y(), 0
        for it in self._items:
            hint = it.sizeHint()
            w, h = hint.width(), hint.height()
            if x + w > rect.right() + 1 and lh > 0:
                x = rect.x()
                y += lh + self._v
                lh = 0
            if not test:
                it.setGeometry(QRect(QPoint(x, y), hint))
            x += w + self._h
            lh = max(lh, h)
        return y + lh - rect.y()


class ElidedLabel(QLabel):
    def __init__(self, text: str = "", mode=Qt.ElideMiddle, role: str = "") -> None:
        super().__init__()
        self._full = text
        self._mode = mode
        if role:
            self.setProperty("role", role)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self._apply()

    def setText(self, text: str) -> None:  # type: ignore[override]
        self._full = text
        self.setToolTip(text)
        self._apply()

    def fullText(self) -> str:
        return self._full

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        self._apply()

    def minimumSizeHint(self) -> QSize:
        return QSize(20, super().minimumSizeHint().height())

    def _apply(self) -> None:
        w = max(self.width() - 2, 10)
        super().setText(QFontMetrics(self.font()).elidedText(self._full, self._mode, w))


class SizeBar(QWidget):
    """Inline proportional bar that glides to its value."""

    def __init__(self, color: str = "#3B82F6", height: int = 8, parent=None) -> None:
        super().__init__(parent)
        self._color = QColor(color)
        self._frac = 0.0
        self._shown = 0.0
        self.setFixedHeight(height)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def set_value(self, frac: float, color: Optional[str] = None) -> None:
        new = max(0.0, min(1.0, frac))
        if color:
            self._color = QColor(color)
        self._frac = new
        if abs(new - self._shown) < 0.002:
            self._shown = new
            self.update()
            return
        animate(self, "fill", self._shown, new, 520, self._step)

    def _step(self, v: float) -> None:
        self._shown = v
        self.update()

    def paintEvent(self, e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect())
        rad = r.height() / 2
        p.setPen(Qt.NoPen)
        p.setBrush(theme.c("track"))
        p.drawRoundedRect(r, rad, rad)
        if self._shown > 0:
            w = max(r.height(), r.width() * self._shown)
            p.setBrush(self._color)
            p.drawRoundedRect(QRectF(0, 0, w, r.height()), rad, rad)


class Page(QWidget):
    """Base page: title block + content area + optional empty state."""
    scan_requested = Signal()

    def __init__(self, title: str, subtitle: str, empty_text: str, scroll: bool = False) -> None:
        super().__init__()
        self.setObjectName("Page")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(PAD, PAD, PAD, PAD)
        outer.setSpacing(PAD)
        head = QHBoxLayout()
        head.setSpacing(12)
        tcol = QVBoxLayout()
        tcol.setSpacing(2)
        self.title = lbl(title, "title")
        self.subtitle = lbl(subtitle, "muted")
        tcol.addWidget(self.title)
        tcol.addWidget(self.subtitle)
        head.addLayout(tcol, 1)
        self.head_right = QHBoxLayout()
        self.head_right.setSpacing(8)
        head.addLayout(self.head_right)
        outer.addLayout(head)

        self.stack = QStackedWidget()
        outer.addWidget(self.stack, 1)

        empty = QFrame()
        empty.setObjectName("EmptyState")
        el = QVBoxLayout(empty)
        el.setAlignment(Qt.AlignCenter)
        el.setSpacing(10)
        self.empty_icon = QLabel()
        self.empty_icon.setAlignment(Qt.AlignCenter)
        self.empty_title = lbl("No scan data yet", "section")
        self.empty_title.setAlignment(Qt.AlignCenter)
        self.empty_sub = lbl(empty_text, "muted", wrap=True)
        self.empty_sub.setAlignment(Qt.AlignCenter)
        self.empty_sub.setMaximumWidth(460)
        self.empty_btn = btn("Scan Drive", "primary", icon("play", "#FFFFFF", 16))
        self.empty_btn.clicked.connect(self.scan_requested.emit)
        el.addStretch(1)
        el.addWidget(self.empty_icon, 0, Qt.AlignHCenter)
        el.addWidget(self.empty_title)
        el.addWidget(self.empty_sub, 0, Qt.AlignHCenter)
        el.addSpacing(6)
        el.addWidget(self.empty_btn, 0, Qt.AlignHCenter)
        el.addStretch(2)
        self.stack.addWidget(empty)

        self.body = QWidget()
        self.body.setObjectName("PageInner")
        self.body_layout = QVBoxLayout(self.body)
        self.body_layout.setContentsMargins(0, 0, 0, 0)
        self.body_layout.setSpacing(PAD)
        if scroll:
            sa = QScrollArea()
            sa.setWidgetResizable(True)
            sa.setFrameShape(QFrame.NoFrame)
            sa.setWidget(self.body)
            self.stack.addWidget(sa)
        else:
            self.stack.addWidget(self.body)
        theme.changed.connect(self.on_theme)
        self.on_theme()

    def set_has_data(self, has: bool) -> None:
        self.stack.setCurrentIndex(1 if has else 0)

    def on_theme(self) -> None:
        self.empty_icon.setPixmap(icon("drive", theme.hex("text2"), 48).pixmap(48, 48))


def _fmt_pct(x: float) -> str:
    if x >= 10:
        return "%d%%" % round(x)
    if x >= 0.1:
        return "%.1f%%" % x
    return "<0.1%" if x > 0 else "0%"


# =============================================================================== segmented bar + pills
class SegmentedBar(QWidget):
    hovered = Signal(str)

    def __init__(self) -> None:
        super().__init__()
        self.setFixedHeight(40)
        self.setMouseTracking(True)
        self._segs: list[tuple[str, str, int, Optional[str]]] = []
        self._rects: list[tuple[QRectF, str]] = []
        self._hl = ""
        self._t = 1.0

    def set_segments(self, segs: list[tuple[str, str, int, Optional[str]]]) -> None:
        self._segs = [s for s in segs if s[2] > 0]
        self._t = 0.0
        animate(self, "reveal", 0, 1, 900, self._set_t)

    def _set_t(self, v: float) -> None:
        self._t = v
        self.update()

    def set_highlight(self, key: str) -> None:
        if key != self._hl:
            self._hl = key
            self.update()

    def paintEvent(self, e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect())
        clip = QPainterPath()
        clip.addRoundedRect(r, 10, 10)
        p.setClipPath(clip)
        p.fillRect(r, theme.c("track"))
        p.setClipRect(QRectF(0, 0, r.width() * self._t, r.height()), Qt.IntersectClip)
        total = sum(s[2] for s in self._segs) or 1
        x = 0.0
        self._rects = []
        n = len(self._segs)
        for i, (key, label, val, color) in enumerate(self._segs):
            w = r.width() * val / total
            rect = QRectF(x, 0, w, r.height())
            self._rects.append((rect, key))
            col = QColor(color) if color else QColor(theme.c("track"))
            if key == "free":
                col = QColor(theme.c("hover"))
            if self._hl and self._hl != key:
                col.setAlphaF(0.28)
            p.fillRect(rect, col)
            if i < n - 1 and w > 3:
                p.fillRect(QRectF(x + w - 1.5, 0, 1.5, r.height()), theme.c("card"))
            x += w
        p.setClipping(False)
        p.setPen(QPen(theme.c("border"), 1))
        p.setBrush(Qt.NoBrush)
        p.drawRoundedRect(r.adjusted(0.5, 0.5, -0.5, -0.5), 10, 10)

    def _key_at(self, pos: QPointF) -> str:
        for rect, key in self._rects:
            if rect.left() <= pos.x() <= rect.right():
                return key
        return ""

    def mouseMoveEvent(self, e) -> None:
        key = self._key_at(e.position())
        self.set_highlight(key)
        self.hovered.emit(key)
        for k, label, val, _ in self._segs:
            if k == key:
                QToolTip.showText(e.globalPosition().toPoint(), "%s\n%s" % (label, fmt_size(val)), self)
                break

    def leaveEvent(self, e) -> None:
        self.hovered.emit("")


class Pill(QPushButton):
    entered = Signal(str)
    left = Signal()

    def __init__(self, key: str, text: str, color: str) -> None:
        super().__init__(text)
        self.key = key
        self.setProperty("variant", "pill")
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setIcon(dot_icon(color, 12))
        self.setIconSize(QSize(12, 12))
        self.setStyleSheet("QPushButton[variant=\"pill\"]:checked{background:%s;border-color:%s;color:#FFFFFF;}"
                           % (color, color))

    def enterEvent(self, e) -> None:
        self.entered.emit(self.key)

    def leaveEvent(self, e) -> None:
        self.left.emit()


# =============================================================================== overview
class DriveCard(QFrame):
    clicked = Signal(str)

    def __init__(self, d: DriveInfo, selected: bool, scanned: bool) -> None:
        super().__init__()
        self.setObjectName("DriveCard")
        self.path = d.path
        self.setProperty("selected", "true" if selected else "false")
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedWidth(250)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(6)
        head = QHBoxLayout()
        ic = QLabel()
        ic.setPixmap(icon("drives", theme.hex("accent"), 22).pixmap(22, 22))
        head.addWidget(ic)
        head.addWidget(lbl("%s  %s" % (d.path, d.label)))
        head.addStretch(1)
        lay.addLayout(head)
        frac = d.used / d.total if d.total else 0
        col = theme.hex("danger") if frac >= 0.9 else theme.hex("warn") if frac >= 0.75 else CAT_COLOR["apps"]
        bar = SizeBar(col, 8)
        bar.set_value(frac)
        lay.addWidget(bar)
        lay.addWidget(lbl("%s free of %s  -  %s" % (fmt_size(d.free), fmt_size(d.total),
                                                    "scanned" if scanned else "not scanned"), "muted"))

    def mousePressEvent(self, e) -> None:
        self.clicked.emit(self.path)


class OverviewPage(Page):
    goto_cleanup = Signal()
    drive_clicked = Signal(str)

    def __init__(self) -> None:
        super().__init__("Drives", "Where your storage goes", "Scan this drive to see a color-coded breakdown "
                         "of apps, caches, videos, images, documents and system data.", scroll=True)
        self._drive: Optional[DriveInfo] = None
        self._result: Optional[ScanResult] = None
        self._apps: list[InstalledApp] = []
        self._targets: list[cleaner.CleanupTarget] = []
        self._locked = ""

        self.drives_host = QWidget()
        self.drives_flow = FlowLayout(self.drives_host, 12, 12)
        self.body_layout.addWidget(self.drives_host)
        card, cl = make_card()
        head = QHBoxLayout()
        self.cap_title = lbl("Storage", "section")
        self.cap_text = lbl("", "muted")
        head.addWidget(self.cap_title)
        head.addStretch(1)
        head.addWidget(self.cap_text)
        cl.addLayout(head)
        self.big = lbl("", "big")
        cl.addWidget(self.big)
        self.bar = SegmentedBar()
        self.bar.hovered.connect(self._on_bar_hover)
        cl.addWidget(self.bar)
        self.legend_host = QWidget()
        self.legend = FlowLayout(self.legend_host, 8, 8)
        cl.addWidget(self.legend_host)
        self.body_layout.addWidget(card)

        row = QHBoxLayout()
        row.setSpacing(PAD)
        # left: top apps
        lc, ll = make_card()
        lh = QHBoxLayout()
        lh.addWidget(lbl("Top 5 space-hogging apps & games", "section"))
        lh.addStretch(1)
        ll.addLayout(lh)
        self.top_list = QVBoxLayout()
        self.top_list.setSpacing(10)
        ll.addLayout(self.top_list)
        ll.addStretch(1)
        row.addWidget(lc, 1)
        # right: cleanup
        rc, rl = make_card()
        rl.addWidget(lbl("Quick cleanup opportunities", "section"))
        self.clean_total = lbl("", "big")
        rl.addWidget(self.clean_total)
        self.clean_sub = lbl("Recoverable without touching your files", "muted")
        rl.addWidget(self.clean_sub)
        self.clean_rows = QVBoxLayout()
        self.clean_rows.setSpacing(8)
        rl.addLayout(self.clean_rows)
        rl.addStretch(1)
        self.review_btn = btn("Review & Clean", "primary", icon("cleanup", "#FFFFFF", 16))
        self.review_btn.clicked.connect(self.goto_cleanup.emit)
        rl.addWidget(self.review_btn, 0, Qt.AlignLeft)
        row.addWidget(rc, 1)
        self.body_layout.addLayout(row)
        self.body_layout.addStretch(1)
        self.set_has_data(True)
        self._rebuild_top_apps()
        self._rebuild_cleanup()

    # ---- data
    def set_drives(self, drives: list[DriveInfo], current: str, scanned: set) -> None:
        clear_layout(self.drives_flow)
        for d in drives:
            c = DriveCard(d, d.path.lower() == current.lower(), d.path in scanned)
            c.clicked.connect(self.drive_clicked.emit)
            self.drives_flow.addWidget(c)
        self.drives_host.updateGeometry()

    def set_drive(self, d: Optional[DriveInfo], result: Optional[ScanResult]) -> None:
        self._drive, self._result = d, result
        self._rebuild_bar()

    def set_apps(self, apps: list[InstalledApp]) -> None:
        self._apps = apps
        self._rebuild_top_apps()

    def set_cleanup(self, targets: list[cleaner.CleanupTarget]) -> None:
        self._targets = targets
        self._rebuild_cleanup()

    def on_theme(self) -> None:
        super().on_theme()
        if hasattr(self, "bar"):
            self.bar.update()
            self._rebuild_top_apps()
            self._rebuild_cleanup()

    # ---- bar
    def _segments(self) -> list[tuple[str, str, int, Optional[str]]]:
        d = self._drive
        if d is None:
            return []
        segs: list[tuple[str, str, int, Optional[str]]] = []
        if self._result is not None:
            totals = dict(self._result.cat_totals)
            accounted = sum(totals.values())
            gap = max(0, d.used - accounted)
            totals["system"] = totals.get("system", 0) + gap
            for key, label, color in CATEGORIES:
                segs.append((key, label, totals.get(key, 0), color))
        else:
            segs.append(("unscanned", "Used space (scan for breakdown)", d.used, theme.hex("text2")))
        segs.append(("free", "Free space", d.free, None))
        return segs

    def _rebuild_bar(self) -> None:
        d = self._drive
        clear_layout(self.legend)
        self._locked = ""
        if d is None:
            self.big.setText("")
            self.cap_text.setText("")
            self.bar.set_segments([])
            return
        pct = 100.0 * d.used / d.total if d.total else 0
        self.title.setText("Drives")
        self.subtitle.setText("%s  -  %s" % (d.path, d.label))
        self.big.setText("%s used" % fmt_size(d.used))
        self.cap_text.setText("of %s  -  %s free  -  %s full" % (fmt_size(d.total), fmt_size(d.free), _fmt_pct(pct)))
        segs = self._segments()
        self.bar.set_segments(segs)
        if self._result is None:
            self.cap_title.setText("Storage  -  not scanned yet")
        else:
            self.cap_title.setText("Storage  -  scanned %s files in %.0f s" % (fmt_count(self._result.files),
                                                                                self._result.elapsed))
        for key, label, val, color in segs:
            if val <= 0 and key not in ("free",):
                continue
            pill = Pill(key, "%s  %s" % (label.replace("&", "&&"), fmt_size(val)), color or theme.hex("text2"))
            pill.entered.connect(self.bar.set_highlight)
            pill.left.connect(lambda: self.bar.set_highlight(self._locked))
            pill.clicked.connect(lambda checked, k=key, pl=pill: self._lock(k, checked, pl))
            self.legend.addWidget(pill)
        self.legend_host.updateGeometry()

    def _lock(self, key: str, checked: bool, pill: Pill) -> None:
        for i in range(self.legend.count()):
            w = self.legend.itemAt(i).widget()
            if isinstance(w, Pill) and w is not pill:
                w.setChecked(False)
        self._locked = key if checked else ""
        self.bar.set_highlight(self._locked)

    def _on_bar_hover(self, key: str) -> None:
        if not key:
            self.bar.set_highlight(self._locked)

    # ---- top apps
    def _clear(self, layout: QVBoxLayout) -> None:
        clear_layout(layout)

    def _rebuild_top_apps(self) -> None:
        self._clear(self.top_list)
        apps = sorted([a for a in self._apps if a.size > 0], key=lambda a: a.size, reverse=True)[:5]
        if not apps:
            self.top_list.addWidget(lbl("Installed apps are loading or none were found.", "muted"))
            return
        mx = apps[0].size or 1
        for a in apps:
            line = QHBoxLayout()
            line.setSpacing(10)
            ic = QLabel()
            ic.setFixedSize(28, 28)
            ic.setPixmap(path_icon(a.display_icon or a.install_location, True).pixmap(24, 24))
            col = QVBoxLayout()
            col.setSpacing(4)
            top = QHBoxLayout()
            nm = ElidedLabel(a.name, Qt.ElideRight)
            sz = lbl(("" if a.measured else "~") + fmt_size(a.size), "mono")
            top.addWidget(nm, 1)
            top.addWidget(sz)
            bar = SizeBar(CAT_COLOR["apps"], 6)
            bar.set_value(a.size / mx)
            col.addLayout(top)
            col.addWidget(bar)
            line.addWidget(ic)
            line.addLayout(col, 1)
            self.top_list.addLayout(line)

    # ---- cleanup
    def _rebuild_cleanup(self) -> None:
        self._clear(self.clean_rows)
        groups = [
            ("Temp files", ["user_temp", "sys_temp", "delivery_opt"], CAT_COLOR["cache"]),
            ("Recycle Bin", ["recycle"], CAT_COLOR["system"]),
            ("App caches", ["app_caches"], CAT_COLOR["apps"]),
        ]
        by = {t.key: t for t in self._targets}
        total = 0
        measured = bool(self._targets) and all(t.measured for t in self._targets)
        for name, keys, color in groups:
            size = sum(by[k].size for k in keys if k in by)
            total += size
            line = QHBoxLayout()
            d = QLabel()
            d.setPixmap(dot_icon(color, 12).pixmap(12, 12))
            line.addWidget(d)
            line.addWidget(lbl(name))
            line.addStretch(1)
            line.addWidget(lbl(fmt_size(size) if measured or size else "measuring...", "mono"))
            self.clean_rows.addLayout(line)
        self.clean_total.setText(fmt_size(total) if measured or total else "...")


# =============================================================================== apps & games
class AppRow(QFrame):
    def __init__(self, app: InstalledApp, max_size: int, parent_page: QWidget) -> None:
        super().__init__()
        self.setObjectName("Row")
        self.app = app
        self._page = parent_page
        lay = QHBoxLayout(self)
        lay.setContentsMargins(12, 10, 12, 10)
        lay.setSpacing(12)
        ic = QLabel()
        ic.setFixedSize(36, 36)
        ic.setAlignment(Qt.AlignCenter)
        ic.setPixmap(path_icon(app.display_icon or app.install_location, True).pixmap(32, 32))
        lay.addWidget(ic)
        mid = QVBoxLayout()
        mid.setSpacing(2)
        top = QHBoxLayout()
        top.setSpacing(8)
        top.addWidget(lbl(app.name))
        self.tag = lbl("Game" if app.is_game else "", "muted")
        if app.is_game:
            top.addWidget(self.tag)
        top.addStretch(1)
        mid.addLayout(top)
        sub = app.install_location or "Install folder unknown"
        if app.publisher:
            sub = "%s   -   %s" % (app.publisher, sub) if not app.install_location else sub
        mid.addWidget(ElidedLabel(sub, Qt.ElideMiddle, "monomuted"))
        lay.addLayout(mid, 3)
        bar_col = QVBoxLayout()
        bar_col.setSpacing(4)
        self.size_lbl = lbl(("" if app.measured else "~") + fmt_size(app.size) if app.size else "unknown", "mono")
        self.size_lbl.setAlignment(Qt.AlignRight)
        self.size_lbl.setToolTip("True disk usage from the scan" if app.measured else
                                 "Registry estimate. Scan the drive holding this app for the true size.")
        self.bar = SizeBar(CAT_COLOR["apps"], 8)
        self.bar.set_value(app.size / max_size if max_size else 0)
        bar_col.addWidget(self.size_lbl)
        bar_col.addWidget(self.bar)
        lay.addLayout(bar_col, 2)
        self.open_btn = btn("Open Folder", "small", icon("open", theme.hex("text"), 16))
        self.open_btn.setEnabled(bool(app.install_location and os.path.isdir(app.install_location)))
        self.open_btn.clicked.connect(self._open)
        self.un_btn = btn("Uninstall", "small", icon("trash", theme.hex("danger"), 16))
        self.un_btn.clicked.connect(self._uninstall)
        lay.addWidget(self.open_btn)
        lay.addWidget(self.un_btn)

    def refresh_icons(self) -> None:
        self.open_btn.setIcon(icon("open", theme.hex("text"), 16))
        self.un_btn.setIcon(icon("trash", theme.hex("danger"), 16))

    def _open(self) -> None:
        try:
            os.startfile(self.app.install_location)
        except OSError as exc:
            inform(self._page, "Cannot open folder", str(exc), warning=True)

    def _uninstall(self) -> None:
        a = self.app
        if not confirm(self._page, "Uninstall %s?" % a.name,
                       "Launch the uninstaller for \"%s\"?" % a.name,
                       "Frees about %s. The app's own uninstaller will ask for final confirmation." % fmt_size(a.size),
                       ok_text="Launch uninstaller", danger=False):
            return
        try:
            if a.source == "steam" or a.extra.get("steam_uninstall"):
                os.startfile(a.extra.get("steam_uninstall") or a.uninstall_string)
            elif a.source == "epic":
                os.startfile("com.epicgames.launcher://store/library")
            elif a.uninstall_string:
                subprocess.Popen(a.uninstall_string, shell=True)
            else:
                os.startfile("ms-settings:appsfeatures")
        except OSError as exc:
            inform(self._page, "Could not start uninstaller", str(exc), warning=True)


class AppsPage(Page):
    def __init__(self) -> None:
        super().__init__("Apps & Games", "Installed programs ranked by true disk usage",
                         "Scan the drive to see the real size of every app and game. Registry estimates "
                         "are shown meanwhile.")
        self.apps: list[InstalledApp] = []
        self.rows: list[AppRow] = []
        self.set_has_data(True)

        bar = QHBoxLayout()
        bar.setSpacing(8)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search apps and games...")
        self.search.setClearButtonEnabled(True)
        self.search.setMinimumWidth(260)
        self.search.textChanged.connect(self.apply_filter)
        bar.addWidget(self.search, 1)
        self.group = QButtonGroup(self)
        self.group.setExclusive(True)
        for i, (name, key) in enumerate((("All", "all"), ("Games", "games"), ("Apps", "apps"), ("1 GB+", "big"))):
            b = btn(name, "pill")
            b.setCheckable(True)
            b.setProperty("filter", key)
            if i == 0:
                b.setChecked(True)
            self.group.addButton(b, i)
            bar.addWidget(b)
        self.group.buttonClicked.connect(lambda _b: self.apply_filter())
        self.sort = QComboBox()
        self.sort.addItems(["Largest first", "Name A-Z"])
        self.sort.currentIndexChanged.connect(lambda _i: self.apply_filter())
        bar.addWidget(self.sort)
        self.body_layout.addLayout(bar)
        self.count = lbl("", "muted")
        self.body_layout.addWidget(self.count)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.host = QWidget()
        self.host.setObjectName("PageInner")
        self.rows_layout = QVBoxLayout(self.host)
        self.rows_layout.setContentsMargins(0, 0, 4, 0)
        self.rows_layout.setSpacing(8)
        self.rows_layout.addStretch(1)
        self.scroll.setWidget(self.host)
        self.body_layout.addWidget(self.scroll, 1)

    def set_apps(self, apps: list[InstalledApp]) -> None:
        self.apps = apps
        for r in self.rows:
            r.hide()
            r.setParent(None)
            r.deleteLater()
        self.rows = []
        mx = max([a.size for a in apps] + [1])
        for a in apps:
            row = AppRow(a, mx, self)
            self.rows.append(row)
        self.apply_filter()

    def on_theme(self) -> None:
        super().on_theme()
        for r in getattr(self, "rows", []):
            r.refresh_icons()
            r.update()

    def apply_filter(self) -> None:
        if not hasattr(self, "rows_layout"):
            return
        q = self.search.text().strip().lower()
        mode = self.group.checkedButton().property("filter") if self.group.checkedButton() else "all"
        vis: list[AppRow] = []
        for r in self.rows:
            a = r.app
            ok = True
            if mode == "games":
                ok = a.is_game
            elif mode == "apps":
                ok = not a.is_game
            elif mode == "big":
                ok = a.size >= 1024 ** 3
            if ok and q:
                ok = q in a.name.lower() or q in a.publisher.lower() or q in a.install_location.lower()
            if ok:
                vis.append(r)
        if self.sort.currentIndex() == 0:
            vis.sort(key=lambda r: r.app.size, reverse=True)
        else:
            vis.sort(key=lambda r: r.app.name.lower())
        while self.rows_layout.count():
            self.rows_layout.takeAt(0)
        shown = set(id(r) for r in vis)
        for r in self.rows:
            if id(r) not in shown:
                r.hide()
        for r in vis:
            self.rows_layout.addWidget(r)
            r.show()
        self.rows_layout.addStretch(1)
        self.count.setText("%d item%s  -  %s" % (len(vis), "" if len(vis) == 1 else "s",
                                                fmt_size(sum(r.app.size for r in vis))))


# =============================================================================== sunburst
class SunburstChart(QWidget):
    navigate = Signal(object)       # Node to zoom into
    go_up = Signal()
    hover_node = Signal(object)

    MAX_KIDS = (14, 7, 5)

    def __init__(self) -> None:
        super().__init__()
        self.setMouseTracking(True)
        self.setMinimumSize(260, 260)
        self._node: Optional[Node] = None
        self._sel: Optional[Node] = None
        self._arcs: list[list] = []          # [node|None, level, a0, a1, label, size]
        self._hover = -1
        self._center_hover = False
        self._t = 1.0
        theme.changed.connect(self.update)

    def set_node(self, node: Optional[Node]) -> None:
        self._node = node
        self._sel = None
        self._hover = -1
        self._arcs = []
        if node is not None and node.size > 0:
            self._add_level(node, 0.0, 360.0, 1)
        self._t = 0.0
        animate(self, "sweep", 0, 1, 750, self._set_t)

    def _set_t(self, v: float) -> None:
        self._t = v
        self.update()

    def set_selected(self, node: Optional[Node]) -> None:
        self._sel = node
        self.update()

    def _add_level(self, parent: Node, a0: float, a1: float, level: int) -> None:
        total = parent.size
        if total <= 0 or level > 3:
            return
        kids = [c for c in parent.sorted_children() if c.size > 0]
        maxk = self.MAX_KIDS[level - 1]
        shown, rest = kids[:maxk], kids[maxk:]
        span = a1 - a0
        cur = a0
        for c in shown:
            sweep = span * c.size / total
            if sweep < 0.25:
                rest.append(c)
                continue
            self._arcs.append([c, level, cur, cur + sweep, c.name, c.size])
            if c.is_dir and level < 3 and sweep >= 5:
                self._add_level(c, cur, cur + sweep, level + 1)
            cur += sweep
        rest_size = sum(c.size for c in rest)
        sweep = span * rest_size / total
        if rest_size > 0 and sweep >= 0.25:
            self._arcs.append([None, level, cur, cur + sweep, "%d more items" % len(rest), rest_size])

    # ---- geometry
    def _geom(self) -> tuple[float, float, float, float, float]:
        w, h = self.width(), self.height()
        R = min(w, h) / 2 - 6
        r0 = R * 0.30
        ring = (R - r0) / 3
        return w / 2, h / 2, R, r0, ring

    def _radii(self, level: int) -> tuple[float, float]:
        _, _, _, r0, ring = self._geom()
        return r0 + (level - 1) * ring + 1.5, r0 + level * ring - 1.5

    @staticmethod
    def _arc_path(cx: float, cy: float, r_in: float, r_out: float, a0: float, a1: float) -> QPainterPath:
        # a0/a1 clockwise degrees from 12 o'clock -> Qt angles (counter-clockwise from 3 o'clock)
        start = 90.0 - a0
        sweep = -(a1 - a0)
        outer = QRectF(cx - r_out, cy - r_out, 2 * r_out, 2 * r_out)
        inner = QRectF(cx - r_in, cy - r_in, 2 * r_in, 2 * r_in)
        path = QPainterPath()
        path.arcMoveTo(outer, start)
        path.arcTo(outer, start, sweep)
        path.arcTo(inner, start + sweep, -sweep)
        path.closeSubpath()
        return path

    def _arc_color(self, arc: list) -> QColor:
        node, level = arc[0], arc[1]
        if node is None:
            return QColor(theme.c("track"))
        col = cat_color(node.category)
        if not node.is_dir:
            col = col.lighter(118)
        if level == 2:
            col = col.lighter(112)
        elif level == 3:
            col = col.lighter(128)
        return col

    def _hit(self, pos: QPointF) -> int:
        cx, cy, R, r0, ring = self._geom()
        dx, dy = pos.x() - cx, pos.y() - cy
        r = math.hypot(dx, dy)
        if r < r0 or r > R:
            return -1
        ang = (math.degrees(math.atan2(dx, -dy)) + 360.0) % 360.0
        for i, a in enumerate(self._arcs):
            r_in, r_out = self._radii(a[1])
            if r_in <= r <= r_out and a[2] <= ang < a[3]:
                return i
        return -1

    # ---- paint
    def paintEvent(self, e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        cx, cy, R, r0, ring = self._geom()
        if self._node is None:
            p.setPen(theme.c("text2"))
            p.drawText(self.rect(), Qt.AlignCenter, "No data")
            return
        # level-1 track shows files too small to draw
        track = QColor(theme.c("track"))
        track.setAlpha(120)
        r_in, r_out = self._radii(1)
        p.fillPath(self._arc_path(cx, cy, r_in, r_out, 0, 359.99), track)
        limit = 360.0 * self._t
        for i, a in enumerate(self._arcs):
            if a[2] >= limit:
                continue
            r_in, r_out = self._radii(a[1])
            path = self._arc_path(cx, cy, r_in, r_out, a[2], max(min(a[3], limit), a[2] + 0.05))
            col = self._arc_color(a)
            if i == self._hover:
                col = col.lighter(130)
            p.setPen(QPen(theme.c("card"), 1.2))
            p.setBrush(col)
            p.drawPath(path)
            if self._sel is not None and a[0] is self._sel:
                p.setPen(QPen(theme.c("text"), 2.2))
                p.setBrush(Qt.NoBrush)
                p.drawPath(path)
        # center
        has_parent = self._node.parent is not None
        cc = theme.c("hover") if self._center_hover and has_parent else theme.c("card")
        p.setPen(QPen(theme.c("border"), 1))
        p.setBrush(cc)
        p.drawEllipse(QPointF(cx, cy), r0 - 3, r0 - 3)
        p.setPen(theme.c("text"))
        f = QFont(self.font())
        f.setPixelSize(13)
        f.setWeight(QFont.DemiBold)
        p.setFont(f)
        tw = int((r0 - 3) * 1.6)
        fm = QFontMetrics(f)
        p.drawText(QRectF(cx - tw / 2, cy - 22, tw, 20), Qt.AlignCenter,
                   fm.elidedText(self._node.name, Qt.ElideMiddle, tw))
        p.setFont(mono_font(12))
        p.setPen(theme.c("text2"))
        p.drawText(QRectF(cx - tw / 2, cy - 2, tw, 18), Qt.AlignCenter, fmt_size(self._node.size))
        if has_parent and self._center_hover:
            f2 = QFont(self.font())
            f2.setPixelSize(11)
            p.setFont(f2)
            p.drawText(QRectF(cx - tw / 2, cy + 16, tw, 16), Qt.AlignCenter, "click to go up")

    # ---- interaction
    def mouseMoveEvent(self, e) -> None:
        pos = e.position()
        cx, cy, R, r0, ring = self._geom()
        center = math.hypot(pos.x() - cx, pos.y() - cy) < r0
        i = self._hit(pos)
        changed = i != self._hover or center != self._center_hover
        self._hover, self._center_hover = i, center
        if changed:
            self.update()
        if i >= 0:
            a = self._arcs[i]
            node = a[0]
            parent_total = self._node.size if self._node else 1
            pct = 100.0 * a[5] / parent_total if parent_total else 0
            is_dir = node is not None and node.is_dir
            QToolTip.showText(e.globalPosition().toPoint(),
                              "%s\n%s  -  %s of this folder%s" % (a[4], fmt_size(a[5]), _fmt_pct(pct),
                                                                  "\nClick to open" if is_dir else ""), self)
            self.setCursor(Qt.PointingHandCursor if is_dir else Qt.ArrowCursor)
            self.hover_node.emit(node)
        else:
            QToolTip.hideText()
            up = center and self._node is not None and self._node.parent is not None
            self.setCursor(Qt.PointingHandCursor if up else Qt.ArrowCursor)
            self.hover_node.emit(None)

    def leaveEvent(self, e) -> None:
        self._hover = -1
        self._center_hover = False
        self.update()

    def mousePressEvent(self, e) -> None:
        if e.button() != Qt.LeftButton:
            return
        i = self._hit(e.position())
        if i >= 0:
            node = self._arcs[i][0]
            if node is not None and node.is_dir:
                self.navigate.emit(node)
        elif self._center_hover and self._node is not None and self._node.parent is not None:
            self.go_up.emit()


# =============================================================================== folder explorer
class ExplorerPage(Page):
    data_changed = Signal(list)       # trashed paths

    def __init__(self) -> None:
        super().__init__("Folder Explorer", "Browse folders by size",
                         "Scan this drive to explore every folder, sorted by how much space it uses.")
        self._root: Optional[Node] = None
        self._cur: Optional[Node] = None
        self._hist: list[Node] = []
        self._rows: list[Optional[Node]] = []

        nav = QHBoxLayout()
        nav.setSpacing(8)
        self.back_btn = btn("Back", "small", icon("back", theme.hex("text"), 16))
        self.back_btn.clicked.connect(self.go_back)
        nav.addWidget(self.back_btn)
        self.crumb_scroll = QScrollArea()
        self.crumb_scroll.setFrameShape(QFrame.NoFrame)
        self.crumb_scroll.setWidgetResizable(True)
        self.crumb_scroll.setFixedHeight(40)
        self.crumb_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.crumb_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.crumb_host = QWidget()
        self.crumb_host.setObjectName("PageInner")
        self.crumb_layout = QHBoxLayout(self.crumb_host)
        self.crumb_layout.setContentsMargins(0, 0, 0, 0)
        self.crumb_layout.setSpacing(0)
        self.crumb_scroll.setWidget(self.crumb_host)
        nav.addWidget(self.crumb_scroll, 1)
        self.body_layout.addLayout(nav)

        split = QHBoxLayout()
        split.setSpacing(PAD)
        lc, ll = make_card(0, 0)
        self.table = QTableWidget(0, 4)
        self.table.setWordWrap(False)
        self.table.setTextElideMode(Qt.ElideMiddle)
        self.table.setHorizontalHeaderLabels(["Name", "% of parent", "Size", ""])
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(40)
        self.table.setShowGrid(False)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.table.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        hh = self.table.horizontalHeader()
        hh.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        hh.setSectionResizeMode(0, QHeaderView.Stretch)
        for c in (1, 2, 3):
            hh.setSectionResizeMode(c, QHeaderView.Fixed)
        self.table.setColumnWidth(1, 90)
        self.table.setColumnWidth(2, 90)
        self.table.setColumnWidth(3, 130)
        self.table.itemSelectionChanged.connect(self._on_select)
        self.table.cellDoubleClicked.connect(lambda r, c: self._open_row(r))
        self.table.itemActivated.connect(lambda it: self._open_row(it.row()))
        ll.addWidget(self.table, 1)
        foot = QHBoxLayout()
        foot.setContentsMargins(12, 8, 12, 12)
        foot.setSpacing(8)
        self.foot_info = lbl("", "muted")
        foot.addWidget(self.foot_info, 1)
        self.open_btn = btn("Show in Explorer", "small", icon("open", theme.hex("text"), 16))
        self.open_btn.clicked.connect(self._show_in_explorer)
        self.trash_btn = btn("Move to Recycle Bin", "small", icon("trash", theme.hex("danger"), 16))
        self.trash_btn.clicked.connect(self._trash_selected)
        foot.addWidget(self.open_btn)
        foot.addWidget(self.trash_btn)
        ll.addLayout(foot)
        split.addWidget(lc, 6)
        rc, rl = make_card()
        rl.addWidget(lbl("Space map", "section"))
        self.sun = SunburstChart()
        self.sun.navigate.connect(lambda n: self.navigate_to(n))
        self.sun.go_up.connect(self.go_up)
        rl.addWidget(self.sun, 1)
        rl.addWidget(lbl("Hover for details. Click a segment to zoom in, the center to go up.", "muted", wrap=True))
        split.addWidget(rc, 4)
        self.body_layout.addLayout(split, 1)
        self._update_buttons()

    def on_theme(self) -> None:
        super().on_theme()
        if hasattr(self, "back_btn"):
            self.back_btn.setIcon(icon("back", theme.hex("text"), 16))
            self.open_btn.setIcon(icon("open", theme.hex("text"), 16))
            self.trash_btn.setIcon(icon("trash", theme.hex("danger"), 16))
            if self._cur is not None:
                self._fill()

    # ---- data
    def set_root(self, root: Optional[Node]) -> None:
        self._root = root
        self._hist = []
        self.set_has_data(root is not None)
        if root is None:
            self._cur = None
            self.table.setRowCount(0)
            self.sun.set_node(None)
            self._update_buttons()
            return
        self._cur = root
        self._refresh_view()

    def refresh(self) -> None:
        """Re-render after the tree changed (e.g. something was trashed)."""
        if self._cur is not None:
            if self._cur.parent is None and self._cur is not self._root:
                self._cur = self._root          # current folder was detached
            self._refresh_view()

    def navigate_to(self, node: Node, push: bool = True) -> None:
        if self._cur is not None and push and node is not self._cur:
            self._hist.append(self._cur)
        self._cur = node
        self._refresh_view()

    def go_back(self) -> None:
        if self._hist:
            self._cur = self._hist.pop()
            self._refresh_view()
        elif self._cur is not None and self._cur.parent is not None:
            self.go_up()

    def go_up(self) -> None:
        if self._cur is not None and self._cur.parent is not None:
            self.navigate_to(self._cur.parent)

    def _update_buttons(self) -> None:
        can_back = bool(self._hist) or (self._cur is not None and self._cur.parent is not None)
        self.back_btn.setEnabled(can_back)
        has = self._selected_node() is not None
        self.open_btn.setEnabled(has or self._cur is not None)
        self.trash_btn.setEnabled(has)

    def _refresh_view(self) -> None:
        self._build_crumbs()
        self._fill()
        self.sun.set_node(self._cur)
        self._update_buttons()

    def _build_crumbs(self) -> None:
        clear_layout(self.crumb_layout)
        chain: list[Node] = []
        n = self._cur
        while n is not None:
            chain.append(n)
            n = n.parent
        chain.reverse()
        for i, node in enumerate(chain):
            b = btn(node.name, "crumb")
            b.setCheckable(True)
            b.setChecked(i == len(chain) - 1)
            b.clicked.connect(lambda checked=False, nd=node: self.navigate_to(nd))
            self.crumb_layout.addWidget(b)
            if i < len(chain) - 1:
                self.crumb_layout.addWidget(lbl(">", "muted"))
        self.crumb_layout.addStretch(1)
        QTimer.singleShot(0, self._scroll_crumbs)

    def _scroll_crumbs(self) -> None:
        sb = self.crumb_scroll.horizontalScrollBar()
        sb.setValue(sb.maximum())

    def _fill(self) -> None:
        node = self._cur
        self.table.setRowCount(0)
        self._rows = []
        if node is None:
            return
        kids = [c for c in node.sorted_children() if c.size > 0 or c.is_dir]
        limit = 600
        shown = kids[:limit]
        total = node.size or 1
        mx = max([c.size for c in shown] + [node.small_size, 1])
        n_rows = len(shown) + (1 if node.small_count else 0) + (1 if len(kids) > limit else 0)
        self.table.setRowCount(n_rows)
        r = 0
        for c in shown:
            self._rows.append(c)
            it = QTableWidgetItem(c.name)
            it.setIcon(icon("folder" if c.is_dir else "files", cat_color(c.category), 20))
            if c.is_dir:
                it.setToolTip("%s\n%s  -  %s files, %s folders" % (c.path, CAT_LABEL.get(c.category, ""),
                                                                  fmt_count(c.file_count), fmt_count(c.folder_count)))
            else:
                it.setToolTip("%s\n%s" % (c.path, CAT_LABEL.get(c.category, "")))
            self.table.setItem(r, 0, it)
            self._fill_cols(r, c.size, total, mx, CAT_COLOR.get(c.category, "#06B6D4"))
            r += 1
        if len(kids) > limit:
            rest = kids[limit:]
            self._rows.append(None)
            self._text_row(r, "%d smaller items" % len(rest), sum(c.size for c in rest), total, mx)
            r += 1
        if node.small_count:
            self._rows.append(None)
            self._text_row(r, "%s files smaller than 1 MB" % fmt_count(node.small_count), node.small_size, total, mx)
        self.foot_info.setText("%s  -  %s files, %s folders" % (fmt_size(node.size), fmt_count(node.file_count),
                                                               fmt_count(node.folder_count)))

    def _fill_cols(self, r: int, size: int, total: int, mx: int, color: str) -> None:
        pct = QTableWidgetItem(_fmt_pct(100.0 * size / total))
        pct.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.table.setItem(r, 1, pct)
        sz = QTableWidgetItem(fmt_size(size))
        sz.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.table.setItem(r, 2, sz)
        self.table.setCellWidget(r, 3, self._bar_cell(size / mx, color))

    def _text_row(self, r: int, text: str, size: int, total: int, mx: int) -> None:
        it = QTableWidgetItem(text)
        it.setIcon(icon("files", theme.hex("text2"), 20))
        f = it.font()
        f.setItalic(True)
        it.setFont(f)
        self.table.setItem(r, 0, it)
        self._fill_cols(r, size, total, mx, theme.hex("text2"))

    @staticmethod
    def _bar_cell(frac: float, color: str) -> QWidget:
        w = QWidget()
        lay = QHBoxLayout(w)
        lay.setContentsMargins(8, 0, 12, 0)
        b = SizeBar(color, 8)
        b.set_value(frac)
        lay.addWidget(b)
        return w

    # ---- selection / actions
    def _selected_node(self) -> Optional[Node]:
        sm = self.table.selectionModel()
        rows = sm.selectedRows() if sm else []
        if not rows:
            return None
        r = rows[0].row()
        return self._rows[r] if 0 <= r < len(self._rows) else None

    def _on_select(self) -> None:
        self.sun.set_selected(self._selected_node())
        self._update_buttons()

    def _open_row(self, row: int) -> None:
        if 0 <= row < len(self._rows):
            n = self._rows[row]
            if n is not None and n.is_dir:
                self.navigate_to(n)

    def select_node(self, node: Node) -> None:
        for i, n in enumerate(self._rows):
            if n is node:
                self.table.selectRow(i)
                self.table.scrollToItem(self.table.item(i, 0))
                break

    def _show_in_explorer(self) -> None:
        n = self._selected_node() or self._cur
        if n is not None:
            open_in_explorer(n.path)

    def _trash_selected(self) -> None:
        n = self._selected_node()
        if n is None:
            return
        path = n.path
        reason = cleaner.protection_reason(path)
        if reason:
            warn_blocked(self, [(path, reason)])
            return
        what = "%s files" % fmt_count(n.file_count) if n.is_dir else "1 file"
        if not confirm(self, "Move to Recycle Bin", "Move %s (%s) to Recycle Bin?" % (what, fmt_size(n.size)), path):
            return

        def done(res: cleaner.TrashResult) -> None:
            if res.failed:
                inform(self, "Some items could not be moved", "%d item(s) failed." % len(res.failed),
                       "\n".join("%s: %s" % (os.path.basename(p), e) for p, e in res.failed[:6]), warning=True)
            if res.trashed:
                self.data_changed.emit(res.trashed)

        trash_with_progress(self, [path], {path: n.size}, done)


# =============================================================================== largest files
class LargestFilesPage(Page):
    data_changed = Signal(list)

    COLS = ["Type", "Name", "Location", "Modified", "Size", "Actions"]

    def __init__(self) -> None:
        super().__init__("Largest Files", "The 200 biggest individual files on this drive",
                         "Scan this drive to list its 200 largest files.")
        self._files: list = []
        self._sort_col = 4
        self._sort_desc = True
        bar = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText("Filter by name or folder...")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._fill)
        bar.addWidget(self.search, 1)
        self.type_box = QComboBox()
        self.type_box.addItem("All types", "")
        for k, l, _ in CATEGORIES:
            self.type_box.addItem(l, k)
        self.type_box.currentIndexChanged.connect(lambda _i: self._fill())
        bar.addWidget(self.type_box)
        self.size_box = QComboBox()
        for name, gb in (("Any size", 0), ("100 MB +", 0.1), ("1 GB +", 1), ("10 GB +", 10), ("50 GB +", 50),
                         ("100 GB +", 100)):
            self.size_box.addItem(name, gb)
        self.size_box.currentIndexChanged.connect(lambda _i: self._fill())
        bar.addWidget(self.size_box)
        exp = btn("Export CSV", "", icon("file", theme.hex("text"), 16))
        exp.clicked.connect(self._export_csv)
        bar.addWidget(exp)
        self.body_layout.addLayout(bar)
        card, cl = make_card(0, 0)
        self.table = QTableWidget(0, len(self.COLS))
        self.table.setWordWrap(False)
        self.table.setTextElideMode(Qt.ElideMiddle)
        self.table.setHorizontalHeaderLabels(self.COLS)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(46)
        self.table.setShowGrid(False)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        hh = self.table.horizontalHeader()
        hh.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        hh.setSectionsClickable(True)
        for c in (0, 3, 4, 5):
            hh.setSectionResizeMode(c, QHeaderView.Fixed)
        hh.setSectionResizeMode(1, QHeaderView.Interactive)
        hh.setSectionResizeMode(2, QHeaderView.Stretch)
        for c, w in ((0, 100), (1, 210), (3, 130), (4, 90), (5, 250)):
            self.table.setColumnWidth(c, w)
        hh.sectionClicked.connect(self._on_header)
        cl.addWidget(self.table)
        self.body_layout.addWidget(card, 1)
        self.footer = lbl("", "muted")
        self.body_layout.addWidget(self.footer)

    def _export_csv(self) -> None:
        import csv
        from PySide6.QtWidgets import QFileDialog
        if not self._files:
            inform(self, "Export CSV", "Nothing to export yet. Scan a drive first.")
            return
        path, _ = QFileDialog.getSaveFileName(self, "Export largest files", "ClearSpace-largest-files.csv",
                                              "CSV files (*.csv)")
        if not path:
            return
        try:
            with open(path, "w", newline="", encoding="utf-8-sig") as fh:
                wr = csv.writer(fh)
                wr.writerow(["Path", "Size (bytes)", "Category", "Modified"])
                for f in self._files:
                    wr.writerow([f.path, f.size, f.category,
                                 datetime.datetime.fromtimestamp(f.mtime).strftime("%Y-%m-%d %H:%M") if f.mtime else ""])
        except OSError as exc:
            inform(self, "Export CSV", "Could not write the file: %s" % exc, warning=True)

    def set_files(self, files: Optional[list]) -> None:
        self.set_has_data(files is not None)
        self._files = list(files or [])
        self._fill()

    def remove_paths(self, paths: list[str]) -> None:
        low = tuple(os.path.normcase(os.path.normpath(p)) for p in paths)

        def gone(path: str) -> bool:
            n = os.path.normcase(os.path.normpath(path))
            return any(n == q or n.startswith(q + "\\") for q in low)

        self._files = [f for f in self._files if not gone(f.path)]
        self._fill()

    def on_theme(self) -> None:
        super().on_theme()
        if hasattr(self, "table") and self._files:
            self._fill()

    def _on_header(self, col: int) -> None:
        if col == 5:
            return
        if col == self._sort_col:
            self._sort_desc = not self._sort_desc
        else:
            self._sort_col, self._sort_desc = col, col in (3, 4)
        self._fill()

    def _fill(self, *_a) -> None:
        if not hasattr(self, "table"):
            return
        q = self.search.text().strip().lower()
        cat = self.type_box.currentData() or ""
        floor = float(self.size_box.currentData() or 0) * (1 << 30)
        rows = [f for f in self._files if (not cat or f.category == cat) and (not q or q in f.path.lower())
                and f.size >= floor]
        keyf = {0: lambda f: f.category, 1: lambda f: os.path.basename(f.path).lower(),
                2: lambda f: os.path.dirname(f.path).lower(), 3: lambda f: f.mtime,
                4: lambda f: f.size}[self._sort_col]
        rows.sort(key=keyf, reverse=self._sort_desc)
        self.table.setUpdatesEnabled(False)
        self.table.setRowCount(0)
        self.table.setRowCount(len(rows))
        for r, f in enumerate(rows):
            holder = QWidget()
            hl = QHBoxLayout(holder)
            hl.setContentsMargins(8, 0, 8, 0)
            hl.addWidget(type_badge(f.category), 0, Qt.AlignVCenter)
            hl.addStretch(1)
            self.table.setCellWidget(r, 0, holder)
            it = QTableWidgetItem(os.path.basename(f.path))
            it.setToolTip(f.path)
            self.table.setItem(r, 1, it)
            loc = QTableWidgetItem(os.path.dirname(f.path))
            loc.setFont(mono_font(12))
            loc.setToolTip(f.path)
            self.table.setItem(r, 2, loc)
            try:
                mt = datetime.datetime.fromtimestamp(f.mtime).strftime("%Y-%m-%d %H:%M")
            except (OSError, ValueError, OverflowError):
                mt = "unknown"
            self.table.setItem(r, 3, QTableWidgetItem(mt))
            sz = QTableWidgetItem(fmt_size(f.size))
            sz.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
            sz.setFont(mono_font(12))
            self.table.setItem(r, 4, sz)
            act = QWidget()
            al = QHBoxLayout(act)
            al.setContentsMargins(4, 0, 4, 0)
            al.setSpacing(6)
            ob = btn("Open Location", "small", icon("open", theme.hex("text"), 14))
            ob.clicked.connect(lambda _=False, p=f.path: self._open_loc(p))
            tb = btn("Recycle", "small", icon("trash", theme.hex("danger"), 14), "Move to Recycle Bin")
            tb.clicked.connect(lambda _=False, fi=f: self._trash(fi))
            al.addWidget(ob)
            al.addWidget(tb)
            self.table.setCellWidget(r, 5, act)
        self.table.setUpdatesEnabled(True)
        self.footer.setText("%d file%s shown  -  %s" % (len(rows), "" if len(rows) == 1 else "s",
                                                       fmt_size(sum(f.size for f in rows))))

    def _open_loc(self, path: str) -> None:
        if not os.path.exists(path):
            inform(self, "File not found", path, "It may have been moved or deleted since the scan.", warning=True)
            return
        subprocess.Popen('explorer /select,"%s"' % os.path.normpath(path))

    def _trash(self, f) -> None:
        reason = cleaner.protection_reason(f.path)
        if reason:
            warn_blocked(self, [(f.path, reason)])
            return
        if not confirm(self, "Move to Recycle Bin", "Move 1 file (%s) to Recycle Bin?" % fmt_size(f.size), f.path):
            return

        def done(res: cleaner.TrashResult) -> None:
            if res.failed:
                inform(self, "Could not move file", res.failed[0][1], f.path, warning=True)
            if res.trashed:
                self.data_changed.emit(res.trashed)

        trash_with_progress(self, [f.path], {f.path: f.size}, done)


# =============================================================================== safe cleanup
class CleanupCard(QFrame):
    toggled = Signal()

    def __init__(self, t: cleaner.CleanupTarget) -> None:
        super().__init__()
        self.t = t
        self.setObjectName("Card")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(PAD, 14, PAD, 14)
        lay.setSpacing(14)
        self.check = QCheckBox()
        self.check.setCursor(Qt.PointingHandCursor)
        self.check.setEnabled(False)
        self.check.toggled.connect(lambda _c: self.toggled.emit())
        lay.addWidget(self.check)
        col = QVBoxLayout()
        col.setSpacing(3)
        head = QHBoxLayout()
        head.addWidget(lbl(t.title, "section"))
        if t.needs_admin:
            head.addWidget(lbl("admin recommended", "muted"))
        head.addStretch(1)
        col.addLayout(head)
        col.addWidget(lbl(t.desc, "muted", wrap=True))
        self.detail = ElidedLabel("", Qt.ElideRight, "monomuted")
        col.addWidget(self.detail)
        lay.addLayout(col, 1)
        right = QVBoxLayout()
        right.setSpacing(2)
        self.size = lbl("measuring...", "section")
        self.size.setAlignment(Qt.AlignRight)
        self.count = lbl("", "muted")
        self.count.setAlignment(Qt.AlignRight)
        right.addWidget(self.size)
        right.addWidget(self.count)
        lay.addLayout(right)
        self.update_data()

    def update_data(self) -> None:
        t = self.t
        if not t.measured:
            self.size.setText("measuring...")
            self.count.setText("")
            return
        self.size.setText(fmt_size(t.size))
        if t.kind == "recycle":
            self.count.setText("%s item%s" % (fmt_count(t.count), "" if t.count == 1 else "s"))
            self.detail.setText("Permanent: items removed from the Recycle Bin cannot be restored.")
        else:
            self.count.setText("%s file%s" % (fmt_count(t.count), "" if t.count == 1 else "s"))
            if t.breakdown:
                parts = sorted(t.breakdown.items(), key=lambda kv: kv[1], reverse=True)
                self.detail.setText("   ".join("%s %s" % (k, fmt_size(v)) for k, v in parts))
            elif not t.sources:
                self.detail.setText("Not found on this PC.")
            else:
                self.detail.setText("; ".join(p for _, p in t.sources[:2]))
        enabled = t.size > 0 or t.count > 0
        self.check.setEnabled(enabled)
        if not enabled:
            self.check.setChecked(False)


class CleanupPage(Page):
    cleaned = Signal(list)          # trashed paths
    remeasure = Signal()

    def __init__(self) -> None:
        super().__init__("Safe Cleanup", "Reclaim space from files Windows and apps can safely recreate", "")
        self.set_has_data(True)
        self._cards: list[CleanupCard] = []
        self._targets: list[cleaner.CleanupTarget] = []
        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.NoFrame)
        host = QWidget()
        host.setObjectName("PageInner")
        self.cards_layout = QVBoxLayout(host)
        self.cards_layout.setContentsMargins(0, 0, 4, 0)
        self.cards_layout.setSpacing(12)
        self._scroll.setWidget(host)
        self.body_layout.addWidget(self._scroll, 1)

        card, cl = make_card()
        row = QHBoxLayout()
        row.setSpacing(12)
        col = QVBoxLayout()
        col.setSpacing(2)
        self.total = lbl("0 B selected", "section")
        self.note = lbl("Files go to the Recycle Bin first, so you can restore them. "
                        "Space is released once the Recycle Bin is emptied.", "muted", wrap=True)
        col.addWidget(self.total)
        col.addWidget(self.note)
        row.addLayout(col, 1)
        self.re_btn = btn("Re-measure", "", icon("refresh", theme.hex("text"), 16))
        self.re_btn.clicked.connect(self.remeasure.emit)
        self.clean_btn = btn("Clean Selected", "primary", icon("trash", "#FFFFFF", 16))
        self.clean_btn.clicked.connect(self._clean)
        row.addWidget(self.re_btn)
        row.addWidget(self.clean_btn)
        cl.addLayout(row)
        self.body_layout.addWidget(card)
        self._update_total()

    def on_theme(self) -> None:
        super().on_theme()
        if hasattr(self, "re_btn"):
            self.re_btn.setIcon(icon("refresh", theme.hex("text"), 16))

    def set_targets(self, targets: list[cleaner.CleanupTarget]) -> None:
        keep = {c.t.key for c in self._cards if c.check.isChecked()}
        for c in self._cards:
            c.hide()
            c.setParent(None)
            c.deleteLater()
        self._cards = []
        while self.cards_layout.count():
            self.cards_layout.takeAt(0)
        self._targets = targets
        for t in targets:
            c = CleanupCard(t)
            c.pending_check = t.key in keep
            c.toggled.connect(self._update_total)
            self._cards.append(c)
            self.cards_layout.addWidget(c)
        self.cards_layout.addStretch(1)
        self._update_total()

    def target_measured(self, key: str) -> None:
        for c in self._cards:
            if c.t.key == key:
                c.update_data()
                if getattr(c, "pending_check", False) and c.check.isEnabled():
                    c.check.setChecked(True)
        self._update_total()

    def _selected(self) -> list[cleaner.CleanupTarget]:
        return [c.t for c in self._cards if c.check.isChecked() and c.check.isEnabled()]

    def _update_total(self) -> None:
        sel = self._selected()
        size = sum(t.size for t in sel)
        count = sum(t.count for t in sel)
        self.total.setText("%s selected  -  %s item%s" % (fmt_size(size), fmt_count(count), "" if count == 1 else "s"))
        self.clean_btn.setEnabled(bool(sel))

    def _clean(self) -> None:
        sel = self._selected()
        if not sel:
            return
        dir_targets = [t for t in sel if t.kind == "dirs"]
        rb = next((t for t in sel if t.kind == "recycle"), None)
        files = sum(t.count for t in dir_targets)
        size = sum(t.size for t in dir_targets)
        paths = cleaner.list_children([p for t in dir_targets for p in t.paths])
        lines = []
        if dir_targets:
            lines.append("Move %s cache/temp files (%s) to Recycle Bin?" % (fmt_count(files), fmt_size(size)))
        info = ""
        if rb is not None:
            lines.append("Permanently empty the Recycle Bin (%s item%s, %s)?" % (
                fmt_count(rb.count), "" if rb.count == 1 else "s", fmt_size(rb.size)))
            info = "Emptying cannot be undone."
            if dir_targets:
                info = ("The Recycle Bin is emptied first, so files moved in this run stay restorable. "
                        "Emptying cannot be undone.")
        if not confirm(self, "Confirm cleanup", "\n".join(lines), info,
                       ok_text="Clean now" if rb is not None else "Move to Recycle Bin"):
            return
        self.clean_btn.setEnabled(False)
        total_items = len(paths)

        def done(res: cleaner.TrashResult) -> None:
            self.clean_btn.setEnabled(True)
            msg = []
            if dir_targets:
                moved = len(res.trashed)
                est = size * moved / total_items if total_items else 0
                msg.append("Moved %s item%s (about %s) to the Recycle Bin." % (
                    fmt_count(moved), "" if moved == 1 else "s", fmt_size(est)))
            if rb is not None:
                msg.append("Recycle Bin emptied." if res.recycle_emptied else "Recycle Bin could not be emptied.")
            if res.failed:
                msg.append("%d item(s) were in use and skipped." % len(res.failed))
            tail = "Empty the Recycle Bin to release the space." if dir_targets and rb is None else ""
            inform(self, "Cleanup finished", "\n".join(msg), tail, warning=bool(res.failed))
            self.cleaned.emit(res.trashed)
            self.remeasure.emit()

        trash_with_progress(self, paths, {}, done, empty_bin=rb is not None,
                            label="Cleaning up...")


# =============================================================================== nav rail / top bar
class DriveSelector(QWidget):
    changed = Signal(str)

    def __init__(self) -> None:
        super().__init__()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        self.combo = QComboBox()
        self.combo.setCursor(Qt.PointingHandCursor)
        self.combo.currentIndexChanged.connect(self._on_idx)
        lay.addWidget(self.combo)
        self.bar = SizeBar(CAT_COLOR["apps"], 6)
        lay.addWidget(self.bar)
        self.info = lbl("", "muted")
        lay.addWidget(self.info)
        self._drives: list[DriveInfo] = []

    def set_drives(self, drives: list[DriveInfo], select: str = "") -> None:
        self._drives = drives
        self.combo.blockSignals(True)
        self.combo.clear()
        for d in drives:
            self.combo.addItem("%s   %s" % (d.path, d.label), d.path)
        self.combo.blockSignals(False)
        idx = 0
        for i, d in enumerate(drives):
            if d.path.lower() == select.lower():
                idx = i
        if drives:
            self.combo.setCurrentIndex(idx)
            self._show(drives[idx])

    def current(self) -> Optional[DriveInfo]:
        i = self.combo.currentIndex()
        return self._drives[i] if 0 <= i < len(self._drives) else None

    def refresh_current(self, d: DriveInfo) -> None:
        for i, old in enumerate(self._drives):
            if old.path == d.path:
                self._drives[i] = d
        self._show(d)

    def _show(self, d: DriveInfo) -> None:
        frac = d.used / d.total if d.total else 0
        col = theme.hex("danger") if frac >= 0.9 else theme.hex("warn") if frac >= 0.75 else CAT_COLOR["apps"]
        self.bar.set_value(frac, col)
        self.info.setText("%s free of %s" % (fmt_size(d.free), fmt_size(d.total)))

    def _on_idx(self, i: int) -> None:
        if 0 <= i < len(self._drives):
            self._show(self._drives[i])
            self.changed.emit(self._drives[i].path)

    def set_locked(self, locked: bool) -> None:
        self.combo.setEnabled(not locked)


class NavSection(QWidget):
    """Collapsible group of nav buttons with an animated chevron and height."""
    toggled_by_user = Signal()

    def __init__(self, title: str, collapsed: bool = False) -> None:
        super().__init__()
        self.title = title
        self.collapsed = collapsed
        self._angle = 0.0 if not collapsed else -90.0
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self.head = QPushButton()
        self.head.setObjectName("NavHead")
        self.head.setCursor(Qt.PointingHandCursor)
        self.head.setFixedHeight(30)
        self.head.setFocusPolicy(Qt.NoFocus)
        self.head.clicked.connect(self._clicked)
        self.head.paintEvent = self._paint_head
        lay.addWidget(self.head)
        self.body = QWidget()
        self.body_lay = QVBoxLayout(self.body)
        self.body_lay.setContentsMargins(0, 0, 0, 4)
        self.body_lay.setSpacing(2)
        lay.addWidget(self.body)
        self.body.setMaximumHeight(0 if collapsed else 16777215)
        self.body.setVisible(not collapsed)
        self.count = 0

    def add_button(self, b: QPushButton) -> None:
        self.body_lay.addWidget(b)
        self.count += 1

    def _paint_head(self, e) -> None:
        p = QPainter(self.head)
        p.setRenderHint(QPainter.Antialiasing)
        col = theme.c("text") if self.head.underMouse() else theme.c("text2")
        p.setPen(col)
        f = QFont(self.head.font())
        f.setPixelSize(11)
        f.setWeight(QFont.DemiBold)
        p.setFont(f)
        p.drawText(QRectF(12, 0, self.head.width() - 40, self.head.height()), Qt.AlignLeft | Qt.AlignVCenter,
                   self.title.upper())
        cx, cy = self.head.width() - 18, self.head.height() / 2
        p.translate(cx, cy)
        p.rotate(self._angle)
        pen = QPen(col, 1.6)
        pen.setCapStyle(Qt.RoundCap)
        pen.setJoinStyle(Qt.RoundJoin)
        p.setPen(pen)
        p.drawLine(QPointF(-4, -2), QPointF(0, 2))
        p.drawLine(QPointF(0, 2), QPointF(4, -2))

    def _clicked(self) -> None:
        self.set_collapsed(not self.collapsed)
        self.toggled_by_user.emit()

    def set_collapsed(self, on: bool) -> None:
        if on == self.collapsed:
            return
        self.collapsed = on
        full = self.body_lay.sizeHint().height() + 4
        self.body.setVisible(True)
        start = self.body.height() if self.body.maximumHeight() > 0 and self.body.maximumHeight() < 16777215 else (
            full if not on else self.body.height())
        a = QVariantAnimation(self)
        a.setDuration(1 if charts.REDUCE_MOTION else 220)
        a.setStartValue(float(self.body.height() if self.body.isVisible() else 0))
        a.setEndValue(0.0 if on else float(full))
        a.setEasingCurve(QEasingCurve.InOutCubic)
        ang0 = self._angle
        ang1 = -90.0 if on else 0.0

        def step(v) -> None:
            v = float(v)
            self.body.setMaximumHeight(int(v))
            k = a.currentTime() / max(1, a.duration())
            self._angle = ang0 + (ang1 - ang0) * k
            self.head.update()

        def done() -> None:
            if on:
                self.body.setVisible(False)
            else:
                self.body.setMaximumHeight(16777215)
            self._angle = ang1
            self.head.update()

        a.valueChanged.connect(step)
        a.finished.connect(done)
        self._anim = a
        a.start()


class NavRail(QFrame):
    page_selected = Signal(int)
    theme_toggled = Signal()
    drive_changed = Signal(str)
    admin_clicked = Signal()

    SECTIONS = [
        ("Overview", [("Drives", "drives"), ("Storage map", "map"), ("Largest files", "file"), ("File types", "types")]),
        ("Health", [("PC health", "shield"), ("Diagnostics", "search2")]),
        ("Clean up", [("Junk cleanup", "trash"), ("Duplicates", "copy"), ("Old & empty", "timer"),
                      ("Windows space", "cleanup")]),
        ("Speed up", [("Boost PC", "bolt"), ("Free RAM", "ram"), ("Startup & boot", "power"),
                      ("Apps & activity", "list"), ("Performance", "bolt")]),
        ("Display", [("Monitor test", "monitor"), ("FPS test", "fps"), ("Wallpaper test", "image")]),
        ("Automate & track", [("Auto care", "timer"), ("Growth history", "growth"), ("Low-space alerts", "bell"),
                              ("Safety & activity", "cleanup")]),
        ("App", [("Settings", "gear")]),
    ]
    PAGES = [item for _, items in SECTIONS for item in items]

    def __init__(self, is_admin: bool) -> None:
        super().__init__()
        self.setObjectName("NavRail")
        self.setFixedWidth(220)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 14, 12, 12)
        lay.setSpacing(6)
        brand = QHBoxLayout()
        brand.setSpacing(10)
        logo = QLabel()
        logo.setPixmap(logo_icon(64).pixmap(32, 32))
        logo.setFixedSize(32, 32)
        brand.addWidget(logo)
        brand.addWidget(lbl("ClearSpace", "section"))
        brand.addStretch(1)
        lay.addLayout(brand)
        lay.addSpacing(8)
        self.drives = DriveSelector()
        self.drives.changed.connect(self.drive_changed.emit)
        lay.addWidget(self.drives)
        lay.addSpacing(4)
        lay.addWidget(divider())
        self.buttons: list[QPushButton] = []
        self.group = QButtonGroup(self)
        self.group.setExclusive(True)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        host = QWidget()
        host.setObjectName("PageInner")
        hl = QVBoxLayout(host)
        hl.setContentsMargins(0, 0, 4, 0)
        hl.setSpacing(2)
        i = 0
        self.sections: list[NavSection] = []
        saved = str(QSettings("ClearSpace", "ClearSpace").value("nav/collapsed", "") or "").split("|")
        for title, items in self.SECTIONS:
            sec = NavSection(title, collapsed=title in saved)
            sec.toggled_by_user.connect(self._save_collapsed)
            hl.addWidget(sec)
            self.sections.append(sec)
            for text, _ic in items:
                b = QPushButton("  " + text.replace("&", "&&"))
                b.setObjectName("NavBtn")
                b.setCheckable(True)
                b.setCursor(Qt.PointingHandCursor)
                b.setIconSize(QSize(18, 18))
                self.group.addButton(b, i)
                self.buttons.append(b)
                sec.add_button(b)
                b.page_section = sec
                i += 1
        hl.addStretch(1)
        scroll.setWidget(host)
        lay.addWidget(scroll, 1)
        self.buttons[0].setChecked(True)
        self.group.idClicked.connect(self.page_selected.emit)
        self.theme_btn = btn("", "", None)
        self.theme_btn.clicked.connect(self.theme_toggled.emit)
        lay.addWidget(self.theme_btn)
        self.admin = QPushButton()
        self.admin.setCursor(Qt.PointingHandCursor)
        self.admin.setProperty("variant", "ghost")
        self.admin.clicked.connect(self.admin_clicked.emit)
        self._is_admin = is_admin
        lay.addWidget(self.admin)
        theme.changed.connect(self.on_theme)
        self.on_theme()

    def select(self, i: int) -> None:
        self.buttons[i].setChecked(True)
        sec = getattr(self.buttons[i], "page_section", None)
        if sec is not None and sec.collapsed:
            sec.set_collapsed(False)
            self._save_collapsed()

    def _save_collapsed(self) -> None:
        QSettings("ClearSpace", "ClearSpace").setValue(
            "nav/collapsed", "|".join(s.title for s in self.sections if s.collapsed))

    def set_all_collapsed(self, on: bool) -> None:
        for s in self.sections:
            s.set_collapsed(on)
        self._save_collapsed()

    def on_theme(self) -> None:
        for i, b in enumerate(self.buttons):
            name = self.PAGES[i][1]
            ic = QIcon()
            ic.addPixmap(icon(name, theme.hex("text2"), 18).pixmap(18, 18), QIcon.Normal, QIcon.Off)
            ic.addPixmap(icon(name, theme.hex("accent"), 18).pixmap(18, 18), QIcon.Normal, QIcon.On)
            b.setIcon(ic)
        self.theme_btn.setText("  Light mode" if theme.is_dark else "  Dark mode")
        self.theme_btn.setIcon(icon("sun" if theme.is_dark else "moon", theme.hex("text"), 16))
        if self._is_admin:
            self.admin.setText("  Run as Admin: active")
            self.admin.setIcon(dot_icon(theme.hex("ok"), 12))
            self.admin.setToolTip("Running as administrator with full drive visibility.")
        else:
            self.admin.setText("  Run as Admin: off")
            self.admin.setIcon(dot_icon(theme.hex("warn"), 12))
            self.admin.setToolTip("Some system folders are hidden from a standard user. Click to restart as administrator.")


class SearchEdit(QLineEdit):
    key_down = Signal()
    key_up = Signal()
    key_escape = Signal()
    key_enter = Signal()
    focus_lost = Signal()

    def focusOutEvent(self, e) -> None:
        super().focusOutEvent(e)
        QTimer.singleShot(220, self.focus_lost.emit)

    def keyPressEvent(self, e) -> None:
        k = e.key()
        if k == Qt.Key_Down:
            self.key_down.emit()
        elif k == Qt.Key_Up:
            self.key_up.emit()
        elif k == Qt.Key_Escape:
            self.key_escape.emit()
        elif k in (Qt.Key_Return, Qt.Key_Enter):
            self.key_enter.emit()
        else:
            super().keyPressEvent(e)


class TopBar(QFrame):
    scan_clicked = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("TopBar")
        self.setFixedHeight(56)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(PAD, 0, PAD, 0)
        lay.setSpacing(16)
        self.dot = QLabel()
        self.dot.setFixedSize(14, 14)
        self.health = lbl("")
        self.health_host = QWidget()
        hh = QHBoxLayout(self.health_host)
        hh.setContentsMargins(0, 0, 0, 0)
        hh.setSpacing(8)
        hh.addWidget(self.dot)
        hh.addWidget(self.health)
        lay.addWidget(self.health_host)
        self.search = SearchEdit()
        self.search.setPlaceholderText("Search files and folders   Ctrl+K")
        self.search.setClearButtonEnabled(True)
        self.search.setMinimumWidth(240)
        self.search.setMaximumWidth(380)
        lay.addWidget(self.search, 1)
        self.prog_host = QWidget()
        ph = QHBoxLayout(self.prog_host)
        ph.setContentsMargins(0, 0, 0, 0)
        ph.setSpacing(12)
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.setTextVisible(False)
        self.bar.setFixedWidth(140)
        self.stats = lbl("", "mono")
        self.path = ElidedLabel("", Qt.ElideMiddle, "monomuted")
        ph.addWidget(self.bar)
        ph.addWidget(self.stats)
        ph.addWidget(self.path, 1)
        lay.addWidget(self.prog_host, 2)
        self.prog_host.hide()
        self.spacer = QWidget()
        lay.addWidget(self.spacer, 1)
        self.scan_btn = btn("Scan Drive", "primary", icon("play", "#FFFFFF", 16))
        self.scan_btn.setMinimumWidth(130)
        self.scan_btn.clicked.connect(self.scan_clicked.emit)
        lay.addWidget(self.scan_btn)
        self._scanning = False

    def set_drive(self, d: Optional[DriveInfo]) -> None:
        if d is None:
            self.health.setText("No drive selected")
            return
        frac = d.used / d.total if d.total else 0
        if frac >= 0.9:
            state, col = "Low space", theme.hex("danger")
        elif frac >= 0.75:
            state, col = "Getting full", theme.hex("warn")
        else:
            state, col = "Healthy", theme.hex("ok")
        self.dot.setPixmap(dot_icon(col, 14).pixmap(14, 14))
        self.health.setText("%s  %s  -  %s free" % (d.path, state, fmt_size(d.free)))

    def set_scanning(self, on: bool) -> None:
        self._scanning = on
        self.prog_host.setVisible(on)
        self.spacer.setVisible(not on)
        self.health_host.setVisible(not on)
        if on:
            self.scan_btn.setText("Stop Scan")
            self.scan_btn.setIcon(icon("stop", "#FFFFFF", 16))
            self.scan_btn.setProperty("variant", "danger")
            self.bar.setValue(0)
        else:
            self.scan_btn.setText("Scan Drive")
            self.scan_btn.setIcon(icon("play", "#FFFFFF", 16))
            self.scan_btn.setProperty("variant", "primary")
        repolish(self.scan_btn)

    def set_progress(self, files: int, folders: int, nbytes: int, path: str, skipped: int, frac: float) -> None:
        self.bar.setValue(int(frac * 1000))
        self.stats.setText("%s files  %s" % (fmt_count(files), fmt_size(nbytes)))
        self.path.setText(path)


class SearchPopup(QFrame):
    """Instant results under the search box. Matches folder names and files of 1 MB+ from the scan index."""
    chosen = Signal(object)

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("Popup")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(6, 6, 6, 6)
        lay.setSpacing(4)
        self.list = QListWidget()
        self.list.setUniformItemSizes(True)
        self.list.setFrameShape(QFrame.NoFrame)
        self.list.itemActivated.connect(self._pick)
        self.list.itemClicked.connect(self._pick)
        lay.addWidget(self.list)
        self.info = lbl("", "muted")
        lay.addWidget(self.info)
        self.hide()

    def show_results(self, results: list, query: str, total: int) -> None:
        self.list.clear()
        for node in results:
            it = QListWidgetItem("%s\n%s   -   %s" % (node.name, node.path, fmt_size(node.size)))
            it.setIcon(icon("folder" if node.is_dir else "file", cat_color(node.category), 20))
            it.setData(Qt.UserRole, node)
            self.list.addItem(it)
        self.info.setText("%d of %s matches for \"%s\"   |   Enter opens, Esc closes" % (
            len(results), fmt_count(total), query) if results else
            "No match. The index holds folders and files of 1 MB+ from your last scan.")
        if results:
            self.list.setCurrentRow(0)
        self.setFixedHeight(min(60 + 46 * max(1, len(results)), 420))
        self.show()
        self.raise_()

    def move_row(self, delta: int) -> None:
        n = self.list.count()
        if n:
            self.list.setCurrentRow(max(0, min(n - 1, self.list.currentRow() + delta)))

    def current(self):
        it = self.list.currentItem()
        return it.data(Qt.UserRole) if it else None

    def _pick(self, it) -> None:
        self.chosen.emit(it.data(Qt.UserRole))
        self.hide()
