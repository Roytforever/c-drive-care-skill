"""Reviewed duplicate recycling and verified cross-volume Downloads copies on Windows."""
import argparse
from contextlib import contextmanager
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import sys

from . import cleanup_windows as win, organizer_store as store, organizer_windows as native
from .care_fs import directory_access, windows_folders


DUPLICATES = 'duplicate-organizer'
MOVE = 'downloads-move'
PACKAGES = {'.exe', '.msi', '.msix', '.msixbundle', '.appx', '.iso', '.img', '.zip', '.7z', '.rar',
            '.tar', '.gz', '.xz', '.bz2', '.tgz', '.cab'}
PERSONAL = {'.mp4', '.mkv', '.mov', '.avi', '.webm', '.wav', '.flac', '.m4v', '.jpg', '.jpeg', '.png',
            '.tif', '.tiff', '.heic', '.dng', '.pdf', '.psd', '.docx', '.pptx', '.xlsx'}
PROTECTED_NAMES = {'$recycle.bin', 'system volume information', '.git', '.ssh', '.gnupg', '.aws',
                   '.kube', '.codex', '.claude', '.liubai', 'windowsapps', 'xwechat_files', 'wechat files',
                   'tencent files', 'nt_qq', 'qqnt', 'msgattach', 'filestorage', 'db_storage',
                   'backups', 'backup', '备份', '聊天记录'}
SENSITIVE_EXTENSIONS = {'.db', '.db3', '.sqlite', '.sqlite3', '.wal', '.shm', '.edb', '.vhd', '.vhdx',
                        '.avhd', '.avhdx', '.vmdk', '.vdi', '.bak', '.pst', '.ost', '.kdbx'}


def intrinsically_protected(path):
    path = Path(path)
    parts = {part.casefold() for part in path.parts}
    if parts & PROTECTED_NAMES or any(p.startswith(('.liubai-recover-', '.liubai-copy-')) for p in parts):
        return '系统、应用私有目录或整理暂存目录受保护'
    if path.anchor and len(path.parts) > 1 and path.parts[1].casefold() in {
            'windows', 'program files', 'program files (x86)', 'programdata', 'recovery', 'boot'}:
        return '操作系统或软件安装目录受保护'
    if ('appdata' in parts or path.suffix.casefold() in SENSITIVE_EXTENSIONS
            or path.name.casefold().endswith(('-wal', '-shm', '-journal'))):
        return '应用数据、会话数据库、备份或虚拟磁盘受保护'
    return ''


def safety_reason(rule, path, protected=(), prefs=None):
    try:
        from . import care_state
    except ImportError as error:
        raise ValueError('本地保护设置无法加载，整理已停止') from error
    reason = intrinsically_protected(path)
    if reason:
        return reason
    if any(Path(path).is_relative_to(Path(p)) for p in protected):
        return '用户指定的目录受保护'
    if care_state.is_ignored(rule, str(path), prefs=prefs):
        return '已被本机忽略规则或受保护目录排除'
    return ''


def allowed(rule, path, protected, prefs=None):
    reason = safety_reason(rule, path, protected, prefs)
    if reason:
        raise ValueError(reason + '：' + str(path))


@contextmanager
def change(plan, paths):
    from .care_state import protected_changes
    with protected_changes() as prefs:
        for path in paths:
            allowed(plan['kind'], path, plan['protected'], prefs)
        yield


