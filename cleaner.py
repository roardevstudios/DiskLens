"""ClearSpace safety + deletion engine. Every removal goes through send2trash (Recycle Bin)."""
from __future__ import annotations

import ctypes
import glob
import os
from ctypes import wintypes
from dataclasses import dataclass, field
from typing import Optional

import send2trash
from PySide6.QtCore import QThread, Signal

from app_detector import find_steam_libraries

SYSTEM_DRIVE = os.environ.get("SystemDrive", "C:") + "\\"
ROOT_BLOCK_NAMES = {"windows", "program files", "program files (x86)", "programdata", "users",
                    "$recycle.bin", "system volume information", "boot", "efi", "recovery",
                    "documents and settings", "perflogs"}
WINDOWS_ALLOWED = (
    ("windows", "temp"),
    ("windows", "softwaredistribution", "download"),
    ("windows", "serviceprofiles", "networkservice", "appdata", "local", "microsoft", "windows",
     "deliveryoptimization", "cache"),
)
BOOT_FILES = {"bootmgr", "bootnxt", "pagefile.sys", "hiberfil.sys", "swapfile.sys", "ntldr", "bootsect.bak"}


def _parts(path: str) -> tuple[str, list[str]]:
    full = os.path.normcase(os.path.abspath(path))
    drive, rest = os.path.splitdrive(full)
    return drive, [p for p in rest.split("\\") if p]


def protection_reason(path: str) -> Optional[str]:
    """Return a human-readable reason when path must never be trashed, else None."""
    if not path:
        return "Empty path."
    drive, parts = _parts(path)
    if not parts:
        return "Drive roots can never be removed."
    name = parts[-1]
    if name.endswith(".sys") or name in BOOT_FILES:
        return "Boot and system files (.sys) are protected."
    first = parts[0]
    if len(parts) == 1 and first in ROOT_BLOCK_NAMES:
        return "'%s' is a protected system folder." % os.path.basename(os.path.abspath(path))
    if first == "users":
        if len(parts) == 2:
            return "User profile folders are protected."
        if len(parts) >= 3 and parts[2] == "appdata" and (
                len(parts) == 3 or (len(parts) == 4 and parts[3] in ("local", "roaming", "locallow"))):
            return "AppData root folders are protected."
    if first in ("windows", "system volume information", "$recycle.bin", "boot", "efi", "recovery"):
        if first == "windows":
            for allowed in WINDOWS_ALLOWED:
                if tuple(parts[:len(allowed)]) == allowed and len(parts) >= len(allowed):
                    return None
        return "Contents of '%s' are protected system data." % first
    return None


def is_protected(path: str) -> bool:
    return protection_reason(path) is not None


# --------------------------------------------------------------------------- measuring
def measure(path: str) -> tuple[int, int]:
    """(bytes, file_count) for a file or folder, never following links."""
    try:
        if os.path.islink(path):
            return 0, 0
        if os.path.isfile(path):
            return os.lstat(path).st_size, 1
    except OSError:
        return 0, 0
    total = count = 0
    stack = [path]
    while stack:
        d = stack.pop()
        try:
            with os.scandir(d) as it:
                for e in it:
                    try:
                        if e.is_symlink():
                            continue
                        if e.is_dir(follow_symlinks=False):
                            tag = getattr(e.stat(follow_symlinks=False), "st_reparse_tag", 0)
                            if tag in (0xA0000003, 0xA000000C):
                                continue
                            stack.append(e.path)
                        else:
                            total += e.stat(follow_symlinks=False).st_size
                            count += 1
                    except OSError:
                        continue
        except OSError:
            continue
    return total, count


def list_children(dirs: list[str]) -> list[str]:
    out: list[str] = []
    for d in dirs:
        try:
            with os.scandir(d) as it:
                out.extend(e.path for e in it)
        except OSError:
            continue
    return out


# --------------------------------------------------------------------------- recycle bin (shell API)
class SHQUERYRBINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("i64Size", ctypes.c_longlong), ("i64NumItems", ctypes.c_longlong)]


def recycle_bin_info() -> tuple[int, int]:
    try:
        info = SHQUERYRBINFO()
        info.cbSize = ctypes.sizeof(SHQUERYRBINFO)
        if ctypes.windll.shell32.SHQueryRecycleBinW(None, ctypes.byref(info)) == 0:
            return int(info.i64Size), int(info.i64NumItems)
    except (OSError, AttributeError):
        pass
    return 0, 0


