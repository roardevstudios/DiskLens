"""ClearSpace page: Boost PC. Asks what the PC is used for, lets the user review, then closes apps and tunes it."""
from __future__ import annotations

import json
import os
import re
import subprocess
import time
from typing import Optional

import psutil
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QFrame, QGridLayout, QHBoxLayout, QPushButton, QScrollArea,
                               QStackedWidget, QVBoxLayout, QWidget)

from system_tools import (PROTECTED_PROCS, ActivityLog, FuncThread, app_settings, end_process, memory_info,
                          trim_working_sets)
from theme import fmt_size, icon, theme
from widgets import PAD, Page, btn, confirm, inform, lbl, make_card

CREATE_NO_WINDOW = 0x08000000
PLAN_HIGH = "8c5e7fda-e8bf-4a96-9a85-a6e23a8c635c"
PLAN_BALANCED = "381b4222-f694-41f0-9685-ff5bb260df2e"

# Never offered for closing, whatever the answers: this tool, shells, editors, AI assistants, and Windows itself.
ALWAYS_KEEP = ("clearspace", "claude", "python", "pythonw", "cmd", "powershell", "pwsh", "conhost", "windowsterminal",
               "wt", "code", "cursor", "node", "git", "openconsole", "sihost", "ctfmon", "searchhost", "shellhost",
               "startmenuexperiencehost", "textinputhost", "runtimebroker", "taskmgr", "securityhealth", "msmpeng",
               "nissrv", "audiodg", "wudfhost", "dllhost", "taskhostw", "applicationframehost", "lockapp")
BROWSERS = ("chrome", "msedge", "firefox", "brave", "opera", "vivaldi", "arc")
CHAT_MEDIA = ("discord", "slack", "teams", "telegram", "whatsapp", "spotify", "skype", "zoom", "signal", "itunes",
              "vlc", "chatgpt")

PURPOSES = {
    "gaming": ("Gaming", "Maximum frame rate, fewer background apps",
               ("steam", "epicgames", "battle.net", "riotclient", "origin", "eadesktop", "ubisoft", "gog",
                "nvidia", "amd", "rtss", "msiafterburner", "obs"), PLAN_HIGH),
    "work": ("Work and browsing", "Office, email and meetings stay smooth",
             ("winword", "excel", "powerpnt", "outlook", "onenote", "teams", "acrobat", "notion", "zoom"),
             PLAN_BALANCED),
    "creative": ("Video and creative", "Editing, rendering, design",
                 ("photoshop", "premiere", "afterfx", "illustrator", "blender", "resolve", "davinci", "obs",
                  "lightroom", "audition", "figma", "capcut", "ableton", "fl64"), PLAN_HIGH),
    "dev": ("Programming", "Editors, builds and containers",
            ("devenv", "idea", "pycharm", "webstorm", "rider", "docker", "postgres", "mysql", "android", "studio64"),
            PLAN_HIGH),
}


def gpu_by_pid() -> dict[int, float]:
    """Per-process GPU engine utilisation from the Windows performance counters (sum over engines, capped at 100)."""
    ps = ("$s=(Get-Counter '\\GPU Engine(*)\\Utilization Percentage' -ErrorAction SilentlyContinue).CounterSamples;"
          "$s | Where-Object {$_.CookedValue -gt 0.5} | ForEach-Object {[pscustomobject]@{n=$_.InstanceName;v=$_.CookedValue}}"
          " | ConvertTo-Json -Compress")
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, text=True,
                           errors="replace", timeout=25, creationflags=CREATE_NO_WINDOW)
        d = json.loads(r.stdout) if r.stdout.strip() else []
    except (OSError, subprocess.SubprocessError, ValueError):
        return {}
    if isinstance(d, dict):
        d = [d]
    out: dict[int, float] = {}
    for x in d:
        m = re.search(r"pid_(\d+)", str(x.get("n", "")))
        if m:
            out[int(m.group(1))] = min(100.0, out.get(int(m.group(1)), 0.0) + float(x.get("v", 0)))
    return out