def preview_duplicates(root, keep, copies, protect=()):
    root, keep = native.local_path(root), native.local_path(keep)
    selected = [native.local_path(p) for p in copies]
    protected = [str(native.local_path(p)) for p in protect]
    if not selected or len(selected) > 256 or len(set([keep, *selected])) != len(selected) + 1:
        raise ValueError('请明确选择一个保留文件和 1–256 个互不重复的其他副本')
    with native.verified_dir(root, native.directory_id(root)):
        for path in [keep, *selected]:
            if path == root or not path.is_relative_to(root):
                raise ValueError('选择的文件必须位于指定核对目录内')
        if intrinsically_protected(keep):
            raise ValueError(intrinsically_protected(keep))
        for path in selected:
            allowed(DUPLICATES, path, protected)
        keeper = native.inspect(keep, reference=True)
        records = [native.inspect(p) for p in selected]
    if (not keeper['bytes'] or any((item['bytes'], item['sha256'], item['zoneSha256'])
            != (keeper['bytes'], keeper['sha256'], keeper['zoneSha256']) for item in records)):
        raise ValueError('需要内容与下载安全标记相同的独立非空副本')
    if len({(item['volume'], item['fileId']) for item in [keeper, *records]}) != len(records) + 1:
        raise ValueError('同一个物理文件不能作为两个副本')
    return {'version': 1, 'kind': DUPLICATES, 'root': str(root), 'keeper': keeper, 'copies': records,
            'protected': protected, 'immediateReclaimedBytes': 0}


def download_root():
    location = windows_folders().get('downloads')
    if not location:
        raise ValueError('无法核验当前用户的下载文件夹')
    return native.local_path(location)


def move_scope(source, size):
    downloads = download_root()
    if source == downloads or not source.is_relative_to(downloads):
        raise ValueError('首批跨盘整理仅支持当前用户下载文件夹中的文件')
    suffix = source.suffix.casefold()
    if suffix not in PACKAGES and not (suffix in PERSONAL and size >= 100 * 1024 * 1024):
        raise ValueError('支持安装介质、压缩包以及至少 100 MiB 的个人媒体和文档')


def preview_move(source, destination, protect=()):
    source, dest = native.local_path(source), native.local_path(destination)
    protected = [str(native.local_path(p)) for p in protect]
    target = dest / source.name
    allowed(MOVE, source, protected)
    allowed(MOVE, target, protected)
    if not source.is_relative_to(download_root()):
        raise ValueError('源文件不在当前用户的下载文件夹中')
    dest_id = native.directory_id(dest)
    with native.verified_dir(dest, dest_id):
        if os.path.lexists(target):
            raise ValueError('目标已有同名项目，请选用其他文件夹')
        file = native.inspect(source)
        move_scope(source, file['bytes'])
        if file['volume'] == dest_id['volume']:
            raise ValueError('请选择另一个本地固定卷')
        free = shutil.disk_usage(dest).free
        if free < file['bytes'] + file['zoneBytes']:
            raise ValueError('目标卷可用空间不足')
    return {'version': 1, 'kind': MOVE, 'source': file, 'destination': str(dest), 'directoryId': dest_id,
            'target': str(target), 'destinationFreeBytes': free, 'protected': protected, 'immediateReclaimedBytes': 0}


def confirm(label, paths):
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        raise ValueError('文件变更仅接受用户在本机交互终端中核对并输入确认')
    print(label)
    for path in paths:
        print('  ' + str(path))
    challenge = 'OK ' + secrets.token_hex(3).upper()
    return input(f'确认这次操作请输入 {challenge}，其他输入取消：').strip() == challenge


def history(state, title, reason):
    from .care_state import record_event
    try:
        cancelled = state['status'] == 'cancelled'
        record_event(state['status'], 'personal', title, reason, scope=state.get('root') or state.get('target'),
                     logical_bytes=0 if cancelled else state.get('logicalProcessedBytes', 0),
                     estimated_bytes=0, volume_delta=state.get('cFreeDeltaBytes'), recoverable=True,
                     result_path=str(store.directory(state['id']) / 'receipt.bin') if state.get('id') else None,
                     items=[] if cancelled else state.get('lastItems', []))
    except (OSError, ValueError, RuntimeError) as error:
        state['historyError'] = str(error)


