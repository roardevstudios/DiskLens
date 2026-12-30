"""ClearSpace - free, offline Windows disk space analyzer. Entry point and main window."""
from __future__ import annotations

import ctypes
import multiprocessing
import os
import shutil
import sys
import time
from typing import Optional

from PySide6.QtCore import QEasingCurve, QPoint, QPropertyAnimation, QSettings, QSize, Qt, QThread, QTimer
from PySide6.QtGui import QGuiApplication, QKeySequence, QShortcut
from PySide6.QtWidgets import (QApplication, QGraphicsOpacityEffect, QHBoxLayout, QMainWindow, QMenu,
                               QStackedWidget, QSystemTrayIcon, QVBoxLayout, QWidget)

import app_detector
import charts
import cleaner
from pages_auto import AlertsPage, AutoCarePage, GrowthPage
from pages_clean import DuplicatesPage, FileTypesPage, SafetyPage
from pages_tidy import TidyPage
from pages_windows import WindowsSpacePage
from pages_boost import BoostPage
from pages_display import FpsTestPage, MonitorTestPage, WallpaperPage
from pages_settings import SettingsPage
from pages_health import DiagnosticsPage, HealthPage
import scan_cache
from pages_speed import ActivityPage, FreeRamPage, PerformancePage, StartupPage
from scanner import DriveInfo, ScanResult, ScanWorker, find_node, list_drives
from system_tools import ActivityLog, FuncThread, HistoryStore, PerfThread, app_settings
from theme import app_font, build_qss, fmt_count, fmt_size, logo_icon, theme
from widgets import (AppsPage, CleanupPage, ExplorerPage, LargestFilesPage, NavRail, OverviewPage,
                     SearchPopup, TopBar, confirm, inform)

APP_NAME = "ClearSpace"
P_DRIVES, P_MAP, P_LARGEST, P_TYPES, P_HEALTH, P_DIAG, P_JUNK, P_DUPS, P_TIDY, P_WIN, P_BOOST, P_RAM, P_STARTUP, P_ACTIVITY, P_PERF, P_MONITOR, P_FPS, P_WALL, P_AUTO, \
    P_GROWTH, P_ALERTS, P_SAFETY, P_SETTINGS = range(23)


def is_admin() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except (OSError, AttributeError):
        return False


def style_titlebar(hwnd: int, dark: bool, bg: str, fg: str) -> None:
    """Windows 11: tint the native caption to the app canvas and follow dark mode."""
    try:
        dwm = ctypes.windll.dwmapi

        def colorref(h: str) -> ctypes.c_int:
            h = h.lstrip("#")
            r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
            return ctypes.c_int(r | (g << 8) | (b << 16))

        v = ctypes.c_int(1 if dark else 0)
        for attr in (20, 19):
            dwm.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(v), 4)
        for attr, col in ((35, bg), (36, fg), (34, bg)):
            c = colorref(col)
            dwm.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(c), 4)
    except (OSError, AttributeError):
        pass


class FadeStack(QStackedWidget):
    """Stacked widget whose pages fade in."""

    def setCurrentIndex(self, i: int) -> None:  # type: ignore[override]
        if i == self.currentIndex():
            return
        super().setCurrentIndex(i)
        w = self.currentWidget()
        if w is None or not self.isVisible():
            return
        eff = QGraphicsOpacityEffect(w)
        w.setGraphicsEffect(eff)
        anim = QPropertyAnimation(eff, b"opacity", w)
        anim.setDuration(220)
        anim.setStartValue(0.0)
        anim.setEndValue(1.0)
        anim.setEasingCurve(QEasingCurve.OutCubic)
        anim.finished.connect(lambda: w.setGraphicsEffect(None))
        anim.start()
        self._anim = anim


