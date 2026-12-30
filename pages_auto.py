"""ClearSpace pages: Auto care, Growth history, Low-space alerts."""
from __future__ import annotations

import datetime
import time
from typing import Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QCheckBox, QComboBox, QHBoxLayout, QSpinBox, QVBoxLayout

from charts import AnimLabel, LineChart
from scanner import DriveInfo
from system_tools import ActivityLog, HistoryStore, app_settings, autostart_enabled, set_autostart
from theme import CAT_COLOR, fmt_size, icon, theme
from widgets import (PAD, ElidedLabel, Page, SizeBar, btn, clear_layout, inform, lbl, make_card, _fmt_pct)


# =============================================================================== auto care
class AutoCarePage(Page):
    run_now = Signal()
    changed = Signal()

    INTERVALS = [("Every day", 1), ("Every 3 days", 3), ("Every week", 7), ("Every month", 30)]

    def __init__(self) -> None:
        super().__init__("Auto care", "Let ClearSpace tidy up on a schedule", "")
        self.set_has_data(True)
        s = app_settings()
        card, cl = make_card()
        self.enable = QCheckBox("Turn on automatic cleanup")
        self.enable.setChecked(s.value("auto/enabled", False, bool))
        cl.addWidget(self.enable)
        row = QHBoxLayout()
        row.addWidget(lbl("Run"))
        self.freq = QComboBox()
        for name, d in self.INTERVALS:
            self.freq.addItem(name, d)
        i = self.freq.findData(int(s.value("auto/days", 7)))
        self.freq.setCurrentIndex(max(0, i))
        row.addWidget(self.freq)
        row.addStretch(1)
        cl.addLayout(row)
        cl.addWidget(lbl("What to clean", "section"))
        self.t_user = QCheckBox("Windows user temp files")
        self.t_apps = QCheckBox("Browser and app caches")
        self.t_bin = QCheckBox("Empty the Recycle Bin (permanent)")
        self.t_user.setChecked(s.value("auto/user_temp", True, bool))
        self.t_apps.setChecked(s.value("auto/app_caches", True, bool))
        self.t_bin.setChecked(s.value("auto/recycle", False, bool))
        for c in (self.t_user, self.t_apps, self.t_bin):
            cl.addWidget(c)
        self.low = QCheckBox("Also clean right away when free space drops below the alert limit")
        self.low.setChecked(s.value("auto/low_trigger", False, bool))
        cl.addWidget(self.low)
        self.body_layout.addWidget(card)

        c2, l2 = make_card()
        l2.addWidget(lbl("Background", "section"))
        self.boot = QCheckBox("Start ClearSpace with Windows (minimized to the tray)")
        self.boot.setChecked(autostart_enabled())
        self.tray = QCheckBox("Keep running in the tray when the window is closed")
        self.tray.setChecked(s.value("auto/tray", False, bool))
        l2.addWidget(self.boot)
        l2.addWidget(self.tray)
        l2.addWidget(lbl("Scheduled runs only happen while ClearSpace is running. Files go to the Recycle Bin, "
                         "and every run is written to Safety & activity.", "muted", wrap=True))
        self.body_layout.addWidget(c2)

        c3, l3 = make_card()
        row3 = QHBoxLayout()
        col = QVBoxLayout()
        col.setSpacing(2)
        self.last = lbl("Last run: never", "muted")
        self.next = lbl("", "muted")
        col.addWidget(self.last)
        col.addWidget(self.next)
        row3.addLayout(col, 1)
        self.run_btn = btn("Run now", "primary", icon("play", "#FFFFFF", 16))
        self.run_btn.clicked.connect(self.run_now.emit)
        row3.addWidget(self.run_btn)
        l3.addLayout(row3)
        self.body_layout.addWidget(c3)
        self.body_layout.addStretch(1)
        for w in (self.enable, self.t_user, self.t_apps, self.t_bin, self.low, self.tray):
            w.toggled.connect(self._save)
        self.freq.currentIndexChanged.connect(lambda _i: self._save())
        self.boot.toggled.connect(self._boot)
        self.refresh_labels()

    def _save(self, *_a) -> None:
        s = app_settings()
        s.setValue("auto/enabled", self.enable.isChecked())
        s.setValue("auto/days", self.freq.currentData())
        s.setValue("auto/user_temp", self.t_user.isChecked())
        s.setValue("auto/app_caches", self.t_apps.isChecked())
        s.setValue("auto/recycle", self.t_bin.isChecked())
        s.setValue("auto/low_trigger", self.low.isChecked())
        s.setValue("auto/tray", self.tray.isChecked())
        self.refresh_labels()
        self.changed.emit()

    def _boot(self, on: bool) -> None:
        if not set_autostart(on):
            self.boot.blockSignals(True)
            self.boot.setChecked(not on)
            self.boot.blockSignals(False)
            inform(self, "Auto care", "Could not change the Windows startup entry.", warning=True)

    def refresh_labels(self) -> None:
        s = app_settings()
        last = float(s.value("auto/last", 0) or 0)
        if last:
            self.last.setText("Last run: %s  -  %s" % (datetime.datetime.fromtimestamp(last).strftime("%Y-%m-%d %H:%M"),
                                                       s.value("auto/last_result", "")))
        else:
            self.last.setText("Last run: never")
        if self.enable.isChecked():
            nxt = (last or time.time()) + int(self.freq.currentData()) * 86400
            self.next.setText("Next run: %s" % datetime.datetime.fromtimestamp(max(nxt, time.time())).strftime("%Y-%m-%d %H:%M"))
        else:
            self.next.setText("Automatic cleanup is off.")