def create_staging_item(state, parent, intent_key, legacy_name, prefix, create):
    """Journal a fresh name first. An existing object without a recorded ID is never adopted."""
    previous = parent / state.get(intent_key, legacy_name)
    for _ in range(8):
        if os.path.lexists(previous):
            retained = state.setdefault('unverifiedStaging', [])
            if str(previous) not in retained:
                retained.append(str(previous))
        leaf = prefix + '-' + secrets.token_hex(12)
        candidate = parent / leaf
        state[intent_key] = leaf
        store.save(state)
        try:
            create(candidate)
            return candidate
        except FileExistsError:
            previous = candidate
    raise OSError('无法分配新的独立暂存名称，已有项目保留')


def create_empty_part(path):
    with path.open('xb'):
        pass


def stage_folder(state, parent, name, key):
    """Only re-use a staging directory whose volume and file ID were journaled."""
    with directory_access(parent, win.WindowsHandles()):
        if key not in state:
            path = create_staging_item(state, parent, key + 'Name', name, name, win.create_private_directory)
            state[key] = native.directory_id(path)
            store.save(state)
        else:
            path = parent / state.get(key + 'Name', name)
        return path, native.verified_dir(path, state[key])


def recycle_one(state, item, index, companions):
    source = Path(item['path'])
    row = next((row for row in state['items'] if row['path'] == str(source)), None)
    if row is None:
        row = {'path': str(source), 'status': 'pending', 'bytes': item['bytes']}
        state['items'].append(row)
    if row['status'] in ('recycled', 'restored'):
        return
    allowed(state['kind'], source, state['protected'])
    name = '.liubai-recover-' + state['id'] + '-' + str(index)
    directory, pinned_dir = stage_folder(state, source.parent, name, 'recoveryDir' + str(index))
    staged = directory / source.name
    row['stagedPath'] = str(staged)
    with pinned_dir:
        try:
            if not os.path.lexists(staged):
                if not os.path.lexists(source):
                    raise ValueError('原件和暂存文件均不在原位，请在回收站核对后恢复')
                with native.verified(source, item, rename=True) as (handle, _, _):
                    row['status'] = 'staging'
                    store.save(state)
                    with change(state, [source, *companions]):
                        native.rename_handle(handle, staged)
            with native.verified(staged, item):
                row['status'] = 'recycling'
                store.save(state)
            with change(state, [source, *companions]):
                row['binItem'] = native.recycle(staged)
            if os.path.lexists(staged):
                raise OSError('Windows 返回后文件仍在暂存位置，已停止并核对原件')
            row.update(status='recycled', reason='已进入 Windows 回收站，可从整理恢复入口还原。')
        except (OSError, ValueError) as error:
            row.update(status='skipped' if os.path.lexists(source) else 'awaiting-restore', reason=str(error))
            # If the Shell could not recycle the item, return the same file by
            # handle. An occupied original path leaves the staged copy recoverable.
            if os.path.lexists(staged):
                row['status'] = 'awaiting-restore'
                try:
                    with native.verified(staged, item, rename=True) as (handle, _, _):
                        if not os.path.lexists(source):
                            native.rename_handle(handle, source)
                            row['status'] = 'skipped'
                except (OSError, ValueError) as rollback:
                    row['reason'] += '。恢复待核对：' + str(rollback)
        store.save(state)


def recycle_duplicates(state):
    keep = Path(state['keeper']['path'])
    if intrinsically_protected(keep):
        raise ValueError(intrinsically_protected(keep))
    with native.verified(keep, state['keeper'], reference=True):
        for index, item in enumerate(state['copies']):
            try:
                recycle_one(state, item, index, [])
            except (OSError, ValueError) as error:
                row = next(r for r in state['items'] if r['path'] == item['path'])
                if row['status'] == 'recycled':
                    raise  # The Shell succeeded but its receipt failed; preserve this outcome.
                row.update(status='skipped' if os.path.lexists(item['path']) else 'awaiting-restore', reason=str(error))
                store.save(state)
    return 'finished' if all(row['status'] == 'recycled' for row in state['items']) else 'partial'


