"""ClearSpace page: Settings."""
from __future__ import annotations

import glob
import os

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QCheckBox, QComboBox, QHBoxLayout, QScrollArea, QFrame, QVBoxLayout, QWidget

import charts
from system_tools import ActivityLog, app_settings, data_dir
from theme import theme
from widgets import NavRail, PAD, Page, btn, confirm, inform, lbl, make_card


class SettingsPage(Page):
    theme_requested = Signal(str)
    collapse_all = Signal(bool)

    def __init__(self) -> None:
        super().__init__("Settings", "Make ClearSpace work the way you like", "")
        self.set_has_data(True)
        s = app_settings()
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        host = QWidget()
        host.setObjectName("PageInner")
        lay = QVBoxLayout(host)
        lay.setContentsMargins(0, 0, 4, 0)
        lay.setSpacing(PAD)
        scroll.setWidget(host)
        self.body_layout.addWidget(scroll, 1)

        # appearance
        c, cl = make_card()
        cl.addWidget(lbl("Appearance", "section"))
        row = QHBoxLayout()
        row.addWidget(lbl("Theme"))
        self.theme_box = QComboBox()
        self.theme_box.addItem("Dark", "dark")
        self.theme_box.addItem("Light", "light")
        self.theme_box.setCurrentIndex(0 if theme.is_dark else 1)
        self.theme_box.currentIndexChanged.connect(lambda _i: self.theme_requested.emit(self.theme_box.currentData()))
        row.addWidget(self.theme_box)
        row.addStretch(1)
        cl.addLayout(row)
        self.reduce = QCheckBox("Reduce motion (turns off most animations)")
        self.reduce.setChecked(s.value("ui/reduce_motion", False, bool))
        self.reduce.toggled.connect(self._reduce)
        cl.addWidget(self.reduce)
        row2 = QHBoxLayout()
        row2.addWidget(lbl("Open this page at start"))
        self.start_box = QComboBox()
        for i, (name, _ic) in enumerate(NavRail.PAGES):
            self.start_box.addItem(name, i)
        self.start_box.setCurrentIndex(max(0, self.start_box.findData(int(s.value("ui/start_page", 0)))))
        self.start_box.currentIndexChanged.connect(lambda _i: app_settings().setValue(
            "ui/start_page", self.start_box.currentData()))
        row2.addWidget(self.start_box)
        row2.addStretch(1)
        cl.addLayout(row2)
        row3 = QHBoxLayout()
        a = btn("Collapse all menu groups", "")
        a.clicked.connect(lambda: self.collapse_all.emit(True))
        b = btn("Expand all menu groups", "")
        b.clicked.connect(lambda: self.collapse_all.emit(False))
        row3.addWidget(a)
        row3.addWidget(b)
        row3.addStretch(1)
        cl.addLayout(row3)
        lay.addWidget(c)

        # scanning
        c2, l2 = make_card()
        l2.addWidget(lbl("Scanning", "section"))
        self.auto_scan = QCheckBox("Scan the system drive automatically when ClearSpace opens")
        self.auto_scan.setChecked(s.value("scan/auto", False, bool))
        self.auto_scan.toggled.connect(lambda v: app_settings().setValue("scan/auto", v))
        self.use_cache = QCheckBox("Show the last saved scan right away at startup")
        self.use_cache.setChecked(s.value("scan/use_cache", True, bool))
        self.use_cache.toggled.connect(lambda v: app_settings().setValue("scan/use_cache", v))
        l2.addWidget(self.auto_scan)
        l2.addWidget(self.use_cache)
        lay.addWidget(c2)

        # data
        c3, l3 = make_card()
        l3.addWidget(lbl("Your data", "section"))
        l3.addWidget(lbl("Everything ClearSpace stores stays on this PC in: " + data_dir(), "muted", wrap=True))
        row4 = QHBoxLayout()
        openb = btn("Open data folder", "")
        openb.clicked.connect(lambda: os.startfile(data_dir()))
        clr = btn("Clear activity log", "")
        clr.clicked.connect(self._clear_log)
        scans = btn("Delete saved scans", "")
        scans.clicked.connect(self._clear_scans)
        reset = btn("Reset all settings", "danger")
        reset.clicked.connect(self._reset)
        for w in (openb, clr, scans, reset):
            row4.addWidget(w)
        row4.addStretch(1)
        l3.addLayout(row4)
        lay.addWidget(c3)

        c4, l4 = make_card()
        l4.addWidget(lbl("About", "section"))
        l4.addWidget(lbl("ClearSpace is free, works offline and has no telemetry. Deleted files always go to the "
                         "Recycle Bin, and protected Windows locations can never be removed from here.", "muted",
                         wrap=True))
        l4.addWidget(lbl("Shortcuts: Ctrl+K search, Ctrl+1 to Ctrl+9 jump to a page, F5 scan.", "muted"))
        lay.addWidget(c4)
        lay.addStretch(1)

    def _reduce(self, on: bool) -> None:
        app_settings().setValue("ui/reduce_motion", on)
        charts.set_reduce_motion(on)

    def _clear_log(self) -> None:
        if confirm(self, "Clear activity log", "Erase the activity log?", "This only removes the history list.",
                   ok_text="Clear", danger=False):
            try:
                os.remove(os.path.join(data_dir(), "activity.jsonl"))
            except OSError:
                pass
            inform(self, "Settings", "Activity log cleared.")

    def _clear_scans(self) -> None:
        if confirm(self, "Delete saved scans", "Delete the saved scan files?", "Your files are not touched. The next "
                   "scan creates them again.", ok_text="Delete", danger=False):
            n = 0
            for f in glob.glob(os.path.join(data_dir(), "scan_*.pkl")):
                try:
                    os.remove(f)
                    n += 1
                except OSError:
                    pass
            inform(self, "Settings", "Removed %d saved scan%s." % (n, "" if n == 1 else "s"))

    def _reset(self) -> None:
        if confirm(self, "Reset settings", "Reset every ClearSpace setting?", "Theme, schedules and alerts go back to "
                   "their defaults. Restart ClearSpace afterwards.", ok_text="Reset", danger=False):
            app_settings().clear()
            inform(self, "Settings", "Settings reset. Restart ClearSpace to apply them.")