def empty_recycle_bin() -> bool:
    """Permanently empties the Windows Recycle Bin via the shell (items already in the bin)."""
    try:
        flags = 0x1 | 0x2 | 0x4   # NOCONFIRMATION | NOPROGRESSUI | NOSOUND
        res = ctypes.windll.shell32.SHEmptyRecycleBinW(None, None, flags)
        return res == 0 or res == -2147418113  # S_OK or E_UNEXPECTED (bin already empty)
    except (OSError, AttributeError):
        return False


# --------------------------------------------------------------------------- cleanup targets
@dataclass
class CleanupTarget:
    key: str
    title: str
    desc: str
    kind: str = "dirs"                                  # dirs | recycle
    sources: list[tuple[str, str]] = field(default_factory=list)   # (label, directory)
    size: int = 0
    count: int = 0
    breakdown: dict = field(default_factory=dict)       # label -> bytes
    needs_admin: bool = False
    measured: bool = False

    @property
    def paths(self) -> list[str]:
        return [p for _, p in self.sources]


def _env(name: str) -> str:
    return os.environ.get(name, "")


def _existing(label: str, path: str, out: list[tuple[str, str]]) -> None:
    if path and os.path.isdir(path):
        out.append((label, path))


def _browser_sources() -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    local, roaming = _env("LOCALAPPDATA"), _env("APPDATA")
    chromium = {
        "Chrome": os.path.join(local, "Google", "Chrome", "User Data"),
        "Edge": os.path.join(local, "Microsoft", "Edge", "User Data"),
        "Brave": os.path.join(local, "BraveSoftware", "Brave-Browser", "User Data"),
    }
    for label, base in chromium.items():
        if not os.path.isdir(base):
            continue
        profiles = [p for p in glob.glob(os.path.join(base, "Default")) + glob.glob(os.path.join(base, "Profile *"))
                    if os.path.isdir(p)]
        for prof in profiles:
            for sub in ("Cache", "Code Cache", "GPUCache", os.path.join("Service Worker", "CacheStorage")):
                _existing(label, os.path.join(prof, sub), out)
        for sub in ("ShaderCache", "GrShaderCache", "GraphiteDawnCache", "DawnCache"):
            _existing(label, os.path.join(base, sub), out)
    for variant in ("discord", "discordptb", "discordcanary"):
        for sub in ("Cache", "Code Cache", "GPUCache"):
            _existing("Discord", os.path.join(roaming, variant, sub), out)
    _existing("Spotify", os.path.join(local, "Spotify", "Storage"), out)
    for lib in find_steam_libraries():
        for sub in ("shadercache", "downloading", "temp"):
            _existing("Steam", os.path.join(lib, sub), out)
        steam_root = os.path.dirname(lib)
        _existing("Steam", os.path.join(steam_root, "appcache", "httpcache"), out)
    seen, uniq = set(), []
    for lab, p in out:
        k = os.path.normcase(p)
        if k not in seen:
            seen.add(k)
            uniq.append((lab, p))
    return uniq


def build_cleanup_targets() -> list[CleanupTarget]:
    windir = _env("WINDIR") or r"C:\Windows"
    user_temp = _env("TEMP") or _env("TMP")
    targets = [
        CleanupTarget("user_temp", "Windows User Temp", "Temporary files created by apps for your account (%TEMP%).",
                      sources=[("User Temp", user_temp)] if user_temp and os.path.isdir(user_temp) else []),
        CleanupTarget("sys_temp", "Windows System Temp", "System-wide temporary files in C:\\Windows\\Temp. Admin rights recommended.",
                      sources=[("System Temp", os.path.join(windir, "Temp"))] if os.path.isdir(os.path.join(windir, "Temp")) else [],
                      needs_admin=True),
        CleanupTarget("delivery_opt", "Windows Update Delivery Optimization Cache",
                      "Cached update files shared with other PCs. Windows downloads them again if needed.",
                      sources=[("Delivery Optimization", p) for p in [
                          os.path.join(windir, "ServiceProfiles", "NetworkService", "AppData", "Local", "Microsoft",
                                       "Windows", "DeliveryOptimization", "Cache")] if os.path.isdir(p)],
                      needs_admin=True),
        CleanupTarget("app_caches", "Browser & App Caches",
                      "Chrome, Edge, Brave, Discord, Spotify and Steam caches that were found on this PC.",
                      sources=_browser_sources()),
        CleanupTarget("recycle", "Windows Recycle Bin",
                      "Items you already deleted. Emptying frees the space and cannot be undone.", kind="recycle"),
    ]
    return targets


