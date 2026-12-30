"""ClearSpace page: big Windows-owned space hogs, cleaned with Windows' own tools (never raw deletion)."""
from __future__ import annotations

import ctypes
import os
import subprocess
from dataclasses import dataclass, field
from typing import Callable, Optional

import winreg
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QScrollArea, QVBoxLayout, QWidget

import cleaner
from system_tools import ActivityLog, FuncThread
from theme import fmt_size, icon, theme
from widgets import PAD, Page, btn, confirm, inform, lbl, make_card

CREATE_NO_WINDOW = 0x08000000
VC_KEY = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Explorer\VolumeCaches"
SAGE = "StateFlags0099"


def _sysdrive() -> str:
    return os.environ.get("SystemDrive", "C:") + "\\"


def _windir() -> str:
    return os.environ.get("SystemRoot", r"C:\Windows")


@dataclass
class WinItem:
    key: str
    title: str
    why: str
    warn: str
    paths: list[str]
    method: str                                  # "cleanmgr" | "powercfg" | "dism"
    cleanmgr: list[str] = field(default_factory=list)
    size: Optional[int] = None


def build_items() -> list[WinItem]:
    d, w = _sysdrive(), _windir()
    return [
        WinItem("old", "Previous Windows installation (Windows.old)",
                "Left behind after a Windows upgrade. Often 10 to 30 GB.",
                "You will no longer be able to go back to the previous version of Windows.",
                [d + "Windows.old", d + "$Windows.~BT", d + "$Windows.~WS"], "cleanmgr",
                ["Previous Installations", "Temporary Setup Files"]),
        WinItem("update", "Windows Update downloads",
                "Installed update packages that Windows keeps in case they are needed again.",
                "Windows may download an update again if it needs it.",
                [os.path.join(w, "SoftwareDistribution", "Download")], "cleanmgr",
                ["Update Cleanup", "Windows Update Cleanup"]),
        WinItem("delivery", "Delivery Optimization files",
                "Cached Windows and Store downloads shared with other PCs.",
                "Cached files are downloaded again when needed.",
                [os.path.join(d, "ProgramData", "Microsoft", "Windows", "DeliveryOptimization", "Cache")],
                "cleanmgr", ["Delivery Optimization Files"]),
        WinItem("dumps", "Crash dumps and error reports",
                "Memory dumps and error reports from crashes.",
                "Crash information for past errors is lost. Nothing else changes.",
                [os.path.join(w, "MEMORY.DMP"), os.path.join(w, "Minidump"),
                 os.path.join(d, "ProgramData", "Microsoft", "Windows", "WER")], "cleanmgr",
                ["System error memory dump files", "Windows Error Reporting Files"]),
        WinItem("hiber", "Hibernation file (hiberfil.sys)",
                "Sized at about 40% of your RAM. Only needed for Hibernate and Fast Startup.",
                "Turns off Hibernate and Fast Startup. You can turn it back on with powercfg /h on.",
                [d + "hiberfil.sys"], "powercfg"),
        WinItem("sxs", "Windows component store (WinSxS)",
                "Old versions of system components. Windows cleans these up safely itself.",
                "Runs the built-in DISM cleanup. It can take several minutes. Its size cannot be measured exactly.",
                [], "dism"),
    ]


def measure_item(it: WinItem) -> int:
    total = 0
    for p in it.paths:
        try:
            if os.path.isfile(p):
                total += os.path.getsize(p)
            elif os.path.isdir(p):
                total += cleaner.measure(p)[0]
        except OSError:
            continue
    return total


def _set_sage(names: list[str]) -> None:
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, VC_KEY, 0, winreg.KEY_READ) as root:
        i = 0
        subs = []
        while True:
            try:
                subs.append(winreg.EnumKey(root, i))
                i += 1
            except OSError:
                break
    for s in subs:
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, VC_KEY + "\\" + s, 0,
                                winreg.KEY_SET_VALUE | winreg.KEY_READ) as k:
                if s in names:
                    winreg.SetValueEx(k, SAGE, 0, winreg.REG_DWORD, 2)
                else:
                    try:
                        winreg.DeleteValue(k, SAGE)
                    except OSError:
                        pass
        except OSError:
            continue


def run_action(it: WinItem) -> tuple[bool, str]:
    """Runs Windows' own cleanup tool for the item. Needs administrator rights."""
    try:
        if it.method == "cleanmgr":
            _set_sage(it.cleanmgr)
            r = subprocess.run(["cleanmgr.exe", "/sagerun:99"], creationflags=CREATE_NO_WINDOW, timeout=3600)
            return r.returncode == 0, "Disk Cleanup finished."
        if it.method == "powercfg":
            r = subprocess.run(["powercfg.exe", "/h", "off"], capture_output=True, text=True,
                               creationflags=CREATE_NO_WINDOW, timeout=120)
            return r.returncode == 0, (r.stdout + r.stderr).strip() or "Hibernation turned off."
        if it.method == "dism":
            r = subprocess.run(["dism.exe", "/Online", "/Cleanup-Image", "/StartComponentCleanup"],
                               capture_output=True, text=True, creationflags=CREATE_NO_WINDOW, timeout=3600)
            return r.returncode == 0, "Component store cleanup finished." if r.returncode == 0 else r.stdout[-400:]
    except (OSError, subprocess.SubprocessError) as exc:
        return False, str(exc)
    return False, "Unknown action."


