"""Persist the last scan of each drive so results appear instantly on the next launch."""
from __future__ import annotations

import os
import pickle
import re
import shutil
import sys
import time

from scanner import Node, ScanResult, TopFile
from system_tools import data_dir

VERSION = 1


def _path(drive: str) -> str:
    safe = re.sub(r"[^A-Za-z0-9]", "", drive) or "root"
    return os.path.join(data_dir(), "scan_%s.pkl" % safe)


def _pack(n: Node) -> list:
    return [n.name, n.is_dir, n.size, n.file_count, n.folder_count, n.category, n.small_size, n.small_count,
            [_pack(c) for c in n.children]]


def _unpack(rec: list, parent: "Node | None") -> Node:
    name, is_dir, size, files, folders, cat, ss, sc, kids = rec
    n = Node(name, parent, is_dir, cat)
    n.size, n.file_count, n.folder_count, n.small_size, n.small_count = size, files, folders, ss, sc
    n.children = [_unpack(k, n) for k in kids]
    return n


def save(res: ScanResult) -> None:
    old = sys.getrecursionlimit()
    try:
        sys.setrecursionlimit(max(old, 20000))
        blob = {
            "v": VERSION, "drive": res.drive, "root": _pack(res.root),
            "top": [(f.size, f.path, f.mtime, f.category) for f in res.top_files],
            "cat": res.cat_totals, "ext": res.ext_stats,
            "skipped": res.skipped, "links": res.links_skipped, "files": res.files, "folders": res.folders,
            "elapsed": res.elapsed, "total": res.total, "used": res.used, "free": res.free,
            "at": res.scanned_at,
        }
        tmp = _path(res.drive) + ".tmp"
        with open(tmp, "wb") as fh:
            pickle.dump(blob, fh, protocol=pickle.HIGHEST_PROTOCOL)
        try:
            os.replace(tmp, _path(res.drive))
        except OSError:
            shutil.copyfile(tmp, _path(res.drive))
            os.remove(tmp)
    except (OSError, RecursionError, pickle.PicklingError):
        pass
    finally:
        sys.setrecursionlimit(old)


def load(drive: str) -> "ScanResult | None":
    p = _path(drive)
    if not os.path.isfile(p):
        return None
    old = sys.getrecursionlimit()
    try:
        sys.setrecursionlimit(max(old, 20000))
        with open(p, "rb") as fh:
            b = pickle.load(fh)
        if b.get("v") != VERSION or b.get("drive") != drive:
            return None
        root = _unpack(b["root"], None)
        index: list = []
        stack = [root]
        while stack:
            n = stack.pop()
            for ch in n.children:
                index.append((ch.name.lower(), ch))
                if ch.is_dir and ch.children:
                    stack.append(ch)
        return ScanResult(
            drive=drive, root=root, top_files=[TopFile(*t) for t in b["top"]], cat_totals=b["cat"],
            ext_stats=b["ext"], index=index, skipped=b["skipped"], links_skipped=b["links"], files=b["files"],
            folders=b["folders"], elapsed=b["elapsed"], total=b["total"], used=b["used"], free=b["free"],
            scanned_at=b["at"])
    except (OSError, pickle.UnpicklingError, EOFError, KeyError, ValueError, RecursionError, TypeError):
        return None
    finally:
        sys.setrecursionlimit(old)


def age_text(ts: float) -> str:
    s = max(0, time.time() - ts)
    if s < 3600:
        return "%d min ago" % (s // 60)
    if s < 86400:
        return "%d h ago" % (s // 3600)
    return "%d days ago" % (s // 86400)
