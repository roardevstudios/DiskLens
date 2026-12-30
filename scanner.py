"""ClearSpace scanner: single-pass os.scandir tree builder on a QThread."""
from __future__ import annotations

import heapq
import multiprocessing
import os
import shutil
import time
from concurrent.futures import FIRST_COMPLETED, ProcessPoolExecutor, wait
from dataclasses import dataclass, field

from PySide6.QtCore import QThread, Signal

import scan_core
from theme import CAT_INDEX, CAT_KEYS

TOP_N = 200
SMALL_FILE_LIMIT = 1024 * 1024          # files below this are aggregated per folder
PROGRESS_INTERVAL = 0.1                 # seconds -> batched signals every 100 ms
REPARSE_SKIP_TAGS = {0xA0000003, 0xA000000C, 0x8000000B, 0x80000018, 0xC0000014}
FILE_ATTR_OFFLINE_MASK = 0x1000 | 0x40000 | 0x400000  # OFFLINE | RECALL_ON_OPEN | RECALL_ON_DATA_ACCESS


class Node:
    """Lightweight tree node. Files below 1 MB are aggregated into the parent's small_* counters."""
    __slots__ = ("name", "parent", "size", "file_count", "folder_count", "category",
                 "children", "is_dir", "small_size", "small_count", "arr")

    def __init__(self, name: str, parent: "Node | None", is_dir: bool, category: str = "other") -> None:
        self.name = name
        self.parent = parent
        self.size = 0
        self.file_count = 0
        self.folder_count = 0
        self.category = category
        self.children: list[Node] = []
        self.is_dir = is_dir
        self.small_size = 0
        self.small_count = 0
        self.arr = None

    @property
    def path(self) -> str:
        names = []
        n = self
        while n is not None:
            names.append(n.name)
            n = n.parent
        names.reverse()
        p = names[0]
        for part in names[1:]:
            p = os.path.join(p, part)
        return p

    def sorted_children(self) -> list["Node"]:
        return sorted(self.children, key=lambda c: c.size, reverse=True)

    def detach(self) -> None:
        """Remove this node from the tree and subtract its size from every ancestor."""
        p = self.parent
        if p is None:
            return
        try:
            p.children.remove(self)
        except ValueError:
            return
        add_folder = 1 if self.is_dir else 0
        files = self.file_count if self.is_dir else 1
        a = p
        while a is not None:
            a.size = max(0, a.size - self.size)
            a.file_count = max(0, a.file_count - files)
            a.folder_count = max(0, a.folder_count - self.folder_count - add_folder)
            a = a.parent
        self.parent = None


def find_node(root: Node, path: str) -> "Node | None":
    """Locate a node by absolute path (case-insensitive); None if outside root or not kept."""
    rp = os.path.normcase(os.path.normpath(root.path))
    tp = os.path.normcase(os.path.normpath(path))
    if tp == rp:
        return root
    prefix = rp if rp.endswith("\\") else rp + "\\"
    if not tp.startswith(prefix):
        return None
    node = root
    for part in tp[len(prefix):].split("\\"):
        if not part:
            continue
        nxt = None
        for ch in node.children:
            if os.path.normcase(ch.name) == part:
                nxt = ch
                break
        if nxt is None:
            return None
        node = nxt
    return node


@dataclass
class TopFile:
    size: int
    path: str
    mtime: float
    category: str


@dataclass
class ScanResult:
    drive: str
    root: Node
    top_files: list[TopFile] = field(default_factory=list)
    cat_totals: dict[str, int] = field(default_factory=dict)
    ext_stats: dict[str, list[int]] = field(default_factory=dict)   # ext -> [bytes, count]
    index: list = field(default_factory=list)                       # (lowercase name, Node) for instant search
    skipped: int = 0
    links_skipped: int = 0
    files: int = 0
    folders: int = 0
    elapsed: float = 0.0
    total: int = 0
    used: int = 0
    free: int = 0
    scanned_at: float = 0.0


