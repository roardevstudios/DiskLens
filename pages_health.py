"""ClearSpace pages: PC health overview and freeze / crash diagnostics."""
from __future__ import annotations

import datetime
from typing import Callable, Optional

from PySide6.QtCore import QEasingCurve, QPropertyAnimation, Qt, QTimer, QVariantAnimation, Signal
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import (QButtonGroup, QFrame, QGraphicsOpacityEffect, QPushButton, QHBoxLayout, QScrollArea, QStackedWidget, QVBoxLayout, QWidget)

import diag
from charts import RingGauge
from fixes import FIXES, is_admin, run_fix
from system_tools import ActivityLog, FuncThread, list_startup
from theme import icon, theme
from widgets import PAD, ElidedLabel, Page, btn, clear_layout, confirm, dot_icon, lbl, make_card

LEVEL_COLOR = {"bad": "danger", "warn": "warn", "info": "accent", "ok": "ok"}


class PulseDot(QWidget):
    """Status dot. Problems pulse; resolve() morphs it to green with a small pop."""

    def __init__(self, level: str) -> None:
        super().__init__()
        self.setFixedSize(22, 22)
        self._color = QColor(theme.hex(LEVEL_COLOR.get(level, "accent")))
        self._t = 0.0
        self._pop = 1.0
        self._loop: Optional[QVariantAnimation] = None
        if level in ("bad", "warn"):
            self._loop = QVariantAnimation(self)
            self._loop.setStartValue(0.0)
            self._loop.setEndValue(1.0)
            self._loop.setDuration(1500 if level == "bad" else 2200)
            self._loop.setLoopCount(-1)
            self._loop.valueChanged.connect(self._tick)
            self._loop.start()

    def _tick(self, v) -> None:
        self._t = float(v)
        self.update()

    def resolve(self) -> None:
        if self._loop is not None:
            self._loop.stop()
        self._t = 0.0
        start = QColor(self._color)
        end = QColor(theme.hex("ok"))
        a = QVariantAnimation(self)
        a.setDuration(520)
        a.setStartValue(0.0)
        a.setEndValue(1.0)
        a.setEasingCurve(QEasingCurve.OutBack)

        def step(v) -> None:
            v = float(v)
            k = max(0.0, min(1.0, v))
            self._color = QColor(int(start.red() + (end.red() - start.red()) * k),
                                 int(start.green() + (end.green() - start.green()) * k),
                                 int(start.blue() + (end.blue() - start.blue()) * k))
            self._pop = 1.0 + 0.5 * (1 - abs(2 * v - 1)) if v <= 1.0 else 1.0
            self.update()

        a.valueChanged.connect(step)
        a.start()
        self._resolve_anim = a

    def paintEvent(self, e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        c = self.rect().center()
        if self._loop is not None and self._loop.state() == QVariantAnimation.Running:
            halo = QColor(self._color)
            halo.setAlphaF(0.45 * (1 - self._t))
            p.setBrush(halo)
            p.setPen(Qt.NoPen)
            r = 5 + 6 * self._t
            p.drawEllipse(c, r, r)
        p.setBrush(self._color)
        p.setPen(Qt.NoPen)
        r = 5 * self._pop
        p.drawEllipse(c, r, r)


def reveal(widgets: list, step_ms: int = 55) -> None:
    """Fade widgets in one after another."""
    for i, w in enumerate(widgets):
        eff = QGraphicsOpacityEffect(w)
        eff.setOpacity(0.0)
        w.setGraphicsEffect(eff)

        def start(w=w, eff=eff) -> None:
            try:
                an = QPropertyAnimation(eff, b"opacity", w)
            except RuntimeError:
                return
            an.setDuration(320)
            an.setStartValue(0.0)
            an.setEndValue(1.0)
            an.setEasingCurve(QEasingCurve.OutCubic)
            an.finished.connect(lambda: w.setGraphicsEffect(None))
            an.start()
            w._reveal = an

        QTimer.singleShot(min(i, 14) * step_ms, start)


class FindingRow(QFrame):
    goto_requested = Signal(str)
    fix_requested = Signal(str, object)

    def __init__(self, f: diag.Finding) -> None:
        super().__init__()
        self.f = f
        self.setObjectName("Row")
        h = QHBoxLayout(self)
        h.setContentsMargins(14, 10, 14, 10)
        h.setSpacing(12)
        self.dot = PulseDot(f.level)
        h.addWidget(self.dot, 0, Qt.AlignTop)
        col = QVBoxLayout()
        col.setSpacing(2)
        self.title = lbl(f.title)
        self.detail = lbl(f.detail, "muted", wrap=True)
        col.addWidget(self.title)
        col.addWidget(self.detail)
        self.status = lbl("", "muted", wrap=True)
        self.status.hide()
        col.addWidget(self.status)
        h.addLayout(col, 1)
        self.fix_btn: Optional[QPushButton] = None
        if f.fix:
            info = FIXES[f.fix]
            self.fix_btn = btn(info.button, "primary", icon("bolt", "#FFFFFF", 16))
            self.fix_btn.clicked.connect(lambda: self.fix_requested.emit(f.fix, self))
            h.addWidget(self.fix_btn, 0, Qt.AlignVCenter)
        if f.action:
            b = btn(f.action_text or "Open", "")
            b.clicked.connect(lambda: self.goto_requested.emit(f.action))
            h.addWidget(b, 0, Qt.AlignVCenter)
        self._dots = 0
        self._timer = QTimer(self)
        self._timer.setInterval(380)
        self._timer.timeout.connect(self._spin)
        self._busy_text = ""

    def _spin(self) -> None:
        self._dots = (self._dots + 1) % 4
        self.status.setText(self._busy_text.rstrip(".") + "." * self._dots)

    def set_busy(self, text: str) -> None:
        self._busy_text = text
        self.status.show()
        self.status.setText(text)
        if self.fix_btn is not None:
            self.fix_btn.setEnabled(False)
            self.fix_btn.setText("Working")
        self._timer.start()

    def finish(self, ok: bool, msg: str) -> None:
        self._timer.stop()
        self.status.show()
        self.status.setText(("Done. " if ok else "Could not fix. ") + msg)
        if ok:
            self.dot.resolve()
            if self.fix_btn is not None:
                self.fix_btn.setText("Fixed")
                self.fix_btn.setIcon(icon("check", "#FFFFFF", 16))
        elif self.fix_btn is not None:
            self.fix_btn.setEnabled(True)
            self.fix_btn.setText("Try again")


def run_fix_ui(page: QWidget, key: str, row: FindingRow, after: Optional[Callable[[], None]] = None) -> None:
    info = FIXES[key]
    if info.needs_admin and not is_admin():
        row.finish(False, "Administrator rights are needed. Use Run as Admin in the left rail.")
        return
    if info.confirm and not confirm(page, info.button, info.confirm, info.detail, ok_text=info.button, danger=False):
        return
    row.set_busy(info.busy)
    th = FuncThread(lambda: run_fix(key), page)
    page._fix_threads = getattr(page, "_fix_threads", []) + [th]

    def done(r) -> None:
        ok, msg = r if r else (False, "The fix failed.")
        row.finish(ok, msg)
        if ok and after is not None:
            after()

    th.done.connect(done)
    th.start()


class _Scroll(QScrollArea):
    def __init__(self) -> None:
        super().__init__()
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.NoFrame)
        host = QWidget()
        host.setObjectName("PageInner")
        self.lay = QVBoxLayout(host)
        self.lay.setContentsMargins(0, 0, 4, 0)
        self.lay.setSpacing(8)
        self.setWidget(host)

    def reset(self) -> None:
        clear_layout(self.lay)


