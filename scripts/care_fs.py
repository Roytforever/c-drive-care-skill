"""Metadata-only traversal for the targeted rules. No shell or write operations."""
from collections import Counter
from contextlib import contextmanager, ExitStack
import ctypes
from ctypes import wintypes
from dataclasses import dataclass, field
from datetime import datetime, timezone
import os
from pathlib import Path
import stat
import time
from threading import Lock
import uuid

from .cache_inventory import SPECIAL, checked_info, local_path
from . import cleanup_windows as win


KNOWN_FOLDERS = {
    'home': '5E6C858F-0E22-4760-9AFE-EA3317B67173',
    'local': 'F1B32785-6FBA-4FCF-9D55-7B8E7F157091',
    'roaming': '3EB685DB-65F9-4CF6-A03A-E3EF65729F3D',
    'documents': 'FDD39AD0-238F-46AF-ADB4-6C85480369C7',
    'downloads': '374DE290-123F-4565-9164-39C4925E467B',
    'desktop': 'B4BFCC3A-DB2C-424C-B029-7FE99A87C641',
    'pictures': '33E28130-4E1E-4676-835A-98395C3BC3BB',
    'videos': '18989B1D-99B5-455B-841C-AB7C74E4DDFC',
    'windows': 'F38BF404-1D43-42F2-9305-67DE0B28FC23',
    'programdata': '62AB5D82-FDC1-4DC3-A9DD-070D1D495D97',
}


def windows_folders(wanted=None):
    """KF_FLAG_DONT_VERIFY obtains redirects without contacting their destinations."""
    shell, ole = ctypes.WinDLL('shell32'), ctypes.WinDLL('ole32')
    get = win.api(shell, 'SHGetKnownFolderPath',
                  [ctypes.c_void_p, wintypes.DWORD, wintypes.HANDLE, ctypes.POINTER(ctypes.c_void_p)],
                  ctypes.c_long)
    free = win.api(ole, 'CoTaskMemFree', [ctypes.c_void_p], None)
    data = {'drive': Path('C:/')}
    for name, guid in KNOWN_FOLDERS.items():
        if wanted is not None and name not in wanted:
            continue
        buffer = ctypes.create_string_buffer(uuid.UUID(guid).bytes_le)
        out = ctypes.c_void_p()
        try:
            ok = get(buffer, 0x4000, None, ctypes.byref(out)) == 0
            data[name] = Path(ctypes.wstring_at(out)) if ok and out.value else None
        finally:
            if out.value:
                free(out)
    return data


def inside(path, root):
    path, root = Path(path), Path(root)
    return (local_path(str(path)) and '..' not in path.parts and
            path.is_relative_to(root))


class LimitReached(Exception):
    pass


class SharedEntries:
    """Reserve half a fair share for each category, lending unused entries to the others."""
    def __init__(self, maximum, categories):
        self.free = maximum
        self.floor = maximum // (2 * len(categories))
        self.used = dict.fromkeys(categories, 0)
        self.lock = Lock()

    def claim(self, category, count):
        with self.lock:
            reserved = sum(max(0, self.floor - used) for name, used in self.used.items() if name != category)
            claimed = min(count, max(0, self.free - reserved))
            self.free -= claimed
            self.used[category] += claimed
            return claimed

    def release(self, category, count):
        with self.lock:
            self.used[category] -= count
            self.free += count

    def finish(self, category):
        with self.lock:
            self.used.pop(category)


class Budget:
    def __init__(self, entries, seconds, scope_entries, scope_seconds, shared=None, category=None):
        self.remaining = entries
        self.deadline = time.monotonic() + seconds
        self.scope_entries = scope_entries
        self.scope_seconds = scope_seconds
        self.shared = shared
        self.category = category

    def claim(self, count):
        count = min(count, self.remaining)
        if self.shared is not None:
            count = self.shared.claim(self.category, count)
        self.remaining -= count
        return count

    def release(self, count):
        self.remaining += count
        if self.shared is not None:
            self.shared.release(self.category, count)

    def time_left(self):
        return max(0, self.deadline - time.monotonic())

    def exhausted(self):
        return self.remaining <= 0 or not self.time_left()

    def scope(self):
        return ScopeBudget(self)


class ScopeBudget:
    def __init__(self, total):
        self.total = total
        self.remaining = total.scope_entries
        self.deadline = min(total.deadline, time.monotonic() + total.scope_seconds)

    def take(self):
        if self.remaining <= 0 or self.total.remaining <= 0 or time.monotonic() >= self.deadline:
            raise LimitReached
        if self.total.claim(1) != 1:
            raise LimitReached
        self.remaining -= 1


