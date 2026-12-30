"""ClearSpace pages: Free RAM, Startup & boot, Apps & activity, Performance."""
from __future__ import annotations

import os
import platform
import time
from collections import deque
from typing import Optional

import psutil
from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import (QAbstractItemView, QButtonGroup, QCheckBox, QFrame, QHBoxLayout, QHeaderView,
                               QLineEdit, QScrollArea, QStackedWidget, QTableWidget, QTableWidgetItem,
                               QVBoxLayout, QWidget)

from charts import AnimLabel, LineChart, RingGauge, animate
from system_tools import (ActivityLog, FuncThread, boot_info, end_process, list_startup, memory_info,
                          set_startup_enabled, trim_working_sets)
from theme import CAT_COLOR, fmt_size, icon, mono_font, theme
from widgets import (PAD, AppsPage, ElidedLabel, Page, SizeBar, btn, clear_layout, confirm, inform, lbl,
                     make_card, path_icon)


def fmt_rate(v: float) -> str:
    return fmt_size(v) + "/s"


def fmt_uptime(seconds: float) -> str:
    seconds = int(seconds)
    d, rem = divmod(seconds, 86400)
    h, rem = divmod(rem, 3600)
    m = rem // 60
    return ("%dd %dh %dm" % (d, h, m)) if d else ("%dh %dm" % (h, m))


# =============================================================================== free ram
class FreeRamPage(Page):
    def __init__(self) -> None:
        super().__init__("Free RAM", "See what is using memory and release idle pages",
                         "")
        self.set_has_data(True)
        self._thread: Optional[FuncThread] = None
        self._hist: deque = deque(maxlen=90)
        row = QHBoxLayout()
        row.setSpacing(PAD)
        lc, ll = make_card()
        ll.addWidget(lbl("Memory in use", "section"))
        self.ring = RingGauge(18)
        self.ring.setMinimumHeight(190)
        ll.addWidget(self.ring, 1)
        self.detail = lbl("", "muted")
        self.detail.setAlignment(Qt.AlignCenter)
        ll.addWidget(self.detail)
        self.free_btn = btn("Free RAM now", "primary", icon("bolt", "#FFFFFF", 16))
        self.free_btn.clicked.connect(self._free)
        ll.addWidget(self.free_btn)
        self.result = lbl("", "muted", wrap=True)
        self.result.setAlignment(Qt.AlignCenter)
        ll.addWidget(self.result)
        row.addWidget(lc, 4)
        rc, rl = make_card()
        rl.addWidget(lbl("Biggest memory users", "section"))
        self.list = QVBoxLayout()
        self.list.setSpacing(8)
        rl.addLayout(self.list)
        rl.addStretch(1)
        row.addWidget(rc, 6)
        self.body_layout.addLayout(row)
        cc, cl = make_card()
        cl.addWidget(lbl("Last 90 seconds", "section"))
        self.chart = LineChart(y_fmt=lambda v: "%.0f%%" % v, x_fmt=lambda v: "now" if v >= 0 else "%ds" % v)
        self.chart.setMinimumHeight(150)
        cl.addWidget(self.chart)
        self.body_layout.addWidget(cc, 1)
        self.show_memory(memory_info())

    def show_memory(self, m: dict) -> None:
        self.ring.set_value(m["percent"] / 100.0, "%.0f%%" % m["percent"], "in use")
        self.detail.setText("%s used of %s  -  %s available" % (fmt_size(m["used"]), fmt_size(m["total"]),
                                                                  fmt_size(m["available"])))

    def on_sample(self, d: dict) -> None:
        s = d["sys"]
        self._hist.append(s["mem_pct"])
        n = len(self._hist)
        self.chart.set_series([{"name": "Memory", "color": CAT_COLOR["apps"], "xs": list(range(-n + 1, 1)),
                                "ys": list(self._hist)}], y_max=100, animate_in=False)
        if abs(self.ring.value * 100 - s["mem_pct"]) > 0.4:
            self.ring.set_value(s["mem_pct"] / 100.0, "%.0f%%" % s["mem_pct"], "in use")
        self.detail.setText("%s used of %s  -  %s available" % (
            fmt_size(s["mem_used"]), fmt_size(s["mem_total"]), fmt_size(s["mem_total"] - s["mem_used"])))
        procs = d.get("procs")
        if procs:
            agg: dict[str, int] = {}
            for p in procs:
                nm = p["name"] or "System"
                agg[nm] = agg.get(nm, 0) + p["rss"]
            top = sorted(agg.items(), key=lambda kv: kv[1], reverse=True)[:9]
            clear_layout(self.list)
            mx = top[0][1] if top else 1
            for name, rss in top:
                line = QVBoxLayout()
                line.setSpacing(3)
                h = QHBoxLayout()
                h.addWidget(lbl(name))
                h.addStretch(1)
                h.addWidget(lbl(fmt_size(rss), "mono"))
                line.addLayout(h)
                b = SizeBar(CAT_COLOR["apps"], 6)
                b.set_value(rss / mx)
                line.addWidget(b)
                self.list.addLayout(line)

    def _free(self) -> None:
        if self._thread is not None:
            return
        self.free_btn.setEnabled(False)
        self.free_btn.setText("Working...")
        self._thread = FuncThread(trim_working_sets, self)
        self._thread.done.connect(self._freed)
        self._thread.start()

    def _freed(self, res) -> None:
        self._thread = None
        self.free_btn.setEnabled(True)
        self.free_btn.setText("Free RAM now")
        if res is None:
            self.result.setText("Could not trim memory.")
            return
        freed, count = res
        self.result.setText("Released %s from %d processes. Windows reloads pages on demand, "
                            "so apps may be a little slower for a moment." % (fmt_size(freed), count))
        ActivityLog.log("Free RAM", "%d processes trimmed" % count, freed)
        self.show_memory(memory_info())


