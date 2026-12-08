"""Read-only, bounded inventory of the default Windows Chromium HTTP cache.

Only regular Simple Cache entry files can be handed to a fresh execution plan.
Blockfile stores share indices and data blocks. Their size is advisory only.
"""
from __future__ import annotations

import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import re
import stat
import time
import uuid


BROWSERS = {
    'chrome': ('Google', 'Chrome', 'chrome.exe'),
    'edge': ('Microsoft', 'Edge', 'msedge.exe'),
}
PROFILE = re.compile(r'(?:Default|Profile [1-9][0-9]{0,5})\Z', re.ASCII)
SIMPLE = re.compile(r'[0-9a-f]{16}_[01s]\Z', re.ASCII)
BLOCK = re.compile(r'(?:data_[0-9]+|f_[0-9a-f]{6,8})\Z', re.ASCII)
SPECIAL = 0x400 | 0x1000 | 0x40000 | 0x400000
MAX_STATE_BYTES = 8 * 1024 * 1024
MAX_PROFILES = 128
MAX_FILES = 20_000
MAX_ENTRIES = 100_000
MAX_SECONDS = 30
OFFICIAL = '请在浏览器的“清除浏览数据”中仅选“缓存的图片和文件”。'


def _local_app_data():
    if os.name != 'nt':
        raise OSError('仅支持 Windows 本机标准用户目录')
    guid = (ctypes.c_ubyte * 16).from_buffer_copy(uuid.UUID('F1B32785-6FBA-4FCF-9D55-7B8E7F157091').bytes_le)
    out = ctypes.c_void_p()
    shell = ctypes.WinDLL('shell32', use_last_error=True)
    get = shell.SHGetKnownFolderPath
    get.argtypes = [ctypes.c_void_p, wintypes.DWORD, wintypes.HANDLE, ctypes.POINTER(ctypes.c_void_p)]
    get.restype = ctypes.c_long
    if get(ctypes.byref(guid), 0, None, ctypes.byref(out)) != 0 or not out.value:
        raise OSError('无法确定当前用户 LocalAppData')
    try:
        result = Path(ctypes.wstring_at(out))
    finally:
        free = ctypes.WinDLL('ole32').CoTaskMemFree
        free.argtypes = [ctypes.c_void_p]
        free(out)
    drive_type = ctypes.WinDLL('kernel32').GetDriveTypeW
    drive_type.argtypes = [wintypes.LPCWSTR]
    drive_type.restype = wintypes.UINT
    if not re.fullmatch(r'[A-Za-z]:', result.drive) or not result.is_absolute() or drive_type(result.anchor) != 3:
        raise ValueError('仅支持本地固定磁盘')
    return result


def _user_data(browser):
    vendor, product, _ = BROWSERS[browser]
    return _local_app_data() / vendor / product / 'User Data'


def browser_profile_root(browser, profile):
    if browser not in BROWSERS or not isinstance(profile, str) or not PROFILE.fullmatch(profile):
        raise ValueError('不支持的浏览器或配置名称')
    return _user_data(browser) / profile / 'Cache' / 'Cache_Data'


def _checked(path, *, directory=False):
    info = os.lstat(path)
    if stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0) & SPECIAL:
        raise ValueError('目录链接、重解析点或云占位')
    if directory and not stat.S_ISDIR(info.st_mode):
        raise ValueError('预期普通目录')
    return info


def _plain_ancestors(path):
    for ancestor in reversed(path.parents):
        _checked(ancestor, directory=True)


def _ordinary_file(path):
    info = _checked(path)
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or not info.st_ino:
        raise ValueError('不是可核验身份的普通单链接文件')
    return info


def _profiles(browser):
    base = _user_data(browser)
    _plain_ancestors(base)
    _checked(base, directory=True)
    path = base / 'Local State'
    info = _ordinary_file(path)
    if info.st_size > MAX_STATE_BYTES:
        raise ValueError('配置清单超过读取上限')
    with path.open('rb') as source:
        opened = os.fstat(source.fileno())
        if (opened.st_dev, opened.st_ino) != (info.st_dev, info.st_ino) or opened.st_nlink != 1:
            raise ValueError('配置清单在读取前已变化')
        raw = source.read(MAX_STATE_BYTES + 1)
    if len(raw) > MAX_STATE_BYTES:
        raise ValueError('配置清单超过读取上限')
    data = json.loads(raw.decode('utf-8-sig'))
    profiles = data.get('profile', {}) if isinstance(data, dict) else None
    registry = profiles.get('info_cache') if isinstance(profiles, dict) else None
    if not isinstance(registry, dict) or len(registry) > MAX_PROFILES:
        raise ValueError('无法确认配置清单或配置数量超限')
    return sorted(name for name, value in registry.items() if PROFILE.fullmatch(name) and isinstance(value, dict))


