"""Read file contents only inside an explicitly selected local comparison folder."""
from collections import Counter, defaultdict
from contextlib import contextmanager, ExitStack
from datetime import datetime, timezone
import hashlib
import os
from pathlib import Path
import stat
from time import monotonic


BLOCK_BYTES = 1024 * 1024
SKIP_ATTRIBUTES = 0x400 | 0x1000 | 0x40000 | 0x400000  # links, offline, recall


@contextmanager
def _directory(path, windows):
    if windows is not None:
        from .care_fs import directory_access
        with directory_access(path, windows):
            yield path
        return
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    with ExitStack() as held:
        descriptor = os.open(path.anchor, flags)
        held.callback(os.close, descriptor)
        for name in path.parts[1:]:
            descriptor = os.open(name, flags, dir_fd=descriptor)
            held.callback(os.close, descriptor)
        yield descriptor


@contextmanager
def _file(path, windows):
    with _directory(path.parent, windows) as parent, ExitStack() as held:
        if windows is not None:
            import msvcrt
            from .cleanup_windows import BasicInfo, FileId, StandardInfo

            # This metadata-only handle pins the ordinary file against replacement
            # and writing before requesting any file contents (cloud recall).
            handle = held.enter_context(windows._handle(path, 0x80, 1))
            attrs = windows._query(handle, 0, BasicInfo).attrs
            standard = windows._query(handle, 1, StandardInfo)
            if attrs & SKIP_ATTRIBUTES or standard.directory or standard.pending:
                raise ValueError('文件需要跳过')
            identity = windows._query(handle, 18, FileId)
            key = (identity.volume, bytes(identity.id))
            if not any(key[1]):
                raise ValueError('文件身份不可用')
            stream = held.enter_context(path.open('rb', buffering=0))
            opened = windows._query(msvcrt.get_osfhandle(stream.fileno()), 18, FileId)
            if (opened.volume, bytes(opened.id)) != key:
                raise ValueError('文件身份已变化')
        else:
            descriptor = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
            stream = held.enter_context(os.fdopen(descriptor, 'rb'))
            info = os.fstat(descriptor)
            if not stat.S_ISREG(info.st_mode) or not info.st_ino:
                raise ValueError('文件身份不可用')
            key = info.st_dev, info.st_ino
        yield stream, key


def _stamp(stream):
    info = os.fstat(stream.fileno())
    return info.st_size, info.st_mtime_ns, info.st_ctime_ns


def inspect_duplicates(root, *, max_entries=50000, max_bytes=4 * 1024**3, max_seconds=45):
    from . import care_state
    from .file_organizer import DUPLICATES, intrinsically_protected, safety_reason
    from .organizer_windows import BAD_FILE, streams
    prefs = care_state.read_state()['ignored']
    value = os.fspath(root)
    scope = Path(value)
    if (not scope.is_absolute() or value.startswith(('\\\\', '//')) or '..' in scope.parts
            or (os.name == 'nt' and (len(scope.drive) != 2 or any(':' in part for part in scope.parts[1:])))):
        raise ValueError('请选择本地绝对目录进行重复文件核对')
    windows = None
    if os.name == 'nt':
        from .cleanup_windows import WindowsHandles
        windows = WindowsHandles()
        if windows.drive_type(scope.anchor) not in (2, 3, 5, 6):
            raise ValueError('请选择本地磁盘上的目录，网络映射盘不支持内容核对')
    with _directory(scope, windows):  # Report an invalid or linked requested root as an input error.
        pass
    deadline = monotonic() + max_seconds
    sizes = defaultdict(list)
    skipped = Counter()
    pending = [scope]
    visited = byte_count = hashed_files = 0
    while pending:
        if monotonic() >= deadline or visited >= max_entries:
            skipped['达到遍历条目或时间上限'] += 1
            break
        directory = pending.pop()
        try:
            with _directory(directory, windows) as pinned, os.scandir(pinned) as entries:
                for entry in entries:
                    if visited >= max_entries or monotonic() >= deadline:
                        skipped['达到遍历条目或时间上限'] += 1
                        break
                    visited += 1
                    path = directory / entry.name
                    try:
                        info = entry.stat(follow_symlinks=False)
                        if stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0) & SKIP_ATTRIBUTES:
                            skipped['链接、云占位或离线文件'] += 1
                        elif stat.S_ISDIR(info.st_mode):
                            pending.append(path)
                        elif stat.S_ISREG(info.st_mode) and info.st_size > 0:
                            sizes[info.st_size].append(path)
                    except OSError:
                        skipped['条目元数据无法读取'] += 1
        except (OSError, ValueError):
            skipped['目录无法核验'] += 1

    groups = []
    for size, paths in sorted(sizes.items(), reverse=True):
        if len(paths) < 2:
            continue
        if monotonic() >= deadline:
            skipped['达到内容读取时间上限'] += 1
            break
        if size * 2 > max_bytes - byte_count:
            skipped['本组超过剩余读取预算'] += 1
            continue
        digests = defaultdict(list)
        seen = set()
        for path in sorted(paths):
            if monotonic() >= deadline or size > max_bytes - byte_count:
                skipped['达到内容读取预算'] += 1
                break
            try:
                with _file(path, windows) as (stream, identity):
                    if identity in seen:
                        continue
                    before = _stamp(stream)
                    if before[0] != size:
                        raise ValueError('文件大小已变化')
                    digest = hashlib.sha256()
                    remaining = size
                    while remaining:
                        if monotonic() >= deadline:
                            raise TimeoutError('达到内容读取时间上限')
                        chunk = stream.read(min(BLOCK_BYTES, remaining))
                        if not chunk:
                            raise ValueError('未读到完整文件')
                        remaining -= len(chunk)
                        byte_count += len(chunk)
                        digest.update(chunk)
                    if _stamp(stream) != before:
                        raise ValueError('比较期间文件已变化')
                    seen.add(identity)
                    hashed_files += 1
                    info = os.fstat(stream.fileno())
                    attrs = getattr(info, 'st_file_attributes', 0)
                    can_keep = not (intrinsically_protected(path) or attrs & (BAD_FILE & ~1))
                    reason = safety_reason(DUPLICATES, path, prefs=prefs)
                    if info.st_nlink != 1:
                        reason = '硬链接只计入比对，保留其所有名称'
                    elif attrs & BAD_FILE:
                        reason = '文件属性受保护'
                    if windows is not None and can_keep:
                        import msvcrt
                        try:
                            streams(windows, msvcrt.get_osfhandle(stream.fileno()))
                        except (OSError, ValueError) as error:
                            reason, can_keep = str(error), False
                    digests[digest.digest()].append({
                        'path': str(path), 'bytes': size, 'protected': bool(reason), 'canKeep': can_keep,
                        'protectionReason': reason,
                        'modifiedAt': datetime.fromtimestamp(info.st_mtime, timezone.utc).isoformat()})
            except (OSError, ValueError):
                skipped['文件无法完整核验或读取期间发生变化'] += 1
        groups.extend({'bytes': size, 'paths': [entry['path'] for entry in matches], 'files': matches,
                       'fullDigest': digest.hex()} for digest, matches in digests.items() if len(matches) > 1)
    return {'root': str(scope), 'groups': groups, 'filesChecked': hashed_files, 'bytesHashed': byte_count,
            'partial': bool(skipped), 'warnings': [f'{reason}（{count}）' for reason, count in skipped.items()]}
