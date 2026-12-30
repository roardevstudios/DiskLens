"""ClearSpace charts: animated line chart, ring gauge, donut, count-up label. Pure QPainter, no web engine."""
from __future__ import annotations

import math
from typing import Callable, Optional

from PySide6.QtCore import QEasingCurve, QPointF, QRectF, Qt, QVariantAnimation, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QLabel, QSizePolicy, QToolTip, QWidget

from theme import fmt_size, mono_font, theme


REDUCE_MOTION = False


def set_reduce_motion(on: bool) -> None:
    global REDUCE_MOTION
    REDUCE_MOTION = bool(on)


def animate(owner, name: str, start: float, end: float, ms: int, on_value: Callable[[float], None],
            easing=QEasingCurve.OutCubic, on_done: Optional[Callable[[], None]] = None) -> None:
    """Run (and replace) a named animation on owner."""
    key = "_anim_" + name
    old = getattr(owner, key, None)
    if old is not None:
        old.stop()
    a = QVariantAnimation(owner)
    a.setStartValue(float(start))
    a.setEndValue(float(end))
    a.setDuration(1 if REDUCE_MOTION else ms)
    a.setEasingCurve(QEasingCurve(easing))
    a.valueChanged.connect(lambda v: on_value(float(v)))
    if on_done:
        a.finished.connect(on_done)
    setattr(owner, key, a)
    a.start()


class AnimLabel(QLabel):
    """Label that counts up/down to a number."""

    def __init__(self, text: str = "", role: str = "", fmt: Callable[[float], str] = fmt_size) -> None:
        super().__init__(text)
        if role:
            self.setProperty("role", role)
        self._fmt = fmt
        self._cur = 0.0
        self._target = 0.0

    def set_value(self, v: float, fmt: Optional[Callable[[float], str]] = None, ms: int = 700) -> None:
        if fmt:
            self._fmt = fmt
        if abs(v - self._target) < 1e-9 and self.text():
            return
        self._target = float(v)

        def step(x: float) -> None:
            self._cur = x
            self.setText(self._fmt(x))

        animate(self, "num", self._cur, v, ms, step, on_done=lambda: self.setText(self._fmt(self._target)))


def _smooth_path(pts: list[QPointF]) -> QPainterPath:
    path = QPainterPath()
    if not pts:
        return path
    path.moveTo(pts[0])
    if len(pts) == 1:
        return path
    for i in range(1, len(pts)):
        p0, p1 = pts[i - 1], pts[i]
        mx = (p0.x() + p1.x()) / 2
        path.cubicTo(QPointF(mx, p0.y()), QPointF(mx, p1.y()), p1)
    return path