def scan_candidates(keep_words: tuple, keep_browser: bool, keep_chat: bool, min_rss: int,
                    use_ram: bool = True, use_cpu: bool = True, use_gpu: bool = True) -> list[dict]:
    """Group the current user's processes by name. Returns closeable candidates that waste RAM, CPU or GPU."""
    me = os.getpid()
    try:
        user = psutil.Process(me).username()
    except psutil.Error:
        user = ""
    win = os.environ.get("SystemRoot", r"C:\Windows").lower()
    procs: list[tuple[psutil.Process, str, str, str]] = []
    for p in psutil.process_iter(["pid", "name", "exe", "username"]):
        info = p.info
        try:
            name = (info["name"] or "").strip() or "System"
            low = name.lower()
            exe = (info["exe"] or "").lower()
            if info["pid"] <= 4 or info["pid"] == me or low in PROTECTED_PROCS:
                continue
            if user and info.get("username") != user:
                continue
            if exe.startswith(win):
                continue
            stem = re.sub(r"\.exe$", "", low)
            if any(stem.startswith(k) or k == stem for k in ALWAYS_KEEP):
                continue
            if use_cpu:
                p.cpu_percent(None)
            procs.append((p, name, stem, info["exe"] or ""))
        except (psutil.Error, AttributeError, KeyError):
            continue
    gpu = gpu_by_pid() if use_gpu else {}
    if use_cpu:
        time.sleep(1.0)
    ncpu = psutil.cpu_count() or 1
    groups: dict[str, dict] = {}
    for p, name, stem, exe in procs:
        try:
            rss = p.memory_info().rss
            cpu = p.cpu_percent(None) / ncpu if use_cpu else 0.0
        except psutil.Error:
            continue
        g = groups.setdefault(name, {"name": name, "pids": [], "rss": 0, "cpu": 0.0, "gpu": 0.0, "exe": exe,
                                     "stem": stem})
        g["pids"].append(p.pid)
        g["rss"] += rss
        g["cpu"] += cpu
        g["gpu"] = min(100.0, g["gpu"] + gpu.get(p.pid, 0.0))
    out = []
    for g in groups.values():
        why = []
        if use_ram and g["rss"] >= min_rss:
            why.append("RAM")
        if use_cpu and g["cpu"] >= 2.0:
            why.append("CPU")
        if use_gpu and g["gpu"] >= 3.0:
            why.append("GPU")
        if not why:
            continue
        stem = g["stem"]
        keep = any(k in stem for k in keep_words)
        browser = any(b in stem for b in BROWSERS)
        chat = any(c in stem for c in CHAT_MEDIA)
        g["keep"] = keep or (browser and keep_browser) or (chat and keep_chat)
        g["tag"] = "browser" if browser else "chat or media" if chat else "app"
        g["why"] = "+".join(why)
        g["weight"] = g["rss"] / (1 << 30) + g["cpu"] / 25.0 + g["gpu"] / 25.0
        out.append(g)
    out.sort(key=lambda g: g["weight"], reverse=True)
    return out[:40]


def _active_plan() -> str:
    try:
        r = subprocess.run(["powercfg", "/getactivescheme"], capture_output=True, text=True,
                           creationflags=CREATE_NO_WINDOW, timeout=15)
        m = re.search(r"([0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12})", r.stdout)
        return m.group(1).lower() if m else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def set_plan(guid: str) -> bool:
    try:
        r = subprocess.run(["powercfg", "/setactive", guid], capture_output=True, text=True,
                           creationflags=CREATE_NO_WINDOW, timeout=15)
        return r.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def run_boost(groups: list[dict], plan: str, free_ram: bool) -> dict:
    before = memory_info()["available"]
    closed, failed = [], []
    for g in groups:
        ok_all = True
        for pid in g["pids"]:
            ok, _msg = end_process(pid)
            ok_all = ok_all and ok
        (closed if ok_all else failed).append(g["name"])
    prev = ""
    plan_ok: Optional[bool] = None
    if plan:
        prev = _active_plan()
        plan_ok = set_plan(plan)
    if free_ram:
        try:
            trim_working_sets()
        except OSError:
            pass
    after = memory_info()["available"]
    return {"closed": closed, "failed": failed, "prev": prev, "plan_ok": plan_ok, "gain": max(0, after - before),
            "plan": plan}


