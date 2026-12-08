"""Win32 metadata handles and per-user sealed cleanup plans. Standard library only."""
import ctypes
import os
from contextlib import contextmanager, ExitStack
from ctypes import wintypes as w
from pathlib import Path
import uuid


class BasicInfo(ctypes.Structure):
    _fields_ = [(name, ctypes.c_int64) for name in ('created', 'accessed', 'written', 'changed')] + [('attrs', w.DWORD)]


class StandardInfo(ctypes.Structure):
    _fields_ = [('allocated', ctypes.c_int64), ('size', ctypes.c_int64), ('links', w.DWORD),
                ('pending', ctypes.c_ubyte), ('directory', ctypes.c_ubyte)]


class FileId(ctypes.Structure):
    _fields_ = [('volume', ctypes.c_uint64), ('id', ctypes.c_ubyte * 16)]


class Blob(ctypes.Structure):
    _fields_ = [('size', w.DWORD), ('data', ctypes.c_void_p)]


def api(dll, name, args, result):
    fn = getattr(dll, name)
    fn.argtypes = args
    fn.restype = result
    return fn


def checked(ok):
    if not ok:
        raise ctypes.WinError(ctypes.get_last_error())


def local_app_data():
    shell = ctypes.WinDLL('shell32')
    ole = ctypes.WinDLL('ole32')
    get = api(shell, 'SHGetKnownFolderPath', [ctypes.c_void_p, w.DWORD, w.HANDLE, ctypes.POINTER(ctypes.c_void_p)], ctypes.c_long)
    free = api(ole, 'CoTaskMemFree', [ctypes.c_void_p], None)
    guid = ctypes.create_string_buffer(uuid.UUID('F1B32785-6FBA-4FCF-9D55-7B8E7F157091').bytes_le)
    out = ctypes.c_void_p()
    if get(guid, 0, None, ctypes.byref(out)) != 0:
        raise OSError('无法定位当前 Windows 用户的本地应用目录')
    try:
        return Path(ctypes.wstring_at(out))
    finally:
        free(out)


def recycle_bin_totals(root):
    """Ask Explorer for aggregate bytes and item count on this drive for this user."""
    class BinInfo(ctypes.Structure):
        if ctypes.sizeof(ctypes.c_void_p) == 4:  # shellapi.h uses pack(1) only on Win32
            _pack_ = 1
        _fields_ = [('size', w.DWORD), ('bytes', ctypes.c_int64), ('items', ctypes.c_int64)]

    info = BinInfo()
    info.size = ctypes.sizeof(info)
    query = api(ctypes.WinDLL('shell32'), 'SHQueryRecycleBinW',
                [w.LPCWSTR, ctypes.POINTER(BinInfo)], ctypes.c_long)
    result = query(root, ctypes.byref(info))
    if result != 0 or min(info.bytes, info.items) < 0:
        raise OSError('Windows 未返回该卷的回收站统计')
    return info.bytes, info.items