class ScanWorker(QThread):
    """Multi-process scanner. The top of the tree is listed here, the remaining folders are farmed out to a
    pool of worker processes (real multi-core, no GIL), then merged and rolled up."""
    progress = Signal(object, object, object, str, object, float)   # files, folders, bytes, path, skipped, fraction
    finished_scan = Signal(object)                                    # ScanResult
    cancelled = Signal()

    SPLIT_AT = 160       # stop expanding in this process once a level has this many folders
    MAX_DEPTH = 5

    def __init__(self, drive: str, parent=None) -> None:
        super().__init__(parent)
        self.drive = drive
        self._cancel = False

    def cancel(self) -> None:
        self._cancel = True

    # -- helpers
    @staticmethod
    def _attach(node: Node, rec: list) -> None:
        node.size, node.file_count, node.folder_count = rec[2], rec[3], rec[4]
        node.category, node.small_size, node.small_count = rec[5], rec[6], rec[7]
        stack = [(node, rec)]
        while stack:
            n, r = stack.pop()
            kids = n.children
            for c in r[8]:
                ch = Node(c[0], n, c[1], c[5])
                ch.size, ch.file_count, ch.folder_count = c[2], c[3], c[4]
                ch.small_size, ch.small_count = c[6], c[7]
                kids.append(ch)
                if c[1] and c[8]:
                    stack.append((ch, c))

    def run(self) -> None:
        t0 = time.perf_counter()
        root_path = self.drive if self.drive.endswith("\\") else self.drive + "\\"
        try:
            du = shutil.disk_usage(root_path)
            total, used, free = du.total, du.used, du.free
        except OSError:
            total = used = free = 0
        n_cat = len(CAT_KEYS)
        cat_idx = CAT_INDEX
        acc = scan_core.Acc()
        root = Node(root_path, None, True, "other")
        root.arr = [0] * n_cat

        # ---- 1. expand the top levels here
        expanded: list[Node] = []
        level = [(root, root_path, None, root_path.lower(), True)]
        tasks: list = []
        depth = 0
        cur_path = root_path
        while level:
            if self._cancel:
                self.cancelled.emit()
                return
            if depth >= 1 and (depth >= self.MAX_DEPTH or len(level) >= self.SPLIT_AT):
                tasks = level
                break
            nxt: list = []
            for node, path, pcat, plc, is_root in level:
                expanded.append(node)
                cur_path = path
                r = scan_core.scan_shallow(path, pcat, plc, is_root, acc)
                if r is None:
                    continue
                dirs, files, fsize, fcount, ss, sc, arr = r
                node.size, node.file_count, node.small_size, node.small_count = fsize, fcount, ss, sc
                node.arr = arr
                for fname, size, cat in files:
                    fn = Node(fname, node, False, cat)
                    fn.size, fn.file_count = size, 1
                    node.children.append(fn)
                for dname, dpath, dcat in dirs:
                    child = Node(dname, node, True, dcat or "other")
                    child.arr = [0] * n_cat if dcat is None else None
                    node.children.append(child)
                    nxt.append((child, dpath, dcat, dname.lower(), False))
            self.progress.emit(sum(c.file_count for c in expanded), 0, sum(c.size for c in expanded),
                               cur_path, acc.skipped + acc.links, 0.0)
            level = nxt
            depth += 1

        # ---- 2. farm the remaining folders out to worker processes
        heaps = [acc.heap]
        cat_tot = [list(acc.cat_tot)]
        ext_list = [acc.exts]
        skipped, links = acc.skipped, acc.links
        frontier_nodes: list[Node] = []
        files_v = multiprocessing.Value("q", 0)
        bytes_v = multiprocessing.Value("q", 0)
        cancel_v = multiprocessing.Value("i", 0)
        base_files = sum(c.file_count for c in expanded)
        base_bytes = sum(c.size for c in expanded)
        done_tasks = 0
        try:
            if tasks:
                workers = max(2, min(os.cpu_count() or 4, 16))
                with ProcessPoolExecutor(max_workers=workers, initializer=scan_core.init_worker,
                                         initargs=(files_v, bytes_v, cancel_v)) as pool:
                    futs = {}
                    for node, path, pcat, plc, _ in tasks:
                        futs[pool.submit(scan_core.scan_subtree, (path, node.name, pcat, plc))] = node
                    pending = set(futs)
                    while pending:
                        if self._cancel:
                            cancel_v.value = 1
                            for f in pending:
                                f.cancel()
                            break
                        done, pending = wait(pending, timeout=PROGRESS_INTERVAL, return_when=FIRST_COMPLETED)
                        for f in done:
                            node = futs[f]
                            res = f.result()
                            self._attach(node, res["tree"])
                            frontier_nodes.append(node)
                            heaps.append(res["heap"])
                            cat_tot.append(res["cat"])
                            ext_list.append(res["exts"])
                            skipped += res["skipped"]
                            links += res["links"]
                            done_tasks += 1
                        fnow = base_files + files_v.value
                        bnow = base_bytes + bytes_v.value
                        self.progress.emit(fnow, 0, bnow, "%s  (%d/%d folders)" % (
                            futs[next(iter(pending))].name if pending else "", done_tasks, len(tasks)),
                            skipped + links, min((bnow / used) if used else 0.0, 0.99))
        except (OSError, RuntimeError, ValueError, ImportError):
            # process pool unavailable (locked-down system): finish the remaining folders in this thread
            for node, path, pcat, plc, _ in tasks:
                if node in frontier_nodes or self._cancel:
                    continue
                res = scan_core.scan_subtree((path, node.name, pcat, plc))
                self._attach(node, res["tree"])
                frontier_nodes.append(node)
                heaps.append(res["heap"])
                cat_tot.append(res["cat"])
                ext_list.append(res["exts"])
                skipped += res["skipped"]
                links += res["links"]
        if self._cancel:
            self.cancelled.emit()
            return

        # ---- 3. roll up the expanded part, build search index
        for fnode in frontier_nodes:
            fnode.arr = None
        order = expanded + frontier_nodes
        for n in reversed(order):
            arr = n.arr
            if arr is not None:
                best, bi = -1, cat_idx["other"]
                for i in range(n_cat):
                    if arr[i] > best:
                        best, bi = arr[i], i
                n.category = CAT_KEYS[bi] if best > 0 else "other"
            p = n.parent
            if p is not None:
                p.size += n.size
                p.file_count += n.file_count
                p.folder_count += n.folder_count + 1
                if p.arr is not None:
                    if arr is not None:
                        for i in range(n_cat):
                            p.arr[i] += arr[i]
                    else:
                        p.arr[cat_idx[n.category]] += n.size
            n.arr = None
        index: list = []
        stack = [root]
        while stack:
            n = stack.pop()
            for ch in n.children:
                index.append((ch.name.lower(), ch))
                if ch.is_dir and ch.children:
                    stack.append(ch)

        merged = heapq.nlargest(TOP_N, (it for h in heaps for it in h))
        top = [TopFile(s, p, m, c) for s, _, p, m, c in merged]
        totals = {CAT_KEYS[i]: sum(c[i] for c in cat_tot) for i in range(n_cat)}
        ext_all: dict[str, list[int]] = {}
        for d in ext_list:
            for k, (b, c) in d.items():
                r = ext_all.get(k)
                if r is None:
                    ext_all[k] = [b, c]
                else:
                    r[0] += b
                    r[1] += c
        res = ScanResult(
            drive=root_path, root=root, top_files=top, cat_totals=totals, ext_stats=ext_all, index=index,
            skipped=skipped, links_skipped=links, files=root.file_count, folders=root.folder_count,
            elapsed=time.perf_counter() - t0, total=total, used=used, free=free, scanned_at=time.time())
        self.progress.emit(res.files, res.folders, root.size, root_path, skipped + links, 1.0)
        self.finished_scan.emit(res)


# --------------------------------------------------------------------------- drives
@dataclass
class DriveInfo:
    path: str
    label: str
    total: int
    used: int
    free: int
    kind: str


def list_drives() -> list[DriveInfo]:
    """Fixed, removable and network drives that are ready."""
    import ctypes
    from ctypes import wintypes

    drives: list[DriveInfo] = []
    try:
        mask = ctypes.windll.kernel32.GetLogicalDrives()
    except (OSError, AttributeError):
        return drives
    kinds = {2: "Removable", 3: "Local disk", 4: "Network"}
    for i in range(26):
        if not mask & (1 << i):
            continue
        path = chr(65 + i) + ":\\"
        dtype = ctypes.windll.kernel32.GetDriveTypeW(path)
        if dtype not in kinds:
            continue
        try:
            du = shutil.disk_usage(path)
        except OSError:
            continue
        buf = ctypes.create_unicode_buffer(261)
        label = ""
        if ctypes.windll.kernel32.GetVolumeInformationW(path, buf, 261, None, None, None, None, 0):
            label = buf.value
        drives.append(DriveInfo(path, label or kinds[dtype], du.total, du.used, du.free, kinds[dtype]))
    return drives
