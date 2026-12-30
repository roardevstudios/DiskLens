"""ClearSpace pages: Monitor test, FPS test, Wallpaper test."""
from __future__ import annotations

import math
import os
import random
import time
from typing import Optional

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (QColor, QFont, QGuiApplication, QImage, QKeySequence, QLinearGradient, QPainter, QPen,
                           QPixmap, QRadialGradient)
from PySide6.QtWidgets import (QButtonGroup, QComboBox, QFileDialog, QFrame, QGridLayout, QHBoxLayout, QLabel,
                               QVBoxLayout, QWidget)

import display_tools as dt
from charts import AnimLabel, LineChart
from system_tools import ActivityLog, app_settings
from theme import CAT_COLOR, icon, theme
from widgets import PAD, Page, btn, confirm, inform, lbl, make_card

PATTERNS = ["Black", "White", "Red", "Green", "Blue", "Gray", "Gradient", "Color bars", "Pixel checker", "Grid",
            "Text sharpness", "Motion"]
PATTERN_HINT = {
    "Black": "Look for bright dots (stuck pixels) and light bleeding at the edges.",
    "White": "Look for dark dots (dead pixels), yellow tint or uneven brightness.",
    "Red": "A pixel that stays bright or dark on red is faulty.",
    "Green": "Check every corner for dead or stuck pixels.",
    "Blue": "Check every corner for dead or stuck pixels.",
    "Gray": "Mid gray shows uneven backlight and vertical banding.",
    "Gradient": "Smooth steps are good. Visible bands mean limited color depth.",
    "Color bars": "Each ramp should run smoothly from dark to bright.",
    "Pixel checker": "Alternating pixels. Look for flicker or moire patterns.",
    "Grid": "Lines should be straight and evenly spaced. Check the edges for cropping.",
    "Text sharpness": "Small text should be crisp. Blurry text means wrong scaling or resolution.",
    "Motion": "The block should move without long trails. Trails mean slow pixel response.",
}