@dataclass
class Tally:
    count: int = 0
    size: int = 0
    samples: list = field(default_factory=list)

    def add(self, path, size, root=None, modified=None):
        self.count += 1
        self.size += size
        item = {'path': path.name, 'bytes': size}
        if modified is not None:
            item['modifiedAt'] = modified_at(modified)
        if root is not None and path.parent != root:
            item['relativePath'] = str(path.relative_to(root))
        self.samples.append(item)
        self.samples.sort(key=lambda sample: (-sample['bytes'], sample.get('relativePath', sample['path'])))
        del self.samples[3:]


@dataclass
class Coverage:
    exists: bool = True
    issues: Counter = field(default_factory=Counter)

    def describe(self):
        return '、'.join(f'{reason}（{count} 处）' for reason, count in self.issues.items())


def modified_at(timestamp):
    try:
        return datetime.fromtimestamp(timestamp, timezone.utc).isoformat(timespec='seconds').replace('+00:00', 'Z')
    except (OSError, ValueError, OverflowError):
        return None


def ordinary(info):
    return not (stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0) & SPECIAL)


@contextmanager
def directory_access(path, handles, pinned_ancestor=None):
    if handles is None:
        if not stat.S_ISDIR(checked_info(path).st_mode):
            raise ValueError
        yield
        return
    # FILE_SHARE_READ | FILE_SHARE_WRITE permits normal activity. Withhold
    # delete sharing until enumeration finishes so no ancestor can be replaced.
    with ExitStack() as stack:
        if pinned_ancestor is None:
            chain = (*reversed(path.parents), path)
        else:
            suffix = path.relative_to(pinned_ancestor)
            chain = (pinned_ancestor.joinpath(*suffix.parts[:i]) for i in range(1,len(suffix.parts)+1))
        for part in chain:
            handle = stack.enter_context(handles._handle(part, 0x80, 3, directory=True))
            attrs = handles._query(handle, 0, win.BasicInfo).attrs
            if not attrs & 0x10 or attrs & SPECIAL:
                raise ValueError
        yield


def walk(path, drive, budget, visit, descend=None, directory_visitor=None, *, with_mtime=False):
    """Walk one pinned lexical scope. Callers may prune subtrees before enumeration.

    Scope ancestors stay pinned across the walk. Descendants are checked when dequeued. Windows
    DirEntry.stat can return zero for nlink/ino, so verify files with lstat.
    """
    result = Coverage()
    if not inside(path, drive) or path == drive:
        result.issues['路径不在指定本地范围'] += 1
        return result
    scope = budget.scope()
    try:
        scope.take()
        initial = checked_info(path)
    except FileNotFoundError:
        result.exists = False
        return result
    except (OSError, ValueError):
        result.issues['链接、云占位或读取受限'] += 1
        return result
    except LimitReached:
        result.issues['达到扫描上限'] += 1
        return result
    if not stat.S_ISDIR(initial.st_mode):
        result.issues['目录类型发生变化'] += 1
        return result
    handles = win.WindowsHandles() if os.name == 'nt' else None
    try:
        with directory_access(path, handles):
            _walk_pinned(path, handles, scope, result, visit, descend, directory_visitor, with_mtime)
    except (OSError, ValueError):
        result.issues['读取受限或目录已变化'] += 1
    return result


def _walk_pinned(path, handles, scope, result, visit, descend, directory_visitor, with_mtime):
    pending = [(path, ())]
    try:
        while pending:
            directory, parent_parts = pending.pop()
            try:
                # Entries are accessed only after their ancestor chain is checked.
                with directory_access(directory, handles, pinned_ancestor=path), os.scandir(directory) as entries:
                    for entry in entries:
                        scope.take()
                        child = Path(entry.path)
                        parts = parent_parts + (entry.name.casefold(),)
                        try:
                            info = entry.stat(follow_symlinks=False)
                            if not ordinary(info):
                                result.issues['跳过链接或云占位'] += 1
                            elif stat.S_ISDIR(info.st_mode):
                                if directory_visitor:
                                    directory_visitor(child, parts)
                                if descend is None or descend(parts):
                                    pending.append((child, parts))
                            elif stat.S_ISREG(info.st_mode):
                                if os.name == 'nt':
                                    info = os.lstat(child)
                                if (not ordinary(info) or not stat.S_ISREG(info.st_mode)
                                        or info.st_nlink != 1 or not info.st_ino):
                                    result.issues['跳过多链接或身份不明的文件'] += 1
                                else:
                                    if with_mtime:
                                        visit(child, parts, info.st_size, info.st_mtime)
                                    else:
                                        visit(child, parts, info.st_size)
                        except (OSError, ValueError):
                            result.issues['读取受限或条目已变化'] += 1
            except (OSError, ValueError):
                result.issues['读取受限或目录已变化'] += 1
    except LimitReached:
        result.issues['达到扫描上限'] += 1
