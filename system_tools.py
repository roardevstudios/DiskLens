"""ClearSpace backend for RAM, startup, processes, performance sampling, history, activity log, duplicates."""
from __future__ import annotations

import ctypes
import hashlib
import json
import os
import re
import struct
import subprocess
import sys
import threading
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Optional

import psutil
from PySide6.QtCore import QThread, Signal

try:
    import winreg
except ImportError:  # pragma: no cover
    winreg = None  # type: ignore

NO_WINDOW = 0x08000000


def data_dir() -> str:
    d = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "ClearSpace")
    os.makedirs(d, exist_ok=True)
    return d


# ------------------------------------------------------------------------------ activity log
class ActivityLog:
    """Append-only local log (JSON lines). Never leaves the machine."""
    path = os.path.join(data_dir(), "activity.jsonl")
    _lock = threading.Lock()

    @classmethod
    def log(cls, action: str, detail: str = "", nbytes: int = 0, ok: bool = True) -> None:
        rec = {"t": time.time(), "action": action, "detail": detail, "bytes": int(nbytes), "ok": bool(ok)}
        try:
            with cls._lock, open(cls.path, "a", encoding="utf-8") as f:
                f.write(json.dumps(rec) + "\n")
        except OSError:
            pass

    @classmethod
    def read(cls, limit: int = 1000) -> list[dict]:
        out: list[dict] = []
        try:
            with open(cls.path, "r", encoding="utf-8") as f:
                lines = f.readlines()[-limit:]
        except OSError:
            return out
        for ln in lines:
            try:
                out.append(json.loads(ln))
            except ValueError:
                continue
        out.reverse()
        return out


# ------------------------------------------------------------------------------ history
class HistoryStore:
    path = os.path.join(data_dir(), "history.json")

    def __init__(self) -> None:
        self.data: dict[str, list[list[float]]] = {}
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                self.data = json.load(f)
        except (OSError, ValueError):
            self.data = {}

    def record(self, drive: str, used: int, total: int, free: int, force: bool = False) -> None:
        pts = self.data.setdefault(drive.upper(), [])
        now = time.time()
        if pts and not force and now - pts[-1][0] < 1800:
            return
        pts.append([now, used, total, free])
        del pts[:-3000]
        self.save()

    def save(self) -> None:
        try:
            with open(self.path, "w", encoding="utf-8") as f:
                json.dump(self.data, f)
        except OSError:
            pass

    def series(self, drive: str) -> list[list[float]]:
        return self.data.get(drive.upper(), [])

    def forecast(self, drive: str) -> Optional[dict]:
        """Linear fit over the last 30 days. Returns slope (bytes/day) and days until full."""
        pts = [p for p in self.series(drive) if p[0] >= time.time() - 30 * 86400]
        if len(pts) < 2 or pts[-1][0] - pts[0][0] < 3600:
            return None
        n = len(pts)
        xs = [(p[0] - pts[0][0]) / 86400.0 for p in pts]
        ys = [p[1] for p in pts]
        mx, my = sum(xs) / n, sum(ys) / n
        den = sum((x - mx) ** 2 for x in xs)
        if den <= 0:
            return None
        slope = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / den
        free = pts[-1][3]
        days = free / slope if slope > 0 else None
        return {"slope_day": slope, "days_full": days, "x0": pts[0][0], "intercept": my - slope * mx}


# ------------------------------------------------------------------------------ RAM
def memory_info() -> dict:
    vm = psutil.virtual_memory()
    sw = psutil.swap_memory()
    return {"total": vm.total, "used": vm.total - vm.available, "available": vm.available,
            "percent": vm.percent, "swap_used": sw.used, "swap_total": sw.total}


def trim_working_sets() -> tuple[int, int]:
    """Ask Windows to page out idle memory of every process we may touch. Returns (bytes freed, processes)."""
    before = psutil.virtual_memory().available
    k32, psapi = ctypes.windll.kernel32, ctypes.windll.psapi
    k32.OpenProcess.restype = ctypes.c_void_p
    count = 0
    for pid in psutil.pids():
        if pid <= 4:
            continue
        h = k32.OpenProcess(0x0100 | 0x0400, False, pid)     # SET_QUOTA | QUERY_INFORMATION
        if not h:
            continue
        try:
            if psapi.EmptyWorkingSet(ctypes.c_void_p(h)):
                count += 1
        finally:
            k32.CloseHandle(ctypes.c_void_p(h))
    time.sleep(0.6)
    after = psutil.virtual_memory().available
    return max(0, after - before), count