class TestScreen(QWidget):
    """Frameless full-screen window that shows test patterns or an image. Space/click next, Esc closes."""
    closed = Signal()

    def __init__(self, screen, start: int = 0, image: Optional[QPixmap] = None, style: str = "Fill") -> None:
        super().__init__()
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.setCursor(Qt.BlankCursor)
        self.setFocusPolicy(Qt.StrongFocus)
        if screen is not None:
            self.setScreen(screen)
            self.setGeometry(screen.geometry())
        self.idx = start
        self.image = image
        self.style = style
        self._t0 = time.perf_counter()
        self._hint_until = time.perf_counter() + 3.0
        self._timer = QTimer(self)
        self._timer.setInterval(0)
        self._timer.timeout.connect(self.update)
        self._timer.start()

    def keyPressEvent(self, e) -> None:
        k = e.key()
        if k == Qt.Key_Escape:
            self.close()
        elif self.image is None and k in (Qt.Key_Space, Qt.Key_Right, Qt.Key_Return):
            self._step(1)
        elif self.image is None and k == Qt.Key_Left:
            self._step(-1)

    def mousePressEvent(self, e) -> None:
        if self.image is not None:
            self.close()
        elif e.button() == Qt.RightButton:
            self._step(-1)
        else:
            self._step(1)

    def _step(self, d: int) -> None:
        self.idx = (self.idx + d) % len(PATTERNS)
        self._hint_until = time.perf_counter() + 2.5

    def closeEvent(self, e) -> None:
        self._timer.stop()
        self.closed.emit()
        super().closeEvent(e)

    def paintEvent(self, e) -> None:
        p = QPainter(self)
        r = QRectF(self.rect())
        if self.image is not None:
            self._paint_image(p, r)
        else:
            self._paint_pattern(p, r, PATTERNS[self.idx])
        if time.perf_counter() < self._hint_until:
            msg = ("Wallpaper preview (%s). Click or Esc to close." % self.style) if self.image is not None else \
                "%d/%d  %s   -   %s   (Space next, Left back, Esc exit)" % (
                    self.idx + 1, len(PATTERNS), PATTERNS[self.idx], PATTERN_HINT[PATTERNS[self.idx]])
            f = QFont("Segoe UI", 13)
            p.setFont(f)
            w = p.fontMetrics().horizontalAdvance(msg) + 40
            box = QRectF((r.width() - w) / 2, r.height() - 80, w, 42)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(0, 0, 0, 190))
            p.drawRoundedRect(box, 10, 10)
            p.setPen(QColor("#FFFFFF"))
            p.drawText(box, Qt.AlignCenter, msg)

    def _paint_image(self, p: QPainter, r: QRectF) -> None:
        p.fillRect(r, QColor("#000000"))
        draw_wallpaper(p, r, self.image, self.style)

    def _paint_pattern(self, p: QPainter, r: QRectF, name: str) -> None:
        solid = {"Black": "#000000", "White": "#FFFFFF", "Red": "#FF0000", "Green": "#00FF00", "Blue": "#0000FF",
                 "Gray": "#808080"}
        if name in solid:
            p.fillRect(r, QColor(solid[name]))
        elif name == "Gradient":
            g = QLinearGradient(0, 0, r.width(), 0)
            g.setColorAt(0, QColor("#000000"))
            g.setColorAt(1, QColor("#FFFFFF"))
            p.fillRect(r, g)
        elif name == "Color bars":
            h = r.height() / 4
            for i, col in enumerate(("#FFFFFF", "#FF0000", "#00FF00", "#0000FF")):
                g = QLinearGradient(0, 0, r.width(), 0)
                g.setColorAt(0, QColor("#000000"))
                g.setColorAt(1, QColor(col))
                p.fillRect(QRectF(0, i * h, r.width(), h), g)
        elif name == "Pixel checker":
            img = QImage(64, 64, QImage.Format_RGB32)
            for y in range(64):
                for x in range(64):
                    img.setPixel(x, y, 0xFFFFFFFF if (x + y) % 2 == 0 else 0xFF000000)
            p.drawTiledPixmap(self.rect(), QPixmap.fromImage(img))
        elif name == "Grid":
            p.fillRect(r, QColor("#000000"))
            p.setPen(QPen(QColor("#FFFFFF"), 1))
            step = 50
            x = 0.0
            while x <= r.width():
                p.drawLine(QPointF(x, 0), QPointF(x, r.height()))
                x += step
            y = 0.0
            while y <= r.height():
                p.drawLine(QPointF(0, y), QPointF(r.width(), y))
                y += step
            p.setPen(QPen(QColor("#FF3030"), 2))
            p.drawRect(r.adjusted(1, 1, -1, -1))
            p.drawEllipse(r.center(), min(r.width(), r.height()) * 0.4, min(r.width(), r.height()) * 0.4)
        elif name == "Text sharpness":
            p.fillRect(r, QColor("#FFFFFF"))
            p.setPen(QColor("#000000"))
            y = 40
            for px in (9, 10, 11, 12, 14, 16, 20, 28):
                f = QFont("Segoe UI")
                f.setPixelSize(px)
                p.setFont(f)
                p.drawText(QPointF(40, y), "%dpx  The quick brown fox jumps over the lazy dog 0123456789" % px)
                y += px + 18
            p.fillRect(QRectF(40, y, r.width() - 80, 1), QColor("#000000"))
            p.fillRect(QRectF(40, y + 6, r.width() - 80, 2), QColor("#000000"))
        elif name == "Motion":
            p.fillRect(r, QColor("#202020"))
            t = (time.perf_counter() - self._t0)
            speed = r.width() / 2.4
            x = (t * speed) % (r.width() + 200) - 100
            p.fillRect(QRectF(x, r.height() * 0.3, 100, r.height() * 0.4), QColor("#FFFFFF"))
            p.fillRect(QRectF(r.width() - x - 100, r.height() * 0.05, 100, r.height() * 0.2), QColor("#FF8800"))


def draw_wallpaper(p: QPainter, r: QRectF, pm: QPixmap, style: str) -> None:
    """Draw pm into r the way Windows would for the chosen fit style."""
    iw, ih = pm.width(), pm.height()
    if iw <= 0 or ih <= 0:
        return
    p.setRenderHint(QPainter.SmoothPixmapTransform)
    if style == "Stretch":
        p.drawPixmap(r, pm, QRectF(pm.rect()))
    elif style == "Center":
        p.drawPixmap(QPointF(r.center().x() - iw / 2, r.center().y() - ih / 2), pm)
    elif style == "Tile":
        p.drawTiledPixmap(r.toRect(), pm)
    else:
        k = max(r.width() / iw, r.height() / ih) if style == "Fill" else min(r.width() / iw, r.height() / ih)
        w, h = iw * k, ih * k
        p.drawPixmap(QRectF(r.center().x() - w / 2, r.center().y() - h / 2, w, h), pm, QRectF(pm.rect()))


