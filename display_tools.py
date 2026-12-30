"""ClearSpace display helpers: video modes, refresh rate and wallpaper settings through the Win32 API."""
from __future__ import annotations

import ctypes
import os
import winreg
from ctypes import wintypes

ENUM_CURRENT_SETTINGS = -1
SPI_SETDESKWALLPAPER = 0x0014
SPI_GETDESKWALLPAPER = 0x0073
SPIF_UPDATEINI_SEND = 0x01 | 0x02

STYLES = {"Fill": (10, 0), "Fit": (6, 0), "Stretch": (2, 0), "Center": (0, 0), "Tile": (0, 1)}


class DEVMODEW(ctypes.Structure):
    _fields_ = [
        ("dmDeviceName", wintypes.WCHAR * 32), ("dmSpecVersion", wintypes.WORD), ("dmDriverVersion", wintypes.WORD),
        ("dmSize", wintypes.WORD), ("dmDriverExtra", wintypes.WORD), ("dmFields", wintypes.DWORD),
        ("dmPositionX", ctypes.c_long), ("dmPositionY", ctypes.c_long), ("dmDisplayOrientation", wintypes.DWORD),
        ("dmDisplayFixedOutput", wintypes.DWORD), ("dmColor", ctypes.c_short), ("dmDuplex", ctypes.c_short),
        ("dmYResolution", ctypes.c_short), ("dmTTOption", ctypes.c_short), ("dmCollate", ctypes.c_short),
        ("dmFormName", wintypes.WCHAR * 32), ("dmLogPixels", wintypes.WORD), ("dmBitsPerPel", wintypes.DWORD),
        ("dmPelsWidth", wintypes.DWORD), ("dmPelsHeight", wintypes.DWORD), ("dmDisplayFlags", wintypes.DWORD),
        ("dmDisplayFrequency", wintypes.DWORD), ("dmICMMethod", wintypes.DWORD), ("dmICMIntent", wintypes.DWORD),
        ("dmMediaType", wintypes.DWORD), ("dmDitherType", wintypes.DWORD), ("dmReserved1", wintypes.DWORD),
        ("dmReserved2", wintypes.DWORD), ("dmPanningWidth", wintypes.DWORD), ("dmPanningHeight", wintypes.DWORD),
    ]


def _enum(device: "str | None", index: int) -> "DEVMODEW | None":
    dm = DEVMODEW()
    dm.dmSize = ctypes.sizeof(DEVMODEW)
    try:
        ok = ctypes.windll.user32.EnumDisplaySettingsW(device, index, ctypes.byref(dm))
    except (OSError, AttributeError):
        return None
    return dm if ok else None


def current_mode(device: "str | None" = None) -> "tuple[int, int, int, int] | None":
    """(width, height, refresh Hz, bits per pixel) of the active mode."""
    dm = _enum(device, ENUM_CURRENT_SETTINGS)
    return (dm.dmPelsWidth, dm.dmPelsHeight, dm.dmDisplayFrequency, dm.dmBitsPerPel) if dm else None


def modes_at(width: int, height: int, device: "str | None" = None) -> list[int]:
    """All refresh rates the display offers at one resolution."""
    rates: set[int] = set()
    i = 0
    while i < 4000:
        dm = _enum(device, i)
        if dm is None:
            break
        if dm.dmPelsWidth == width and dm.dmPelsHeight == height and dm.dmDisplayFrequency > 1:
            rates.add(int(dm.dmDisplayFrequency))
        i += 1
    return sorted(rates)


def best_modes(device: "str | None" = None) -> "tuple[int, int] | None":
    """Highest resolution offered (width, height)."""
    best = None
    i = 0
    while i < 4000:
        dm = _enum(device, i)
        if dm is None:
            break
        t = (int(dm.dmPelsWidth), int(dm.dmPelsHeight))
        if best is None or t[0] * t[1] > best[0] * best[1]:
            best = t
        i += 1
    return best


# ------------------------------------------------------------------------------ wallpaper
def get_wallpaper() -> str:
    buf = ctypes.create_unicode_buffer(520)
    try:
        ctypes.windll.user32.SystemParametersInfoW(SPI_GETDESKWALLPAPER, 520, buf, 0)
    except (OSError, AttributeError):
        return ""
    return buf.value


def get_style() -> str:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Control Panel\Desktop") as k:
            wp = str(winreg.QueryValueEx(k, "WallpaperStyle")[0])
            tile = str(winreg.QueryValueEx(k, "TileWallpaper")[0])
    except OSError:
        return "Fill"
    for name, (a, b) in STYLES.items():
        if str(a) == wp and str(b) == tile:
            return name
    return "Fill"


def set_wallpaper(path: str, style: str = "Fill") -> bool:
    wp, tile = STYLES.get(style, STYLES["Fill"])
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Control Panel\Desktop", 0, winreg.KEY_SET_VALUE) as k:
            winreg.SetValueEx(k, "WallpaperStyle", 0, winreg.REG_SZ, str(wp))
            winreg.SetValueEx(k, "TileWallpaper", 0, winreg.REG_SZ, str(tile))
        return bool(ctypes.windll.user32.SystemParametersInfoW(SPI_SETDESKWALLPAPER, 0, os.path.abspath(path),
                                                              SPIF_UPDATEINI_SEND))
    except (OSError, AttributeError):
        return False
