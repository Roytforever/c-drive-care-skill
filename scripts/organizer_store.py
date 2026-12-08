"""Private, atomic, per-user organizer receipts and crash-released operation locks."""
from contextlib import contextmanager
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
from uuid import uuid4

from . import cleanup_windows as win
from .care_fs import directory_access


def root():
    return win.local_app_data() / 'CDriveCareSkill' / 'Organizer'


def directory(operation_id):
    if not re.fullmatch('[a-f0-9]{32}', operation_id):
        raise ValueError('整理记录编号无效')
    return root() / operation_id


def save(state):
    target = directory(state['id'])
    state['updatedAt'] = datetime.now(timezone.utc).isoformat()
    blob = win.crypt(json.dumps(state, ensure_ascii=False, allow_nan=False).encode('utf-8'), True)
    with directory_access(target, win.WindowsHandles()):
        temporary = target / (uuid4().hex + '.tmp')
        try:
            with temporary.open('xb') as stream:
                stream.write(blob)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, target / 'receipt.bin')
        finally:
            temporary.unlink(missing_ok=True)


def create(plan):
    state = {**plan, 'id': uuid4().hex, 'status': 'pending', 'items': []}
    target = directory(state['id'])
    handles = win.WindowsHandles()
    for folder in (target.parent.parent, target.parent):
        with directory_access(folder.parent, handles):
            if not os.path.lexists(folder):
                try:
                    win.create_private_directory(folder)
                except FileExistsError:
                    pass
    with directory_access(target.parent, handles):
        win.create_private_directory(target)
        with directory_access(target, handles):
            with (target / 'active.lock').open('xb') as marker:
                marker.write(b'1')
            save(state)
    return state


def load(operation_id):
    target, handles = directory(operation_id), win.WindowsHandles()
    with directory_access(target, handles):
        state = json.loads(win.crypt(handles.read_private(target / 'receipt.bin'), False))
    if state.get('id') != operation_id or state.get('version') != 1:
        raise ValueError('整理记录的身份或版本无效')
    return state


@contextmanager
def locked(operation_id):
    target, handles = directory(operation_id), win.WindowsHandles()
    with directory_access(target, handles), handles._handle(target / 'active.lock', 0x80000080, 0):
        yield load(operation_id)


def recent():
    target = root()
    if not os.path.lexists(target):
        return []
    with directory_access(target, win.WindowsHandles()), os.scandir(target) as entries:
        ids = [entry.name for entry in entries if re.fullmatch('[a-f0-9]{32}', entry.name)]
    rows = []
    for identifier in ids:
        try:
            state = load(identifier)
            rows.append({key: state[key] for key in ('id', 'kind', 'status', 'updatedAt')})
        except (OSError, ValueError, KeyError):
            rows.append({'id': identifier, 'status': 'unreadable', 'kind': 'unknown', 'updatedAt': ''})
    return sorted(rows, key=lambda item: item['updatedAt'], reverse=True)