def copy_blocks(source, output, checkpoint):
    recorded = output.tell()
    for chunk in iter(lambda: source.read(native.BLOCK), b''):
        if output.write(chunk) != len(chunk):
            raise OSError('目标卷未写入完整数据块')
        if output.tell() - recorded >= 32 * native.BLOCK:
            output.flush()
            os.fsync(output.fileno())
            recorded = output.tell()
            checkpoint(recorded)


def verify_copy_target(state, target):
    expected = state['targetFile']
    with native.pinned(target) as (_, stream, identity, _):
        if state.get('phase') == 'publishing':
            # NTFS can give the renamed copy the creation time of a former file at this name.
            expected = {**expected, 'created': identity['created']}
        native.verify_identity(stream, identity, expected)
    state['targetFile'] = expected
    state['phase'] = 'copied'


def copy_file(state):
    source = Path(state['source']['path'])
    destination, target = Path(state['destination']), Path(state['target'])
    move_scope(source, state['source']['bytes'])
    for path in (source, target):
        allowed(MOVE, path, state['protected'])
    with native.verified_dir(destination, state['directoryId']), native.verified(source, state['source']) as (_, original, zone):
        if os.path.lexists(target):
            if 'targetFile' not in state:
                raise ValueError('目标同名文件已存在，原文件保留')
            verify_copy_target(state, target)
            return 'finished'  # A crash after publication requires validation, never another copy.
        staged_dir, pinned_dir = stage_folder(state, destination, '.liubai-copy-' + state['id'], 'copyDir')
        with pinned_dir:
            if 'partId' not in state:
                part = create_staging_item(state, staged_dir, 'partName', source.name, '.liubai-part', create_empty_part)
                with native.pinned(part) as (_, _, identity, _):
                    state['partId'] = identity['fileId']
                    store.save(state)
            else:
                part = staged_dir / state.get('partName', source.name)
            with native.pinned(part, writable=True) as (_, output, partial, _):
                if partial['fileId'] != state['partId'] or partial['bytes'] > state['source']['bytes']:
                    raise ValueError('暂存副本已更换或超出预期大小')
                for block in iter(lambda: output.read(native.BLOCK), b''):
                    if original.read(len(block)) != block:
                        raise ValueError('中断前已复制部分与源文件不同')
                remaining = state['source']['bytes'] - partial['bytes']
                if shutil.disk_usage(destination).free < remaining + len(zone or b''):
                    raise ValueError('目标盘剩余空间不足，原件和已复制部分保留')
                state['phase'] = 'copying'
                def checkpoint(count):
                    state['copiedBytes'] = count
                    store.save(state)
                checkpoint(partial['bytes'])
                try:
                    copy_blocks(original, output, checkpoint)
                    output.flush()
                    os.fsync(output.fileno())
                finally:
                    checkpoint(output.tell())
            with native.pinned(part, writable=True) as (handle, _, identity, existing_zone):
                if identity['fileId'] != state['partId']:
                    raise ValueError('暂存副本已被更换')
                if zone is not None and existing_zone is None:
                    with Path(str(part) + native.ZONE).open('xb') as mark:
                        mark.write(zone)
                        mark.flush()
                        os.fsync(mark.fileno())
                native.set_modified(handle, state['source']['modified'])
            with native.pinned(part, rename=True) as (handle, output, identity, _):
                sha = native.fingerprint(output)
                if (identity['fileId'] != state['partId'] or identity['bytes'] != state['source']['bytes']
                        or identity['zoneSha256'] != state['source']['zoneSha256'] or sha != state['source']['sha256']):
                    raise ValueError('完整内容或下载安全标记复核失败，原文件保留')
                state['targetFile'] = {'path': str(target), **identity, 'sha256': sha}
                state['phase'] = 'publishing'
                store.save(state)
                with change(state, (source, target)):
                    native.rename_handle(handle, target)
        verify_copy_target(state, target)
        try:
            native.retire_empty_stage(staged_dir, state['copyDir'])
        except (OSError, ValueError) as error:
            state['stageNotice'] = '已核验目标副本，原临时目录保留：' + str(error)
        return 'finished'


