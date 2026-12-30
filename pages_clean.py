"""ClearSpace pages: File types, Duplicates, Safety & activity."""
from __future__ import annotations

import datetime
import os
import subprocess
from typing import Optional

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QFrame, QHBoxLayout, QHeaderView, QLineEdit,
                               QProgressBar, QTableWidget, QTableWidgetItem, QTreeWidget, QTreeWidgetItem,
                               QVBoxLayout, QWidget)

import cleaner
from app_detector import EXT_CATEGORY
from charts import AnimLabel, DonutChart
from scanner import ScanResult
from system_tools import ActivityLog, DupWorker
from theme import CAT_COLOR, CAT_LABEL, CATEGORIES, fmt_count, fmt_size, icon, mono_font, theme
from widgets import (PAD, ElidedLabel, Page, SizeBar, _fmt_pct, btn, clear_layout, confirm, dot_icon, inform,
                     lbl, make_card, trash_with_progress)


# =============================================================================== file types
class FileTypesPage(Page):
    def __init__(self) -> None:
        super().__init__("File types", "What kinds of files fill this drive",
                         "Scan this drive to see a breakdown by file type and extension.")
        self._res: Optional[ScanResult] = None
        row = QHBoxLayout()
        row.setSpacing(PAD)
        lc, ll = make_card()
        ll.addWidget(lbl("By category", "section"))
        self.donut = DonutChart()
        self.donut.hovered.connect(self._on_hover)
        ll.addWidget(self.donut, 1)
        self.legend = QVBoxLayout()
        self.legend.setSpacing(6)
        ll.addLayout(self.legend)
        row.addWidget(lc, 4)
        rc, rl = make_card()
        head = QHBoxLayout()
        head.addWidget(lbl("Top extensions", "section"))
        head.addStretch(1)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Filter extensions...")
        self.search.setClearButtonEnabled(True)
        self.search.setMaximumWidth(220)
        self.search.textChanged.connect(self._fill_ext)
        head.addWidget(self.search)
        rl.addLayout(head)
        self.table = QTableWidget(0, 5)
        self.table.setWordWrap(False)
        self.table.setHorizontalHeaderLabels(["Extension", "Category", "Files", "Size", ""])
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(36)
        self.table.setShowGrid(False)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionMode(QAbstractItemView.NoSelection)
        hh = self.table.horizontalHeader()
        hh.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        hh.setSectionResizeMode(0, QHeaderView.Fixed)
        hh.setSectionResizeMode(1, QHeaderView.Stretch)
        for c, w in ((0, 110), (2, 90), (3, 100), (4, 160)):
            self.table.setColumnWidth(c, w)
            if c != 0:
                hh.setSectionResizeMode(c, QHeaderView.Fixed)
        rl.addWidget(self.table, 1)
        row.addWidget(rc, 6)
        self.body_layout.addLayout(row, 1)

    def set_result(self, res: Optional[ScanResult]) -> None:
        self._res = res
        self.set_has_data(res is not None)
        if res is None:
            return
        segs = [(k, l, res.cat_totals.get(k, 0), c) for k, l, c in CATEGORIES]
        total = sum(s[2] for s in segs)
        self.donut.set_segments(segs, fmt_size(total), "%s files" % fmt_count(res.files))
        clear_layout(self.legend)
        for k, l, v, c in sorted(segs, key=lambda s: s[2], reverse=True):
            line = QHBoxLayout()
            d = lbl("")
            d.setPixmap(dot_icon(c, 12).pixmap(12, 12))
            line.addWidget(d)
            line.addWidget(lbl(l))
            line.addStretch(1)
            line.addWidget(lbl("%s  %s" % (fmt_size(v), _fmt_pct(100 * v / total if total else 0)), "mono"))
            self.legend.addLayout(line)
        self._fill_ext()

    def _on_hover(self, key: str) -> None:
        pass

    def _fill_ext(self, *_a) -> None:
        res = self._res
        if res is None:
            return
        q = self.search.text().strip().lower().lstrip(".")
        items = sorted(res.ext_stats.items(), key=lambda kv: kv[1][0], reverse=True)
        if q:
            items = [kv for kv in items if q in kv[0]]
        items = items[:60]
        mx = max([kv[1][0] for kv in items] + [1])
        self.table.setUpdatesEnabled(False)
        self.table.setRowCount(len(items))
        for r, (ext, (size, count)) in enumerate(items):
            cat = EXT_CATEGORY.get(ext, "other")
            it = QTableWidgetItem(ext)
            it.setFont(mono_font(12))
            self.table.setItem(r, 0, it)
            ci = QTableWidgetItem(CAT_LABEL[cat])
            ci.setIcon(dot_icon(CAT_COLOR[cat], 12))
            self.table.setItem(r, 1, ci)
            cn = QTableWidgetItem(fmt_count(count))
            cn.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
            self.table.setItem(r, 2, cn)
            sz = QTableWidgetItem(fmt_size(size))
            sz.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
            self.table.setItem(r, 3, sz)
            holder = QWidget()
            hl = QHBoxLayout(holder)
            hl.setContentsMargins(8, 0, 8, 0)
            bar = SizeBar(CAT_COLOR[cat], 8)
            bar.set_value(size / mx)
            hl.addWidget(bar)
            self.table.setCellWidget(r, 4, holder)
        self.table.setUpdatesEnabled(True)


