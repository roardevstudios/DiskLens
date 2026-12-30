"""ClearSpace page: Old files and empty folders (reviewed, then moved to the Recycle Bin)."""
from __future__ import annotations

import datetime
import os
import time
from typing import Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QAbstractItemView, QButtonGroup, QComboBox, QHBoxLayout, QHeaderView, QTableWidget,
                               QTableWidgetItem)

import cleaner
from scanner import Node, ScanResult
from system_tools import FuncThread
from theme import fmt_size, icon, theme
from widgets import PAD, Page, btn, confirm, inform, lbl, make_card, trash_with_progress

MAX_ROWS = 600
SKIP_CATEGORIES = ("system", "apps")


def collect_old_files(root: Node, min_size: int, cutoff: float) -> list[tuple[str, int, float]]:
    """Walk the tree (files of 1 MB+), stat candidates, return (path, size, mtime) older than cutoff."""
    out: list[tuple[str, int, float]] = []
    stack = [(root, root.name)]
    cand: list[tuple[str, int]] = []
    while stack:
        node, path = stack.pop()
        for ch in node.children:
            p = os.path.join(path, ch.name)
            if ch.is_dir:
                if ch.category in SKIP_CATEGORIES and ch.parent is not root:
                    continue
                stack.append((ch, p))
            elif ch.size >= min_size and ch.category not in SKIP_CATEGORIES:
                cand.append((p, ch.size))
    cand.sort(key=lambda t: t[1], reverse=True)
    for p, size in cand:
        if cleaner.protection_reason(p):
            continue
        try:
            m = os.stat(p).st_mtime
        except OSError:
            continue
        if m < cutoff:
            out.append((p, size, m))
            if len(out) >= MAX_ROWS:
                break
    return out


def collect_empty_dirs(root: Node) -> list[str]:
    """Folders that the scan saw as empty, re-verified on disk."""
    found: list[str] = []
    stack = [(root, root.name)]
    while stack:
        node, path = stack.pop()
        for ch in node.children:
            if not ch.is_dir:
                continue
            p = os.path.join(path, ch.name)
            if ch.file_count == 0 and not ch.children:
                found.append(p)
            else:
                stack.append((ch, p))
    out = []
    for p in found:
        if cleaner.protection_reason(p):
            continue
        try:
            if not os.listdir(p):
                out.append(p)
        except OSError:
            continue
        if len(out) >= 5000:
            break
    return out