# =============================================================================== growth history
class GrowthPage(Page):
    def __init__(self, store: HistoryStore) -> None:
        super().__init__("Growth history", "How fast your drive is filling up", "")
        self.set_has_data(True)
        self.store = store
        self._drive: Optional[DriveInfo] = None
        top = QHBoxLayout()
        top.setSpacing(PAD)
        self.stats: dict[str, AnimLabel] = {}
        for key, title in (("used", "Used now"), ("d7", "Change, 7 days"), ("d30", "Change, 30 days"),
                           ("full", "Estimated time until full")):
            c, cl = make_card()
            cl.addWidget(lbl(title, "muted"))
            big = AnimLabel("...", "big")
            self.stats[key] = big
            cl.addWidget(big)
            top.addWidget(c, 1)
        self.body_layout.addLayout(top)
        cc, cl = make_card()
        cl.addWidget(lbl("Used space over time", "section"))
        self.chart = LineChart(y_fmt=fmt_size, x_fmt=lambda v: datetime.datetime.fromtimestamp(v).strftime("%b %d %H:%M"))
        self.chart.empty_text = "Collecting data. ClearSpace records your drive size each time it runs."
        self.chart.setMinimumHeight(260)
        cl.addWidget(self.chart, 1)
        self.note = lbl("", "muted", wrap=True)
        cl.addWidget(self.note)
        self.body_layout.addWidget(cc, 1)

    def set_drive(self, d: Optional[DriveInfo]) -> None:
        self._drive = d
        self.refresh()

    def refresh(self) -> None:
        d = self._drive
        if d is None:
            return
        pts = self.store.series(d.path)
        self.title.setText("Growth history  -  %s" % d.path)
        self.stats["used"].set_value(d.used, fmt_size)
        if not pts:
            self.chart.set_series([], animate_in=False)
            return
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        series = [{"name": "Used", "color": CAT_COLOR["apps"], "xs": xs, "ys": ys}]
        fc = self.store.forecast(d.path)
        now = time.time()

        def change(days: int):
            base = [p for p in pts if p[0] <= now - days * 86400]
            ref = base[-1][1] if base else None
            return None if ref is None else d.used - ref

        for key, days in (("d7", 7), ("d30", 30)):
            c = change(days)
            lab = self.stats[key]
            if c is None:
                lab._target = 0
                lab.setText("not yet")
            else:
                lab.set_value(c, lambda v: ("+" if v >= 0 else "-") + fmt_size(abs(v)))
        if fc and fc["slope_day"] > 0:
            horizon = min(fc["days_full"] or 90, 90)
            x_end = now + horizon * 86400
            series.append({"name": "Forecast", "color": theme.hex("warn"), "dashed": True,
                           "xs": [pts[-1][0], x_end], "ys": [pts[-1][1], min(d.total, pts[-1][1] + fc["slope_day"] * horizon)]})
            days = fc["days_full"]
            self.stats["full"].setText("%d days" % days if days and days < 3650 else "over 10 years")
            self.note.setText("Growing about %s per day over the last 30 days." % fmt_size(fc["slope_day"]))
        else:
            self.stats["full"].setText("not growing" if fc else "not yet")
            self.note.setText("" if fc else "Keep ClearSpace running or open it regularly. A forecast appears after a few hours of data.")
        self.chart.set_series(series, animate_in=True)


