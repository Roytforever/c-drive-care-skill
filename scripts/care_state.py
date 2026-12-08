"""Per-user ignore preferences and local care receipts shared by both entry points."""
from contextlib import contextmanager, nullcontext
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
from uuid import uuid4

from . import cleanup_windows as win


def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec='milliseconds')


def state_dir():
    if os.name == 'nt':
        return win.local_app_data() / 'CDriveCareSkill' / 'CareState'
    return Path.home() / '.local' / 'state' / 'liubai-storage'


def _verify_files(folder):
    for name in ('care.sqlite3', 'care.sqlite3-journal', 'care.sqlite3-shm', 'care.sqlite3-wal'):
        path = folder / name
        if os.path.lexists(path):
            info = path.lstat()
            if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
                    or getattr(info, 'st_file_attributes', 0) & win.WindowsHandles.BAD_DIR):
                raise ValueError('本地设置或日志文件类型异常，请核对 ' + str(path))


@contextmanager
def _connect(write=False):
    folder = state_dir()
    for path in (*reversed(folder.parents), folder):
        if os.path.lexists(path):
            info = path.lstat()
            if not stat.S_ISDIR(info.st_mode) or getattr(info, 'st_file_attributes', 0) & win.WindowsHandles.BAD_DIR:
                raise ValueError('本地设置位置包含链接或异常目录：' + str(path))
    database = folder / 'care.sqlite3'
    if not write and not os.path.lexists(database):
        yield None
        return
    if write:
        if os.name == 'nt':
            parent = folder.parent
            with win.WindowsHandles().directory(parent, create_below=parent.parent):
                if not folder.exists():
                    try:
                        win.create_private_directory(folder)
                    except FileExistsError:
                        pass
        else:
            folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    pinned = win.WindowsHandles().directory(folder) if os.name == 'nt' else nullcontext()
    with pinned:
        _verify_files(folder)
        db = None
        try:
            uri = database.as_uri() + ('?mode=rwc' if write else '?mode=ro')
            db = sqlite3.connect(uri, uri=True, timeout=15)
            db.execute('PRAGMA trusted_schema=OFF')
            if write:
                db.execute('BEGIN IMMEDIATE')
                db.execute('CREATE TABLE IF NOT EXISTS ignores '
                           '(id TEXT PRIMARY KEY, kind TEXT, value TEXT, created TEXT, UNIQUE(kind,value))')
                db.execute('CREATE TABLE IF NOT EXISTS receipts (id TEXT PRIMARY KEY, payload TEXT NOT NULL)')
            yield db
            if write:
                db.commit()
        except sqlite3.Error as exc:
            raise ValueError('无法读取或保存留白的本地设置与历史：' + str(exc)) from exc
        finally:
            if db is not None:
                db.close()


def _ignores(db):
    if db is None:
        return []
    out = []
    for key, kind, value, created in db.execute('SELECT id,kind,value,created FROM ignores ORDER BY rowid'):
        if kind not in ('ruleId', 'path') or not isinstance(value, str) or not value:
            raise ValueError('忽略设置格式异常，请核对本地设置。')
        out.append({'id': key, kind: value, 'createdAt': created})
    return out


def read_state():
    with _connect() as db:
        events = [] if db is None else [json.loads(row[0]) for row in db.execute(
            'SELECT payload FROM receipts ORDER BY rowid DESC LIMIT 50')]
        return {'ignored': _ignores(db), 'history': events}


def history_page(offset=0, limit=50):
    if type(offset) is not int or not 0 <= offset <= 100_000_000 or type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError('历史分页参数无效。')
    with _connect() as db:
        rows = [] if db is None else list(db.execute(
            'SELECT payload FROM receipts ORDER BY rowid DESC LIMIT ? OFFSET ?', (limit+1,offset)))
        return {'history':[json.loads(row[0]) for row in rows[:limit]], 'offset':offset,
                'nextOffset': offset + limit if len(rows)>limit else None, 'ignored':_ignores(db)}


def _directory_key(value):
    path = Path(value)
    if (not path.is_absolute() or '..' in path.parts or str(path).startswith(('\\\\', '//'))
            or (os.name == 'nt' and not re.fullmatch(r'[A-Za-z]:', path.drive))):
        raise ValueError('请选择本地绝对目录。')
    return os.path.normcase(os.path.normpath(path))


def _under(child, parent):
    try:
        return os.path.commonpath((child, parent)) == parent
    except ValueError:
        return False


def add_ignore(*, rule_id=None, path=None):
    if (rule_id is None) == (path is None):
        raise ValueError('请选择一条规则或一个目录。')
    if path is not None:
        value = _directory_key(path)
        if not Path(value).is_dir():
            raise ValueError('选择的保护目录不存在。')
        if os.name == 'nt':
            with win.WindowsHandles().directory(Path(value)):
                pass
        kind = 'path'
    else:
        if not isinstance(rule_id, str) or not re.fullmatch('[a-zA-Z0-9_-]{1,128}', rule_id):
            raise ValueError('规则标识无效。')
        kind, value = 'ruleId', rule_id
    with _connect(write=True) as db:
        db.execute('INSERT OR IGNORE INTO ignores VALUES (?,?,?,?)', (uuid4().hex, kind, value, utc_now()))
        return next(entry for entry in _ignores(db) if entry.get(kind) == value)


def remove_ignore(key):
    with _connect(write=True) as db:
        return db.execute('DELETE FROM ignores WHERE id=?', (key,)).rowcount == 1


def is_ignored(rule_id, path, prefs=None):
    if prefs is None:
        with _connect() as db:
            prefs = _ignores(db)
    if not prefs:
        return False
    candidate = os.path.normcase(os.path.abspath(path))
    return any((rule_id is not None and entry.get('ruleId') == rule_id)
               or ('path' in entry and _under(candidate, entry['path'])) for entry in prefs)


def scope_protected(rule_id, path, prefs):
    """An unfiltered provider action on a parent could also affect ignored children."""
    if is_ignored(rule_id, path, prefs):
        return True
    candidate = os.path.normcase(os.path.abspath(path))
    return any('path' in row and _under(row['path'], candidate) for row in prefs)


@contextmanager
def protected_changes():
    """Order an accepted mutation against simultaneous changes to the ignore list."""
    with _connect(write=True) as db:
        yield _ignores(db)


def record_event(status, category, title, reason, *, scope=None, logical_bytes=0,
                 estimated_bytes=None, volume_delta=None, recoverable=None, result_path=None, items=None):
    event = dict(id=uuid4().hex, at=utc_now(), status=status, category=category, title=title,
                 reason=reason, logicalBytes=logical_bytes, estimatedBytes=estimated_bytes,
                 volumeFreeDeltaBytes=volume_delta)
    if scope is not None:
        event['scope'] = str(scope)
    if result_path is not None:
        event['resultPath'] = str(result_path)
    if recoverable is not None:
        event['recoverable'] = recoverable
    if items:
        event['items'] = items[:100]
        event['totalItems'] = len(items)
    with _connect(write=True) as db:
        db.execute('INSERT INTO receipts VALUES (?,?)', (event['id'], json.dumps(event, ensure_ascii=False)))
    return event
