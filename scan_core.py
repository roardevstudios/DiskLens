"""ClearSpace scan core: Qt-free so worker *processes* import it instantly (true multi-core scanning)."""
from __future__ import annotations

import heapq
import os

from app_detector import dir_category, file_category

CAT_KEYS = ["apps", "cache", "video", "image", "docs", "system", "other"]
CAT_INDEX = {k: i for i, k in enumerate(CAT_KEYS)}
N_CAT = len(CAT_KEYS)
SMALL_FILE_LIMIT = 1024 * 1024
TOP_N = 200
REPARSE_SKIP_TAGS = {0xA0000003, 0xA000000C, 0x8000000B, 0x80000018, 0xC0000014}
FILE_ATTR_OFFLINE_MASK = 0x1000 | 0x40000 | 0x400000

_shared = None


def init_worker(files_v, bytes_v, cancel_v) -> None:
    global _shared
    _shared = (files_v, bytes_v, cancel_v)


class Acc:
    """Accumulators shared by every folder handled in one process/task."""
    __slots__ = ("heap", "cat_tot", "exts", "skipped", "links", "seq")

    def __init__(self) -> None:
        self.heap: list = []
        self.cat_tot = [0] * N_CAT
        self.exts: dict = {}
        self.skipped = 0
        self.links = 0
        self.seq = 0


def scan_shallow(path: str, pcat, parent_lc: str, is_root: bool, acc: Acc):
    """List one folder. Returns (dirs, files, fsize, fcount, small_size, small_count, arr) or None."""
    try:
        it = os.scandir(path)
    except OSError:
        acc.skipped += 1
        return None
    dirs: list = []
    files: list = []
    fsize = fcount = small_size = small_count = 0
    arr = [0] * N_CAT if pcat is None else None
    heap, cat_tot, exts = acc.heap, acc.cat_tot, acc.exts
    with it:
        while True:
            try:
                entry = next(it)
            except StopIteration:
                break
            except OSError:
                acc.skipped += 1
                break
            try:
                if entry.is_symlink():
                    acc.links += 1
                    continue
                is_dir = entry.is_dir(follow_symlinks=False)
                st = entry.stat(follow_symlinks=False)
            except OSError:
                acc.skipped += 1
                continue
            if is_dir:
                tag = getattr(st, "st_reparse_tag", 0)
                if tag and tag in REPARSE_SKIP_TAGS:
                    acc.links += 1
                    continue
                name = entry.name
                cpath = entry.path
                dirs.append((name, cpath, dir_category(pcat, parent_lc, name, cpath, is_root)))
                continue
            size = st.st_size
            if getattr(st, "st_file_attributes", 0) & FILE_ATTR_OFFLINE_MASK:
                size = 0
            fname = entry.name
            fcount += 1
            fsize += size
            cat = file_category(fname, pcat)
            ci = CAT_INDEX[cat]
            if arr is not None:
                arr[ci] += size
            cat_tot[ci] += size
            dot = fname.rfind(".")
            ek = fname[dot:].lower() if dot > 0 else "(none)"
            rec = exts.get(ek)
            if rec is None:
                exts[ek] = [size, 1]
            else:
                rec[0] += size
                rec[1] += 1
            if size >= SMALL_FILE_LIMIT:
                files.append((fname, size, cat))
            else:
                small_size += size
                small_count += 1
            if size > 0 and (len(heap) < TOP_N or size > heap[0][0]):
                acc.seq += 1
                item = (size, acc.seq, entry.path, st.st_mtime, cat)
                if len(heap) < TOP_N:
                    heapq.heappush(heap, item)
                else:
                    heapq.heapreplace(heap, item)
    return dirs, files, fsize, fcount, small_size, small_count, arr


def scan_subtree(task):
    """Scan a whole subtree serially (runs inside a worker process).
    Node record: [name, is_dir, size, files, folders, category, small_size, small_count, children]."""
    path, name, pcat, parent_lc = task
    acc = Acc()
    files_v, bytes_v, cancel_v = _shared if _shared else (None, None, None)
    root = [name, True, 0, 0, 0, pcat or "other", 0, 0, [], None, pcat]
    stack = [(root, path, pcat, parent_lc)]
    order = []
    pend_f = pend_b = 0
    cancelled = False
    while stack:
        rec, p, pc, plc = stack.pop()
        order.append(rec)
        r = scan_shallow(p, pc, plc, False, acc)
        if r is None:
            continue
        dirs, files, fsize, fcount, ss, sc, arr = r
        rec[2], rec[3], rec[6], rec[7], rec[9] = fsize, fcount, ss, sc, arr
        ch = rec[8]
        for fname, size, cat in files:
            ch.append([fname, False, size, 1, 0, cat, 0, 0, None])
        for dname, dpath, dcat in dirs:
            child = [dname, True, 0, 0, 0, dcat or "other", 0, 0, [], None, dcat]
            ch.append(child)
            stack.append((child, dpath, dcat, dname.lower()))
        pend_f += fcount
        pend_b += fsize
        if files_v is not None and pend_f >= 4096:
            with files_v.get_lock():
                files_v.value += pend_f
            with bytes_v.get_lock():
                bytes_v.value += pend_b
            pend_f = pend_b = 0
            if cancel_v.value:
                cancelled = True
                break
    if files_v is not None and (pend_f or pend_b):
        with files_v.get_lock():
            files_v.value += pend_f
        with bytes_v.get_lock():
            bytes_v.value += pend_b
    # roll up (children come after parents in `order`, so walk it backwards)
    index_of = {id(r): r for r in order}
    parent_of: dict = {}
    for r in order:
        for c in r[8]:
            if c[1]:
                parent_of[id(c)] = r
    for r in reversed(order):
        arr = r[9]
        if arr is not None:
            best, bi = -1, CAT_INDEX["other"]
            for i in range(N_CAT):
                if arr[i] > best:
                    best, bi = arr[i], i
            r[5] = CAT_KEYS[bi] if best > 0 else "other"
        par = parent_of.get(id(r))
        if par is not None:
            par[2] += r[2]
            par[3] += r[3]
            par[4] += r[4] + 1
            if par[9] is not None:
                if arr is not None:
                    for i in range(N_CAT):
                        par[9][i] += arr[i]
                else:
                    par[9][CAT_INDEX[r[5]]] += r[2]
        del r[9:]
    del index_of
    return {"tree": root, "heap": acc.heap, "cat": acc.cat_tot, "exts": acc.exts,
            "skipped": acc.skipped, "links": acc.links, "cancelled": cancelled}