def _screen_by_name(name: str):
    for s in QGuiApplication.screens():
        if s.name() == name:
            return s
    return QGuiApplication.primaryScreen()


def _screens_combo() -> QComboBox:
    c = QComboBox()
    for i, s in enumerate(QGuiApplication.screens()):
        g = s.geometry()
        px = int(g.width() * s.devicePixelRatio())
        c.addItem("Monitor %d: %dx%d%s" % (i + 1, px, int(g.height() * s.devicePixelRatio()),
                                         "  (main)" if s == QGuiApplication.primaryScreen() else ""), s.name())
    return c


# =============================================================================== monitor test
class MonitorTestPage(Page):
    def __init__(self) -> None:
        super().__init__("Monitor test", "Check for dead pixels, color, banding and motion blur", "")
        self.set_has_data(True)
        self._win: Optional[TestScreen] = None
        top = QHBoxLayout()
        top.setSpacing(PAD)
        self.screen_box = _screens_combo()
        self.screen_box.currentIndexChanged.connect(lambda _i: self.refresh_info())
        top.addWidget(self.screen_box, 1)
        full = btn("Start full test", "primary", icon("play", "#FFFFFF", 16))
        full.clicked.connect(lambda: self._start(0))
        top.addWidget(full)
        self.body_layout.addLayout(top)
        self.info_card, il = make_card()
        il.addWidget(lbl("Your display", "section"))
        self.info = QGridLayout()
        self.info.setHorizontalSpacing(24)
        il.addLayout(self.info)
        self.tips = QVBoxLayout()
        self.tips.setSpacing(6)
        il.addLayout(self.tips)
        self.body_layout.addWidget(self.info_card)
        grid_card, gl = make_card()
        gl.addWidget(lbl("Single tests. Click one, then Space for the next pattern and Esc to exit.", "muted"))
        grid = QGridLayout()
        grid.setSpacing(8)
        for i, name in enumerate(PATTERNS):
            b = btn(name, "")
            b.clicked.connect(lambda _c=False, k=i: self._start(k))
            grid.addWidget(b, i // 4, i % 4)
        gl.addLayout(grid)
        self.body_layout.addWidget(grid_card)
        self.body_layout.addStretch(1)
        self.refresh_info()

    def refresh_info(self) -> None:
        while self.info.count():
            it = self.info.takeAt(0)
            if it.widget() is not None:
                it.widget().deleteLater()
        while self.tips.count():
            it = self.tips.takeAt(0)
            if it.widget() is not None:
                it.widget().deleteLater()
        s = _screen_by_name(self.screen_box.currentData())
        g = s.geometry()
        dpr = s.devicePixelRatio()
        w, h = int(g.width() * dpr), int(g.height() * dpr)
        cur = dt.current_mode(s.name() if s.name().startswith("\\\\.\\") else None)
        hz = cur[2] if cur else round(s.refreshRate())
        rates = dt.modes_at(w, h, s.name() if s.name().startswith("\\\\.\\") else None)
        top = max(rates) if rates else hz
        native = dt.best_modes(s.name() if s.name().startswith("\\\\.\\") else None)
        rows = [("Resolution", "%d x %d" % (w, h)), ("Refresh rate", "%d Hz" % hz),
                ("Highest refresh at this size", "%d Hz" % top), ("Scaling", "%d%%" % round(dpr * 100)),
                ("Color depth", "%d-bit" % cur[3] if cur else "-"),
                ("Physical size", "%.0f x %.0f mm" % (s.physicalSize().width(), s.physicalSize().height()))]
        for i, (k, v) in enumerate(rows):
            self.info.addWidget(lbl(k, "muted"), i // 3 * 2, i % 3)
            self.info.addWidget(lbl(v, "section"), i // 3 * 2 + 1, i % 3)
        tips = []
        if hz < top:
            tips.append(("Your monitor can run at %d Hz but is set to %d Hz. Motion and scrolling will look smoother "
                         "at %d Hz." % (top, hz, top), "Open refresh rate settings", "ms-settings:display-advanced"))
        if not tips:
            tips.append(("Resolution and refresh rate are already at the best this display offers.", "", ""))
        for text, action, uri in tips:
            row = QHBoxLayout()
            row.addWidget(lbl(text, "muted", wrap=True), 1)
            if action:
                b = btn(action, "primary")
                b.clicked.connect(lambda _c=False, u=uri: os.startfile(u))
                row.addWidget(b)
            host = QWidget()
            host.setLayout(row)
            self.tips.addWidget(host)

    def _start(self, idx: int) -> None:
        s = _screen_by_name(self.screen_box.currentData())
        self._win = TestScreen(s, idx)
        self._win.show()
        self._win.activateWindow()
        self._win.setFocus()
        ActivityLog.log("Monitor test", PATTERNS[idx])


# =============================================================================== fps test
class FpsCanvas(QWidget):
    finished = Signal(list)
    live = Signal(float)

    def __init__(self) -> None:
        super().__init__()
        self.setMinimumHeight(300)
        self.running = False
        self.count = 400
        self.duration = 10.0
        self._sprites: list = []
        self._last = 0.0
        self._start = 0.0
        self._times: list[float] = []
        self._timer = QTimer(self)
        self._timer.setInterval(0)
        self._timer.timeout.connect(self.update)
        self._live_t = 0.0
        self._live_n = 0

    def begin(self, count: int, duration: float = 10.0) -> None:
        self.count, self.duration = count, duration
        random.seed(7)
        self._sprites = [[random.random(), random.random(), random.uniform(-0.4, 0.4), random.uniform(-0.4, 0.4),
                          random.uniform(8, 34), random.random()] for _ in range(count)]
        self._times = []
        self._last = self._start = time.perf_counter()
        self._live_t = self._last
        self._live_n = 0
        self.running = True
        self._timer.start()

    def paintEvent(self, e) -> None:
        now = time.perf_counter()
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect())
        g = QLinearGradient(0, 0, 0, r.height())
        g.setColorAt(0, QColor(theme.hex("card")))
        g.setColorAt(1, QColor(theme.hex("bg")))
        p.fillRect(r, g)
        if not self.running:
            p.setPen(theme.c("text2"))
            p.drawText(r, Qt.AlignCenter, ("Test finished. Press Start to run it again." if self._times else
                                           "Press Start. A scene of %d moving shapes is drawn for %d seconds." % (
                                               self.count, int(self.duration))))
            return
        dt_s = now - self._last
        self._last = now
        self._times.append(dt_s)
        t = now - self._start
        for s in self._sprites:
            s[0] = (s[0] + s[2] * dt_s * 0.5) % 1.0
            s[1] = (s[1] + s[3] * dt_s * 0.5) % 1.0
            x, y, rad = s[0] * r.width(), s[1] * r.height(), s[4]
            hue = (s[5] + t * 0.05) % 1.0
            col = QColor.fromHsvF(hue, 0.65, 0.95, 0.75)
            grad = QRadialGradient(QPointF(x, y), rad)
            grad.setColorAt(0, col)
            c2 = QColor(col)
            c2.setAlpha(0)
            grad.setColorAt(1, c2)
            p.setPen(Qt.NoPen)
            p.setBrush(grad)
            p.drawEllipse(QPointF(x, y), rad, rad)
        bar = (t % 1.0) * r.width()
        p.fillRect(QRectF(bar, 0, 4, r.height()), QColor(255, 255, 255, 90))
        self._live_n += 1
        if now - self._live_t >= 0.25:
            self.live.emit(self._live_n / (now - self._live_t))
            self._live_t, self._live_n = now, 0
        if t >= self.duration:
            self.running = False
            self._timer.stop()
            self.finished.emit(self._times[1:])
            self.update()


def percentile(vals: list[float], pct: float) -> float:
    if not vals:
        return 0.0
    s = sorted(vals)
    k = min(len(s) - 1, max(0, int(round(pct / 100.0 * (len(s) - 1)))))
    return s[k]


class FpsTestPage(Page):
    def __init__(self) -> None:
        super().__init__("FPS test", "Measures how smoothly this PC can draw animation", "")
        self.set_has_data(True)
        bar = QHBoxLayout()
        bar.setSpacing(8)
        self.group = QButtonGroup(self)
        self.group.setExclusive(True)
        for i, (name, n) in enumerate((("Light", 150), ("Medium", 500), ("Heavy", 1400))):
            b = btn(name, "pill")
            b.setCheckable(True)
            b.setChecked(i == 1)
            b.setProperty("n", n)
            self.group.addButton(b, i)
            bar.addWidget(b)
        bar.addStretch(1)
        self.live = lbl("", "mono")
        bar.addWidget(self.live)
        self.start_btn = btn("Start 10 second test", "primary", icon("play", "#FFFFFF", 16))
        self.start_btn.clicked.connect(self._start)
        bar.addWidget(self.start_btn)
        self.body_layout.addLayout(bar)
        self.canvas = FpsCanvas()
        self.canvas.finished.connect(self._done)
        self.canvas.live.connect(lambda v: self.live.setText("%.0f FPS" % v))
        card, cl = make_card(0, 0)
        cl.addWidget(self.canvas)
        self.body_layout.addWidget(card, 2)
        stats = QHBoxLayout()
        stats.setSpacing(PAD)
        self.stat: dict[str, AnimLabel] = {}
        for key, title in (("avg", "Average FPS"), ("low", "1% low FPS"), ("min", "Lowest FPS"), ("stut", "Stutters")):
            c, cl2 = make_card(12, 2)
            cl2.addWidget(lbl(title, "muted"))
            a = AnimLabel("-", "big", lambda v: "%.0f" % v)
            self.stat[key] = a
            cl2.addWidget(a)
            stats.addWidget(c, 1)
        self.body_layout.addLayout(stats)
        cc, ccl = make_card(12, 6)
        ccl.addWidget(lbl("Frame time (lower is better)", "section"))
        self.chart = LineChart(y_fmt=lambda v: "%.0f ms" % v, x_fmt=lambda v: "%.0fs" % v)
        self.chart.empty_text = "Run the test to see frame times."
        self.chart.setMinimumHeight(130)
        ccl.addWidget(self.chart)
        self.verdict = lbl("", "muted", wrap=True)
        ccl.addWidget(self.verdict)
        self.body_layout.addWidget(cc, 1)

    def _start(self) -> None:
        if self.canvas.running:
            return
        n = int(self.group.checkedButton().property("n"))
        self.start_btn.setEnabled(False)
        self.start_btn.setText("Testing...")
        self.canvas.begin(n)

    def _done(self, times: list) -> None:
        self.start_btn.setEnabled(True)
        self.start_btn.setText("Start 10 second test")
        self.live.setText("")
        if len(times) < 10:
            self.verdict.setText("The test was interrupted.")
            return
        avg = 1.0 / (sum(times) / len(times))
        low1 = 1.0 / max(0.0001, percentile(times, 99))
        mn = 1.0 / max(times)
        med = percentile(times, 50)
        stut = sum(1 for t in times if t > med * 2.2 and t > 0.025)
        for k, v in (("avg", avg), ("low", low1), ("min", mn), ("stut", stut)):
            self.stat[k].set_value(v, lambda x: "%.0f" % x)
        xs, ys, acc = [], [], 0.0
        step = max(1, len(times) // 400)
        for i in range(0, len(times), step):
            acc = sum(times[:i + 1])
            xs.append(acc)
            ys.append(times[i] * 1000.0)
        self.chart.set_series([{"name": "Frame time", "color": CAT_COLOR["apps"], "xs": xs, "ys": ys}],
                              y_max=max(33.0, max(ys) * 1.1), animate_in=True)
        screen = QGuiApplication.primaryScreen()
        hz = screen.refreshRate()
        if avg >= hz * 0.95:
            msg = "Smooth. This PC keeps up with your %.0f Hz display." % hz
        elif avg >= 55:
            msg = "Good. Over 55 FPS on this scene."
        elif avg >= 30:
            msg = "Playable but not smooth at this load. Close background apps with Boost PC and try again."
        else:
            msg = "Slow at this load. Try Light, update your graphics driver, and close background apps."
        if stut > 5:
            msg += " %d stutters were detected: sudden long frames." % stut
        msg += " This test measures desktop drawing speed, not 3D game performance."
        self.verdict.setText(msg)
        ActivityLog.log("FPS test", "%.0f fps average" % avg)


# =============================================================================== wallpaper test
class WallpaperPreview(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.pm: Optional[QPixmap] = None
        self.style = "Fill"
        self.aspect = 16 / 9
        self.setMinimumHeight(240)

    def paintEvent(self, e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w = min(self.width() - 20, (self.height() - 20) * self.aspect)
        h = w / self.aspect
        r = QRectF((self.width() - w) / 2, (self.height() - h) / 2, w, h)
        p.setPen(QPen(QColor(theme.hex("border")), 3))
        p.setBrush(QColor("#000000"))
        p.drawRoundedRect(r.adjusted(-4, -4, 4, 4), 8, 8)
        p.setClipRect(r)
        if self.pm is None:
            p.fillRect(r, QColor(theme.hex("card")))
            p.setPen(theme.c("text2"))
            p.drawText(r, Qt.AlignCenter, "Choose an image")
        else:
            draw_wallpaper(p, r, self.pm, self.style)


class WallpaperPage(Page):
    def __init__(self) -> None:
        super().__init__("Wallpaper test", "See how an image fits your screen before you use it", "")
        self.set_has_data(True)
        self.pm: Optional[QPixmap] = None
        self.path = ""
        self._win: Optional[TestScreen] = None
        top = QHBoxLayout()
        top.setSpacing(8)
        pick = btn("Choose image...", "primary", icon("image", "#FFFFFF", 16))
        pick.clicked.connect(self._pick)
        top.addWidget(pick)
        self.screen_box = _screens_combo()
        self.screen_box.currentIndexChanged.connect(lambda _i: self._analyse())
        top.addWidget(self.screen_box)
        self.style_group = QButtonGroup(self)
        self.style_group.setExclusive(True)
        for i, name in enumerate(dt.STYLES):
            b = btn(name, "pill")
            b.setCheckable(True)
            b.setChecked(name == "Fill")
            self.style_group.addButton(b, i)
            top.addWidget(b)
        top.addStretch(1)
        self.body_layout.addLayout(top)
        row = QHBoxLayout()
        row.setSpacing(PAD)
        pc, pl = make_card()
        self.preview = WallpaperPreview()
        pl.addWidget(self.preview, 1)
        row.addWidget(pc, 3)
        ac, al = make_card()
        al.addWidget(lbl("Quality check", "section"))
        self.report = QVBoxLayout()
        self.report.setSpacing(6)
        al.addLayout(self.report)
        al.addStretch(1)
        self.full_btn = btn("Preview full screen", "", icon("monitor", theme.hex("text"), 16))
        self.full_btn.clicked.connect(self._full)
        self.set_btn = btn("Set as wallpaper", "primary", icon("check", "#FFFFFF", 16))
        self.set_btn.clicked.connect(self._set)
        self.restore_btn = btn("Restore previous wallpaper", "")
        self.restore_btn.clicked.connect(self._restore)
        for b in (self.full_btn, self.set_btn, self.restore_btn):
            al.addWidget(b)
        row.addWidget(ac, 2)
        self.body_layout.addLayout(row, 1)
        self.style_group.idClicked.connect(self._style)
        self._refresh_buttons()

    def _style(self, i: int) -> None:
        self.preview.style = list(dt.STYLES)[i]
        self.preview.update()
        self._analyse()

    def _refresh_buttons(self) -> None:
        has = self.pm is not None
        self.full_btn.setEnabled(has)
        self.set_btn.setEnabled(has)
        self.restore_btn.setVisible(bool(app_settings().value("wallpaper/prev", "")))

    def _pick(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Choose a wallpaper", os.path.expanduser("~"),
                                              "Images (*.jpg *.jpeg *.png *.bmp *.webp)")
        if not path:
            return
        pm = QPixmap(path)
        if pm.isNull():
            inform(self, "Wallpaper test", "That image could not be opened.", warning=True)
            return
        self.pm, self.path = pm, path
        self.preview.pm = pm
        self._refresh_buttons()
        self._analyse()
        self.preview.update()

    def _analyse(self) -> None:
        while self.report.count():
            it = self.report.takeAt(0)
            if it.widget() is not None:
                it.widget().deleteLater()
        if self.pm is None:
            self.report.addWidget(lbl("No image chosen.", "muted"))
            return
        s = _screen_by_name(self.screen_box.currentData())
        g = s.geometry()
        sw, sh = int(g.width() * s.devicePixelRatio()), int(g.height() * s.devicePixelRatio())
        iw, ih = self.pm.width(), self.pm.height()
        self.preview.aspect = sw / sh
        self.preview.update()
        style = list(dt.STYLES)[max(0, self.style_group.checkedId())]
        k = max(sw / iw, sh / ih)
        size = os.path.getsize(self.path) / (1024 * 1024)
        lines = [("%s" % os.path.basename(self.path), "muted"),
                 ("Image %d x %d, %.1f MB" % (iw, ih, size), "muted"),
                 ("Screen %d x %d" % (sw, sh), "muted")]
        if iw >= sw and ih >= sh:
            ratio = min(iw / sw, ih / sh)
            lines.append(("Sharp. The image is %.1fx the screen size." % ratio, "ok"))
        else:
            lines.append(("Soft. The image is stretched to %.0f%% of its size to fill the screen. Use a larger "
                          "image (at least %d x %d)." % (k * 100, sw, sh), "warn"))
        ia, sa = iw / ih, sw / sh
        if style == "Fill" and abs(ia - sa) > 0.03:
            lost = (1 - (sa / ia if ia > sa else ia / sa)) * 100
            lines.append(("The shape differs, so Fill crops about %.0f%% of the image." % lost, "warn"))
        elif style == "Fit" and abs(ia - sa) > 0.03:
            lines.append(("Fit leaves black bars because the shapes differ.", "warn"))
        elif style == "Stretch" and abs(ia - sa) > 0.03:
            lines.append(("Stretch distorts the image because the shapes differ.", "warn"))
        else:
            lines.append(("The shape matches your screen.", "ok"))
        if size > 20:
            lines.append(("Very large file. It can slow down sign-in and use extra memory.", "warn"))
        for text, level in lines:
            l = lbl(text, "muted" if level == "muted" else "", wrap=True)
            if level in ("ok", "warn"):
                l.setStyleSheet("color: %s;" % theme.hex("ok" if level == "ok" else "warn"))
            self.report.addWidget(l)

    def _full(self) -> None:
        if self.pm is None:
            return
        s = _screen_by_name(self.screen_box.currentData())
        style = list(dt.STYLES)[max(0, self.style_group.checkedId())]
        self._win = TestScreen(s, 0, self.pm, style)
        self._win.show()
        self._win.activateWindow()
        self._win.setFocus()

    def _set(self) -> None:
        if self.pm is None:
            return
        style = list(dt.STYLES)[max(0, self.style_group.checkedId())]
        if not confirm(self, "Set as wallpaper", "Set \"%s\" as your desktop wallpaper (%s)?" % (
                os.path.basename(self.path), style), "You can go back with Restore previous wallpaper.",
                ok_text="Set wallpaper", danger=False):
            return
        s = app_settings()
        if not s.value("wallpaper/prev", ""):
            s.setValue("wallpaper/prev", dt.get_wallpaper())
            s.setValue("wallpaper/prev_style", dt.get_style())
        if dt.set_wallpaper(self.path, style):
            ActivityLog.log("Wallpaper set", os.path.basename(self.path))
            self._refresh_buttons()
        else:
            inform(self, "Wallpaper test", "Windows did not accept that image.", warning=True)

    def _restore(self) -> None:
        s = app_settings()
        prev = str(s.value("wallpaper/prev", "") or "")
        if prev and os.path.isfile(prev) and dt.set_wallpaper(prev, str(s.value("wallpaper/prev_style", "Fill"))):
            s.remove("wallpaper/prev")
            ActivityLog.log("Wallpaper restored", os.path.basename(prev))
        else:
            inform(self, "Wallpaper test", "The previous wallpaper could not be restored.", warning=True)
        self._refresh_buttons()