class TidyPage(Page):
    data_changed = Signal(list)

    def __init__(self) -> None:
        super().__init__("Old files & empty folders", "Stale big files and folders with nothing in them",
                         "Scan this drive to find old files and empty folders.")
        self.res: Optional[ScanResult] = None
        self._thread: Optional[FuncThread] = None
        self._rows: list[tuple[str, int]] = []
        self.mode = 0
        top = QHBoxLayout()
        top.setSpacing(8)
        self.group = QButtonGroup(self)
        self.group.setExclusive(True)
        for i, name in enumerate(("Old files", "Empty folders")):
            b = btn(name, "pill")
            b.setCheckable(True)
            b.setChecked(i == 0)
            self.group.addButton(b, i)
            top.addWidget(b)
        self.group.idClicked.connect(self._set_mode)
        self.age = QComboBox()
        for name, days in (("Not changed in 6 months", 182), ("Not changed in 1 year", 365),
                           ("Not changed in 2 years", 730)):
            self.age.addItem(name, days)
        self.age.setCurrentIndex(1)
        self.minsize = QComboBox()
        for name, mb in (("1 MB or larger", 1), ("50 MB or larger", 50), ("500 MB or larger", 500)):
            self.minsize.addItem(name, mb)
        top.addWidget(self.age)
        top.addWidget(self.minsize)
        top.addStretch(1)
        self.find = btn("Find", "primary", icon("search", "#FFFFFF", 16))
        self.find.clicked.connect(self._find)
        top.addWidget(self.find)
        self.sel_all = btn("Select all", "")
        self.sel_all.clicked.connect(lambda: self._check_all(True))
        top.addWidget(self.sel_all)
        self.trash = btn("Move selected to Recycle Bin", "danger", icon("trash", "#FFFFFF", 16))
        self.trash.clicked.connect(self._trash)
        top.addWidget(self.trash)
        self.body_layout.addLayout(top)
        card, cl = make_card(0, 0)
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["", "Path", "Last changed", "Size"])
        self.table.setWordWrap(False)
        self.table.setTextElideMode(Qt.ElideMiddle)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(34)
        self.table.setShowGrid(False)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        hh = self.table.horizontalHeader()
        hh.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        hh.setSectionResizeMode(0, QHeaderView.Fixed)
        hh.setSectionResizeMode(1, QHeaderView.Stretch)
        hh.setSectionResizeMode(2, QHeaderView.Fixed)
        hh.setSectionResizeMode(3, QHeaderView.Fixed)
        self.table.setColumnWidth(0, 40)
        self.table.setColumnWidth(2, 140)
        self.table.setColumnWidth(3, 110)
        self.table.itemChanged.connect(lambda _i: self._update_footer())
        cl.addWidget(self.table)
        self.body_layout.addWidget(card, 1)
        self.footer = lbl("", "muted")
        self.body_layout.addWidget(self.footer)
        self._set_mode(0)

    # ------------------------------------------------------------------ data
    def set_result(self, res: Optional[ScanResult]) -> None:
        self.res = res
        self.set_has_data(res is not None)
        self._fill([], 0)
        self.footer.setText("Press Find to look through the last scan." if res else "")

    def shutdown(self) -> None:
        if self._thread is not None:
            self._thread.wait(5000)

    def _set_mode(self, i: int) -> None:
        self.mode = i
        self.age.setVisible(i == 0)
        self.minsize.setVisible(i == 0)
        self.table.setHorizontalHeaderLabels(["", "Path", "Last changed" if i == 0 else "", "Size" if i == 0 else ""])
        self._fill([], 0)
        self.footer.setText("Press Find to look through the last scan." if self.res else "")

    def _find(self) -> None:
        if self.res is None or self._thread is not None:
            return
        self.find.setEnabled(False)
        self.find.setText("Searching...")
        root = self.res.root
        if self.mode == 0:
            cutoff = time.time() - int(self.age.currentData()) * 86400
            min_size = int(self.minsize.currentData()) * 1024 * 1024
            fn = lambda: collect_old_files(root, min_size, cutoff)
        else:
            fn = lambda: [(p, 0, 0.0) for p in collect_empty_dirs(root)]
        self._thread = FuncThread(fn, self)
        self._thread.done.connect(self._found)
        self._thread.start()

    def _found(self, rows) -> None:
        self._thread = None
        self.find.setEnabled(True)
        self.find.setText("Find")
        rows = rows or []
        self._fill(rows, self.mode)
        if not rows:
            self.footer.setText("Nothing found." if self.mode == 0 else "No empty folders found.")

    def _fill(self, rows: list, mode: int) -> None:
        self.table.blockSignals(True)
        self.table.setRowCount(len(rows))
        for r, (path, size, mtime) in enumerate(rows):
            chk = QTableWidgetItem()
            chk.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled)
            chk.setCheckState(Qt.Unchecked)
            chk.setData(Qt.UserRole, (path, size))
            self.table.setItem(r, 0, chk)
            self.table.setItem(r, 1, QTableWidgetItem(path))
            self.table.setItem(r, 2, QTableWidgetItem(
                datetime.datetime.fromtimestamp(mtime).strftime("%Y-%m-%d") if mode == 0 and mtime else ""))
            sz = QTableWidgetItem(fmt_size(size) if mode == 0 else "")
            sz.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
            self.table.setItem(r, 3, sz)
        self.table.blockSignals(False)
        if rows:
            self._update_footer()

    def _checked(self) -> list[tuple[str, int]]:
        out = []
        for r in range(self.table.rowCount()):
            it = self.table.item(r, 0)
            if it is not None and it.checkState() == Qt.Checked:
                out.append(it.data(Qt.UserRole))
        return out

    def _check_all(self, on: bool) -> None:
        self.table.blockSignals(True)
        for r in range(self.table.rowCount()):
            self.table.item(r, 0).setCheckState(Qt.Checked if on else Qt.Unchecked)
        self.table.blockSignals(False)
        self._update_footer()

    def _update_footer(self) -> None:
        sel = self._checked()
        total = sum(s for _p, s in sel)
        shown = self.table.rowCount()
        extra = "  (showing the largest %d)" % MAX_ROWS if self.mode == 0 and shown >= MAX_ROWS else ""
        self.footer.setText("%d found%s  -  %d selected%s" % (
            shown, extra, len(sel), ", %s" % fmt_size(total) if self.mode == 0 else ""))

    def _trash(self) -> None:
        sel = self._checked()
        if not sel:
            inform(self, "Nothing selected", "Tick the rows you want to move to the Recycle Bin.")
            return
        what = "%d old file%s (%s)" % (len(sel), "" if len(sel) == 1 else "s", fmt_size(sum(s for _p, s in sel))) \
            if self.mode == 0 else "%d empty folder%s" % (len(sel), "" if len(sel) == 1 else "s")
        if not confirm(self, "Move to Recycle Bin", "Move %s to the Recycle Bin?" % what,
                       "You can restore them from the Recycle Bin."):
            return
        paths = [p for p, _s in sel]
        sizes = {p: s for p, s in sel}

        def done(res: cleaner.TrashResult) -> None:
            if res.trashed:
                gone = set(res.trashed)
                for r in range(self.table.rowCount() - 1, -1, -1):
                    it = self.table.item(r, 0)
                    if it is not None and it.data(Qt.UserRole)[0] in gone:
                        self.table.removeRow(r)
                self._update_footer()
                self.data_changed.emit(list(res.trashed))

        trash_with_progress(self, paths, sizes, done)