class LineChart(QWidget):
    """Series: dict(name, color, xs, ys, dashed=False, fill=True). Reveals left-to-right on set_series(animate=True)."""

    def __init__(self, y_fmt: Callable[[float], str] = lambda v: "%.0f" % v,
                 x_fmt: Callable[[float], str] = lambda v: "%.0f" % v, compact: bool = False) -> None:
        super().__init__()
        self.y_fmt, self.x_fmt = y_fmt, x_fmt
        self.compact = compact
        self.series: list[dict] = []
        self.y_max_fixed: Optional[float] = None
        self.y_min = 0.0
        self.empty_text = "No data yet"
        self._t = 1.0
        self._hover_x: Optional[float] = None
        self.setMouseTracking(True)
        self.setMinimumHeight(70 if compact else 160)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        theme.changed.connect(self.update)

    def set_series(self, series: list[dict], y_max: Optional[float] = None, animate_in: bool = True) -> None:
        self.series = series
        self.y_max_fixed = y_max
        if animate_in:
            self._t = 0.0
            animate(self, "reveal", 0, 1, 900, self._set_t, QEasingCurve.OutCubic)
        else:
            self._t = 1.0
            self.update()

    def _set_t(self, v: float) -> None:
        self._t = v
        self.update()

    def _plot(self) -> QRectF:
        if self.compact:
            return QRectF(4, 4, self.width() - 8, self.height() - 8)
        return QRectF(76, 10, self.width() - 92, self.height() - 38)

    def _ranges(self) -> tuple[float, float, float, float]:
        xs = [x for s in self.series for x in s["xs"]]
        ys = [y for s in self.series for y in s["ys"]]
        if not xs:
            return 0, 1, 0, 1
        x0, x1 = min(xs), max(xs)
        if x1 == x0:
            x1 = x0 + 1
        ymax = self.y_max_fixed if self.y_max_fixed is not None else (max(ys) * 1.12 if ys and max(ys) > 0 else 1)
        ymin = self.y_min
        if self.y_max_fixed is None and ys:
            lo = min(ys)
            span = max(ys) - lo
            if span > 0 and lo > 0 and lo > span * 2:      # zoom in on slowly changing series
                ymin = max(0.0, lo - span * 0.6)
                ymax = max(ys) + span * 0.2
        return x0, x1, ymin, ymax if ymax > ymin else ymin + 1

    def paintEvent(self, e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = self._plot()
        if not self.series or not any(s["xs"] for s in self.series):
            p.setPen(theme.c("text2"))
            p.drawText(self.rect(), Qt.AlignCenter, self.empty_text)
            return
        x0, x1, y0, y1 = self._ranges()
        grid = QColor(theme.c("border"))
        p.setFont(mono_font(11))
        if not self.compact:
            for i in range(5):
                yy = r.top() + r.height() * i / 4
                p.setPen(QPen(grid, 1))
                p.drawLine(QPointF(r.left(), yy), QPointF(r.right(), yy))
                val = y1 - (y1 - y0) * i / 4
                p.setPen(theme.c("text2"))
                p.drawText(QRectF(0, yy - 9, r.left() - 8, 18), Qt.AlignRight | Qt.AlignVCenter, self.y_fmt(val))
            p.setPen(theme.c("text2"))
            p.drawText(QRectF(r.left() - 20, r.bottom() + 6, 150, 16), Qt.AlignLeft, self.x_fmt(x0))
            p.drawText(QRectF(r.right() - 140, r.bottom() + 6, 150, 16), Qt.AlignRight, self.x_fmt(x1))

        def px(x: float) -> float:
            return r.left() + (x - x0) / (x1 - x0) * r.width()

        def py(y: float) -> float:
            return r.bottom() - (y - y0) / (y1 - y0) * r.height()

        p.save()
        p.setClipRect(QRectF(r.left() - 2, r.top() - 4, (r.width() + 6) * self._t, r.height() + 8))
        for s in self.series:
            pts = [QPointF(px(x), py(y)) for x, y in zip(s["xs"], s["ys"])]
            if not pts:
                continue
            col = QColor(s["color"])
            path = _smooth_path(pts)
            if s.get("fill", True) and len(pts) > 1 and not s.get("dashed"):
                area = QPainterPath(path)
                area.lineTo(QPointF(pts[-1].x(), r.bottom()))
                area.lineTo(QPointF(pts[0].x(), r.bottom()))
                area.closeSubpath()
                g = QLinearGradient(0, r.top(), 0, r.bottom())
                c1, c2 = QColor(col), QColor(col)
                c1.setAlpha(110)
                c2.setAlpha(6)
                g.setColorAt(0, c1)
                g.setColorAt(1, c2)
                p.fillPath(area, g)
            pen = QPen(col, 2.2)
            pen.setCapStyle(Qt.RoundCap)
            pen.setJoinStyle(Qt.RoundJoin)
            if s.get("dashed"):
                pen.setStyle(Qt.DashLine)
            p.setPen(pen)
            p.setBrush(Qt.NoBrush)
            p.drawPath(path)
            if len(pts) == 1:
                p.setBrush(col)
                p.drawEllipse(pts[0], 4, 4)
        p.restore()
        if self._hover_x is not None and not self.compact:
            best = None
            for s in self.series:
                if s.get("dashed"):
                    continue
                for x, y in zip(s["xs"], s["ys"]):
                    d = abs(px(x) - self._hover_x)
                    if best is None or d < best[0]:
                        best = (d, x)
            if best is not None:
                hx = px(best[1])
                p.setPen(QPen(theme.c("text2"), 1, Qt.DashLine))
                p.drawLine(QPointF(hx, r.top()), QPointF(hx, r.bottom()))
                for s in self.series:
                    if s.get("dashed"):
                        continue
                    for x, y in zip(s["xs"], s["ys"]):
                        if x == best[1]:
                            p.setBrush(QColor(s["color"]))
                            p.setPen(QPen(theme.c("card"), 2))
                            p.drawEllipse(QPointF(hx, py(y)), 4.5, 4.5)

    def mouseMoveEvent(self, e) -> None:
        if self.compact or not self.series:
            return
        self._hover_x = e.position().x()
        x0, x1, y0, y1 = self._ranges()
        r = self._plot()
        xv = x0 + (self._hover_x - r.left()) / max(r.width(), 1) * (x1 - x0)
        best = None
        lines = []
        for s in self.series:
            if s.get("dashed") or not s["xs"]:
                continue
            i = min(range(len(s["xs"])), key=lambda k: abs(s["xs"][k] - xv))
            if best is None:
                best = s["xs"][i]
            lines.append("%s: %s" % (s["name"], self.y_fmt(s["ys"][i])))
        if best is not None:
            QToolTip.showText(e.globalPosition().toPoint(), "%s\n%s" % (self.x_fmt(best), "\n".join(lines)), self)
        self.update()

    def leaveEvent(self, e) -> None:
        self._hover_x = None
        self.update()


class RingGauge(QWidget):
    def __init__(self, thickness: int = 16) -> None:
        super().__init__()
        self.value = 0.0
        self._shown = 0.0
        self.thickness = thickness
        self.big = ""
        self.small = ""
        self.color_fn: Callable[[float], str] = lambda v: theme.hex("danger") if v >= 0.9 else (
            theme.hex("warn") if v >= 0.75 else theme.hex("accent"))
        self.setMinimumSize(150, 150)
        theme.changed.connect(self.update)

    def set_value(self, v: float, big: str, small: str = "") -> None:
        self.value = max(0.0, min(1.0, v))
        self.big, self.small = big, small
        animate(self, "ring", self._shown, self.value, 800, self._step)

    def _step(self, x: float) -> None:
        self._shown = x
        self.update()

    def paintEvent(self, e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        side = min(self.width(), self.height()) - self.thickness - 4
        rect = QRectF((self.width() - side) / 2, (self.height() - side) / 2, side, side)
        pen = QPen(theme.c("track"), self.thickness)
        pen.setCapStyle(Qt.RoundCap)
        p.setPen(pen)
        p.drawArc(rect, 0, 360 * 16)
        if self._shown > 0.003:
            pen2 = QPen(QColor(self.color_fn(self._shown)), self.thickness)
            pen2.setCapStyle(Qt.RoundCap)
            p.setPen(pen2)
            p.drawArc(rect, 90 * 16, int(-360 * 16 * self._shown))
        f = QFont(self.font())
        f.setPixelSize(max(16, int(side * 0.2)))
        f.setWeight(QFont.Bold)
        p.setFont(f)
        p.setPen(theme.c("text"))
        p.drawText(QRectF(rect.left(), rect.center().y() - side * 0.2, side, side * 0.28), Qt.AlignCenter, self.big)
        f2 = QFont(self.font())
        f2.setPixelSize(12)
        p.setFont(f2)
        p.setPen(theme.c("text2"))
        p.drawText(QRectF(rect.left(), rect.center().y() + side * 0.08, side, 20), Qt.AlignCenter, self.small)


class DonutChart(QWidget):
    hovered = Signal(str)

    def __init__(self) -> None:
        super().__init__()
        self.segs: list[tuple[str, str, float, str]] = []     # key, label, value, color
        self._t = 1.0
        self._hl = ""
        self.center_big = ""
        self.center_small = ""
        self.setMouseTracking(True)
        self.setMinimumSize(220, 220)
        theme.changed.connect(self.update)

    def set_segments(self, segs: list[tuple[str, str, float, str]], big: str = "", small: str = "") -> None:
        self.segs = [s for s in segs if s[2] > 0]
        self.center_big, self.center_small = big, small
        self._t = 0.0
        animate(self, "sweep", 0, 1, 1000, self._set_t, QEasingCurve.OutCubic)

    def _set_t(self, v: float) -> None:
        self._t = v
        self.update()

    def set_highlight(self, key: str) -> None:
        if key != self._hl:
            self._hl = key
            self.update()

    def _geom(self) -> tuple[QRectF, float]:
        full = min(self.width(), self.height()) - 30
        th = full * 0.17
        side = full - th
        return QRectF((self.width() - side) / 2, (self.height() - side) / 2, side, side), th

    def paintEvent(self, e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        rect, th = self._geom()
        total = sum(s[2] for s in self.segs)
        if total <= 0:
            p.setPen(theme.c("text2"))
            p.drawText(self.rect(), Qt.AlignCenter, "No data")
            return
        start = 90.0
        for key, label, val, color in self.segs:
            span = -360.0 * val / total * self._t
            col = QColor(color)
            w = th
            if self._hl and self._hl != key:
                col.setAlphaF(0.3)
            elif key == self._hl:
                w = th + 8
            pen = QPen(col, w)
            pen.setCapStyle(Qt.FlatCap)
            p.setPen(pen)
            gap = 1.2 if len(self.segs) > 1 else 0
            if abs(span) > gap:
                p.drawArc(rect, int(start * 16), int((span + (gap if span < 0 else -gap)) * 16))
            start += span
        f = QFont(self.font())
        f.setPixelSize(22)
        f.setWeight(QFont.Bold)
        p.setFont(f)
        p.setPen(theme.c("text"))
        p.drawText(QRectF(rect.left(), rect.center().y() - 24, rect.width(), 30), Qt.AlignCenter, self.center_big)
        f.setPixelSize(12)
        f.setWeight(QFont.Normal)
        p.setFont(f)
        p.setPen(theme.c("text2"))
        p.drawText(QRectF(rect.left(), rect.center().y() + 6, rect.width(), 20), Qt.AlignCenter, self.center_small)

    def _key_at(self, pos: QPointF) -> tuple[str, str, float]:
        rect, th = self._geom()
        c = rect.center()
        dx, dy = pos.x() - c.x(), pos.y() - c.y()
        r = math.hypot(dx, dy)
        if abs(r - rect.width() / 2) > th / 2 + 6:
            return "", "", 0
        ang = (math.degrees(math.atan2(dx, -dy)) + 360) % 360
        total = sum(s[2] for s in self.segs) or 1
        cur = 0.0
        for key, label, val, _ in self.segs:
            span = 360.0 * val / total
            if cur <= ang < cur + span:
                return key, label, val
            cur += span
        return "", "", 0

    def mouseMoveEvent(self, e) -> None:
        key, label, val = self._key_at(e.position())
        self.set_highlight(key)
        self.hovered.emit(key)
        total = sum(s[2] for s in self.segs) or 1
        if key:
            QToolTip.showText(e.globalPosition().toPoint(), "%s\n%s  -  %.1f%%" % (label, fmt_size(val), 100 * val / total), self)
        else:
            QToolTip.hideText()

    def leaveEvent(self, e) -> None:
        self.set_highlight("")
        self.hovered.emit("")