class WindowsHandles:
    """Pin every directory, then validate and dispose each file through one handle."""
    # Reparse, offline, recall on open/access, system, hidden, read-only.
    BAD_FILE = 0x400 | 0x1000 | 0x40000 | 0x400000 | 0x4 | 0x2 | 0x1
    BAD_DIR = 0x400 | 0x1000 | 0x40000 | 0x400000

    def __init__(self):
        if os.name != 'nt':
            raise OSError('仅支持 Windows 本地缓存清理')
        dll = ctypes.WinDLL('kernel32', use_last_error=True)
        self.open = api(dll, 'CreateFileW', [w.LPCWSTR, w.DWORD, w.DWORD, ctypes.c_void_p, w.DWORD, w.DWORD, w.HANDLE], w.HANDLE)
        self.info = api(dll, 'GetFileInformationByHandleEx', [w.HANDLE, ctypes.c_int, ctypes.c_void_p, w.DWORD], w.BOOL)
        self.dispose = api(dll, 'SetFileInformationByHandle', [w.HANDLE, ctypes.c_int, ctypes.c_void_p, w.DWORD], w.BOOL)
        self.read = api(dll, 'ReadFile', [w.HANDLE, ctypes.c_void_p, w.DWORD, ctypes.POINTER(w.DWORD), ctypes.c_void_p], w.BOOL)
        self.close = api(dll, 'CloseHandle', [w.HANDLE], w.BOOL)
        self.final_path = api(dll, 'GetFinalPathNameByHandleW', [w.HANDLE, w.LPWSTR, w.DWORD, w.DWORD], w.DWORD)
        self.drive_type = api(dll, 'GetDriveTypeW', [w.LPCWSTR], w.UINT)

    def _query(self, handle, kind, cls):
        out = cls()
        checked(self.info(handle, kind, ctypes.byref(out), ctypes.sizeof(out)))
        return out

    @contextmanager
    def _handle(self, path, access, sharing, directory=False):
        name = '\\\\?\\' + str(path)
        # OPEN_REPARSE_POINT prevents traversal of a link at the final component.
        flags = 0x00200000 | (0x02000000 if directory else 0)
        handle = self.open(name, access, sharing, None, 3, flags, None)
        if handle == ctypes.c_void_p(-1).value:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            buf = ctypes.create_unicode_buffer(32768)
            length = self.final_path(handle, buf, len(buf), 0)
            checked(length)
            if length >= len(buf) or os.path.normcase(buf.value.rstrip('\\')) != os.path.normcase(name.rstrip('\\')):
                raise ValueError('最终位置与已核验路径不同')
            yield handle
        finally:
            checked(self.close(handle))

    @contextmanager
    def directory(self, root, create_below=None):
        root = Path(root)
        if not root.is_absolute() or len(root.drive) != 2 or self.drive_type(root.anchor) != 3 or '..' in root.parts:
            raise ValueError('仅允许本地固定盘绝对目录')
        with ExitStack() as stack:
            for part in (*reversed(root.parents), root):
                if create_below and part != create_below and part.is_relative_to(create_below):
                    try:
                        part.mkdir()
                    except FileExistsError:
                        pass
                # No delete sharing: these directory objects cannot be renamed while held.
                handle = stack.enter_context(self._handle(part, 0x80, 1, directory=True))
                attrs = self._query(handle, 0, BasicInfo).attrs
                if not attrs & 0x10 or attrs & self.BAD_DIR:
                    raise ValueError('目录是链接、云占位或不受支持的目录')
            yield root

    @contextmanager
    def file(self, path, allow_delete=False):
        with self._handle(path, 0x80 | (0x10000 if allow_delete else 0), 0) as handle:
            basic = self._query(handle, 0, BasicInfo)
            std = self._query(handle, 1, StandardInfo)
            fid = self._query(handle, 18, FileId)
            if basic.attrs & self.BAD_FILE or std.directory or std.links != 1 or std.pending or not any(fid.id):
                raise ValueError('文件属性、链接数或身份不符合规则')
            # Deleting a file also deletes its named streams; decline such files.
            streams = ctypes.create_string_buffer(8192)
            checked(self.info(handle, 7, streams, len(streams)))
            following = int.from_bytes(streams.raw[:4], 'little')
            length = int.from_bytes(streams.raw[4:8], 'little')
            if following or length != 14 or streams.raw[24:38].decode('utf-16-le') != '::$DATA':
                raise ValueError('存在附加数据流或无法确认流布局')
            identity = {'id': bytes(fid.id).hex(), 'volume': str(fid.volume), 'bytes': std.size,
                        'created': basic.created, 'modified': basic.written, 'changed': basic.changed,
                        'attributes': basic.attrs}
            yield handle, identity

    def read_private(self, path, limit=16 * 1024 * 1024):
        # Read from the same validated object; no reopen through a mutable path.
        with self._handle(path, 0x80000080, 1) as handle:
            basic = self._query(handle, 0, BasicInfo)
            std = self._query(handle, 1, StandardInfo)
            if basic.attrs & self.BAD_DIR or std.directory or std.links != 1 or not 0 < std.size <= limit:
                raise ValueError('计划文件类型或大小无效')
            buffer = ctypes.create_string_buffer(std.size)
            read = w.DWORD()
            checked(self.read(handle, buffer, std.size, ctypes.byref(read), None))
            if read.value != std.size:
                raise ValueError('未能完整读取计划')
            return buffer.raw

    def delete_checked(self, path, expected):
        with self.file(path, allow_delete=True) as (handle, seen):
            if expected != seen:
                raise ValueError('文件自预览后已变化')
            disposition = ctypes.c_ubyte(1)
            checked(self.dispose(handle, 4, ctypes.byref(disposition), ctypes.sizeof(disposition)))