PROTECTED_PROCS = {"system", "system idle process", "registry", "smss.exe", "csrss.exe", "wininit.exe",
                   "winlogon.exe", "services.exe", "lsass.exe", "svchost.exe", "dwm.exe", "fontdrvhost.exe",
                   "memcompression", "secure system", "explorer.exe"}


def end_process(pid: int) -> tuple[bool, str]:
    if pid <= 4 or pid == os.getpid():
        return False, "Protected process."
    try:
        p = psutil.Process(pid)
        if p.name().lower() in PROTECTED_PROCS:
            return False, "'%s' is a protected Windows process." % p.name()
        p.terminate()
        try:
            p.wait(3)
        except psutil.TimeoutExpired:
            p.kill()
        return True, ""
    except psutil.AccessDenied:
        return False, "Access denied. Run as administrator."
    except psutil.NoSuchProcess:
        return True, ""
    except psutil.Error as exc:
        return False, str(exc)


# ------------------------------------------------------------------------------ startup
@dataclass
class StartupItem:
    name: str
    command: str
    source: str                 # "HKCU Run", "HKLM Run", "HKLM Run (32-bit)", "Startup folder", "Common Startup folder"
    kind: str                   # run | folder
    hive: int = 0               # 0 HKCU, 1 HKLM
    approved_key: str = ""
    enabled: bool = True
    extra: dict = field(default_factory=dict)


_RUN = r"Software\Microsoft\Windows\CurrentVersion\Run"
_RUN32 = r"Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Run"
_APPR = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved"


def _hive(i: int):
    return winreg.HKEY_CURRENT_USER if i == 0 else winreg.HKEY_LOCAL_MACHINE


def _approved_enabled(hive: int, sub: str, name: str) -> bool:
    try:
        with winreg.OpenKey(_hive(hive), _APPR + "\\" + sub) as k:
            data, _ = winreg.QueryValueEx(k, name)
            return not (data and data[0] & 1)
    except OSError:
        return True


def list_startup() -> list[StartupItem]:
    items: list[StartupItem] = []
    if winreg is None:
        return items
    for hive, sub, src, appr in ((0, _RUN, "HKCU Run", "Run"), (1, _RUN, "HKLM Run", "Run"),
                                 (1, _RUN32, "HKLM Run (32-bit)", "Run32")):
        try:
            with winreg.OpenKey(_hive(hive), sub) as k:
                i = 0
                while True:
                    try:
                        name, val, _t = winreg.EnumValue(k, i)
                    except OSError:
                        break
                    i += 1
                    items.append(StartupItem(name, str(val), src, "run", hive, appr,
                                             _approved_enabled(hive, appr, name)))
        except OSError:
            continue
    folders = [(os.path.join(os.environ.get("APPDATA", ""), r"Microsoft\Windows\Start Menu\Programs\Startup"),
                "Startup folder", 0),
               (os.path.join(os.environ.get("PROGRAMDATA", ""), r"Microsoft\Windows\Start Menu\Programs\StartUp"),
                "Common Startup folder", 1)]
    for path, src, hive in folders:
        try:
            for fn in os.listdir(path):
                if fn.lower() == "desktop.ini" or fn.lower().endswith(".disabled"):
                    continue
                items.append(StartupItem(fn, os.path.join(path, fn), src, "folder", hive, "StartupFolder",
                                         _approved_enabled(hive, "StartupFolder", fn)))
        except OSError:
            continue
    return items


def set_startup_enabled(item: StartupItem, enabled: bool) -> tuple[bool, str]:
    try:
        key = winreg.CreateKeyEx(_hive(item.hive), _APPR + "\\" + item.approved_key, 0, winreg.KEY_SET_VALUE)
        with key:
            if enabled:
                data = struct.pack("<I8x", 2)
            else:
                ft = int((time.time() + 11644473600) * 10_000_000)
                data = struct.pack("<IQ", 3, ft)
            winreg.SetValueEx(key, item.name, 0, winreg.REG_BINARY, data)
        item.enabled = enabled
        return True, ""
    except PermissionError:
        return False, "Needs administrator rights for this entry."
    except OSError as exc:
        return False, str(exc)


