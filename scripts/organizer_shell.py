"""Windows Shell recycle-only operation. No permanent-delete or fallback implementation."""
import ctypes as c
from ctypes import wintypes as w
import uuid

from .cleanup_windows import api


def guid(value):
    return c.create_string_buffer(uuid.UUID(value).bytes_le)


def ok(value):
    if value < 0:
        raise OSError(f'Windows Shell 操作停止（0x{value & 0xffffffff:08x}）')


def pre_delete(_this, flags, _item):
    # The Shell calls this sink with the actual operation it is about to perform.
    return 0 if flags & 0x80 else -2147467260  # TSF_DELETE_RECYCLE_IF_POSSIBLE, otherwise E_ABORT


def method(pointer, slot, *types):
    table = c.cast(pointer, c.POINTER(c.POINTER(c.c_void_p))).contents
    return c.WINFUNCTYPE(c.c_long, c.c_void_p, *types)(table[slot])


def reveal_file(path):
    """Select this precise shell item in its parent without invoking its file association."""
    p = c.c_void_p
    ole, shell = c.OleDLL('ole32'), c.WinDLL('shell32')
    api(ole, 'CoInitializeEx', [p, w.DWORD], c.c_long)(None, 2)
    pidl = p()
    try:
        parse = api(shell, 'SHParseDisplayName', [w.LPCWSTR, p, c.POINTER(p), w.DWORD, p], c.c_long)
        ok(parse(str(path), None, c.byref(pidl), 0, None))
        select = api(shell, 'SHOpenFolderAndSelectItems', [p, w.UINT, p, w.DWORD], c.c_long)
        ok(select(pidl, 0, None, 0))
    finally:
        if pidl:
            api(ole, 'CoTaskMemFree', [p], None)(pidl)
        api(ole, 'CoUninitialize', [], None)()


def recycle_only(path):
    p = c.c_void_p
    ole = c.OleDLL('ole32')
    shell = c.WinDLL('shell32')
    operation, item = p(), p()
    iid_sink = uuid.UUID('04b0f1a7-9490-44bc-96e1-4296a31252e2').bytes_le
    iid_unknown = uuid.UUID('00000000-0000-0000-c000-000000000046').bytes_le
    klass = guid('3ad05575-8857-4850-9277-11b85bdb8e09')
    iid_op = guid('947aab5f-0a5c-4c13-b4d6-4bf7836fc9f8')
    iid_item = guid('43826d1e-e718-42ee-bc55-a1e261c37bfe')
    state = {'references': 1, 'recycled': False, 'binItem': None, 'result': None}
    callbacks = []

    def add(fn, *types):
        cb = c.WINFUNCTYPE(c.c_long, p, *types)(fn)
        callbacks.append(cb)

    def query(this, iid, out):
        if c.string_at(iid, 16) in (iid_unknown, iid_sink):
            out[0] = this
            state['references'] += 1
            return 0
        out[0] = None
        return -2147467262  # E_NOINTERFACE

    def ref(_this, change):
        state['references'] += change
        return state['references']

    def after(_this, _flags, _item, status, new_item):
        state['result'] = status
        state['recycled'] = status >= 0 and bool(new_item)
        if state['recycled']:
            display = p()
            get_name = method(new_item, 5, w.DWORD, c.POINTER(p))
            if get_name(new_item, 0x80028000, c.byref(display)) == 0 and display:
                try:
                    state['binItem'] = c.wstring_at(display)
                finally:
                    api(ole, 'CoTaskMemFree', [p], None)(display)
        return 0

    noop = lambda *_: 0
    add(query, p, c.POINTER(p))
    add(lambda obj: ref(obj, 1))
    add(lambda obj: ref(obj, -1))
    add(noop)                             # StartOperations
    add(noop, c.c_long)                   # FinishOperations
    add(noop, w.DWORD, p, p)              # PreRenameItem
    add(noop, w.DWORD, p, p, c.c_long, p)
    for _ in ('move', 'copy'):
        add(noop, w.DWORD, p, p, p)
        add(noop, w.DWORD, p, p, p, c.c_long, p)
    add(pre_delete, w.DWORD, p)           # PreDeleteItem
    add(after, w.DWORD, p, c.c_long, p)   # PostDeleteItem
    add(noop, w.DWORD, p, p)              # PreNewItem
    add(noop, w.DWORD, p, p, p, w.DWORD, c.c_long, p)
    add(noop, w.UINT, w.UINT)             # UpdateProgress
    for _ in range(3):
        add(noop)                         # ResetTimer / PauseTimer / ResumeTimer
    table = (p * len(callbacks))(*(c.cast(cb, p).value for cb in callbacks))
    sink = c.pointer(c.cast(table, c.POINTER(p)))
    initialize = api(ole, 'CoInitializeEx', [p, w.DWORD], c.c_long)
    initialize(None, 2)  # Each successful call (S_OK or S_FALSE) needs CoUninitialize.
    try:
        create = api(ole, 'CoCreateInstance', [p, p, w.DWORD, p, c.POINTER(p)], c.c_long)
        ok(create(klass, None, 1, iid_op, c.byref(operation)))
        create_item = api(shell, 'SHCreateItemFromParsingName', [w.LPCWSTR, p, p, c.POINTER(p)], c.c_long)
        ok(create_item(str(path), None, iid_item, c.byref(item)))
        # RECYCLEONDELETE, EARLYFAILURE, NOERRORUI, NOCONFIRMATION and SILENT.
        # The callback must still affirm that this individual item will be recycled.
        ok(method(operation, 5, w.DWORD)(operation, 0x80000 | 0x100000 | 0x400 | 0x10 | 4))
        ok(method(operation, 18, p, p)(operation, item, sink))
        ok(method(operation, 21)(operation))
        aborted = w.BOOL()
        ok(method(operation, 22, c.POINTER(w.BOOL))(operation, c.byref(aborted)))
        if aborted or not state['recycled']:
            raise OSError(f"Windows 未确认回收结果（取消={bool(aborted.value)}，项目结果={state['result']}）")
        return state['binItem']
    finally:
        for interface in (item, operation):
            if interface:
                method(interface, 2)(interface)
        api(ole, 'CoUninitialize', [], None)()