def crypt(data, seal):
    """DPAPI binds confidentiality and integrity to the current Windows user."""
    if os.name != 'nt':
        raise OSError('当前用户 DPAPI 不可用')
    dll = ctypes.WinDLL('crypt32', use_last_error=True)
    args = [ctypes.POINTER(Blob), ctypes.c_void_p, ctypes.POINTER(Blob), ctypes.c_void_p,
            ctypes.c_void_p, w.DWORD, ctypes.POINTER(Blob)]
    fn = api(dll, 'CryptProtectData' if seal else 'CryptUnprotectData', args, w.BOOL)
    buf = ctypes.create_string_buffer(data)
    source = Blob(len(data), ctypes.cast(buf, ctypes.c_void_p))
    dest = Blob()
    checked(fn(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(dest)))
    try:
        return ctypes.string_at(dest.data, dest.size)
    finally:
        free = api(ctypes.WinDLL('kernel32'), 'LocalFree', [ctypes.c_void_p], ctypes.c_void_p)
        free(dest.data)


def create_private_directory(path):
    """New plan directories grant access only to this user and LocalSystem."""
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    volume = api(kernel, 'GetVolumeInformationW', [w.LPCWSTR, w.LPWSTR, w.DWORD, ctypes.c_void_p,
                 ctypes.c_void_p, ctypes.POINTER(w.DWORD), w.LPWSTR, w.DWORD], w.BOOL)
    flags = w.DWORD()
    checked(volume(path.anchor, None, 0, None, None, ctypes.byref(flags), None, 0))
    if not flags.value & 8:  # FILE_PERSISTENT_ACLS
        raise ValueError('不能在不支持用户访问控制的卷保存清理清单')
    adv = ctypes.WinDLL('advapi32', use_last_error=True)
    proc = api(kernel, 'GetCurrentProcess', [], w.HANDLE)
    close = api(kernel, 'CloseHandle', [w.HANDLE], w.BOOL)
    free = api(kernel, 'LocalFree', [ctypes.c_void_p], ctypes.c_void_p)
    get_token = api(adv, 'OpenProcessToken', [w.HANDLE, w.DWORD, ctypes.POINTER(w.HANDLE)], w.BOOL)
    get_info = api(adv, 'GetTokenInformation', [w.HANDLE, ctypes.c_int, ctypes.c_void_p, w.DWORD, ctypes.POINTER(w.DWORD)], w.BOOL)
    sid_string = api(adv, 'ConvertSidToStringSidW', [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)], w.BOOL)
    to_descriptor = api(adv, 'ConvertStringSecurityDescriptorToSecurityDescriptorW',
                        [w.LPCWSTR, w.DWORD, ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p], w.BOOL)
    class SecurityAttributes(ctypes.Structure):
        _fields_ = [('length', w.DWORD), ('descriptor', ctypes.c_void_p), ('inherit', w.BOOL)]
    mkdir = api(kernel, 'CreateDirectoryW', [w.LPCWSTR, ctypes.POINTER(SecurityAttributes)], w.BOOL)
    token = w.HANDLE()
    checked(get_token(proc(), 8, ctypes.byref(token)))
    try:
        size = w.DWORD()
        get_info(token, 1, None, 0, ctypes.byref(size))
        if not 0 < size.value < 65536:
            raise OSError('无法定位当前用户身份')
        data = ctypes.create_string_buffer(size.value)
        checked(get_info(token, 1, data, size, ctypes.byref(size)))
        sid = ctypes.c_void_p.from_buffer(data)
        result = ctypes.c_void_p()
        checked(sid_string(sid, ctypes.byref(result)))
        try:
            sddl = f'D:P(A;OICI;FA;;;{ctypes.wstring_at(result)})(A;OICI;FA;;;SY)'
        finally:
            free(result)
    finally:
        close(token)
    descriptor = ctypes.c_void_p()
    checked(to_descriptor(sddl, 1, ctypes.byref(descriptor), None))
    try:
        attrs = SecurityAttributes(ctypes.sizeof(SecurityAttributes), descriptor, False)
        checked(mkdir(str(path), ctypes.byref(attrs)))
    finally:
        free(descriptor)