# =============================================================================== startup & boot
class StartupRow(QFrame):
    def __init__(self, item, page: "StartupPage") -> None:
        super().__init__()
        self.setObjectName("Row")
        self.setFixedHeight(58)
        self.item, self.page = item, page
        lay = QHBoxLayout(self)
        lay.setContentsMargins(12, 10, 12, 10)
        lay.setSpacing(12)
        ic = lbl("")
        ic.setFixedSize(32, 32)
        target = item.command.strip('"').split('" ')[0].split(" --")[0].split(" /")[0]
        ic.setPixmap(path_icon(target).pixmap(28, 28))
        lay.addWidget(ic)
        col = QVBoxLayout()
        col.setSpacing(2)
        col.addWidget(lbl(item.name))
        col.addWidget(ElidedLabel(item.command, Qt.ElideMiddle, "monomuted"))
        lay.addLayout(col, 1)
        lay.addWidget(lbl(item.source, "muted"))
        self.sw = QCheckBox("Enabled")
        self.sw.setChecked(item.enabled)
        self.sw.setCursor(Qt.PointingHandCursor)
        self.sw.toggled.connect(self._toggled)
        lay.addWidget(self.sw)

    def _toggled(self, on: bool) -> None:
        ok, msg = set_startup_enabled(self.item, on)
        if not ok:
            self.sw.blockSignals(True)
            self.sw.setChecked(not on)
            self.sw.blockSignals(False)
            inform(self.page, "Could not change startup item", msg, warning=True)
            return
        ActivityLog.log("Startup " + ("enabled" if on else "disabled"), self.item.name)
        self.page.update_count()