class WinRow(QFrame):
    run_clicked = Signal(object)

    def __init__(self, it: WinItem, admin: bool) -> None:
        super().__init__()
        self.it = it
        self.setObjectName("Row")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(14)
        col = QVBoxLayout()
        col.setSpacing(3)
        col.addWidget(lbl(it.title))
        col.addWidget(lbl(it.why, "muted", wrap=True))
        lay.addLayout(col, 1)
        self.size = lbl("measuring...", "mono")
        self.size.setMinimumWidth(110)
        self.size.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        lay.addWidget(self.size)
        self.go = btn("Clean", "primary" if admin else "", icon("cleanup", "#FFFFFF" if admin else theme.hex("text"), 16))
        self.go.setMinimumWidth(110)
        self.go.clicked.connect(lambda: self.run_clicked.emit(it))
        lay.addWidget(self.go)

    def set_size(self, n: Optional[int]) -> None:
        self.it.size = n
        if self.it.method == "dism":
            self.size.setText("-")
        else:
            self.size.setText(fmt_size(n) if n else "not present")
        if self.it.method != "dism" and not n:
            self.go.setEnabled(False)


class WindowsSpacePage(Page):
    done = Signal()

    def __init__(self, admin: bool) -> None:
        super().__init__("Windows space", "Big Windows-owned files, cleaned with Windows' own tools", "")
        self.set_has_data(True)
        self.admin = admin
        self._threads: list = []
        self._busy = False
        self.banner = lbl("", "muted", wrap=True)
        self.body_layout.addWidget(self.banner)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        host = QWidget()
        host.setObjectName("PageInner")
        self.lay = QVBoxLayout(host)
        self.lay.setContentsMargins(0, 0, 4, 0)
        self.lay.setSpacing(10)
        scroll.setWidget(host)
        self.body_layout.addWidget(scroll, 1)
        self.rows: list[WinRow] = []
        self.status = lbl("", "muted")
        self.body_layout.addWidget(self.status)
        self.set_admin(admin)
        self.reload()

    def set_admin(self, admin: bool) -> None:
        self.admin = admin
        self.banner.setText("These files are owned by Windows, so ClearSpace never deletes them directly. "
                            "It runs Windows' own cleanup for each item. "
                            + ("" if admin else "Administrator rights are needed: use \"Run as Admin\" in the left rail."))

    def reload(self) -> None:
        while self.lay.count():
            w = self.lay.takeAt(0).widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()
        self.rows = []
        items = build_items()
        for it in items:
            row = WinRow(it, self.admin)
            row.run_clicked.connect(self._run)
            self.rows.append(row)
            self.lay.addWidget(row)
        self.lay.addStretch(1)
        for row in self.rows:
            th = FuncThread(lambda it=row.it: measure_item(it), self)
            th.done.connect(lambda n, r=row: r.set_size(n))
            self._threads.append(th)
            th.start()

    def _run(self, it: WinItem) -> None:
        if self._busy:
            return
        if not self.admin:
            inform(self, "Administrator needed", "Restart ClearSpace as administrator to clean Windows files.",
                   "Click \"Run as Admin\" at the bottom of the left rail.", warning=True)
            return
        size = "about %s" % fmt_size(it.size) if it.size else ""
        if not confirm(self, "Clean: " + it.title, "Run Windows cleanup for \"%s\"? %s" % (it.title, size),
                       it.warn + "\n\nThis does not use the Recycle Bin and cannot be undone.", ok_text="Clean now"):
            return
        self._busy = True
        self.status.setText("Working on: %s ... Windows may show its own progress window." % it.title)
        th = FuncThread(lambda: run_action(it), self)
        th.done.connect(lambda r: self._finished(it, r))
        self._threads.append(th)
        th.start()

    def _finished(self, it: WinItem, r) -> None:
        self._busy = False
        ok, msg = r if r else (False, "Cleanup failed.")
        ActivityLog.log("Windows cleanup", "%s: %s" % (it.title, msg), it.size or 0, ok=ok)
        self.status.setText(("Done: " if ok else "Failed: ") + it.title + ". " + msg)
        self.reload()
        self.done.emit()

    def shutdown(self) -> None:
        for t in self._threads:
            t.wait(2000)