# =============================================================================== low space alerts
class AlertsPage(Page):
    changed = Signal()

    def __init__(self) -> None:
        super().__init__("Low-space alerts", "Get a Windows notification before a drive fills up", "")
        self.set_has_data(True)
        s = app_settings()
        card, cl = make_card()
        self.enable = QCheckBox("Warn me when a drive is running low")
        self.enable.setChecked(s.value("alerts/enabled", True, bool))
        cl.addWidget(self.enable)
        row = QHBoxLayout()
        row.setSpacing(12)
        row.addWidget(lbl("Alert when free space is below"))
        self.gb = QSpinBox()
        self.gb.setRange(1, 5000)
        self.gb.setSuffix(" GB")
        self.gb.setValue(int(s.value("alerts/gb", 20)))
        row.addWidget(self.gb)
        row.addWidget(lbl("or below"))
        self.pct = QSpinBox()
        self.pct.setRange(1, 90)
        self.pct.setSuffix(" %")
        self.pct.setValue(int(s.value("alerts/pct", 10)))
        row.addWidget(self.pct)
        row.addStretch(1)
        cl.addLayout(row)
        cl.addWidget(lbl("Checked every minute while ClearSpace is running. The same drive is not repeated more than "
                         "once every 6 hours.", "muted", wrap=True))
        self.body_layout.addWidget(card)
        self.drive_card, self.drive_layout = make_card()
        self.drive_layout.addWidget(lbl("Your drives", "section"))
        self.drive_list = QVBoxLayout()
        self.drive_list.setSpacing(12)
        self.drive_layout.addLayout(self.drive_list)
        self.body_layout.addWidget(self.drive_card)
        hc, hl = make_card()
        hl.addWidget(lbl("Recent alerts", "section"))
        self.history = QVBoxLayout()
        self.history.setSpacing(6)
        hl.addLayout(self.history)
        self.body_layout.addWidget(hc)
        self.body_layout.addStretch(1)
        for w in (self.enable,):
            w.toggled.connect(self._save)
        self.gb.valueChanged.connect(self._save)
        self.pct.valueChanged.connect(self._save)

    def _save(self, *_a) -> None:
        s = app_settings()
        s.setValue("alerts/enabled", self.enable.isChecked())
        s.setValue("alerts/gb", self.gb.value())
        s.setValue("alerts/pct", self.pct.value())
        self.changed.emit()

    def is_low(self, d: DriveInfo) -> bool:
        return d.free < self.gb.value() * (1 << 30) or (d.total and 100.0 * d.free / d.total < self.pct.value())

    def set_drives(self, drives: list[DriveInfo]) -> None:
        clear_layout(self.drive_list)
        for d in drives:
            col = QVBoxLayout()
            col.setSpacing(4)
            h = QHBoxLayout()
            low = self.is_low(d)
            h.addWidget(lbl("%s  %s" % (d.path, d.label)))
            h.addStretch(1)
            h.addWidget(lbl(("LOW  " if low else "") + "%s free of %s" % (fmt_size(d.free), fmt_size(d.total)), "mono"))
            col.addLayout(h)
            b = SizeBar(theme.hex("danger") if low else CAT_COLOR["docs"], 8)
            b.set_value(d.used / d.total if d.total else 0)
            col.addWidget(b)
            self.drive_list.addLayout(col)
        self.refresh_history()

    def refresh_history(self) -> None:
        clear_layout(self.history)
        recs = [r for r in ActivityLog.read(500) if r["action"] == "Low space alert"][:6]
        if not recs:
            self.history.addWidget(lbl("No alerts yet.", "muted"))
        for r in recs:
            self.history.addWidget(lbl("%s   %s" % (datetime.datetime.fromtimestamp(r["t"]).strftime("%Y-%m-%d %H:%M"),
                                                   r["detail"]), "muted"))