class CleanupSizer(QThread):
    """Measures every cleanup target off the UI thread."""
    target_done = Signal(str, object, object, object)   # key, size, count, breakdown
    finished_all = Signal()

    def __init__(self, targets: list[CleanupTarget], parent=None) -> None:
        super().__init__(parent)
        self.targets = targets
        self._stop = False

    def stop(self) -> None:
        self._stop = True

    def run(self) -> None:
        """Measure every source folder in parallel (I/O bound, so threads overlap well)."""
        from concurrent.futures import ThreadPoolExecutor, as_completed
        jobs: dict = {}
        totals = {t.key: [0, 0, {}, len([1 for _ in t.sources])] for t in self.targets}
        with ThreadPoolExecutor(max_workers=12) as pool:
            for t in self.targets:
                if t.kind == "recycle":
                    jobs[pool.submit(recycle_bin_info)] = (t, "")
                    continue
                if not t.sources:
                    self.target_done.emit(t.key, 0, 0, {})
                for label, d in t.sources:
                    jobs[pool.submit(measure, d)] = (t, label)
            for fut in as_completed(jobs):
                if self._stop:
                    break
                t, label = jobs[fut]
                try:
                    s, c = fut.result()
                except Exception:  # noqa: BLE001
                    s, c = 0, 0
                if t.kind == "recycle":
                    self.target_done.emit(t.key, s, c, {})
                    continue
                rec = totals[t.key]
                rec[0] += s
                rec[1] += c
                rec[2][label] = rec[2].get(label, 0) + s
                rec[3] -= 1
                if rec[3] <= 0:
                    self.target_done.emit(t.key, rec[0], rec[1], rec[2])
        self.finished_all.emit()


# --------------------------------------------------------------------------- trashing
@dataclass
class TrashResult:
    trashed: list[str] = field(default_factory=list)
    failed: list[tuple[str, str]] = field(default_factory=list)
    blocked: list[tuple[str, str]] = field(default_factory=list)
    bytes_trashed: int = 0
    recycle_emptied: bool = False


class TrashWorker(QThread):
    """Moves paths to the Recycle Bin with send2trash; optionally empties the bin afterwards."""
    progress = Signal(int, int, str)        # done, total, current
    finished_trash = Signal(object)         # TrashResult

    CHUNK = 400

    def __init__(self, paths: list[str], sizes: Optional[dict[str, int]] = None,
                 empty_bin: bool = False, parent=None) -> None:
        super().__init__(parent)
        self.paths = [os.path.abspath(p) for p in paths]
        self.sizes = sizes or {}
        self.empty_bin = empty_bin
        self._cancel = False

    def cancel(self) -> None:
        self._cancel = True

    def execute(self) -> TrashResult:
        """Do the work synchronously. Recycle Bin (if requested) is emptied FIRST so that
        files trashed in this same run are never permanently removed."""
        res = TrashResult()
        if self.empty_bin:
            res.recycle_emptied = empty_recycle_bin()
        allowed: list[str] = []
        for p in self.paths:
            reason = protection_reason(p)
            if reason:
                res.blocked.append((p, reason))
            else:
                allowed.append(p)
        total = len(allowed)
        done = 0
        for i in range(0, total, self.CHUNK):
            if self._cancel:
                break
            chunk = [p for p in allowed[i:i + self.CHUNK] if os.path.lexists(p)]
            self.progress.emit(done, total, chunk[0] if chunk else "")
            if chunk:
                try:
                    send2trash.send2trash(chunk)
                    ok = chunk
                except Exception:                      # noqa: BLE001 - isolate in-use files item by item
                    ok = []
                    for p in chunk:
                        if not os.path.lexists(p):
                            ok.append(p)
                            continue
                        try:
                            send2trash.send2trash(p)
                            ok.append(p)
                        except Exception as exc:       # noqa: BLE001 - report every failure to the user
                            res.failed.append((p, str(exc)))
                for p in ok:
                    res.trashed.append(p)
                    res.bytes_trashed += self.sizes.get(p, 0)
            done = min(total, i + self.CHUNK)
            self.progress.emit(done, total, "")
        return res

    def run(self) -> None:
        self.finished_trash.emit(self.execute())