def free_c():
    try:
        return shutil.disk_usage('C:\\').free
    except OSError:
        return None


def perform(operation_id, operation, title):
    with store.locked(operation_id) as state:
        if operation is recover and not recovery_items(state):
            raise ValueError('本次记录没有待复位的回收项目，已保留原操作和复制进度。')
        previous = {r['path']: r['status'] for r in state['items']}
        was_copied = state.get('phase') == 'copied'
        before = free_c()
        try:
            state['status'] = operation(state)
            reason = '操作结果已逐项核对'
        except (OSError, ValueError, RuntimeError) as error:
            state['status'] = 'partial' if state.get('items') or state.get('phase') else 'failed'
            reason = str(error)
        after = free_c()
        last = [dict(row) for row in state['items'] if previous.get(row['path']) != row['status']]
        if operation is copy_file and state['status'] == 'finished':
            last.append({'path': state['target'], 'status': 'verified' if was_copied else 'copied',
                         'bytes': state['source']['bytes'], 'reason': '目标完整 SHA-256 和下载安全标记已核验'})
        if not last and state['status'] in ('failed', 'partial'):
            last.append({'path': state.get('target') or state.get('root'), 'status': state['status'], 'reason': reason})
        state['lastItems'] = last
        state['logicalProcessedBytes'] = sum(r.get('bytes', 0) for r in last if r['status'] in ('copied', 'recycled', 'restored'))
        state['cFreeDeltaBytes'] = after - before if before is not None and after is not None else None
        state['reason'] = reason
        try:
            store.save(state)
        except (OSError, ValueError) as error:
            state['receiptError'] = str(error)
        history(state, title, reason)
        return state


def start(plan):
    if plan['kind'] == DUPLICATES:
        title, operation = '重复文件送入回收站', recycle_duplicates
        paths = ['保留 ' + plan['keeper']['path'], *('回收 ' + f['path'] for f in plan['copies'])]
    else:
        title, operation = '下载文件跨盘复制', copy_file
        paths = [plan['source']['path'], '复制到 ' + plan['target'], '复制完成后保留原件']
    if not confirm(title, paths):
        cancelled = {**plan, 'status': 'cancelled'}
        history(cancelled, title, '用户取消')
        return cancelled
    try:
        state = store.create(plan)
    except (ValueError, OSError) as error:
        state = {**plan, 'status': 'failed', 'reason': str(error)}
        history(state, title, '未能建立私有操作记录：' + str(error))
        return state
    print('本次整理编号：' + state['id'], file=sys.stderr, flush=True)
    return perform(state['id'], operation, title)


def print_result(state):
    print('状态：' + state['status'] + '  ' + state.get('reason', ''))
    for row in state.get('lastItems') or state.get('items', []):
        print(f"{row['status']}  {row['path']}  {row.get('reason', '')}")
    for row in state.get('items', []):
        if row['status'] in ('recycled', 'awaiting-restore') and row.get('stagedPath'):
            print('恢复时在 Windows 回收站按文件名和“原位置”核对：' + str(Path(row['stagedPath']).parent))
            print('选择“还原”后，在本次整理编号下选择“将已还原文件复位”。')
    if 'id' in state:
        print('整理编号：' + state['id'])
        if 'copiedBytes' in state:
            print(f"已复制 {state['copiedBytes']:,} / {state['source']['bytes']:,} 字节。")
        print(f"本次已处理 {state.get('logicalProcessedBytes', 0):,} 个逻辑字节，即时释放量 0 字节。"
              f"C 盘同期可用空间净变化：{state.get('cFreeDeltaBytes')} 字节。")
    if state.get('stageNotice'):
        print(state['stageNotice'])
    for path in state.get('unverifiedStaging', []):
        print('上次中断时尚未记录文件身份，已保留原样：' + path)
    for key in ('receiptError', 'historyError'):
        if key in state:
            print('记录未能保存：' + state[key], file=sys.stderr)


