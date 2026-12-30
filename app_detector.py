"""ClearSpace classification rules + installed apps/games detector (registry, Steam, Epic, Xbox)."""
from __future__ import annotations

import difflib
import os
import re
from dataclasses import dataclass, field
from typing import Optional

try:
    import winreg
except ImportError:  # non-Windows import safety (tests only)
    winreg = None  # type: ignore

# --------------------------------------------------------------------------- classification
APP_EXT = {".exe", ".msi", ".dll", ".pak", ".vpk"}
VIDEO_EXT = {".mp4", ".mkv", ".avi", ".mov", ".wmv", ".webm", ".flv", ".m4v"}
IMAGE_EXT = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp", ".raw", ".cr2", ".nef", ".svg", ".psd"}
DOC_EXT = {".pdf", ".docx", ".xlsx", ".pptx", ".txt", ".zip", ".rar", ".7z", ".tar", ".gz", ".iso"}

EXT_CATEGORY: dict[str, str] = {}
for _e in APP_EXT:
    EXT_CATEGORY[_e] = "apps"
for _e in VIDEO_EXT:
    EXT_CATEGORY[_e] = "video"
for _e in IMAGE_EXT:
    EXT_CATEGORY[_e] = "image"
for _e in DOC_EXT:
    EXT_CATEGORY[_e] = "docs"

SYSTEM_FILES = {"pagefile.sys", "hiberfil.sys", "swapfile.sys"}
SYSTEM_ROOT_DIRS = {"windows", "$recycle.bin", "system volume information", "windows.old",
                    "$windows.~bt", "$windows.~ws", "$sysreset", "recovery", "config.msi", "$winreagent"}
CACHE_NAMES = {"cache", "code cache", "gpucache", "shadercache", "dawncache", "grshadercache",
               "dawngraphitecache", "dawnwebgpucache", "cache_data", "cachestorage"}
CACHE_PATH_SUFFIXES = ("\\appdata\\local\\temp", "\\appdata\\local\\crashdumps",
                       "\\spotify\\storage", "\\discord\\cache")
APPS_DIR_NAMES = {"program files", "program files (x86)", "epic games", "xboxgames", "windowsapps"}


def dir_category(parent_cat: Optional[str], parent_name_lc: str, name: str, path: str,
                 parent_is_root: bool) -> Optional[str]:
    """Path-based category for a directory, or None when only file extensions decide.
    Priority: system > cache > apps. Children inherit the parent's path-based category."""
    if parent_cat == "system":
        return "system"
    lname = name.lower()
    if lname in CACHE_NAMES:
        return "cache"
    if lname in ("temp", "crashdumps", "storage"):
        lp = path.lower()
        if lp.endswith(CACHE_PATH_SUFFIXES):
            return "cache"
    if parent_cat == "cache":
        return "cache"
    if parent_cat == "apps":
        return "apps"
    if parent_is_root and lname in SYSTEM_ROOT_DIRS:
        return "system"
    if lname in APPS_DIR_NAMES:
        return "apps"
    if lname == "common" and parent_name_lc == "steamapps":
        return "apps"
    return None


def file_category(name: str, dir_cat: Optional[str]) -> str:
    lname = name.lower()
    if lname in SYSTEM_FILES:
        return "system"
    if dir_cat is not None:
        return dir_cat
    dot = lname.rfind(".")
    if dot >= 0:
        return EXT_CATEGORY.get(lname[dot:], "other")
    return "other"


def classify_path(path: str) -> str:
    """Classify an arbitrary absolute path (used by tooling/tests, not the hot scan loop)."""
    path = os.path.normpath(path)
    drive, rest = os.path.splitdrive(path)
    parts = [p for p in rest.split("\\") if p]
    if not parts:
        return "system"
    cat: Optional[str] = None
    cur = drive + "\\"
    parent_name = ""
    for i, part in enumerate(parts[:-1]):
        cur = os.path.join(cur, part)
        cat = dir_category(cat, parent_name, part, cur, i == 0)
        parent_name = part.lower()
    return file_category(parts[-1], cat)