class PurposeCard(QFrame):
    clicked = Signal()

    def __init__(self, key: str, title: str, sub: str) -> None:
        super().__init__()
        self.key = key
        self.setObjectName("PurposeCard")
        self.setCursor(Qt.PointingHandCursor)
        self.setMinimumHeight(110)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 14, 18, 14)
        lay.addWidget(lbl(title, "section"))
        lay.addWidget(lbl(sub, "muted", wrap=True))
        lay.addStretch(1)

    def mousePressEvent(self, e) -> None:
        self.clicked.emit()


class BoostPage(Page):
    done = Signal()

    def __init__(self) -> None:
        super().__init__("Boost PC", "Tell ClearSpace what you do. It closes what you do not need and tunes Windows.",
                         "")
        self.set_has_data(True)
        self.purpose = ""
        self._groups: list[dict] = []
        self._checks: list[tuple[QCheckBox, dict]] = []
        self._threads: list = []
        self.steps = QStackedWidget()
        self.body_layout.addWidget(self.steps, 1)
        self._build_purpose()
        self._build_questions()
        self._build_review()
        self._build_result()

    # ------------------------------------------------------------------ step 0
    def _build_purpose(self) -> None:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(PAD)
        lay.addWidget(lbl("What are you using this PC for right now?", "section"))
        grid = QGridLayout()
        grid.setSpacing(12)
        self.cards: dict[str, PurposeCard] = {}
        for i, (key, (title, sub, _k, _p)) in enumerate(PURPOSES.items()):
            c = PurposeCard(key, title, sub)
            c.clicked.connect(lambda k=key: self._choose(k))
            self.cards[key] = c
            grid.addWidget(c, i // 2, i % 2)
        lay.addLayout(grid)
        self.undo_box = lbl("", "muted", wrap=True)
        lay.addWidget(self.undo_box)
        self.undo_btn = btn("Restore my previous power plan", "")
        self.undo_btn.clicked.connect(self._undo_plan)
        lay.addWidget(self.undo_btn, 0, Qt.AlignLeft)
        lay.addStretch(1)
        self.steps.addWidget(w)
        self._refresh_undo()

    def _choose(self, key: str) -> None:
        self.purpose = key
        self.q_title.setText("A few questions for: " + PURPOSES[key][0])
        self.steps.setCurrentIndex(1)

    # ------------------------------------------------------------------ step 1
    def _pills(self, lay: QVBoxLayout, title: str, options: list[tuple[str, object]], default: int) -> QButtonGroup:
        lay.addWidget(lbl(title))
        row = QHBoxLayout()
        row.setSpacing(8)
        g = QButtonGroup(self)
        g.setExclusive(True)
        for i, (name, val) in enumerate(options):
            b = btn(name, "pill")
            b.setCheckable(True)
            b.setChecked(i == default)
            b.setProperty("val", val)
            g.addButton(b, i)
            row.addWidget(b)
        row.addStretch(1)
        lay.addLayout(row)
        return g

    @staticmethod
    def _val(g: QButtonGroup):
        b = g.checkedButton()
        return b.property("val") if b else None

    def _build_questions(self) -> None:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        card, cl = make_card()
        self.q_title = lbl("", "section")
        cl.addWidget(self.q_title)
        self.g_browser = self._pills(cl, "Do you need your web browser?", [("Yes, keep it open", True),
                                                                          ("No, close it", False)], 0)
        self.g_chat = self._pills(cl, "Keep chat and music apps (Discord, Spotify, Teams...)?",
                                  [("Yes, keep them", True), ("No, close them", False)], 0)
        self.g_level = self._pills(cl, "How hard should it clean up?",
                                   [("Light: only big apps (300 MB+)", 300), ("Normal (100 MB+)", 100),
                                    ("Maximum (30 MB+)", 30)], 1)
        self.g_plan = self._pills(cl, "Change the Windows power plan for this job?",
                                  [("Yes, best for this job", True), ("No, leave it", False)], 0)
        cl.addWidget(lbl("What should it free up?"))
        res_row = QHBoxLayout()
        self.chk_use_ram = QCheckBox("RAM")
        self.chk_use_cpu = QCheckBox("CPU")
        self.chk_use_gpu = QCheckBox("GPU (adds a few seconds)")
        for c in (self.chk_use_ram, self.chk_use_cpu, self.chk_use_gpu):
            c.setChecked(True)
            res_row.addWidget(c)
        res_row.addStretch(1)
        cl.addLayout(res_row)
        self.chk_ram = QCheckBox("Also free up idle memory (RAM) afterwards")
        self.chk_ram.setChecked(True)
        cl.addWidget(self.chk_ram)
        row = QHBoxLayout()
        back = btn("Back", "")
        back.clicked.connect(lambda: self.steps.setCurrentIndex(0))
        nxt = btn("Find apps to close", "primary", icon("search", "#FFFFFF", 16))
        self.find_btn = nxt
        nxt.clicked.connect(self._find)
        row.addWidget(back)
        row.addStretch(1)
        row.addWidget(nxt)
        cl.addLayout(row)
        lay.addWidget(card)
        lay.addStretch(1)
        self.steps.addWidget(w)

    # ------------------------------------------------------------------ step 2
    def _build_review(self) -> None:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)
        self.r_title = lbl("", "section")
        lay.addWidget(self.r_title)
        self.r_note = lbl("Tick what ClearSpace may close. Unsaved work in those apps is lost. "
                          "Nothing is closed until you press Boost.", "muted", wrap=True)
        lay.addWidget(self.r_note)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        self.r_host = QWidget()
        self.r_host.setObjectName("PageInner")
        self.r_lay = QVBoxLayout(self.r_host)
        self.r_lay.setContentsMargins(0, 0, 4, 0)
        self.r_lay.setSpacing(6)
        scroll.setWidget(self.r_host)
        lay.addWidget(scroll, 1)
        self.r_plan = lbl("", "muted")
        lay.addWidget(self.r_plan)
        row = QHBoxLayout()
        back = btn("Back", "")
        back.clicked.connect(lambda: self.steps.setCurrentIndex(1))
        self.boost_btn = btn("Boost now", "primary", icon("bolt", "#FFFFFF", 16))
        self.boost_btn.clicked.connect(self._boost)
        row.addWidget(back)
        row.addStretch(1)
        self.r_total = lbl("", "mono")
        row.addWidget(self.r_total)
        row.addWidget(self.boost_btn)
        lay.addLayout(row)
        self.steps.addWidget(w)

    def _find(self) -> None:
        _t, _s, keep, _p = PURPOSES[self.purpose]
        kb, kc = bool(self._val(self.g_browser)), bool(self._val(self.g_chat))
        min_rss = int(self._val(self.g_level)) * 1024 * 1024
        ur, uc, ug = self.chk_use_ram.isChecked(), self.chk_use_cpu.isChecked(), self.chk_use_gpu.isChecked()
        if not (ur or uc or ug):
            inform(self, "Boost PC", "Tick at least one of RAM, CPU or GPU.")
            return
        self.find_btn.setEnabled(False)
        self.find_btn.setText("Looking at what is running...")
        th = FuncThread(lambda: scan_candidates(keep, kb, kc, min_rss, ur, uc, ug), self)
        th.done.connect(self._found)
        self._threads.append(th)
        th.start()

    def _found(self, groups) -> None:
        self.find_btn.setEnabled(True)
        self.find_btn.setText("Find apps to close")
        self._groups = groups or []
        while self.r_lay.count():
            it = self.r_lay.takeAt(0)
            if it.widget() is not None:
                it.widget().hide()
                it.widget().setParent(None)
                it.widget().deleteLater()
        self._checks = []
        self.r_title.setText("Apps ClearSpace can close for: " + PURPOSES[self.purpose][0])
        for g in self._groups:
            row = QFrame()
            row.setObjectName("Row")
            h = QHBoxLayout(row)
            h.setContentsMargins(12, 8, 12, 8)
            cb = QCheckBox("%s   (%d process%s)" % (g["name"], len(g["pids"]), "" if len(g["pids"]) == 1 else "es"))
            cb.setChecked(not g["keep"])
            cb.toggled.connect(self._update_total)
            h.addWidget(cb, 1)
            h.addWidget(lbl(g["tag"] + (", kept for your job" if g["keep"] else "") + "  -  uses " + g["why"], "muted"))
            for text, wdt in ((fmt_size(g["rss"]), 80), ("CPU %.0f%%" % g["cpu"], 72), ("GPU %.0f%%" % g["gpu"], 72)):
                sz = lbl(text, "mono")
                sz.setMinimumWidth(wdt)
                sz.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
                h.addWidget(sz)
            self.r_lay.addWidget(row)
            self._checks.append((cb, g))
        if not self._groups:
            self.r_lay.addWidget(lbl("Nothing big is running in the background. You are already lean.", "muted"))
        self.r_lay.addStretch(1)
        plan = bool(self._val(self.g_plan))
        self.r_plan.setText("Power plan: will switch to %s, and you can restore it afterwards." % (
            "Balanced" if PURPOSES[self.purpose][3] == PLAN_BALANCED else "High performance") if plan
            else "Power plan: unchanged.")
        self._update_total()
        self.steps.setCurrentIndex(2)

    def _update_total(self, *_a) -> None:
        sel = [g for cb, g in self._checks if cb.isChecked()]
        self.r_total.setText("%d apps frees about %s, CPU %.0f%%, GPU %.0f%%" % (
            len(sel), fmt_size(sum(g["rss"] for g in sel)), sum(g["cpu"] for g in sel), min(100, sum(g["gpu"] for g in sel))))

    # ------------------------------------------------------------------ step 3
    def _build_result(self) -> None:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        card, cl = make_card()
        self.res_title = lbl("", "big")
        self.res_text = lbl("", "muted", wrap=True)
        cl.addWidget(self.res_title)
        cl.addWidget(self.res_text)
        row = QHBoxLayout()
        again = btn("Start over", "")
        again.clicked.connect(lambda: (self.steps.setCurrentIndex(0), self._refresh_undo()))
        row.addWidget(again)
        row.addStretch(1)
        cl.addLayout(row)
        lay.addWidget(card)
        lay.addStretch(1)
        self.steps.addWidget(w)

    def _boost(self) -> None:
        sel = [g for cb, g in self._checks if cb.isChecked()]
        plan = PURPOSES[self.purpose][3] if bool(self._val(self.g_plan)) else ""
        if not sel and not plan and not self.chk_ram.isChecked():
            inform(self, "Boost PC", "Nothing is selected.")
            return
        if sel and not confirm(self, "Boost PC", "Close %d app%s now?" % (len(sel), "" if len(sel) == 1 else "s"),
                               "Unsaved work in them will be lost.", ok_text="Close and boost", danger=True):
            return
        self.boost_btn.setEnabled(False)
        self.boost_btn.setText("Boosting...")
        free = self.chk_ram.isChecked()
        th = FuncThread(lambda: run_boost(sel, plan, free), self)
        th.done.connect(self._boosted)
        self._threads.append(th)
        th.start()

    def _boosted(self, r) -> None:
        self.boost_btn.setEnabled(True)
        self.boost_btn.setText("Boost now")
        if not r:
            inform(self, "Boost PC", "Something went wrong.", warning=True)
            return
        if r["plan"] and r["plan_ok"] and r["prev"] and r["prev"] != r["plan"]:
            app_settings().setValue("boost/prev_plan", r["prev"])
        lines = ["Closed %d app%s." % (len(r["closed"]), "" if len(r["closed"]) == 1 else "s")]
        if r["failed"]:
            lines.append("Could not close: %s (try Run as Admin)." % ", ".join(r["failed"][:6]))
        if r["plan"]:
            lines.append("Power plan changed." if r["plan_ok"] else
                         "Could not change the power plan (this PC may not offer it).")
        lines.append("Memory available went up by %s." % fmt_size(r["gain"]))
        self.res_title.setText("Boosted for " + PURPOSES[self.purpose][0].lower())
        self.res_text.setText("\n".join(lines))
        ActivityLog.log("Boost PC", "%s: closed %d apps" % (PURPOSES[self.purpose][0], len(r["closed"])), r["gain"])
        self.steps.setCurrentIndex(3)
        self.done.emit()

    def _refresh_undo(self) -> None:
        prev = str(app_settings().value("boost/prev_plan", "") or "")
        self.undo_btn.setVisible(bool(prev))
        self.undo_box.setText("Your power plan was changed by a previous boost." if prev else "")

    def _undo_plan(self) -> None:
        s = app_settings()
        prev = str(s.value("boost/prev_plan", "") or "")
        if prev and set_plan(prev):
            s.remove("boost/prev_plan")
            ActivityLog.log("Boost PC", "Power plan restored")
        else:
            inform(self, "Boost PC", "Could not restore the previous power plan.", warning=True)
        self._refresh_undo()

    def shutdown(self) -> None:
        for t in self._threads:
            t.wait(3000)