def boot_info() -> dict:
    """Uptime plus last boot duration from the Windows diagnostics log (may need admin)."""
    info = {"boot_time": psutil.boot_time(), "boot_ms": None}
    try:
        out = subprocess.run(
            ["wevtutil", "qe", "Microsoft-Windows-Diagnostics-Performance/Operational",
             "/q:*[System[(EventID=100)]]", "/c:1", "/rd:true", "/f:xml"],
            capture_output=True, text=True, timeout=10, creationflags=NO_WINDOW).stdout
        m = re.search(r'Name=.BootTime.>(\d+)<', out)
        if m:
            info["boot_ms"] = int(m.group(1))
    except (OSError, subprocess.SubprocessError):
        pass
    return info


# ------------------------------------------------------------------------------ run with Windows
def autostart_enabled() -> bool:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN) as k:
            winreg.QueryValueEx(k, "ClearSpace")
            return True
    except OSError:
        return False


def set_autostart(on: bool) -> bool:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN, 0, winreg.KEY_SET_VALUE) as k:
            if on:
                if getattr(sys, "frozen", False):
                    cmd = '"%s" --minimized' % sys.executable
                else:
                    cmd = '"%s" "%s" --minimized' % (sys.executable, os.path.abspath(sys.argv[0]))
                winreg.SetValueEx(k, "ClearSpace", 0, winreg.REG_SZ, cmd)
            else:
                try:
                    winreg.DeleteValue(k, "ClearSpace")
                except OSError:
                    pass
        return True
    except OSError:
        return False


# ------------------------------------------------------------------------------ live sampling
class PerfThread(QThread):
    """Samples system + process stats off the UI thread. Only works while `active`."""
    sample = Signal(object)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.active = False
        self._stop = threading.Event()
        self._procs: dict[int, psutil.Process] = {}
        self._io: dict[int, tuple[int, float]] = {}
        self._ncpu = psutil.cpu_count() or 1

    def stop(self) -> None:
        self._stop.set()

    def run(self) -> None:
        psutil.cpu_percent(percpu=True)
        last_d, last_n, last_t = psutil.disk_io_counters(), psutil.net_io_counters(), time.time()
        tick = 0
        while not self._stop.wait(1.0):
            now = time.time()
            dt = max(now - last_t, 0.001)
            d, n = psutil.disk_io_counters(), psutil.net_io_counters()
            cores = psutil.cpu_percent(percpu=True)
            vm = psutil.virtual_memory()
            s = {"cpu": sum(cores) / len(cores) if cores else 0.0, "cores": cores,
                 "mem_pct": vm.percent, "mem_used": vm.total - vm.available, "mem_total": vm.total,
                 "disk_read": (d.read_bytes - last_d.read_bytes) / dt if d and last_d else 0.0,
                 "disk_write": (d.write_bytes - last_d.write_bytes) / dt if d and last_d else 0.0,
                 "net_up": (n.bytes_sent - last_n.bytes_sent) / dt, "net_down": (n.bytes_recv - last_n.bytes_recv) / dt,
                 "t": now}
            last_d, last_n, last_t = d, n, now
            procs = None
            if self.active and tick % 2 == 0:
                procs = self._sample_procs(now)
            tick += 1
            self.sample.emit({"sys": s, "procs": procs})

    def _sample_procs(self, now: float) -> list[dict]:
        out: list[dict] = []
        alive = set()
        for p in psutil.process_iter():
            pid = p.pid
            alive.add(pid)
            cached = self._procs.get(pid)
            if cached is None:
                self._procs[pid] = p
                try:
                    p.cpu_percent(None)
                except psutil.Error:
                    pass
                cpu = 0.0
                cached = p
                fresh = True
            else:
                fresh = False
            try:
                with cached.oneshot():
                    name = cached.name()
                    rss = cached.memory_info().rss
                    cpu = 0.0 if fresh else cached.cpu_percent(None) / self._ncpu
                    status = cached.status()
                    io_rate = 0.0
                    try:
                        io = cached.io_counters()
                        tot = io.read_bytes + io.write_bytes
                        prev = self._io.get(pid)
                        if prev:
                            io_rate = max(0.0, (tot - prev[0]) / max(now - prev[1], 0.001))
                        self._io[pid] = (tot, now)
                    except (psutil.Error, AttributeError):
                        pass
                    try:
                        exe = cached.exe()
                    except psutil.Error:
                        exe = ""
                out.append({"pid": pid, "name": name, "rss": rss, "cpu": cpu, "io": io_rate,
                            "status": status, "exe": exe})
            except psutil.Error:
                continue
        for pid in list(self._procs):
            if pid not in alive:
                self._procs.pop(pid, None)
                self._io.pop(pid, None)
        return out


