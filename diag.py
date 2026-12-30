"""ClearSpace diagnostics: read-only collectors for PC health, freezes, crashes and app hangs. No Qt in here."""
from __future__ import annotations

import csv
import io
import json
import os
import shutil
import subprocess
import time
import xml.etree.ElementTree as ET
from collections import Counter
from dataclasses import dataclass, field

import psutil

CREATE_NO_WINDOW = 0x08000000
NS = {"e": "http://schemas.microsoft.com/win/2004/08/events/event"}
DAYS = 30


@dataclass
class Event:
    log: str
    event_id: int
    provider: str
    when: float
    data: list[str] = field(default_factory=list)


def _run(cmd: list[str], timeout: int = 40) -> str:
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, errors="replace", timeout=timeout,
                           creationflags=CREATE_NO_WINDOW)
        return r.stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def query_events(log: str, ids: list[int], days: int = DAYS, limit: int = 200) -> list[Event]:
    """Newest-first events from a Windows event log. Empty list when the log cannot be read."""
    cond = " or ".join("EventID=%d" % i for i in ids)
    q = "*[System[(%s) and TimeCreated[timediff(@SystemTime) <= %d]]]" % (cond, days * 86400 * 1000)
    out = _run(["wevtutil", "qe", log, "/q:" + q, "/c:%d" % limit, "/rd:true", "/f:xml"])
    if not out.strip():
        return []
    events: list[Event] = []
    try:
        root = ET.fromstring("<Events>" + out + "</Events>")
    except ET.ParseError:
        return []
    for ev in root.findall("e:Event", NS) or root.findall("Event"):
        sysn = ev.find("e:System", NS)
        if sysn is None:
            continue
        try:
            eid = int(sysn.findtext("e:EventID", "0", NS))
            prov = sysn.find("e:Provider", NS).get("Name", "")
            t = sysn.find("e:TimeCreated", NS).get("SystemTime", "")
            when = time.mktime(time.strptime(t[:19], "%Y-%m-%dT%H:%M:%S")) - time.timezone
        except (AttributeError, ValueError):
            continue
        data = [d.text or "" for d in ev.findall("e:EventData/e:Data", NS)]
        events.append(Event(log, eid, prov, when, data))
    return events


def not_responding_now() -> list[str]:
    out = _run(["tasklist", "/FI", "STATUS eq NOT RESPONDING", "/FO", "CSV", "/NH"], 20)
    names = []
    for row in csv.reader(io.StringIO(out)):
        if row and row[0] and not row[0].startswith("INFO"):
            names.append(row[0])
    return names


def disk_health() -> list[dict]:
    out = _run(["powershell", "-NoProfile", "-Command",
                "Get-PhysicalDisk | Select-Object FriendlyName,HealthStatus,MediaType,Size | ConvertTo-Json -Compress"],
               30)
    try:
        d = json.loads(out)
    except ValueError:
        return []
    if isinstance(d, dict):
        d = [d]
    return [{"name": x.get("FriendlyName", "Disk"), "health": str(x.get("HealthStatus", "")),
             "media": str(x.get("MediaType", "")), "size": x.get("Size") or 0} for x in d]


# ------------------------------------------------------------------------------ freeze / crash analysis
@dataclass
class Finding:
    level: str           # "bad" | "warn" | "ok" | "info"
    title: str
    detail: str
    action: str = ""     # page key the UI can jump to
    action_text: str = ""
    fix: str = ""        # key into fixes.FIXES: a one-click repair


