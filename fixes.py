"""ClearSpace one-click fixes. Each fix uses a Windows tool or a safe, reversible action. No Qt in here."""
from __future__ import annotations

import ctypes
import os
import subprocess
from dataclasses import dataclass

import psutil

from system_tools import ActivityLog, end_process, memory_info, trim_working_sets

CREATE_NO_WINDOW = 0x08000000


def is_admin() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except (OSError, AttributeError):
        return False


@dataclass
class FixInfo:
    key: str
    button: str
    confirm: str = ""            # empty: no confirmation dialog
    detail: str = ""
    needs_admin: bool = False
    busy: str = "Working..."


FIXES: dict[str, FixInfo] = {
    "ram": FixInfo("ram", "Free RAM now", busy="Releasing idle memory..."),
    "hung": FixInfo("hung", "End frozen apps", "End every app that is not responding now?",
                    "Unsaved work in those apps is lost.", busy="Ending frozen apps..."),
    "explorer": FixInfo("explorer", "Restart Explorer", "Restart Windows Explorer?",
                        "The taskbar and open folder windows disappear for a moment, then come back.",
                        busy="Restarting Explorer..."),
    "sfc": FixInfo("sfc", "Check system files", "Run the Windows system file checker?",
                   "It takes several minutes and repairs damaged system files. Windows does the work.",
                   needs_admin=True, busy="Checking system files. This takes several minutes..."),
    "chkdsk": FixInfo("chkdsk", "Scan drive", "Scan the system drive for errors?",
                      "This is the read-only online scan. Nothing is repaired without your say-so.",
                      needs_admin=True, busy="Scanning the drive..."),
    "memtest": FixInfo("memtest", "Test my memory", busy="Opening the Windows Memory Diagnostic..."),
    "driver": FixInfo("driver", "Check driver updates", busy="Opening Windows Update..."),
    "power": FixInfo("power", "Use High performance", "Switch the power plan to High performance?",
                     "You can switch it back from the Boost PC page.", busy="Switching power plan..."),
}


def _run(cmd: list[str], timeout: int) -> tuple[int, str]:
    r = subprocess.run(cmd, capture_output=True, errors="replace", timeout=timeout, creationflags=CREATE_NO_WINDOW)
    out = r.stdout if isinstance(r.stdout, str) else r.stdout.decode("utf-8", "replace")
    return r.returncode, out.replace("\x00", "").strip()


def run_fix(key: str) -> tuple[bool, str]:
    try:
        if key == "ram":
            freed, n = trim_working_sets()
            ActivityLog.log("Fix: Free RAM", "%d processes trimmed" % n, freed)
            return True, "Released %.1f GB from %d processes." % (freed / 2**30, n)
        if key == "hung":
            from diag import not_responding_now
            names = {n.lower() for n in not_responding_now()}
            closed = 0
            for p in psutil.process_iter(["pid", "name"]):
                if (p.info["name"] or "").lower() in names and end_process(p.info["pid"])[0]:
                    closed += 1
            ActivityLog.log("Fix: End frozen apps", "%d processes" % closed)
            return True, "Ended %d frozen process%s." % (closed, "" if closed == 1 else "es") if closed else \
                "Nothing is frozen right now."
        if key == "explorer":
            subprocess.run(["taskkill", "/f", "/im", "explorer.exe"], capture_output=True,
                           creationflags=CREATE_NO_WINDOW, timeout=20)
            subprocess.Popen(["explorer.exe"], creationflags=CREATE_NO_WINDOW)
            ActivityLog.log("Fix: Restart Explorer", "")
            return True, "Windows Explorer restarted."
        if key in ("sfc", "chkdsk"):
            if not is_admin():
                return False, "Needs administrator rights. Use Run as Admin in the left rail."
            if key == "sfc":
                code, out = _run(["sfc", "/scannow"], 3600)
                ActivityLog.log("Fix: System file check", "exit %d" % code)
                return code == 0, "System file check finished. Details: %s\\Logs\\CBS\\CBS.log" % os.environ.get(
                    "SystemRoot", r"C:\Windows")
            drive = os.environ.get("SystemDrive", "C:")
            code, out = _run(["chkdsk", drive, "/scan"], 3600)
            tail = " ".join(out.splitlines()[-4:])[:240]
            ActivityLog.log("Fix: Drive scan", "exit %d" % code)
            return code == 0, tail or "Scan finished."
        if key == "memtest":
            subprocess.Popen(["mdsched.exe"])
            return True, "Windows Memory Diagnostic opened. It asks before it restarts the PC."
        if key == "driver":
            os.startfile("ms-settings:windowsupdate-optionalupdates")
            return True, "Windows Update opened. Install the graphics and chipset driver updates."
        if key == "power":
            from pages_boost import PLAN_HIGH, _active_plan, set_plan
            from system_tools import app_settings
            prev = _active_plan()
            if set_plan(PLAN_HIGH):
                if prev and prev != PLAN_HIGH:
                    app_settings().setValue("boost/prev_plan", prev)
                ActivityLog.log("Fix: Power plan", "High performance")
                return True, "Power plan set to High performance."
            return False, "This PC does not offer the High performance plan."
    except (OSError, subprocess.SubprocessError, psutil.Error) as exc:
        return False, str(exc)
    return False, "Unknown fix."