# =============================================================================== duplicates
class DuplicatesPage(Page):
    data_changed = Signal(list)

    def __init__(self) -> None:
        super().__init__("Duplicates", "Identical files wasting space (verified by content, not name)",
                         "Scan this drive first. ClearSpace then compares your larger files by content.")
        self._res: Optional[ScanResult] = None
        self._worker: Optional[DupWorker] = None
        self._groups: list = []
        bar = QHBoxLayout()
        bar.setSpacing(8)
        self.min_box = QComboBox()
        for label, v in (("Files 1 MB+", 1 << 20), ("Files 10 MB+", 10 << 20), ("Files 100 MB+", 100 << 20)):
            self.min_box.addItem(label, v)
        bar.addWidget(self.min_box)
        self.find_btn = btn("Find duplicates", "primary", icon("search", "#FFFFFF", 16))
        self.find_btn.clicked.connect(self._find)
        bar.addWidget(self.find_btn)
        self.prog = QProgressBar()
        self.prog.setTextVisible(False)
        self.prog.setRange(0, 1000)
        self.prog.hide()
        bar.addWidget(self.prog, 1)
        self.stage = lbl("", "muted")
        bar.addWidget(self.stage)
        bar.addStretch(1)
        self.auto_btn = btn("Select extras", "", icon("check", theme.hex("text"), 16),
                            "In every group keep the oldest copy and tick the rest")
        self.auto_btn.clicked.connect(self._auto_select)
        self.trash_btn = btn("Move selected to Recycle Bin", "danger", icon("trash", "#FFFFFF", 16))
        self.trash_btn.clicked.connect(self._trash)
        bar.addWidget(self.auto_btn)
        bar.addWidget(self.trash_btn)
        self.body_layout.addLayout(bar)
        card, cl = make_card(0, 0)
        self.tree = QTreeWidget()
        self.tree.setColumnCount(3)
        self.tree.setHeaderLabels(["File", "Size", "Modified"])
        self.tree.setRootIsDecorated(True)
        self.tree.setUniformRowHeights(True)
        self.tree.setIndentation(18)
        self.tree.header().setSectionResizeMode(0, QHeaderView.Stretch)
        self.tree.header().setSectionResizeMode(1, QHeaderView.Fixed)
        self.tree.header().setSectionResizeMode(2, QHeaderView.Fixed)
        self.tree.setColumnWidth(1, 100)
        self.tree.setColumnWidth(2, 150)
        self.tree.setStyleSheet("QTreeWidget{background:transparent;border:none;}"
                                "QTreeWidget::item{padding:5px 4px;}")
        self.tree.itemChanged.connect(self._update_summary)
        cl.addWidget(self.tree)
        self.body_layout.addWidget(card, 1)
        self.summary = lbl("", "muted")
        self.body_layout.addWidget(self.summary)
        self._busy = False
        self._update_buttons()

    def set_result(self, res: Optional[ScanResult]) -> None:
        self._res = res
        self.set_has_data(res is not None)
        self.tree.clear()
        self._groups = []
        self.summary.setText("")
        self._update_buttons()

    def _update_buttons(self) -> None:
        self.find_btn.setEnabled(self._res is not None and not self._busy)
        self.auto_btn.setEnabled(bool(self._groups))
        self.trash_btn.setEnabled(bool(self._checked_paths()))

    def _find(self) -> None:
        if self._res is None or self._busy:
            return
        lim = self.min_box.currentData()
        files = []
        for _name, node in self._res.index:
            if node.is_dir or node.size < lim or node.category in ("system", "apps"):
                continue
            files.append((node.path, node.size))
        if len(files) < 2:
            inform(self, "Duplicates", "No candidate files of that size were found.")
            return
        self._busy = True
        self.tree.clear()
        self.prog.show()
        self.prog.setValue(0)
        self._update_buttons()
        self._worker = DupWorker(files, self)
        self._worker.progress.connect(self._on_progress)
        self._worker.finished_dups.connect(self._on_done)
        self._worker.start()

    def _on_progress(self, done: int, total: int, stage: str) -> None:
        self.prog.setValue(int(1000 * done / total) if total else 0)
        self.stage.setText(stage)

    def _on_done(self, groups: list) -> None:
        self._busy = False
        self.prog.hide()
        self.stage.setText("")
        if self._worker is not None:
            self._worker.deleteLater()
            self._worker = None
        self._groups = groups
        self.tree.blockSignals(True)
        self.tree.setUpdatesEnabled(False)
        for size, paths in groups[:500]:
            infos = []
            for p in paths:
                try:
                    infos.append((os.stat(p).st_mtime, p))
                except OSError:
                    continue
            infos.sort()
            if len(infos) < 2:
                continue
            top = QTreeWidgetItem(self.tree, ["%s  x %d copies" % (os.path.basename(infos[0][1]), len(infos)),
                                              fmt_size(size), "wastes %s" % fmt_size(size * (len(infos) - 1))])
            top.setIcon(0, icon("copy", theme.hex("accent"), 18))
            for mt, p in infos:
                ch = QTreeWidgetItem(top, [p, fmt_size(size), datetime.datetime.fromtimestamp(mt).strftime("%Y-%m-%d %H:%M")])
                ch.setFlags(ch.flags() | Qt.ItemIsUserCheckable)
                ch.setCheckState(0, Qt.Unchecked)
                ch.setData(0, Qt.UserRole, size)
                ch.setFont(0, mono_font(12))
        self.tree.setUpdatesEnabled(True)
        self.tree.blockSignals(False)
        waste = sum(s * (len(p) - 1) for s, p in groups)
        self.summary.setText("%d duplicate groups  -  %s reclaimable" % (len(groups), fmt_size(waste))
                             if groups else "No duplicates found.")
        ActivityLog.log("Duplicate search", "%d groups, %s reclaimable" % (len(groups), fmt_size(waste)))
        self._update_buttons()

    def _auto_select(self) -> None:
        self.tree.blockSignals(True)
        for i in range(self.tree.topLevelItemCount()):
            g = self.tree.topLevelItem(i)
            for j in range(g.childCount()):
                g.child(j).setCheckState(0, Qt.Unchecked if j == 0 else Qt.Checked)
        self.tree.blockSignals(False)
        self.tree.expandAll()
        self._update_summary()

    def _checked_paths(self) -> list[tuple[str, int]]:
        out = []
        for i in range(self.tree.topLevelItemCount()):
            g = self.tree.topLevelItem(i)
            for j in range(g.childCount()):
                c = g.child(j)
                if c.checkState(0) == Qt.Checked:
                    out.append((c.text(0), int(c.data(0, Qt.UserRole) or 0)))
        return out

    def _update_summary(self, *_a) -> None:
        sel = self._checked_paths()
        if sel:
            self.summary.setText("%d selected  -  %s" % (len(sel), fmt_size(sum(s for _, s in sel))))
        self._update_buttons()

    def _trash(self) -> None:
        sel = self._checked_paths()
        if not sel:
            return
        for i in range(self.tree.topLevelItemCount()):
            g = self.tree.topLevelItem(i)
            if g.childCount() and all(g.child(j).checkState(0) == Qt.Checked for j in range(g.childCount())):
                inform(self, "Keep one copy", "Every copy in the group \"%s\" is selected." % g.text(0).split("  x ")[0],
                       "Untick at least one copy per group so no file is lost.", warning=True)
                return
        size = sum(s for _, s in sel)
        if not confirm(self, "Move duplicates", "Move %d duplicate file%s (%s) to Recycle Bin?" % (
                len(sel), "" if len(sel) == 1 else "s", fmt_size(size))):
            return
        paths = [p for p, _ in sel]

        def done(res: cleaner.TrashResult) -> None:
            if res.trashed:
                gone = set(res.trashed)
                for i in reversed(range(self.tree.topLevelItemCount())):
                    g = self.tree.topLevelItem(i)
                    for j in reversed(range(g.childCount())):
                        if os.path.abspath(g.child(j).text(0)) in gone:
                            g.removeChild(g.child(j))
                    if g.childCount() < 2:
                        self.tree.takeTopLevelItem(i)
                self.data_changed.emit(res.trashed)
            if res.failed:
                inform(self, "Some files could not be moved", "%d failed." % len(res.failed), res.failed[0][1], warning=True)
            self._update_summary()

        trash_with_progress(self, paths, dict(sel), done, label="Moving duplicates...")

    def shutdown(self) -> None:
        if self._worker is not None:
            self._worker.cancel()
            self._worker.wait(3000)