class HealthPage(Page):
    goto = Signal(str)

    def __init__(self) -> None:
        super().__init__("PC health", "A quick check of storage, memory, CPU, startup and drives", "")
        self.set_has_data(True)
        self._threads: list = []
        self._busy = False
        top = QHBoxLayout()
        top.setSpacing(PAD)
        card, cl = make_card()
        self.ring = RingGauge(16)
        self.ring.setMinimumSize(190, 190)
        self.ring.color_fn = lambda v: theme.hex("ok") if v >= 0.75 else theme.hex("warn") if v >= 0.55 else theme.hex("danger")
        cl.addWidget(self.ring, 1)
        self.verdict = lbl("Checking...", "section")
        self.verdict.setAlignment(Qt.AlignCenter)
        cl.addWidget(self.verdict)
        self.recheck = btn("Check again", "primary", icon("refresh", "#FFFFFF", 16))
        self.recheck.clicked.connect(self.run)
        cl.addWidget(self.recheck)
        top.addWidget(card, 3)
        card2, cl2 = make_card()
        cl2.addWidget(lbl("Fix next", "section"))
        self.next_lay = QVBoxLayout()
        self.next_lay.setSpacing(8)
        cl2.addLayout(self.next_lay)
        cl2.addStretch(1)
        diagb = btn("Why is my PC freezing?", "", icon("search", theme.hex("text"), 16))
        diagb.clicked.connect(lambda: self.goto.emit("diag"))
        cl2.addWidget(diagb)
        top.addWidget(card2, 5)
        self.body_layout.addLayout(top)
        self.scroll = _Scroll()
        self.body_layout.addWidget(self.scroll, 1)

    def _mk(self, f: diag.Finding) -> FindingRow:
        row = FindingRow(f)
        row.goto_requested.connect(self.goto.emit)
        row.fix_requested.connect(lambda key, r: run_fix_ui(self, key, r, lambda: QTimer.singleShot(1800, self.run)))
        return row

    def run(self) -> None:
        if self._busy:
            return
        self._busy = True
        self.recheck.setEnabled(False)
        self.recheck.setText("Checking...")

        def work():
            try:
                n = sum(1 for s in list_startup() if s.enabled)
            except OSError:
                n = 0
            return diag.health_check(n)

        th = FuncThread(work, self)
        th.done.connect(self._done)
        self._threads.append(th)
        th.start()

    def _done(self, r) -> None:
        self._busy = False
        self.recheck.setEnabled(True)
        self.recheck.setText("Check again")
        if not r:
            self.verdict.setText("Could not run the check.")
            return
        score = r["score"]
        self.ring.set_value(score / 100.0, str(score), "out of 100")
        self.verdict.setText("Excellent" if score >= 90 else "Good" if score >= 75 else "Needs attention"
                             if score >= 55 else "Poor")
        self.scroll.reset()
        order = {"bad": 0, "warn": 1, "info": 2, "ok": 3}
        items = sorted(r["items"], key=lambda f: order[f.level])
        rows = []
        for f in items:
            row = self._mk(f)
            self.scroll.lay.addWidget(row)
            rows.append(row)
        self.scroll.lay.addStretch(1)
        reveal(rows)
        clear_layout(self.next_lay)
        todo = [f for f in items if f.level in ("bad", "warn", "info") and f.action][:3]
        if not todo:
            self.next_lay.addWidget(lbl("Nothing to fix. Your PC looks healthy.", "muted"))
        for f in todo:
            b = btn(f.action_text, "")
            b.clicked.connect(lambda _c=False, k=f.action: self.goto.emit(k))
            line = QHBoxLayout()
            line.addWidget(lbl(f.title.split(":")[0] + " - " + f.title.split(":", 1)[-1].strip(), "muted"), 1)
            line.addWidget(b)
            w = QWidget()
            w.setLayout(line)
            self.next_lay.addWidget(w)
        ActivityLog.log("Health check", "score %d" % score)

    def shutdown(self) -> None:
        for t in self._threads:
            t.wait(5000)