def trusted_profile(browser, profile):
    if browser not in BROWSERS or not isinstance(profile, str) or not PROFILE.fullmatch(profile):
        return False
    try:
        if profile not in _profiles(browser):
            return False
        prefs = _user_data(browser) / profile / 'Preferences'
        _plain_ancestors(prefs)
        _ordinary_file(prefs)
        return True
    except (OSError, ValueError, RecursionError):
        return False


def safe_cached_filename(name):
    return isinstance(name, str) and bool(SIMPLE.fullmatch(name))


def _record(path):
    info = _ordinary_file(path)
    return {'name': path.name, 'path': str(path), 'bytes': info.st_size, 'mtimeNs': info.st_mtime_ns,
            'ctimeNs': info.st_ctime_ns, 'device': info.st_dev, 'inode': info.st_ino}


def cache_identity(path):
    path = Path(path)
    if not safe_cached_filename(path.name):
        raise ValueError('文件名未命中缓存条目规则')
    _plain_ancestors(path)
    return _record(path)


def supported_cache_layout(root):
    """Recheck the current, caller-pinned cache root immediately before execution."""
    root = Path(root)
    if root.name != 'Cache_Data' or root.parent.name != 'Cache':
        return False
    found = False
    deadline = time.monotonic() + MAX_SECONDS
    try:
        _plain_ancestors(root)
        _checked(root, directory=True)
        with os.scandir(root) as entries:
            for count, entry in enumerate(entries, 1):
                if count > MAX_ENTRIES or time.monotonic() >= deadline or BLOCK.fullmatch(entry.name):
                    return False
                if safe_cached_filename(entry.name):
                    _ordinary_file(root / entry.name)
                    found = True
    except (OSError, ValueError):
        return False
    return found


class _ProcessEntry(ctypes.Structure):
    _fields_ = [('dwSize', wintypes.DWORD), ('cntUsage', wintypes.DWORD),
                ('th32ProcessID', wintypes.DWORD), ('th32DefaultHeapID', ctypes.c_size_t),
                ('th32ModuleID', wintypes.DWORD), ('cntThreads', wintypes.DWORD),
                ('th32ParentProcessID', wintypes.DWORD), ('pcPriClassBase', wintypes.LONG),
                ('dwFlags', wintypes.DWORD), ('szExeFile', ctypes.c_wchar * 260)]


def browser_running(browser):
    """System process snapshot. A process in any user session blocks this rule."""
    if browser not in BROWSERS or os.name != 'nt':
        return None
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    snapshot = kernel.CreateToolhelp32Snapshot
    snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    snapshot.restype = wintypes.HANDLE
    handle = snapshot(2, 0)
    if handle in (None, ctypes.c_void_p(-1).value):
        return None
    try:
        first, following = kernel.Process32FirstW, kernel.Process32NextW
        for call in (first, following):
            call.argtypes = [wintypes.HANDLE, ctypes.POINTER(_ProcessEntry)]
            call.restype = wintypes.BOOL
        entry = _ProcessEntry()
        entry.dwSize = ctypes.sizeof(entry)
        if not first(handle, ctypes.byref(entry)):
            return None
        while True:
            if entry.szExeFile.casefold() == BROWSERS[browser][2]:
                return True
            if not following(handle, ctypes.byref(entry)):
                return False if ctypes.get_last_error() == 18 else None
    finally:
        close = kernel.CloseHandle
        close.argtypes = [wintypes.HANDLE]
        close(handle)


def _group(browser, profile=None, root=None):
    return {'ruleId': browser + '-web-cache-v1', 'browser': browser, 'profile': profile,
            'root': str(root) if root else None, 'status': 'unknown', 'files': [], 'bytes': None,
            'knownBytes': None, 'knownFileCount': 0, 'skipped': 0, 'skipReasons': {}, 'message': ''}


def _skip(group, reason):
    group['skipped'] += 1
    reasons = group['skipReasons']
    reasons[reason] = reasons.get(reason, 0) + 1