class MainWindow(QMainWindow):
    def __init__(self, start_hidden: bool = False) -> None:
        super().__init__()
        self.setWindowTitle(APP_NAME)
        self.setWindowIcon(logo_icon(128))
        self.resize(1280, 800)
        self.setMinimumSize(QSize(1024, 680))
        self.settings = QSettings("ClearSpace", "ClearSpace")
        theme.set_mode(str(self.settings.value("theme", "dark")))

        self.results: dict[str, ScanResult] = {}
        self.apps: list[app_detector.InstalledApp] = []
        self.drives: list[DriveInfo] = []
        self.worker: Optional[ScanWorker] = None
        self.sizer: Optional[cleaner.CleanupSizer] = None
        self._threads: list[QThread] = []
        self.targets: list[cleaner.CleanupTarget] = []
        self.admin = is_admin()
        self.history = HistoryStore()
        self._quitting = False
        self._startup_loaded = False
        self._autocare_running = False

        root = QWidget()
        root.setObjectName("Root")
        self.setCentralWidget(root)
        outer = QHBoxLayout(root)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        self.nav = NavRail(self.admin)
        outer.addWidget(self.nav)
        right = QVBoxLayout()
        right.setContentsMargins(0, 0, 0, 0)
        right.setSpacing(0)
        self.top = TopBar()
        right.addWidget(self.top)
        self.stack = FadeStack()
        right.addWidget(self.stack, 1)
        outer.addLayout(right, 1)

        self.overview = OverviewPage()
        self.explorer = ExplorerPage()
        self.largest = LargestFilesPage()
        self.types = FileTypesPage()
        self.cleanup = CleanupPage()
        self.dups = DuplicatesPage()
        self.tidy = TidyPage()
        self.winspace = WindowsSpacePage(self.admin)
        self.boost = BoostPage()
        self.health = HealthPage()
        self.diagpage = DiagnosticsPage()
        self.ram = FreeRamPage()
        self.startup = StartupPage()
        self.apps_page = AppsPage()
        self.activity = ActivityPage(self.apps_page)
        self.perf_page = PerformancePage()
        self.monitor = MonitorTestPage()
        self.fps = FpsTestPage()
        self.wall = WallpaperPage()
        self.settings_page = SettingsPage()
        self.auto = AutoCarePage()
        self.growth = GrowthPage(self.history)
        self.alerts = AlertsPage()
        self.safety = SafetyPage()
        self.pages = [self.overview, self.explorer, self.largest, self.types, self.health, self.diagpage, self.cleanup, self.dups, self.tidy, self.winspace, self.boost, self.ram,
                      self.startup, self.activity, self.perf_page, self.monitor, self.fps, self.wall, self.auto, self.growth, self.alerts, self.safety, self.settings_page]
        for p in self.pages:
            self.stack.addWidget(p)

        self.popup = SearchPopup(root)
        self.popup.setFixedWidth(560)
        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(90)
        self._search_timer.timeout.connect(self._do_search)

        self.perf = PerfThread(self)
        self.perf.sample.connect(self._on_sample)
        self.perf.start()

        self._wire()
        self._setup_tray()
        self._apply_theme()
        self._load_drives()
        if app_settings().value("scan/use_cache", True, bool):
            QTimer.singleShot(150, self._load_cached)
        QTimer.singleShot(250, self._load_apps)
        QTimer.singleShot(600, self._measure_cleanup)

        self._alert_timer = QTimer(self)
        self._alert_timer.setInterval(60_000)
        self._alert_timer.timeout.connect(self._tick)
        self._alert_timer.start()
        QTimer.singleShot(4000, self._tick)
        self._start_hidden = start_hidden
        charts.set_reduce_motion(app_settings().value("ui/reduce_motion", False, bool))
        sp = int(app_settings().value("ui/start_page", 0))
        if 0 < sp < len(self.pages):
            QTimer.singleShot(0, lambda: self._goto(sp))
        if app_settings().value("scan/auto", False, bool):
            QTimer.singleShot(2500, lambda: None if self.worker or self.current_drive() is None else self._start_scan())

    # ------------------------------------------------------------------ wiring
    def _wire(self) -> None:
        self.nav.page_selected.connect(self._on_page)
        self.nav.theme_toggled.connect(theme.toggle)
        self.nav.drive_changed.connect(self._on_drive_changed)
        self.nav.admin_clicked.connect(self._relaunch_admin)
        self.top.scan_clicked.connect(self._toggle_scan)
        for p in (self.overview, self.explorer, self.largest, self.types, self.dups, self.tidy):
            p.scan_requested.connect(self._start_scan)
        self.overview.goto_cleanup.connect(lambda: self._goto(P_JUNK))
        self.overview.drive_clicked.connect(self._select_drive)
        self.explorer.data_changed.connect(self._apply_trashed)
        self.largest.data_changed.connect(self._apply_trashed)
        self.dups.data_changed.connect(self._apply_trashed)
        self.tidy.data_changed.connect(self._apply_trashed)
        self.winspace.done.connect(self._refresh_drive_numbers)
        for pg in (self.health, self.diagpage):
            pg.goto.connect(self._goto_key)
        self.cleanup.cleaned.connect(self._apply_trashed)
        self.cleanup.remeasure.connect(self._measure_cleanup)
        self.settings_page.theme_requested.connect(lambda mname: theme.set_mode(mname))
        self.settings_page.collapse_all.connect(self.nav.set_all_collapsed)
        self.auto.run_now.connect(lambda: self._run_autocare(True))
        self.alerts.changed.connect(self._tick)
        theme.changed.connect(self._apply_theme)
        # search
        s = self.top.search
        s.textChanged.connect(lambda _t: self._search_timer.start())
        s.key_down.connect(lambda: self.popup.move_row(1))
        s.key_up.connect(lambda: self.popup.move_row(-1))
        s.key_enter.connect(self._search_enter)
        s.key_escape.connect(self._search_close)
        s.focus_lost.connect(lambda: None if s.hasFocus() else self.popup.hide())
        self.popup.chosen.connect(self._search_chosen)
        for n in range(1, 10):
            QShortcut(QKeySequence("Ctrl+%d" % n), self, activated=lambda i=n - 1: self._goto(i))
        QShortcut(QKeySequence("F5"), self, activated=self._start_scan)
        for seq in ("Ctrl+K", "Ctrl+F"):
            QShortcut(QKeySequence(seq), self, activated=self._focus_search)

    def _setup_tray(self) -> None:
        self.tray: Optional[QSystemTrayIcon] = None
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        self.tray = QSystemTrayIcon(logo_icon(64), self)
        self.tray.setToolTip(APP_NAME)
        menu = QMenu()
        menu.addAction("Open ClearSpace", self._show_from_tray)
        menu.addAction("Quit", self._quit)
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(lambda r: self._show_from_tray() if r == QSystemTrayIcon.Trigger else None)
        self.tray.show()

    def _show_from_tray(self) -> None:
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def _notify(self, title: str, msg: str) -> None:
        if self.tray is not None:
            self.tray.showMessage(title, msg, QSystemTrayIcon.Warning, 9000)

    # ------------------------------------------------------------------ navigation
    def _goto(self, i: int) -> None:
        self.nav.select(i)
        self._on_page(i)

    def _goto_key(self, key: str) -> None:
        idx = {"junk": P_JUNK, "ram": P_RAM, "startup": P_STARTUP, "activity": P_ACTIVITY, "boost": P_BOOST,
               "diag": P_DIAG, "health": P_HEALTH}.get(key)
        if idx is not None:
            self._goto(idx)

    def _on_page(self, i: int) -> None:
        self.stack.setCurrentIndex(i)
        self.perf.active = i in (P_RAM, P_ACTIVITY)
        if i == P_STARTUP and not self._startup_loaded:
            self._startup_loaded = True
            self.startup.reload()
        elif i == P_HEALTH and not getattr(self, '_health_ran', False):
            self._health_ran = True
            self.health.run()
        elif i == P_SAFETY:
            self.safety.refresh()
        elif i == P_GROWTH:
            self.growth.set_drive(self.current_drive())
        elif i == P_ALERTS:
            self.alerts.set_drives(self.drives)
        self.popup.hide()

    def _on_sample(self, d: dict) -> None:
        self.perf_page.on_sample(d)
        self.ram.on_sample(d)
        self.activity.on_sample(d)

    # ------------------------------------------------------------------ theme
    def _apply_theme(self) -> None:
        QApplication.instance().setStyleSheet(build_qss(theme.pal))
        self.settings.setValue("theme", theme.mode)
        style_titlebar(int(self.winId()), theme.is_dark, theme.hex("nav"), theme.hex("text"))
        self.nav.on_theme()

    def showEvent(self, e) -> None:
        super().showEvent(e)
        style_titlebar(int(self.winId()), theme.is_dark, theme.hex("nav"), theme.hex("text"))

    # ------------------------------------------------------------------ drives
    def _load_drives(self) -> None:
        self.drives = list_drives()
        sysdrive = os.environ.get("SystemDrive", "C:") + "\\"
        self.nav.drives.set_drives(self.drives, sysdrive)
        for d in self.drives:
            self.history.record(d.path, d.used, d.total, d.free)
        self._on_drive_changed(self.nav.drives.current().path if self.nav.drives.current() else "")

    def current_drive(self) -> Optional[DriveInfo]:
        return self.nav.drives.current()

    def _select_drive(self, path: str) -> None:
        cb = self.nav.drives.combo
        for i in range(cb.count()):
            if cb.itemData(i) == path:
                cb.setCurrentIndex(i)
                return

    def _on_drive_changed(self, path: str) -> None:
        d = self.current_drive()
        self.top.set_drive(d)
        self.show_result()
        self.growth.set_drive(d)

    def show_result(self) -> None:
        d = self.current_drive()
        res = self.results.get(d.path) if d else None
        self.overview.set_drives(self.drives, d.path if d else "", set(self.results))
        self.overview.set_drive(d, res)
        self.explorer.set_root(res.root if res else None)
        self.largest.set_files(res.top_files if res else None)
        self.types.set_result(res)
        self.dups.set_result(res)
        self.tidy.set_result(res)

    def _refresh_drive_numbers(self) -> None:
        self.drives = list_drives() or self.drives
        cur = self.current_drive()
        if cur is None:
            return
        for d in self.drives:
            if d.path == cur.path:
                self.nav.drives.refresh_current(d)
                self.top.set_drive(d)

    # ------------------------------------------------------------------ scanning
    def _toggle_scan(self) -> None:
        if self.worker is not None:
            self.worker.cancel()
            self.top.scan_btn.setEnabled(False)
            self.top.scan_btn.setText("Stopping...")
            return
        self._start_scan()

    def _start_scan(self) -> None:
        if self.worker is not None:
            return
        d = self.current_drive()
        if d is None:
            inform(self, APP_NAME, "No drive available to scan.", warning=True)
            return
        self.worker = ScanWorker(d.path, self)
        self.worker.progress.connect(self.top.set_progress)
        self.worker.finished_scan.connect(self._on_scan_done)
        self.worker.cancelled.connect(self._end_scan)
        self.top.set_scanning(True)
        self.nav.drives.set_locked(True)
        self.worker.start()

    def _end_scan(self) -> None:
        w = self.worker
        self.worker = None
        if w is not None:
            w.wait(8000)
            w.deleteLater()
        self.top.set_scanning(False)
        self.top.scan_btn.setEnabled(True)
        self.nav.drives.set_locked(False)

    def _on_scan_done(self, res: ScanResult) -> None:
        self.results[res.drive] = res
        self._end_scan()
        self._refresh_drive_numbers()
        self.history.record(res.drive, res.used, res.total, res.free, force=True)
        ActivityLog.log("Scan", "%s: %s files in %.0f s" % (res.drive, fmt_count(res.files), res.elapsed))
        self.show_result()
        self._attach_sizes()
        th = FuncThread(lambda: scan_cache.save(res), self)
        self._track(th)
        th.start()
        self.growth.set_drive(self.current_drive())
        if res.skipped and not self.admin:
            self.top.health.setToolTip("%s folders could not be read. Run as administrator for full visibility."
                                       % fmt_count(res.skipped))

    # ------------------------------------------------------------------ scan cache
    def _load_cached(self) -> None:
        for d in self.drives:
            th = FuncThread(lambda p=d.path: (p, scan_cache.load(p)), self)
            th.done.connect(self._cached_loaded)
            self._track(th)
            th.start()

    def _cached_loaded(self, r) -> None:
        if not r or r[1] is None or r[0] in self.results:
            return
        self.results[r[0]] = r[1]
        self.show_result()
        self._attach_sizes()

    # ------------------------------------------------------------------ apps
    def _track(self, th: QThread) -> None:
        self._threads.append(th)
        th.finished.connect(lambda t=th: self._threads.remove(t) if t in self._threads else None)

    def _load_apps(self) -> None:
        th = FuncThread(app_detector.load_installed_apps, self)
        th.done.connect(self._apps_loaded)
        self._track(th)
        th.start()

    def _apps_loaded(self, apps) -> None:
        self.apps = apps or []
        self._attach_sizes()

    def _attach_sizes(self) -> None:
        if not self.apps:
            self.apps_page.set_apps([])
            self.overview.set_apps([])
            return
        roots = [r.root for r in self.results.values()]

        def work():
            app_detector.attach_true_sizes(self.apps, roots)
            return self.apps

        th = FuncThread(work, self)
        th.done.connect(self._sizes_attached)
        self._track(th)
        th.start()

    def _sizes_attached(self, apps) -> None:
        apps = apps if apps is not None else self.apps
        self.apps_page.set_apps(apps)
        self.overview.set_apps(apps)

    # ------------------------------------------------------------------ cleanup
    def _measure_cleanup(self) -> None:
        if self.sizer is not None and self.sizer.isRunning():
            self.sizer.stop()
            self.sizer.wait(3000)
        self.targets = cleaner.build_cleanup_targets()
        self.cleanup.set_targets(self.targets)
        self.overview.set_cleanup(self.targets)
        self.sizer = cleaner.CleanupSizer(self.targets, self)
        self.sizer.target_done.connect(self._target_done)
        self.sizer.start()

    def _target_done(self, key: str, size: int, count: int, breakdown: dict) -> None:
        for t in self.targets:
            if t.key == key:
                t.size, t.count, t.breakdown, t.measured = int(size), int(count), breakdown, True
        self.cleanup.target_measured(key)
        self.overview.set_cleanup(self.targets)

    def _apply_trashed(self, paths: list) -> None:
        if not paths:
            return
        for res in self.results.values():
            drive = os.path.normcase(os.path.splitdrive(res.root.path)[0])
            for p in paths:
                if os.path.normcase(os.path.splitdrive(p)[0]) != drive:
                    continue
                node = find_node(res.root, p)
                if node is not None and node.parent is not None:
                    res.cat_totals[node.category] = max(0, res.cat_totals.get(node.category, 0) - node.size)
                    node.detach()
                norm = os.path.normcase(os.path.normpath(p))
                res.top_files = [f for f in res.top_files
                                 if not (os.path.normcase(os.path.normpath(f.path)) == norm
                                         or os.path.normcase(os.path.normpath(f.path)).startswith(norm + "\\"))]
        self.largest.remove_paths(paths)
        self.explorer.refresh()
        self._refresh_drive_numbers()
        d = self.current_drive()
        res = self.results.get(d.path) if d else None
        self.overview.set_drive(d, res)
        self.types.set_result(res)
        self._attach_sizes()
        if self.sender() is not self.cleanup:
            self._measure_cleanup()

    # ------------------------------------------------------------------ search
    def _focus_search(self) -> None:
        self.top.search.setFocus()
        self.top.search.selectAll()

    def _do_search(self) -> None:
        q = self.top.search.text().strip().lower()
        if not q:
            self.popup.hide()
            return
        d = self.current_drive()
        res = self.results.get(d.path) if d else None
        if res is None:
            self.popup.show_results([], q, 0)
            self.popup.info.setText("Scan this drive first. Search then runs instantly on the scan index.")
        else:
            toks = q.split()
            hits = [n for name, n in res.index if toks[0] in name]
            for t in toks[1:]:
                hits = [n for n in hits if t in n.name.lower()]
            hits = [n for n in hits if n.parent is not None]
            hits.sort(key=lambda n: n.size, reverse=True)
            self.popup.show_results(hits[:60], q, len(hits))
        pos = self.top.search.mapTo(self.centralWidget(), QPoint(0, self.top.search.height() + 6))
        self.popup.move(pos)
        self.popup.raise_()

    def _search_enter(self) -> None:
        node = self.popup.current()
        if node is not None:
            self._search_chosen(node)
            self.popup.hide()
        elif self.top.search.text().strip():
            self._do_search()

    def _search_close(self) -> None:
        self.popup.hide()
        self.top.search.clearFocus()

    def _search_chosen(self, node) -> None:
        if node is None or (node.parent is None and node.is_dir is False):
            return
        self._goto(P_MAP)
        target = node if node.is_dir else node.parent
        if target is not None:
            self.explorer.navigate_to(target)
        if not node.is_dir:
            self.explorer.select_node(node)

    # ------------------------------------------------------------------ auto care, alerts
    def _tick(self) -> None:
        """Every minute: refresh drive numbers, record history, low-space alerts, scheduled cleanup."""
        self._refresh_drive_numbers()
        s = app_settings()
        for d in self.drives:
            self.history.record(d.path, d.used, d.total, d.free)
        low_now = False
        if s.value("alerts/enabled", True, bool):
            for d in self.drives:
                if self.alerts.is_low(d):
                    low_now = True
                    key = "alerts/last/" + d.path
                    if time.time() - float(s.value(key, 0) or 0) > 6 * 3600:
                        s.setValue(key, time.time())
                        msg = "%s has only %s free of %s." % (d.path, fmt_size(d.free), fmt_size(d.total))
                        self._notify("Low disk space", msg)
                        ActivityLog.log("Low space alert", msg)
        if self.stack.currentIndex() == P_ALERTS:
            self.alerts.set_drives(self.drives)
        self.overview.set_drives(self.drives, self.current_drive().path if self.current_drive() else "", set(self.results))
        if s.value("auto/enabled", False, bool) and not self._autocare_running:
            last = float(s.value("auto/last", 0) or 0)
            due = time.time() - last >= int(s.value("auto/days", 7)) * 86400
            if due or (low_now and s.value("auto/low_trigger", False, bool)
                       and time.time() - last > 3600):
                self._run_autocare(False)

    def _run_autocare(self, manual: bool) -> None:
        if self._autocare_running:
            return
        s = app_settings()
        keys = []
        if s.value("auto/user_temp", True, bool):
            keys.append("user_temp")
        if s.value("auto/app_caches", True, bool):
            keys.append("app_caches")
        empty_bin = s.value("auto/recycle", False, bool)
        if not keys and not empty_bin:
            if manual:
                inform(self, "Auto care", "Choose at least one thing to clean.")
            return
        if manual and not confirm(self, "Run Auto care now", "Clean the selected items now?",
                                  "Files are moved to the Recycle Bin." + (" The Recycle Bin will also be emptied permanently."
                                                                          if empty_bin else ""),
                                  ok_text="Run now", danger=False):
            return
        self._autocare_running = True
        self.auto.run_btn.setEnabled(False)

        def work():
            targets = [t for t in cleaner.build_cleanup_targets() if t.key in keys]
            paths = cleaner.list_children([p for t in targets for p in t.paths])
            size = sum(cleaner.measure(p)[0] for p in paths)
            worker = cleaner.TrashWorker(paths, {}, empty_bin=empty_bin)
            return worker.execute(), size, len(paths)

        th = FuncThread(work, self)
        th.done.connect(lambda r: self._autocare_done(r, manual))
        self._track(th)
        th.start()

    def _autocare_done(self, r, manual: bool) -> None:
        self._autocare_running = False
        self.auto.run_btn.setEnabled(True)
        s = app_settings()
        s.setValue("auto/last", time.time())
        if r is None:
            s.setValue("auto/last_result", "failed")
            ActivityLog.log("Auto care", "Run failed", 0, ok=False)
        else:
            res, size, n = r
            msg = "%d items moved (about %s)" % (len(res.trashed), fmt_size(size))
            s.setValue("auto/last_result", msg)
            ActivityLog.log("Auto care", msg, size, ok=True)
            if res.trashed:
                self._apply_trashed(res.trashed)
            if not manual:
                self._notify("Auto care finished", msg)
        self.auto.refresh_labels()
        self._measure_cleanup()

    # ------------------------------------------------------------------ admin
    def _relaunch_admin(self) -> None:
        if self.admin:
            inform(self, APP_NAME, "ClearSpace is already running as administrator.")
            return
        if not confirm(self, "Restart as administrator?", "Restart ClearSpace with administrator rights?",
                       "Needed to read protected system folders. Any scan results will be discarded.",
                       ok_text="Restart as administrator", danger=False):
            return
        if getattr(sys, "frozen", False):
            exe, params = sys.executable, ""
        else:
            exe, params = sys.executable, '"%s"' % os.path.abspath(sys.argv[0])
        rc = ctypes.windll.shell32.ShellExecuteW(None, "runas", exe, params, None, 1)
        if rc > 32:
            self._quit()

    # ------------------------------------------------------------------ shutdown
    def _quit(self) -> None:
        self._quitting = True
        self._shutdown()
        if self.tray is not None:
            self.tray.hide()
        QApplication.quit()

    def _shutdown(self) -> None:
        self._alert_timer.stop()
        self.perf.stop()
        self.dups.shutdown()
        self.tidy.shutdown()
        self.winspace.shutdown()
        self.boost.shutdown()
        self.health.shutdown()
        self.diagpage.shutdown()
        if self.worker is not None:
            self.worker.cancel()
            self.worker.wait(8000)
        if self.sizer is not None and self.sizer.isRunning():
            self.sizer.stop()
            self.sizer.wait(3000)
        self.perf.wait(3000)
        for th in list(self._threads):
            th.wait(3000)

    def closeEvent(self, e) -> None:
        s = app_settings()
        if (not self._quitting and self.tray is not None and s.value("auto/enabled", False, bool)
                and s.value("auto/tray", False, bool)):
            e.ignore()
            self.hide()
            self._notify(APP_NAME, "Still running in the tray for Auto care.")
            return
        self._quitting = True
        self._shutdown()
        super().closeEvent(e)
        QApplication.quit()


def main() -> int:
    multiprocessing.freeze_support()
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("ClearSpace.DiskAnalyzer")
    except (OSError, AttributeError):
        pass
    QGuiApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setOrganizationName("ClearSpace")
    app.setQuitOnLastWindowClosed(False)
    app.setFont(app_font())
    hidden = "--minimized" in sys.argv
    win = MainWindow(start_hidden=hidden)
    app.lastWindowClosed.connect(lambda: None)
    if hidden and win.tray is not None:
        pass
    else:
        win.show()
    rc = app.exec()
    return rc


if __name__ == "__main__":
    sys.exit(main())