# ------------------------------------------------------------------------------ duplicates
def _quick_hash(path: str, size: int) -> Optional[bytes]:
    try:
        h = hashlib.blake2b(digest_size=16)
        with open(path, "rb") as f:
            h.update(f.read(65536))
            if size > 131072:
                f.seek(size // 2)
                h.update(f.read(65536))
                f.seek(max(0, size - 65536))
                h.update(f.read(65536))
        return h.digest()
    except OSError:
        return None


def _full_hash(path: str) -> Optional[bytes]:
    try:
        h = hashlib.blake2b(digest_size=20)
        with open(path, "rb", buffering=0) as f:
            while True:
                b = f.read(4 * 1024 * 1024)
                if not b:
                    break
                h.update(b)
        return h.digest()
    except OSError:
        return None


class DupWorker(QThread):
    """Size -> quick hash (3 x 64 KB) -> full hash. Parallel, cancellable."""
    progress = Signal(int, int, str)          # done, total, stage
    finished_dups = Signal(object)            # list[(size, [paths])]

    def __init__(self, files: list[tuple[str, int]], parent=None) -> None:
        super().__init__(parent)
        self.files = files
        self._cancel = False

    def cancel(self) -> None:
        self._cancel = True

    def run(self) -> None:
        by_size: dict[int, list[str]] = defaultdict(list)
        for path, size in self.files:
            by_size[size].append(path)
        cands = {s: p for s, p in by_size.items() if len(p) > 1 and s > 0}
        total = sum(len(p) for p in cands.values())
        done = 0
        pool = ThreadPoolExecutor(max_workers=8)
        try:
            quick_groups: list[tuple[int, list[str]]] = []
            self.progress.emit(0, total, "Comparing file samples")
            for size, paths in cands.items():
                if self._cancel:
                    return
                futs = [(p, pool.submit(_quick_hash, p, size)) for p in paths]
                bucket: dict[bytes, list[str]] = defaultdict(list)
                for p, f in futs:
                    h = f.result()
                    if h is not None:
                        bucket[h].append(p)
                    done += 1
                    if done % 20 == 0:
                        self.progress.emit(done, total, "Comparing file samples")
                quick_groups.extend((size, g) for g in bucket.values() if len(g) > 1)
            total2 = sum(len(g) for _, g in quick_groups)
            done2 = 0
            result: list[tuple[int, list[str]]] = []
            self.progress.emit(0, total2, "Verifying full content")
            for size, paths in quick_groups:
                if self._cancel:
                    return
                futs = [(p, pool.submit(_full_hash, p)) for p in paths]
                bucket2: dict[bytes, list[str]] = defaultdict(list)
                for p, f in futs:
                    h = f.result()
                    if h is not None:
                        bucket2[h].append(p)
                    done2 += 1
                    if done2 % 4 == 0:
                        self.progress.emit(done2, total2, "Verifying full content")
                result.extend((size, g) for g in bucket2.values() if len(g) > 1)
            result.sort(key=lambda r: r[0] * (len(r[1]) - 1), reverse=True)
            self.finished_dups.emit(result)
        finally:
            pool.shutdown(wait=False, cancel_futures=True)


class FuncThread(QThread):
    """Run any callable off the UI thread; result (or None on error) arrives via `done`."""
    done = Signal(object)

    def __init__(self, fn, parent=None) -> None:
        super().__init__(parent)
        self.fn = fn

    def run(self) -> None:
        try:
            self.done.emit(self.fn())
        except Exception:  # noqa: BLE001 - background helper must never kill the app
            self.done.emit(None)


def app_settings():
    from PySide6.QtCore import QSettings
    return QSettings("ClearSpace", "ClearSpace")