class DiagnosticsPage(Page):
    goto = Signal(str)

    def __init__(self) -> None:
        super().__init__("Diagnostics", "Find out why your PC or your apps freeze", "")
        self.set_has_data(True)
        self._threads: list = []
        self._busy = False
        bar = QHBoxLayout()
        self.group = QButtonGroup(self)
        self.group.setExclusive(True)
        for i, name in enumerate(("Why is my PC freezing?", "Why are my apps freezing?")):
            b = btn(name, "pill")
            b.setCheckable(True)
            b.setChecked(i == 0)
            self.group.addButton(b, i)
            bar.addWidget(b)
        bar.addStretch(1)
        self.run_btn = btn("Run diagnostics", "primary", icon("play", "#FFFFFF", 16))
        self.run_btn.clicked.connect(self.run)
        bar.addWidget(self.run_btn)
        self.body_layout.addLayout(bar)
        self.note = lbl("Reads the Windows event log of the last 30 days. Nothing is changed.", "muted")
        self.body_layout.addWidget(self.note)
        self.stack = QStackedWidget()
        self.pc_view = _Scroll()
        self.app_view = _Scroll()
        self.stack.addWidget(self.pc_view)
        self.stack.addWidget(self.app_view)
        self.body_layout.addWidget(self.stack, 1)
        self.group.idClicked.connect(self._switch)
        self._ran = [False, False]
        self.pc_view.lay.addWidget(lbl("Press Run diagnostics.", "muted"))
        self.app_view.lay.addWidget(lbl("Press Run diagnostics.", "muted"))

    def _mk(self, f: diag.Finding) -> FindingRow:
        row = FindingRow(f)
        row.goto_requested.connect(self.goto.emit)
        row.fix_requested.connect(lambda key, r: run_fix_ui(self, key, r))
        return row

    def _switch(self, i: int) -> None:
        self.stack.setCurrentIndex(i)
        if not self._ran[i]:
            self.run()

    def run(self) -> None:
        if self._busy:
            return
        self._busy = True
        idx = self.stack.currentIndex()
        self.run_btn.setEnabled(False)
        self.run_btn.setText("Analysing...")
        th = FuncThread(diag.analyse_freezes if idx == 0 else diag.analyse_app_hangs, self)
        th.done.connect(lambda r, i=idx: self._done(i, r))
        self._threads.append(th)
        th.start()

    def _done(self, idx: int, r) -> None:
        self._busy = False
        self.run_btn.setEnabled(True)
        self.run_btn.setText("Run diagnostics")
        view = self.pc_view if idx == 0 else self.app_view
        view.reset()
        if not r:
            view.lay.addWidget(lbl("Diagnostics could not run.", "muted"))
            return
        self._ran[idx] = True
        if idx == 0:
            order = {"bad": 0, "warn": 1, "info": 2, "ok": 3}
            rows = []
            for f in sorted(r["findings"], key=lambda f: order[f.level]):
                row = self._mk(f)
                view.lay.addWidget(row)
                rows.append(row)
            reveal(rows)
            if r["disks"]:
                c, cl = make_card(12, 4)
                cl.addWidget(lbl("Physical drives", "section"))
                for d in r["disks"]:
                    cl.addWidget(lbl("%s   %s   %s" % (d["name"], d["media"], d["health"]), "muted"))
                view.lay.addWidget(c)
        else:
            if r["now"]:
                view.lay.addWidget(self._mk(diag.Finding(
                    "bad", "Not responding right now: %s" % ", ".join(sorted(set(r["now"]))[:6]),
                    "Wait a minute. If it stays frozen, end it here.", "activity", "Open Apps & activity", fix="hung")))
            for t in r["tips"]:
                view.lay.addWidget(self._mk(diag.Finding("info", t, "", fix="ram" if t.startswith("RAM") else "")))
            view.lay.addWidget(self._mk(diag.Finding(
                "info", "Taskbar or windows laggy?", "Restarting Windows Explorer fixes most desktop and taskbar "
                "freezes without a reboot.", fix="explorer")))
            if r["rows"]:
                c, cl = make_card(0, 0)
                head = QHBoxLayout()
                head.setContentsMargins(14, 10, 14, 4)
                for text, w in (("Application", 0), ("Hangs", 70), ("Crashes", 80), ("Last", 110), ("Faulting module", 190)):
                    l = lbl(text, "muted")
                    if w:
                        l.setFixedWidth(w)
                        head.addWidget(l)
                    else:
                        head.addWidget(l, 1)
                hw = QWidget()
                hw.setLayout(head)
                cl.addWidget(hw)
                for x in r["rows"][:25]:
                    line = QHBoxLayout()
                    line.setContentsMargins(14, 6, 14, 6)
                    line.addWidget(ElidedLabel(x["app"], Qt.ElideMiddle), 1)
                    for text, w, role in ((str(x["hangs"]), 70, "mono"), (str(x["crashes"]), 80, "mono"),
                                          (datetime.datetime.fromtimestamp(x["last"]).strftime("%b %d") if x["last"] else "",
                                           110, "muted"), (x["module"] or "-", 190, "monomuted")):
                        l = lbl(text, role)
                        l.setFixedWidth(w)
                        line.addWidget(l)
                    rw = QWidget()
                    rw.setLayout(line)
                    cl.addWidget(rw)
                view.lay.addWidget(c)
        view.lay.addStretch(1)
        ActivityLog.log("Diagnostics", "freezes" if idx == 0 else "app hangs")

    def shutdown(self) -> None:
        for t in self._threads:
            t.wait(8000)