class StartupPage(Page):
    def __init__(self) -> None:
        super().__init__("Startup & boot", "Programs that launch when Windows starts",
                         "")
        self.set_has_data(True)
        self.rows: list[StartupRow] = []
        self._threads: list = []
        top = QHBoxLayout()
        top.setSpacing(PAD)
        for attr, title in (("up", "Uptime"), ("boot", "Last boot time"), ("count", "Startup items enabled")):
            c, cl = make_card()
            cl.addWidget(lbl(title, "muted"))
            big = lbl("...", "big")
            setattr(self, attr, big)
            cl.addWidget(big)
            top.addWidget(c, 1)
        self.body_layout.addLayout(top)
        bar = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search startup items...")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._filter)
        bar.addWidget(self.search, 1)
        rf = btn("Refresh", "", icon("refresh", theme.hex("text"), 16))
        rf.clicked.connect(self.reload)
        bar.addWidget(rf)
        self.body_layout.addLayout(bar)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        host = QWidget()
        host.setObjectName("PageInner")
        self.rows_layout = QVBoxLayout(host)
        self.rows_layout.setContentsMargins(0, 0, 4, 0)
        self.rows_layout.setSpacing(8)
        self.rows_layout.addStretch(1)
        self.scroll.setWidget(host)
        self.body_layout.addWidget(self.scroll, 1)
        self.note = lbl("Disabling an entry only stops it launching at sign-in. Nothing is uninstalled.", "muted")
        self.body_layout.addWidget(self.note)

    def reload(self) -> None:
        t = FuncThread(list_startup, self)
        t.done.connect(self._items)
        self._threads.append(t)
        t.start()
        b = FuncThread(boot_info, self)
        b.done.connect(self._boot)
        self._threads.append(b)
        b.start()

    def _boot(self, info) -> None:
        if not info:
            return
        up = time.time() - info["boot_time"]
        self.up.setText(fmt_uptime(up))
        ms = info.get("boot_ms")
        self.boot.setText("%.1f s" % (ms / 1000.0) if ms else "needs admin")

    def _items(self, items) -> None:
        self.rows = []
        host = QWidget()
        host.setObjectName("PageInner")
        lay = QVBoxLayout(host)
        lay.setContentsMargins(0, 0, 4, 0)
        lay.setSpacing(8)
        for it in sorted(items or [], key=lambda i: (not i.enabled, i.name.lower())):
            row = StartupRow(it, self)
            self.rows.append(row)
            lay.addWidget(row)
        lay.addStretch(1)
        self.scroll.setWidget(host)
        self.update_count()
        self._filter()

    def update_count(self) -> None:
        self.count.setText("%d of %d" % (sum(1 for r in self.rows if r.sw.isChecked()), len(self.rows)))

    def _filter(self, *_a) -> None:
        q = self.search.text().strip().lower()
        for r in self.rows:
            r.setVisible(not q or q in r.item.name.lower() or q in r.item.command.lower())