def analyse_freezes() -> dict:
    """Why is the PC freezing or crashing? Reads System/Application logs of the last 30 days."""
    sysev = query_events("System", [41, 6008, 1001, 2004, 7, 11, 51, 55, 153, 17, 18, 19, 20, 129, 4101], DAYS)
    appev = query_events("Application", [1002, 1000], DAYS)
    findings: list[Finding] = []
    by_id: Counter = Counter()
    for e in sysev:
        key = e.event_id
        if e.provider.lower().startswith("disk") or e.provider.lower() == "ntfs":
            key = "disk"
        elif "whea" in e.provider.lower():
            key = "whea"
        elif e.event_id == 129:
            key = "storage"
        elif e.event_id == 4101:
            key = "gpu"
        by_id[key] += 1
    bsod = [e for e in sysev if e.event_id == 1001 and "bugcheck" in " ".join(e.data).lower()]
    kp = by_id.get(41, 0)
    if bsod:
        codes = Counter()
        for e in bsod:
            for d in e.data:
                if "0x" in d.lower():
                    codes[d.split()[0][:12]] += 1
                    break
        top = ", ".join("%s x%d" % kv for kv in codes.most_common(3))
        findings.append(Finding("bad", "Blue screens: %d in the last %d days" % (len(bsod), DAYS),
                                "Windows crashed and restarted. Stop codes: %s. Common causes are a bad driver, "
                                "faulty RAM, or overheating. Update graphics and chipset drivers first." % (top or "unknown"),
                                "", "", fix="sfc"))
    elif kp:
        findings.append(Finding("bad", "Unexpected power loss or hard reset: %d time(s)" % kp,
                                "Windows did not shut down cleanly (Kernel-Power 41). That is a power cut, a held "
                                "power button, or a hard freeze that forced a reset. A freeze you had to power-off "
                                "from lands here.", "", ""))
    if by_id.get(6008):
        findings.append(Finding("warn", "Unexpected shutdowns: %d" % by_id[6008],
                                "The previous shutdown was not clean. Check power supply, cables and temperatures."))
    if by_id.get("disk"):
        findings.append(Finding("bad", "Disk errors: %d" % by_id["disk"],
                                "Windows logged read or write problems on a drive. This causes freezes. Back up "
                                "your files, check the cable, and run a disk check (chkdsk) or the drive maker's tool.", fix="chkdsk"))
    if by_id.get("whea"):
        findings.append(Finding("bad", "Hardware errors: %d" % by_id["whea"],
                                "The CPU, RAM or motherboard reported errors (WHEA). Often overheating, an "
                                "overclock, or failing memory. Reset overclocks and clean the fans.", fix="memtest"))
    if by_id.get(2004):
        findings.append(Finding("warn", "Ran out of memory: %d time(s)" % by_id[2004],
                                "Windows ran short of RAM and apps slowed down or closed. Close heavy apps or add RAM.",
                                "ram", "Open Free RAM", fix="ram"))
    if by_id.get("gpu"):
        findings.append(Finding("warn", "Graphics driver resets: %d" % by_id["gpu"],
                                "The GPU stopped answering and the driver restarted. Update or reinstall the "
                                "graphics driver.", fix="driver"))
    if by_id.get("storage"):
        findings.append(Finding("warn", "Storage driver resets: %d" % by_id["storage"],
                                "Windows had to reset a drive controller because a drive stopped answering. "
                                "That shows up as short freezes. Check cables, update the storage driver and firmware.", fix="chkdsk"))
    mem = psutil.virtual_memory()
    if mem.percent >= 88:
        findings.append(Finding("warn", "Memory is almost full right now (%d%%)" % mem.percent,
                                "When RAM runs out Windows swaps to disk and everything stutters.", "ram", "Free RAM", fix="ram"))
    cpu = psutil.cpu_percent(interval=0.6)
    if cpu >= 85:
        findings.append(Finding("warn", "CPU is very busy right now (%d%%)" % cpu,
                                "Something is using almost all of the processor. Open Apps & activity and sort by CPU.",
                                "activity", "Find the app"))
    free_pct = 100.0 * shutil.disk_usage(os.environ.get("SystemDrive", "C:") + "\\").free / max(
        1, shutil.disk_usage(os.environ.get("SystemDrive", "C:") + "\\").total)
    if free_pct < 10:
        findings.append(Finding("warn", "System drive is nearly full (%.0f%% free)" % free_pct,
                                "Windows needs free space for its page file and updates. Below 10% it gets slow.",
                                "junk", "Clean up"))
    uptime_days = (time.time() - psutil.boot_time()) / 86400
    if uptime_days > 14:
        findings.append(Finding("info", "Not restarted for %d days" % uptime_days,
                                "Restarting clears memory leaks and finishes pending updates."))
    disks = disk_health()
    bad = [d for d in disks if d["health"].lower() not in ("healthy", "")]
    if bad:
        findings.append(Finding("bad", "Drive reports a problem: %s" % ", ".join(d["name"] for d in bad),
                                "Windows says this physical drive is not healthy. Back up now."))
    if not findings:
        findings.append(Finding("ok", "No freeze or crash causes found",
                                "No blue screens, hardware errors, disk errors or power losses in the last %d days." % DAYS))
    return {"findings": findings, "counts": dict((str(k), v) for k, v in by_id.items()), "disks": disks,
            "events": len(sysev), "blue": len(bsod)}


def analyse_app_hangs() -> dict:
    """Which apps hang or crash, and which are not responding right now."""
    ev = query_events("Application", [1002, 1000], DAYS, 400)
    hangs: Counter = Counter()
    crashes: Counter = Counter()
    modules: dict[str, Counter] = {}
    last: dict[str, float] = {}
    for e in ev:
        if e.provider not in ("Application Error", "Application Hang"):
            continue
        app = (e.data[0] if e.data else "").strip()
        if not app:
            continue
        if e.event_id == 1002:
            hangs[app] += 1
        else:
            crashes[app] += 1
            if len(e.data) > 3 and e.data[3]:
                modules.setdefault(app, Counter())[e.data[3]] += 1
        last[app] = max(last.get(app, 0), e.when)
    rows = []
    for app in set(hangs) | set(crashes):
        mod = modules.get(app)
        rows.append({"app": app, "hangs": hangs[app], "crashes": crashes[app], "last": last.get(app, 0),
                     "module": mod.most_common(1)[0][0] if mod else ""})
    rows.sort(key=lambda r: r["hangs"] + r["crashes"], reverse=True)
    now = not_responding_now()
    tips = []
    mem = psutil.virtual_memory()
    if mem.percent >= 85:
        tips.append("RAM is %d%% full. Apps freeze when Windows has to swap to disk. Close apps or use Free RAM." % mem.percent)
    if rows and rows[0]["module"].lower() in ("nvwgf2umx.dll", "atidxx64.dll", "igd10iumd64.dll", "nvlddmkm.sys"):
        tips.append("The top crashing app fails inside a graphics driver module (%s). Update the graphics driver."
                    % rows[0]["module"])
    if rows and rows[0]["hangs"] + rows[0]["crashes"] >= 5:
        tips.append("%s failed %d times. Update it, reinstall it, or disable its add-ons and overlays." % (
            rows[0]["app"], rows[0]["hangs"] + rows[0]["crashes"]))
    if not tips and not rows and not now:
        tips.append("No app hangs or crashes recorded in the last %d days." % DAYS)
    return {"rows": rows, "now": now, "tips": tips}


