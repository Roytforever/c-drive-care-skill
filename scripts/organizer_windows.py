"""Pinned Windows file identities and recycle-only Shell operations for the organizer."""
from contextlib import contextmanager, ExitStack
import ctypes
from ctypes import wintypes as w
from datetime import datetime, timezone
import hashlib
import os
from pathlib import Path
import re
import uuid

from . import cleanup_windows as win
from .care_fs import directory_access


BLOCK = 1024 * 1024
ZONE = ':Zone.Identifier'
BAD_FILE = win.WindowsHandles.BAD_FILE | 0x4000 | 0x200  # encrypted or sparse


def local_path(value):
    value = os.fspath(value)
    path = Path(value)
    if (not path.is_absolute() or not re.fullmatch(r'[a-zA-Z]:', path.drive)
            or '..' in path.parts or any(':' in part or part.endswith((' ', '.'))
            or re.fullmatch(r'(?:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\..*)?', part, re.I)
            for part in path.parts[1:])):
        raise ValueError('请选择本地固定盘的规范绝对路径')
    return path


def modified_at(ticks):
    return datetime.fromtimestamp((ticks - 116444736000000000) / 10_000_000, timezone.utc).isoformat()


def streams(handles, handle):
    data = ctypes.create_string_buffer(65536)
    win.checked(handles.info(handle, 7, data, len(data)))
    raw, offset, names = data.raw, 0, set()
    while True:
        following = int.from_bytes(raw[offset:offset + 4], 'little')
        length = int.from_bytes(raw[offset + 4:offset + 8], 'little')
        size = int.from_bytes(raw[offset + 8:offset + 16], 'little')
        if not 0 < length <= len(raw) - offset - 24:
            raise ValueError('无法核验数据流名称')
        name = raw[offset + 24:offset + 24 + length].decode('utf-16-le')
        if name not in ('::$DATA', ZONE + ':$DATA') or (name != '::$DATA' and size > BLOCK):
            raise ValueError('包含无法完整保留的数据流')
        names.add(name)
        if not following:
            break
        if following < length + 24 or offset + following > len(raw) - 24:
            raise ValueError('无法核验数据流布局')
        offset += following
    if '::$DATA' not in names:
        raise ValueError('无法读取主数据流')
    return ZONE + ':$DATA' in names


def read_handle(handle, writable=False):
    import msvcrt
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    process = win.api(kernel, 'GetCurrentProcess', [], w.HANDLE)()
    duplicate = win.api(kernel, 'DuplicateHandle', [w.HANDLE, w.HANDLE, w.HANDLE, ctypes.POINTER(w.HANDLE),
                         w.DWORD, w.BOOL, w.DWORD], w.BOOL)
    new = w.HANDLE()
    win.checked(duplicate(process, handle, process, ctypes.byref(new), 0, False, 2))
    mode = os.O_RDWR if writable else os.O_RDONLY
    return os.fdopen(msvcrt.open_osfhandle(new.value, mode | os.O_BINARY), 'r+b' if writable else 'rb', buffering=0)


@contextmanager
def pinned(path, rename=False, writable=False, reference=False):
    path = local_path(path)
    handles = win.WindowsHandles()
    if handles.drive_type(path.anchor) != 3:
        raise ValueError('文件整理仅适用于本地固定磁盘')
    with directory_access(path.parent, handles), ExitStack() as stack:
        access = 0x80000080 | (0x10000 if rename else 0) | (0x40000000 if writable else 0)
        handle = stack.enter_context(handles._handle(path, access, 1))
        basic = handles._query(handle, 0, win.BasicInfo)
        standard = handles._query(handle, 1, win.StandardInfo)
        fid = handles._query(handle, 18, win.FileId)
        bad = BAD_FILE & ~1 if reference and not (rename or writable) else BAD_FILE
        if (basic.attrs & bad or standard.directory or (not reference and standard.links != 1)
                or standard.links < 1 or standard.pending or not any(fid.id)):
            raise ValueError('文件被保护、是硬链接、正在使用或身份不可核验')
        zone = None
        if streams(handles, handle):
            zone_handle = stack.enter_context(handles._handle(str(path) + ZONE, 0x80000080, 5))
            with read_handle(zone_handle) as stream:
                zone = stream.read(BLOCK + 1)
            if len(zone) > BLOCK:
                raise ValueError('下载安全标记超过可核验上限')
        stream = stack.enter_context(read_handle(handle, writable))
        identity = {'volume': str(fid.volume), 'fileId': bytes(fid.id).hex(), 'bytes': standard.size,
                    'created': basic.created, 'modified': basic.written, 'modifiedAt': modified_at(basic.written),
                    'attributes': basic.attrs, 'links': standard.links,
                    'zoneSha256': hashlib.sha256(zone).hexdigest() if zone is not None else None,
                    'zoneBytes': len(zone or b'')}
        yield handle, stream, identity, zone