# =============================================================================== apps & activity
class ProcessView(QWidget):
    COLS = ["Name", "Instances", "CPU", "Memory", "Disk I/O"]

    def __init__(self) -> None:
        super().__init__()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(PAD)
        bar = QHBoxLayout()
        bar.setSpacing(8)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search running apps...")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._render)
        bar.addWidget(self.search, 1)
        self.end_btn = btn("End task", "danger", icon("stop", "#FFFFFF", 16))
        self.end_btn.clicked.connect(self._end)
        self.end_btn.setEnabled(False)
        bar.addWidget(self.end_btn)
        lay.addLayout(bar)
        card, cl = make_card(0, 0)
        self.table = QTableWidget(0, len(self.COLS))
        self.table.setWordWrap(False)
        self.table.setHorizontalHeaderLabels(self.COLS)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(34)
        self.table.setShowGrid(False)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        hh = self.table.horizontalHeader()
        hh.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        hh.setSectionsClickable(True)
        hh.setSectionResizeMode(0, QHeaderView.Stretch)
        for c, w in ((1, 90), (2, 80), (3, 110), (4, 110)):
            hh.setSectionResizeMode(c, QHeaderView.Fixed)
            self.table.setColumnWidth(c, w)
        hh.sectionClicked.connect(self._sort)
        self.table.itemSelectionChanged.connect(lambda: self.end_btn.setEnabled(bool(self.table.selectedItems())))
        cl.addWidget(self.table)
        lay.addWidget(card, 1)
        self.footer = lbl("", "muted")
        lay.addWidget(self.footer)
        self._groups: list[dict] = []
        self._sort_col, self._desc = 3, True
        self._sel_name = ""

    def update_procs(self, procs: list[dict]) -> None:
        agg: dict[str, dict] = {}
        for p in procs:
            g = agg.setdefault(p["name"] or "System", {"name": p["name"] or "System", "n": 0, "cpu": 0.0, "rss": 0, "io": 0.0,
                                           "pids": [], "exe": p["exe"]})
            g["n"] += 1
            g["cpu"] += p["cpu"]
            g["rss"] += p["rss"]
            g["io"] += p["io"]
            g["pids"].append(p["pid"])
            if not g["exe"]:
                g["exe"] = p["exe"]
        self._groups = list(agg.values())
        self._render()

    def _sort(self, col: int) -> None:
        if col == self._sort_col:
            self._desc = not self._desc
        else:
            self._sort_col, self._desc = col, col != 0
        self._render()

    def _render(self, *_a) -> None:
        key = {0: lambda g: g["name"].lower(), 1: lambda g: g["n"], 2: lambda g: g["cpu"],
               3: lambda g: g["rss"], 4: lambda g: g["io"]}[self._sort_col]
        q = self.search.text().strip().lower()
        rows = [g for g in self._groups if not q or q in g["name"].lower()]
        rows.sort(key=key, reverse=self._desc)
        sel = self._selected_group()
        sel_name = sel["name"] if sel else self._sel_name
        self.table.setUpdatesEnabled(False)
        self.table.blockSignals(True)
        self.table.setRowCount(len(rows))
        for i, g in enumerate(rows):
            self._set(i, 0, g["name"], Qt.AlignLeft)
            self._set(i, 1, str(g["n"]), Qt.AlignRight)
            self._set(i, 2, "%.1f%%" % g["cpu"], Qt.AlignRight)
            self._set(i, 3, fmt_size(g["rss"]), Qt.AlignRight)
            self._set(i, 4, fmt_size(g["io"]) + "/s" if g["io"] >= 1024 else "-", Qt.AlignRight)
            if g["name"] == sel_name:
                self.table.selectRow(i)
        self.table.blockSignals(False)
        self.table.setUpdatesEnabled(True)
        self._shown = rows
        self.end_btn.setEnabled(bool(self.table.selectionModel().selectedRows()))
        self.footer.setText("%d apps  -  %s in use" % (len(rows), fmt_size(sum(g["rss"] for g in rows))))

    def _set(self, r: int, c: int, text: str, align) -> None:
        it = self.table.item(r, c)
        if it is None:
            it = QTableWidgetItem()
            self.table.setItem(r, c, it)
        it.setText(text)
        it.setTextAlignment(align | Qt.AlignVCenter)

    def _selected_group(self) -> Optional[dict]:
        rows = self.table.selectionModel().selectedRows() if self.table.selectionModel() else []
        if rows and hasattr(self, "_shown") and 0 <= rows[0].row() < len(self._shown):
            return self._shown[rows[0].row()]
        return None

    def _end(self) -> None:
        g = self._selected_group()
        if g is None:
            return
        if not confirm(self, "End task", "End \"%s\" (%d process%s)?" % (g["name"], g["n"], "" if g["n"] == 1 else "es"),
                       "Unsaved work in this app will be lost.", ok_text="End task"):
            return
        failed = ""
        for pid in g["pids"]:
            ok, msg = end_process(pid)
            if not ok:
                failed = msg
        ActivityLog.log("End task", g["name"], 0, ok=not failed)
        if failed:
            inform(self, "Could not end task", failed, warning=True)


class ActivityPage(Page):
    def __init__(self, installed: AppsPage) -> None:
        super().__init__("Apps & activity", "What is running now, and what is installed", "")
        self.set_has_data(True)
        bar = QHBoxLayout()
        self.group = QButtonGroup(self)
        self.group.setExclusive(True)
        for i, name in enumerate(("Running", "Installed")):
            b = btn(name, "pill")
            b.setCheckable(True)
            b.setChecked(i == 0)
            self.group.addButton(b, i)
            bar.addWidget(b)
        bar.addStretch(1)
        self.body_layout.addLayout(bar)
        self.stack = QStackedWidget()
        self.running = ProcessView()
        self.installed = installed
        installed.title.hide()
        installed.subtitle.hide()
        self.stack.addWidget(self.running)
        self.stack.addWidget(installed)
        self.body_layout.addWidget(self.stack, 1)
        self.group.idClicked.connect(self.stack.setCurrentIndex)

    def on_sample(self, d: dict) -> None:
        if d.get("procs") and self.stack.currentIndex() == 0:
            self.running.update_procs(d["procs"])