def reveal(path):
    from .organizer_shell import reveal_file
    reveal_file(native.local_path(path))


def move_followup(state):
    target = Path(state['target'])
    with native.verified(target, state['targetFile']):
        reveal(target)
    source = state['source']
    if not confirm('核对目标副本后，将下载原件送入回收站', [str(target), source['path']]):
        cancelled = {**state, 'status': 'cancelled'}
        history(cancelled, '下载原件去留', '用户保留原件')
        return cancelled

    def recycle_source(saved):
        move_scope(Path(saved['source']['path']), saved['source']['bytes'])
        with native.verified_dir(Path(saved['destination']), saved['directoryId']), native.verified(target, saved['targetFile']):
            recycle_one(saved, saved['source'], 0, [target])
        return 'finished' if saved['items'][0]['status'] == 'recycled' else 'partial'
    return perform(state['id'], recycle_source, '核验跨盘副本后回收原件')


def recovery_items(state):
    return [row for row in state['items'] if row.get('stagedPath') and
            row.get('status') in ('staging', 'recycling', 'recycled', 'awaiting-restore')]


def recover(state):
    requested = recovery_items(state)
    if not requested:
        raise ValueError('本次记录没有待复位的回收项目。')
    expected = state.get('copies', [state.get('source')])
    lookup = {item['path']: item for item in expected}
    for row in requested:
        source, staged = Path(row['path']), Path(row.get('stagedPath', row['path']))
        item = lookup[str(source)]
        try:
            if os.path.lexists(source):
                with native.verified(source, item):
                    row.update(status='restored', reason='原位置已核验')
            elif os.path.lexists(staged):
                with native.verified(staged, item, rename=True) as (handle, _, _), change(state, [source]):
                    native.rename_handle(handle, source)
                row.update(status='restored', reason='已核验并回到原位置')
            else:
                row.update(status='awaiting-restore', reason='请在 Windows 回收站还原此项目，再回到这里完成复位')
        except (OSError, ValueError) as error:
            row.update(status='awaiting-restore', reason='原位置已占用或暂不能复位：' + str(error))
        store.save(state)
    return 'finished' if all(row['status'] == 'restored' for row in requested) else 'partial'


def path_input(prompt):
    return input(prompt).strip().strip('"')


def menu():
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        raise ValueError('请在本机交互终端中打开文件整理')
    print('文件整理 · Windows 回收站内的文件即时释放量为 0。')
    while True:
        try:
            choice = input('\n1 重复文件送入回收站   2 下载文件跨盘复制   3 恢复与继续   4 导入重复文件复核清单   0 返回：').strip()
            if choice in ('', '0'):
                return 0
            if choice == '1':
                from .duplicate_scan import inspect_duplicates
                scope = path_input('核对目录的完整路径：')
                groups = inspect_duplicates(scope)['groups']
                for n, group in enumerate(groups, 1):
                    print(f"{n}. {group['bytes']:,} 字节  " + ' | '.join(group['paths']))
                if not groups:
                    print('未找到重复组。')
                    continue
                selected = int(input('组号（0 返回）：'))
                if not 1 <= selected <= len(groups):
                    continue
                group = groups[selected - 1]
                files, evidence = group['paths'], group['files']
                for i, entry in enumerate(evidence, 1):
                    role = '可选保留或回收'
                    if entry['protected']:
                        role = '只可保留' if entry['canKeep'] else '受保护'
                        role += ' · ' + entry['protectionReason']
                    print(f"{i}. {entry['path']}  |  {entry['bytes']:,} 字节  |  {entry['modifiedAt']}  |  {role}")
                k = int(input('明确保留的文件编号：'))
                indexes = [int(i) for i in input('送入回收站的副本编号，以空格分隔：').split()]
                if not all(1 <= i <= len(files) for i in [k, *indexes]):
                    raise ValueError('文件编号超出列表')
                if not evidence[k - 1]['canKeep'] or any(evidence[i - 1]['protected'] for i in indexes):
                    raise ValueError('所选文件角色超出该项的保护范围，请按列表重新选择')
                plan = preview_duplicates(scope, files[k - 1], [files[i - 1] for i in indexes])
            elif choice == '2':
                plan = preview_move(path_input('下载文件的完整路径：'), path_input('另一个卷中的目标文件夹：'))
            elif choice == '3':
                rows = store.recent()
                for row in rows:
                    print(row['id'], row['kind'], row['status'], row['updatedAt'])
                identifier = input('整理编号（回车返回）：').strip()
                if identifier:
                    resume_menu(store.load(identifier))
                continue
            elif choice == '4':
                from .care_session import read_checklist, review_imported_duplicates
                path = path_input('复核清单的完整路径（回车返回）：')
                if path:
                    review_imported_duplicates(read_checklist(path))
                continue
            else:
                continue
            state = start(plan)
            print_result(state)
            if state['kind'] == MOVE and state['status'] == 'finished':
                print_result(move_followup(state))
        except (OSError, RuntimeError, ValueError, KeyError) as error:
            print(str(error), file=sys.stderr)
        except EOFError:
            return 0