# =============================================================================== safety & activity
class SafetyPage(Page):
    def __init__(self) -> None:
        super().__init__("Safety & activity", "Everything ClearSpace does is logged on this PC only",
                         "")
        self.set_has_data(True)
        top = QHBoxLayout()
        top.setSpacing(PAD)
        c1, l1 = make_card()
        l1.addWidget(lbl("Moved to Recycle Bin", "muted"))
        self.stat_bytes = AnimLabel("0 B", "big")
        l1.addWidget(self.stat_bytes)
        self.stat_items = lbl("", "muted")
        l1.addWidget(self.stat_items)
        top.addWidget(c1, 1)
        c2, l2 = make_card()
        l2.addWidget(lbl("Protected locations (never removable)", "section"))
        for t in ("Drive roots, Windows, Program Files, ProgramData, Users and profile folders",
                  "System Volume Information, $Recycle.Bin, boot and .sys files",
                  "AppData root folders. Only caches inside them are cleaned"):
            l2.addWidget(lbl("-  " + t, "muted", wrap=True))
        top.addWidget(c2, 2)
        c3, l3 = make_card()
        l3.addWidget(lbl("Safety rules", "section"))
        for t in ("Deletes go through the Recycle Bin, so they can be restored",
                  "Every removal asks for confirmation with item count and size",
                  "No telemetry: nothing leaves this PC"):
            l3.addWidget(lbl("-  " + t, "muted", wrap=True))
        top.addWidget(c3, 2)
        self.body_layout.addLayout(top)
        bar = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search activity...")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self.refresh)
        bar.addWidget(self.search, 1)
        rb = btn("Open Recycle Bin", "", icon("trash", theme.hex("text"), 16))
        rb.clicked.connect(lambda: subprocess.Popen("explorer shell:RecycleBinFolder"))
        bar.addWidget(rb)
        cl = btn("Clear log", "", icon("refresh", theme.hex("text"), 16))
        cl.clicked.connect(self._clear)
        bar.addWidget(cl)
        self.body_layout.addLayout(bar)
        card, cl_ = make_card(0, 0)
        self.table = QTableWidget(0, 4)
        self.table.setWordWrap(False)
        self.table.setTextElideMode(Qt.ElideMiddle)
        self.table.setHorizontalHeaderLabels(["When", "Action", "Details", "Size"])
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(34)
        self.table.setShowGrid(False)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        hh = self.table.horizontalHeader()
        hh.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        hh.setSectionResizeMode(2, QHeaderView.Stretch)
        for c, w in ((0, 150), (1, 170), (3, 100)):
            hh.setSectionResizeMode(c, QHeaderView.Fixed)
            self.table.setColumnWidth(c, w)
        cl_.addWidget(self.table)
        self.body_layout.addWidget(card, 1)

    def refresh(self, *_a) -> None:
        recs = ActivityLog.read(1000)
        trashed = [r for r in recs if r["action"].startswith("Recycle") and r.get("ok")]
        self.stat_bytes.set_value(sum(r.get("bytes", 0) for r in trashed))
        self.stat_items.setText("%d actions logged" % len(recs))
        q = self.search.text().strip().lower()
        if q:
            recs = [r for r in recs if q in (r["action"] + " " + r["detail"]).lower()]
        recs = recs[:400]
        self.table.setUpdatesEnabled(False)
        self.table.setRowCount(len(recs))
        for i, r in enumerate(recs):
            self.table.setItem(i, 0, QTableWidgetItem(datetime.datetime.fromtimestamp(r["t"]).strftime("%Y-%m-%d %H:%M:%S")))
            a = QTableWidgetItem(r["action"] + ("" if r.get("ok", True) else "  (failed)"))
            self.table.setItem(i, 1, a)
            d = QTableWidgetItem(r["detail"])
            d.setToolTip(r["detail"])
            self.table.setItem(i, 2, d)
            s = QTableWidgetItem(fmt_size(r["bytes"]) if r.get("bytes") else "")
            s.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
            self.table.setItem(i, 3, s)
        self.table.setUpdatesEnabled(True)

    def _clear(self) -> None:
        if confirm(self, "Clear activity log", "Delete the local activity log?",
                   "Files you moved to the Recycle Bin are not affected.", ok_text="Clear log"):
            try:
                os.remove(ActivityLog.path)
            except OSError:
                pass
            self.refresh()