# =============================================================================== performance
class PerfCard(QFrame):
    def __init__(self, title: str, series: list[tuple[str, str]], y_fmt, y_max: Optional[float] = None) -> None:
        super().__init__()
        self.setObjectName("Card")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(PAD, 12, PAD, 12)
        lay.setSpacing(6)
        head = QHBoxLayout()
        head.addWidget(lbl(title, "section"))
        head.addStretch(1)
        self.value = lbl("", "mono")
        head.addWidget(self.value)
        lay.addLayout(head)
        self.chart = LineChart(y_fmt=y_fmt, x_fmt=lambda v: "now" if v >= 0 else "%ds" % v)
        self.chart.setMinimumHeight(110)
        lay.addWidget(self.chart, 1)
        self.names = series
        self.y_max = y_max
        self.hist = [deque(maxlen=90) for _ in series]

    def push(self, values: list[float], label: str) -> None:
        for h, v in zip(self.hist, values):
            h.append(v)
        n = len(self.hist[0])
        xs = list(range(-n + 1, 1))
        ymax = self.y_max
        if ymax is None:
            peak = max(max(h) for h in self.hist)
            ymax = max(peak * 1.25, 1024 * 100)
        self.chart.set_series([{"name": nm, "color": col, "xs": xs, "ys": list(h)}
                               for (nm, col), h in zip(self.names, self.hist)], y_max=ymax, animate_in=False)
        self.value.setText(label)


class PerformancePage(Page):
    def __init__(self) -> None:
        super().__init__("Performance", "Live CPU, memory, disk and network", "")
        self.set_has_data(True)
        info = QHBoxLayout()
        info.setSpacing(PAD)
        vm = psutil.virtual_memory()
        for title, val in (("Processor", platform.processor().split(",")[0][:38] or "CPU"),
                           ("Cores / threads", "%s / %s" % (psutil.cpu_count(logical=False), psutil.cpu_count())),
                           ("Installed RAM", fmt_size(vm.total)),
                           ("System", "%s %s" % (platform.system(), platform.release()))):
            c, cl = make_card(12, 2)
            cl.addWidget(lbl(title, "muted"))
            cl.addWidget(ElidedLabel(val, Qt.ElideRight))
            info.addWidget(c, 1)
        self.body_layout.addLayout(info)
        grid = QHBoxLayout()
        grid.setSpacing(PAD)
        left = QVBoxLayout()
        left.setSpacing(PAD)
        right = QVBoxLayout()
        right.setSpacing(PAD)
        pct = lambda v: "%.0f%%" % v
        self.cpu = PerfCard("CPU", [("CPU", CAT_COLOR["apps"])], pct, 100)
        self.mem = PerfCard("Memory", [("Memory", CAT_COLOR["image"])], pct, 100)
        self.disk = PerfCard("Disk", [("Read", CAT_COLOR["docs"]), ("Write", CAT_COLOR["cache"])], fmt_rate)
        self.net = PerfCard("Network", [("Download", CAT_COLOR["other"]), ("Upload", CAT_COLOR["video"])], fmt_rate)
        left.addWidget(self.cpu)
        left.addWidget(self.disk)
        right.addWidget(self.mem)
        right.addWidget(self.net)
        grid.addLayout(left, 1)
        grid.addLayout(right, 1)
        self.body_layout.addLayout(grid, 1)
        cc, cl = make_card(12, 6)
        cl.addWidget(lbl("Per-core load", "section"))
        self.cores_layout = QHBoxLayout()
        self.cores_layout.setSpacing(6)
        self.core_bars: list = []
        cl.addLayout(self.cores_layout)
        self.body_layout.addWidget(cc)

    def on_sample(self, d: dict) -> None:
        s = d["sys"]
        self.cpu.push([s["cpu"]], "%.0f%%" % s["cpu"])
        self.mem.push([s["mem_pct"]], "%.0f%%  (%s)" % (s["mem_pct"], fmt_size(s["mem_used"])))
        self.disk.push([s["disk_read"], s["disk_write"]], "R %s   W %s" % (fmt_rate(s["disk_read"]), fmt_rate(s["disk_write"])))
        self.net.push([s["net_down"], s["net_up"]], "down %s   up %s" % (fmt_rate(s["net_down"]), fmt_rate(s["net_up"])))
        cores = s["cores"]
        if len(self.core_bars) != len(cores):
            clear_layout(self.cores_layout)
            self.core_bars = []
            for i in range(len(cores)):
                col = QVBoxLayout()
                col.setSpacing(3)
                b = SizeBar(CAT_COLOR["apps"], 8)
                col.addWidget(b)
                col.addWidget(lbl(str(i), "muted"))
                self.cores_layout.addLayout(col)
                self.core_bars.append(b)
        for b, v in zip(self.core_bars, cores):
            b.set_value(v / 100.0, CAT_COLOR["apps"] if v < 85 else theme.hex("danger"))