# --------------------------------------------------------------------------- installed apps
@dataclass
class InstalledApp:
    name: str
    publisher: str = ""
    version: str = ""
    install_location: str = ""
    display_icon: str = ""
    uninstall_string: str = ""
    quiet_uninstall: str = ""
    estimated_size: int = 0            # bytes, from registry
    true_size: int = -1                # bytes, from scan, -1 = not measured
    is_game: bool = False
    source: str = "registry"           # registry | steam | epic | xbox
    folder_found: str = ""             # folder matched in the scan
    key_name: str = ""
    extra: dict = field(default_factory=dict)

    @property
    def size(self) -> int:
        return self.true_size if self.true_size >= 0 else self.estimated_size

    @property
    def measured(self) -> bool:
        return self.true_size >= 0


UNINSTALL_PATHS = [
    (0, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall", 0x0100),          # HKLM 64
    (0, r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall", 0x0100),
    (1, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall", 0),               # HKCU
]
GAME_HINTS = ("steamapps", "epic games", "xboxgames", "gog galaxy\\games", "gog games", "riot games",
              "battle.net", "ubisoft", "origin games", "ea games", "rockstar games", "\\games\\")
GAME_NAME_HINTS = ("steam app", "epic games", "fortnite", "minecraft", "valorant", "league of legends")


def _val(key, name, default=None):
    try:
        v, _ = winreg.QueryValueEx(key, name)
        return v
    except OSError:
        return default


def _clean_icon(raw: str) -> str:
    if not raw:
        return ""
    raw = os.path.expandvars(raw.strip())
    if raw.startswith('"'):
        end = raw.find('"', 1)
        raw = raw[1:end] if end > 0 else raw[1:]
    else:
        raw = re.sub(r",\s*-?\d+$", "", raw)
    raw = re.sub(r",\s*-?\d+$", "", raw)
    return raw.strip()


def _clean_location(raw: str) -> str:
    if not raw:
        return ""
    raw = os.path.expandvars(str(raw).strip().strip('"'))
    return raw.rstrip("\\/") if len(raw) > 3 else raw


def _guess_location_from_icon(icon: str) -> str:
    if icon and icon.lower().endswith((".exe", ".ico")):
        d = os.path.dirname(icon)
        low = d.lower()
        if d and "\\windows\\" not in low and not low.endswith("\\windows") and os.path.isdir(d):
            return d
    return ""


def read_registry_apps() -> list[InstalledApp]:
    """Read HKLM, HKLM\\WOW6432Node and HKCU uninstall keys."""
    apps: dict[tuple, InstalledApp] = {}
    if winreg is None:
        return []
    hives = (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER)
    for hive_i, sub, flag in UNINSTALL_PATHS:
        try:
            root = winreg.OpenKey(hives[hive_i], sub, 0, winreg.KEY_READ | flag)
        except OSError:
            continue
        with root:
            try:
                count = winreg.QueryInfoKey(root)[0]
            except OSError:
                continue
            for i in range(count):
                try:
                    kn = winreg.EnumKey(root, i)
                    with winreg.OpenKey(root, kn) as k:
                        name = _val(k, "DisplayName")
                        if not name or not str(name).strip():
                            continue
                        if _val(k, "SystemComponent", 0) == 1:
                            continue
                        if _val(k, "ParentKeyName") or _val(k, "ParentDisplayName"):
                            continue
                        name = str(name).strip()
                        if re.match(r"^(KB\d+|Security Update|Update for)", name, re.I):
                            continue
                        icon = _clean_icon(str(_val(k, "DisplayIcon", "") or ""))
                        loc = _clean_location(_val(k, "InstallLocation", "") or "")
                        if loc and not os.path.isdir(loc):
                            loc = ""
                        if not loc:
                            loc = _guess_location_from_icon(icon)
                        unin = str(_val(k, "UninstallString", "") or "")
                        quiet = str(_val(k, "QuietUninstallString", "") or "")
                        est = _val(k, "EstimatedSize", 0) or 0
                        try:
                            est = int(est) * 1024
                        except (TypeError, ValueError):
                            est = 0
                        app = InstalledApp(
                            name=name, publisher=str(_val(k, "Publisher", "") or ""),
                            version=str(_val(k, "DisplayVersion", "") or ""),
                            install_location=loc, display_icon=icon, uninstall_string=unin,
                            quiet_uninstall=quiet, estimated_size=est, key_name=kn)
                        low = (loc + " " + name).lower()
                        app.is_game = any(h in low for h in GAME_HINTS) or any(
                            h in name.lower() for h in GAME_NAME_HINTS) or kn.lower().startswith("steam app ")
                        ident = (name.lower(), loc.lower())
                        if ident not in apps or (est > apps[ident].estimated_size):
                            apps[ident] = app
                except OSError:
                    continue
    return list(apps.values())


def _read_acf(path: str) -> dict:
    out: dict = {}
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            txt = f.read()
    except OSError:
        return out
    for key in ("appid", "name", "installdir", "SizeOnDisk"):
        m = re.search(r'"%s"\s+"([^"]*)"' % key, txt)
        if m:
            out[key] = m.group(1)
    return out


def find_steam_libraries() -> list[str]:
    """Return steamapps folders: from the registry Steam path and libraryfolders.vdf."""
    libs: list[str] = []
    steam_path = ""
    if winreg is not None:
        for hive, sub, val in ((winreg.HKEY_CURRENT_USER, r"SOFTWARE\Valve\Steam", "SteamPath"),
                               (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Valve\Steam", "InstallPath")):
            try:
                with winreg.OpenKey(hive, sub) as k:
                    steam_path = str(winreg.QueryValueEx(k, val)[0])
                    break
            except OSError:
                continue
    steam_path = os.path.normpath(steam_path) if steam_path else ""
    if steam_path:
        libs.append(os.path.join(steam_path, "steamapps"))
        vdf = os.path.join(steam_path, "steamapps", "libraryfolders.vdf")
        try:
            with open(vdf, "r", encoding="utf-8", errors="replace") as f:
                for m in re.finditer(r'"path"\s+"([^"]+)"', f.read()):
                    libs.append(os.path.join(m.group(1).replace("\\\\", "\\"), "steamapps"))
        except OSError:
            pass
    seen, out = set(), []
    for l in libs:
        k = os.path.normcase(l)
        if k not in seen and os.path.isdir(l):
            seen.add(k)
            out.append(l)
    return out


def read_steam_games() -> list[InstalledApp]:
    games: list[InstalledApp] = []
    for lib in find_steam_libraries():
        try:
            names = os.listdir(lib)
        except OSError:
            continue
        for fn in names:
            if not (fn.startswith("appmanifest_") and fn.endswith(".acf")):
                continue
            d = _read_acf(os.path.join(lib, fn))
            if not d.get("name") or not d.get("installdir"):
                continue
            loc = os.path.join(lib, "common", d["installdir"])
            if not os.path.isdir(loc):
                continue
            try:
                est = int(d.get("SizeOnDisk", "0"))
            except ValueError:
                est = 0
            games.append(InstalledApp(
                name=d["name"], publisher="Steam", install_location=loc,
                uninstall_string="steam://uninstall/" + d.get("appid", ""), estimated_size=est,
                is_game=True, source="steam", key_name="steam_" + d.get("appid", "")))
    return games


def read_epic_games() -> list[InstalledApp]:
    games: list[InstalledApp] = []
    manifests = os.path.join(os.environ.get("PROGRAMDATA", r"C:\ProgramData"),
                             "Epic", "EpicGamesLauncher", "Data", "Manifests")
    try:
        files = [f for f in os.listdir(manifests) if f.lower().endswith(".item")]
    except OSError:
        return games
    import json
    for fn in files:
        try:
            with open(os.path.join(manifests, fn), "r", encoding="utf-8", errors="replace") as f:
                d = json.load(f)
        except (OSError, ValueError):
            continue
        loc = d.get("InstallLocation") or ""
        name = d.get("DisplayName") or ""
        if not name or not os.path.isdir(loc):
            continue
        games.append(InstalledApp(
            name=name, publisher="Epic Games", install_location=os.path.normpath(loc),
            estimated_size=int(d.get("InstallSize", 0) or 0), is_game=True, source="epic",
            uninstall_string="com.epicgames.launcher://apps/%s?action=launch" % d.get("AppName", ""),
            key_name="epic_" + str(d.get("AppName", "")), extra={"epic_uninstall": True}))
    return games


def load_installed_apps() -> list[InstalledApp]:
    """All installed apps/games, with launcher games merged in (no duplicates by location)."""
    apps = read_registry_apps()
    have = {os.path.normcase(a.install_location) for a in apps if a.install_location}
    for extra in read_steam_games() + read_epic_games():
        key = os.path.normcase(extra.install_location)
        if key in have:
            for a in apps:
                if os.path.normcase(a.install_location) == key:
                    a.is_game = True
                    if extra.source == "steam":
                        a.extra["steam_uninstall"] = extra.uninstall_string
            continue
        # drop registry "Steam App NNN" entries superseded by the manifest
        have.add(key)
        apps.append(extra)
    return apps


# --------------------------------------------------------------------------- scan cross-reference
def _norm_name(s: str) -> str:
    s = re.sub(r"\(.*?\)|\[.*?\]", " ", s.lower())
    s = re.sub(r"\b(x64|x86|64-bit|32-bit|version|ver|edition|the|inc|llc|corporation)\b", " ", s)
    s = re.sub(r"[\d.]+$", " ", s.strip())
    return re.sub(r"[^a-z0-9]+", "", s)


def _candidate_dirs(roots: list) -> list:
    """Directories under Program Files, Steam/Epic/Xbox libraries, found in scanned trees."""
    cands = []
    containers = {"program files", "program files (x86)", "common", "epic games", "xboxgames",
                  "games", "programdata"}
    for root in roots:
        stack = [(root, 0)]
        while stack:
            node, depth = stack.pop()
            if depth > 6:
                continue
            for ch in node.children:
                if not ch.is_dir:
                    continue
                low = ch.name.lower()
                if low in containers or (low == "common" and node.name.lower() == "steamapps"):
                    if low == "programdata":
                        # AppData-style app folders live here
                        cands.extend(c for c in ch.children if c.is_dir)
                    else:
                        cands.extend(c for c in ch.children if c.is_dir)
                if depth < 5 and low not in ("windows", "winsxs", "$recycle.bin", "node_modules"):
                    stack.append((ch, depth + 1))
    return cands


def attach_true_sizes(apps: list[InstalledApp], roots: list) -> None:
    """Fill app.true_size from scanned folder sizes; fuzzy match when InstallLocation is blank."""
    from scanner import find_node  # local import avoids cycle at module load

    if not roots:
        return
    cands = _candidate_dirs(roots)
    cand_norm = [(c, _norm_name(c.name)) for c in cands]
    used: set[int] = set()
    for app in apps:
        app.true_size = -1
        app.folder_found = ""
        node = None
        if app.install_location:
            for r in roots:
                node = find_node(r, app.install_location)
                if node is not None:
                    break
        if node is None and cand_norm:
            nn = _norm_name(app.name)
            pub = _norm_name(app.publisher)
            best, best_score = None, 0.0
            for c, cn in cand_norm:
                if not cn or not nn or id(c) in used:
                    continue
                if cn == nn:
                    score = 1.0
                elif len(cn) >= 4 and (cn in nn or nn in cn):
                    score = 0.9
                elif pub and cn == pub:
                    score = 0.6
                else:
                    score = difflib.SequenceMatcher(None, cn, nn).ratio()
                if score > best_score:
                    best, best_score = c, score
            if best is not None and best_score >= 0.82:
                node = best
                used.add(id(best))
        if node is not None:
            app.true_size = node.size
            app.folder_found = node.path
            if not app.install_location:
                app.install_location = node.path