# ------------------------------------------------------------------------------ health score
def health_check(startup_enabled: int) -> dict:
    """Overall score 0-100 plus per-area results and next steps. Read-only."""
    score = 100
    items: list[Finding] = []
    sysdrive = os.environ.get("SystemDrive", "C:") + "\\"
    du = shutil.disk_usage(sysdrive)
    free_pct = 100.0 * du.free / max(1, du.total)
    if free_pct < 10:
        score -= 22
        items.append(Finding("bad", "Storage: only %.0f%% free on %s" % (free_pct, sysdrive),
                             "Windows slows down and cannot install updates when the system drive is this full.",
                             "junk", "Free up space"))
    elif free_pct < 20:
        score -= 10
        items.append(Finding("warn", "Storage: %.0f%% free on %s" % (free_pct, sysdrive),
                             "Getting full. Clean junk and large files before it hurts speed.", "junk", "Free up space"))
    else:
        items.append(Finding("ok", "Storage: %.0f%% free on %s" % (free_pct, sysdrive), "Plenty of room."))
    mem = psutil.virtual_memory()
    if mem.percent >= 92:
        score -= 22
        items.append(Finding("bad", "Memory: %d%% in use" % mem.percent, "RAM is nearly full, so apps will stutter.",
                             "ram", "Free RAM", fix="ram"))
    elif mem.percent >= 80:
        score -= 10
        items.append(Finding("warn", "Memory: %d%% in use" % mem.percent, "High. Close apps you are not using.",
                             "boost", "Boost PC", fix="ram"))
    else:
        items.append(Finding("ok", "Memory: %d%% in use" % mem.percent, "Comfortable."))
    cpu = psutil.cpu_percent(interval=0.5)
    if cpu >= 85:
        score -= 10
        items.append(Finding("warn", "CPU: %d%% busy" % cpu, "Something is working hard right now.",
                             "activity", "Find the app"))
    else:
        items.append(Finding("ok", "CPU: %d%% busy" % cpu, "Idle enough."))
    if startup_enabled > 20:
        score -= 10
        items.append(Finding("warn", "Startup: %d apps launch with Windows" % startup_enabled,
                             "Many startup apps slow down boot and use memory all day.", "startup", "Trim startup"))
    elif startup_enabled > 12:
        score -= 5
        items.append(Finding("info", "Startup: %d apps launch with Windows" % startup_enabled,
                             "A little heavy. Disable ones you do not need.", "startup", "Trim startup"))
    else:
        items.append(Finding("ok", "Startup: %d apps launch with Windows" % startup_enabled, "Lean."))
    up = (time.time() - psutil.boot_time()) / 86400
    if up > 14:
        score -= 6
        items.append(Finding("info", "Uptime: %d days" % up, "A restart clears leaks and applies updates."))
    else:
        items.append(Finding("ok", "Uptime: %.1f days" % up, "Fine."))
    disks = disk_health()
    badd = [d for d in disks if d["health"].lower() not in ("healthy", "")]
    if badd:
        score -= 30
        items.append(Finding("bad", "Drive health: %s" % ", ".join("%s is %s" % (d["name"], d["health"]) for d in badd),
                             "Back up your files now.", "diag", "See diagnostics"))
    elif disks:
        items.append(Finding("ok", "Drive health: %s" % ", ".join("%s OK" % d["name"] for d in disks[:3]),
                             "Windows reports the drives as healthy."))
    plan = _run(["powercfg", "/getactivescheme"], 15).lower()
    if "a1841308-3541-4fab-bc81-f71556f20b4a" in plan:
        score -= 6
        items.append(Finding("warn", "Power plan: Power saver", "Power saver limits CPU speed. "
                             "Fine on battery, slow at a desk.", "", "", fix="power"))
    battery = None
    try:
        battery = psutil.sensors_battery()
    except (AttributeError, OSError):
        pass
    if battery is not None and battery.percent is not None:
        items.append(Finding("ok" if battery.percent > 20 or battery.power_plugged else "warn",
                             "Battery: %d%%%s" % (battery.percent, " (charging)" if battery.power_plugged else ""),
                             "Low battery can make Windows throttle the CPU."))
    return {"score": max(0, min(100, score)), "items": items}