def resume_menu(state):
    print_result(state)
    can_restore = bool(recovery_items(state))
    has_copy = state['kind'] == MOVE and 'targetFile' in state
    options = ['1 重试上次操作']
    if has_copy:
        options.append('2 查看目标副本并决定原件去留')
    if can_restore:
        options.extend(('3 打开回收站', '4 将已还原文件复位'))
    choice = input('   '.join([*options, '0 返回：'])).strip()
    if choice in ('3', '4') and not can_restore:
        print('本次记录没有待复位的回收项目。')
        return
    if choice == '3':
        subprocess.Popen([str(Path(os.environ['SystemRoot']) / 'explorer.exe'), 'shell:RecycleBinFolder'])
    elif choice == '2' and has_copy:
        print_result(move_followup(state))
    elif choice in ('1', '4'):
        paths = [item['path'] for item in state['copies']] if state['kind'] == DUPLICATES else [state['source']['path'], state['target']]
        if not confirm('将已还原文件放回原位置' if choice == '4' else '重新核验并继续原操作', paths):
            history({**state, 'status': 'cancelled'}, '继续文件整理', '用户取消')
            return
        fn = recover if choice == '4' else (copy_file if state['kind'] == MOVE else recycle_duplicates)
        print_result(perform(state['id'], fn, '恢复与继续'))


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, 'reconfigure'):
            stream.reconfigure(encoding='utf-8')
    parser = argparse.ArgumentParser(description='本地文件整理与只读预览')
    commands = parser.add_subparsers(dest='cmd', required=True)
    duplicate = commands.add_parser('preview-duplicates')
    duplicate.add_argument('--root', required=True)
    duplicate.add_argument('--keep', required=True)
    duplicate.add_argument('--copy', action='append', required=True)
    duplicate.add_argument('--protect', action='append', default=[])
    move = commands.add_parser('preview-move')
    move.add_argument('--source', required=True)
    move.add_argument('--destination', required=True)
    move.add_argument('--protect', action='append', default=[])
    status = commands.add_parser('status')
    status.add_argument('--id')
    commands.add_parser('menu')
    args = parser.parse_args(argv)
    try:
        if os.name != 'nt':
            raise ValueError('文件整理需要 Windows 本地桌面')
        if args.cmd == 'menu':
            return menu()
        if args.cmd == 'preview-duplicates':
            data = preview_duplicates(args.root, args.keep, args.copy, args.protect)
        elif args.cmd == 'preview-move':
            data = preview_move(args.source, args.destination, args.protect)
        else:
            data = store.load(args.id) if args.id else store.recent()
        print(json.dumps(data, ensure_ascii=False))
        return 0
    except (OSError, ValueError, RuntimeError, EOFError) as error:
        print(json.dumps({'error': str(error)}, ensure_ascii=False), file=sys.stderr)
        return 1