def fingerprint(stream):
    stream.seek(0)
    digest = hashlib.sha256()
    for block in iter(lambda: stream.read(BLOCK), b''):
        digest.update(block)
    stream.seek(0)
    return digest.hexdigest()


def inspect(path, reference=False):
    with pinned(path, reference=reference) as (_, stream, identity, _):
        return {'path': str(path), **identity, 'sha256': fingerprint(stream)}


def verify_identity(stream, identity, expected):
    recorded = {'links': 1, 'zoneBytes': 0, **expected}
    if (any(recorded.get(key) != value for key, value in identity.items())
            or fingerprint(stream) != expected['sha256']):
        raise ValueError('文件身份、修改时间、内容或下载安全标记自预览后已变化')


@contextmanager
def verified(path, expected, rename=False, reference=False):
    with pinned(path, rename=rename, reference=reference) as (handle, stream, identity, zone):
        verify_identity(stream, identity, expected)
        yield handle, stream, zone


def set_modified(handle, ticks):
    timestamp = w.FILETIME(ticks & 0xffffffff, ticks >> 32)
    set_time = win.api(ctypes.WinDLL('kernel32', use_last_error=True), 'SetFileTime',
                       [w.HANDLE, ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(w.FILETIME)], w.BOOL)
    win.checked(set_time(handle, None, None, ctypes.byref(timestamp)))


def rename_handle(handle, destination):
    class Rename(ctypes.Structure):
        _fields_ = [('replace', w.DWORD), ('root', w.HANDLE), ('length', w.DWORD), ('name', w.WCHAR * 1)]
    encoded = str(destination).encode('utf-16-le')
    buf = ctypes.create_string_buffer(Rename.name.offset + len(encoded) + 2)
    desc = Rename.from_buffer(buf)
    desc.length = len(encoded)
    ctypes.memmove(ctypes.addressof(buf) + Rename.name.offset, encoded, len(encoded))
    set_info = win.api(ctypes.WinDLL('kernel32', use_last_error=True), 'SetFileInformationByHandle',
                       [w.HANDLE, ctypes.c_int, ctypes.c_void_p, w.DWORD], w.BOOL)
    win.checked(set_info(handle, 3, buf, len(buf)))  # FileRenameInfo, ReplaceIfExists is FALSE.


def directory_id(path):
    path = local_path(path)
    handles = win.WindowsHandles()
    if handles.drive_type(path.anchor) != 3:
        raise ValueError('请选择本地固定磁盘上的文件夹')
    with directory_access(path, handles), handles._handle(path, 0x80, 3, directory=True) as handle:
        identity = handles._query(handle, 18, win.FileId)
        if not any(identity.id):
            raise ValueError('本卷未提供可核验的文件夹身份')
        return {'volume': str(identity.volume), 'fileId': bytes(identity.id).hex()}


@contextmanager
def verified_dir(path, expected):
    with directory_access(path, win.WindowsHandles()):
        if directory_id(path) != expected:
            raise ValueError('文件夹或所在卷自预览后已变化')
        yield


def retire_empty_stage(path, expected):
    """Dispose only our same-ID directory by handle. Windows itself requires it to be empty."""
    handles = win.WindowsHandles()
    with directory_access(path.parent, handles), handles._handle(path, 0x10080, 1, directory=True) as handle:
        identity = handles._query(handle, 18, win.FileId)
        attrs = handles._query(handle, 0, win.BasicInfo).attrs
        if (attrs & handles.BAD_DIR or not attrs & 0x10
                or expected != {'volume': str(identity.volume), 'fileId': bytes(identity.id).hex()}):
            raise ValueError('暂存目录身份已变化')
        disposition = ctypes.c_ubyte(1)
        win.checked(handles.dispose(handle, 4, ctypes.byref(disposition), ctypes.sizeof(disposition)))


def recycle(path):
    """IFileOperation. The progress sink vetoes a permanent-delete fallback."""
    from .organizer_shell import recycle_only
    return recycle_only(path)