def _scan_profile(browser, profile, running, budget):
    root = browser_profile_root(browser, profile)
    group = _group(browser, profile, root)
    mode = None
    files = []
    known_size = known_count = 0
    try:
        prefs = root.parents[1] / 'Preferences'
        _plain_ancestors(prefs)
        _ordinary_file(prefs)
        _plain_ancestors(root)
        _checked(root, directory=True)
        with os.scandir(root) as entries:
            for entry in entries:
                if budget['entries'] <= 0 or time.monotonic() >= budget['deadline']:
                    group.update(status='partial', message='达到时间或条目上限，不能生成本组清理计划。')
                    break
                budget['entries'] -= 1
                name = entry.name
                simple = safe_cached_filename(name)
                block = bool(BLOCK.fullmatch(name))
                if block:
                    mode = 'block'
                elif simple and mode is None:
                    mode = 'simple'
                if not simple and not block:
                    _skip(group, 'not-cache-entry')
                    continue
                try:
                    record = _record(root / name)
                except (ValueError, OSError):
                    _skip(group, 'unsafe-or-unreadable')
                    continue
                known_count += 1
                known_size += record['bytes']
                if simple and mode != 'block' and running is False:
                    if budget['files'] <= 0:
                        group.update(status='partial', message='候选文件达到上限，本组仅展示已识别占用。')
                        break
                    budget['files'] -= 1
                    files.append(record)
        group.update(knownBytes=known_size, knownFileCount=known_count)
        if group['status'] == 'partial':
            return group
        if mode == 'block':
            group.update(status='unsupported', message='检测到共享索引的块缓存，所示为已识别数据文件的逻辑大小。' + OFFICIAL)
        elif running is not False:
            status = 'running' if running is True else 'unknown'
            group.update(status=status, message='浏览器正在运行或无法确认已完全退出。关闭后重新体检。' + OFFICIAL)
        elif mode is None and group['skipped']:
            group.update(status='unsupported', message='此缓存目录未发现支持的独立条目格式。' + OFFICIAL)
        elif group['skipReasons'].get('unsafe-or-unreadable'):
            group.update(status='partial', message='部分匹配项不是安全普通文件或无法读取，本组不生成计划。')
        else:
            if browser_running(browser) is not False:
                group.update(status='unknown', message='扫描期间进程状态发生变化。关闭浏览器后重新体检。')
            else:
                group.update(status='ready', files=files, bytes=sum(f['bytes'] for f in files),
                             message='仅匹配网页缓存目录中的 Chromium Simple Cache 独立条目。')
    except FileNotFoundError:
        group.update(status='missing', message='配置或标准缓存目录未找到。')
    except (OSError, ValueError):
        group.update(status='unknown', message='存在链接、云占位、访问限制或文件变化，无法安全核验。')
    return group


def discover_browser_cache(browser='all', *, max_files=MAX_FILES, max_seconds=None, max_entries=None):
    """Return local metadata only. Caller cannot override trusted roots or authorize deletion here."""
    if browser not in (*BROWSERS, 'all') or type(max_files) is not int or not 1 <= max_files <= MAX_FILES:
        raise ValueError('浏览器或清理体检上限无效')
    seconds = MAX_SECONDS if max_seconds is None else max_seconds
    entries = MAX_ENTRIES if max_entries is None else max_entries
    if type(seconds) not in (int, float) or not 0 < seconds < float('inf') or type(entries) is not int or entries < 1:
        raise ValueError('浏览器体检时间和条目上限必须为正数')
    seconds, entries = min(seconds, MAX_SECONDS), min(entries, MAX_ENTRIES)
    rules = []
    budget = {'files': max_files, 'entries': entries, 'deadline': time.monotonic() + seconds}
    for name in BROWSERS if browser == 'all' else [browser]:
        try:
            profiles = _profiles(name)
        except FileNotFoundError:
            group = _group(name)
            group.update(status='missing', message='未找到标准稳定版用户数据目录或配置清单。')
            rules.append(group)
            continue
        except (OSError, ValueError, RecursionError):
            group = _group(name)
            group.update(message='无法从标准配置清单确认用户目录。')
            rules.append(group)
            continue
        if not profiles:
            group = _group(name)
            group.update(status='missing', message='没有已注册的 Default 或 Profile N 配置。')
            rules.append(group)
            continue
        running = browser_running(name)
        for profile in profiles:
            if budget['entries'] <= 0 or time.monotonic() >= budget['deadline']:
                group = _group(name, profile)
                group.update(status='partial', message='已达到浏览器检查预算，此配置待单独复查。')
                rules.append(group)
            else:
                rules.append(_scan_profile(name, profile, running, budget))
    return {'version': 1, 'rules': rules, 'limits': {'maxFiles': max_files, 'maxEntries': entries,
            'maxSeconds': seconds, 'visitedEntries': entries - budget['entries']}, 'warnings': []}
