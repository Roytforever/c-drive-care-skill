"""Preview and explicitly confirm a one-time plan for Chromium HTTP cache files."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import sys
import time

if __package__:
    from . import browser_cache as rules, cleanup_windows as win, care_state
else:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from scripts import browser_cache as rules, cleanup_windows as win, care_state


TTL = 15 * 60
MAX_FILES = 5000
BROWSERS = ('edge', 'chrome')
IMPACT = '网页缓存会重新下载，首次访问可能变慢。处理成功的缓存文件将直接删除。'


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode('utf-8')


def write_new(path, data):
    with path.open('xb') as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())


def store_root():
    return win.local_app_data() / 'CDriveCareSkill' / 'CleanupPlans'


def review(plan):
    return {'planId': plan['id'], 'browser': plan['browser'], 'expiresAtUnix': plan['expires'],
            'impact': IMPACT, 'profiles': [
                {'profile': group['profile'], 'ruleId': group['ruleId'], 'root': group['root'],
                 'files': [{'path': str(Path(group['root']) / file['name']), 'bytes': file['identity']['bytes']}
                           for file in group['files']]} for group in plan['groups']]}


def assert_closed(browser):
    running = rules.browser_running(browser)
    if running is not False:
        raise ValueError('请先正常退出浏览器后重试' if running else '无法确认浏览器已退出，不能执行清理')


def preview(browser, profile=None):
    handles = win.WindowsHandles()
    prefs = care_state.read_state()['ignored']
    assert_closed(browser)
    if profile is not None:
        rules.browser_profile_root(browser, profile)  # validate before scanning
    found = rules.discover_browser_cache(browser)
    unverified = over_limit = 0
    groups, skipped, total, count = [], [], 0, 0
    for item in found['rules']:
        name = item['profile']
        if item['browser'] != browser or (profile is not None and name != profile):
            continue
        if item['status'] != 'ready':
            skipped.append({'profile': name, 'reason': item['status']})
            continue
        root = Path(rules.browser_profile_root(browser, name))
        if care_state.is_ignored('web-cache-' + browser, root, prefs):
            skipped.append({'profile': name, 'reason': '已在忽略设置中保护'})
            continue
        accepted = []
        if count >= MAX_FILES:
            over_limit += len(item['files'])
            continue
        try:
            with handles.directory(root):
                if not rules.trusted_profile(browser, name):
                    raise ValueError('资料目录无法从浏览器配置确认')
                for index, entry in enumerate(item['files']):
                    filename = entry['name']
                    if not rules.safe_cached_filename(filename):
                        continue
                    if care_state.is_ignored('web-cache-' + browser, root / filename, prefs):
                        unverified += 1
                        continue
                    if count >= MAX_FILES:
                        over_limit += len(item['files']) - index
                        break
                    try:
                        with handles.file(root / filename) as (handle, identity):
                            allocated = (None if identity['attributes'] & (0x200 | 0x800)
                                         else handles._query(handle, 1, win.StandardInfo).allocated)
                            accepted.append({'name': filename, 'identity': identity,
                                             'allocated': allocated if allocated is not None and allocated >= 0 else None})
                    except (OSError, ValueError):
                        unverified += 1
                        continue
                    total += identity['bytes']
                    count += 1
        except (OSError, ValueError) as exc:
            skipped.append({'profile': name, 'reason': str(exc)})
        if accepted:
            groups.append({'profile': name, 'root': str(root), 'ruleId': browser + '-web-cache-v1',
                           'files': accepted})
    if not count:
        return {'status': 'nothing-to-confirm', 'browser': browser, 'files': 0, 'skipped': skipped,
                'metadataSkipped': unverified, 'overLimit': over_limit,
                'warnings': found.get('warnings', []), 'message': '没有可安全确认的已验证网页缓存文件'}
    assert_closed(browser)
    plan_id = secrets.token_hex(16)
    now = int(time.time())
    plan = {'version': 1, 'id': plan_id, 'created': now, 'expires': now + TTL, 'browser': browser,
            'groups': groups, 'count': count, 'bytes': total}
    parent = store_root()
    with handles.directory(parent, create_below=parent.parents[1]):
        directory = parent / plan_id
        win.create_private_directory(directory)
        with handles.directory(directory):
            write_new(directory / 'review.json', encode(review(plan)))
            write_new(directory / 'plan.sealed', win.crypt(encode(plan), True))
    return {'status': 'awaiting-user', 'planId': plan_id, 'browser': browser, 'files': count,
            'logicalBytes': total, 'expiresAtUnix': plan['expires'], 'review': str(directory / 'review.json'),
            'profiles': [g['profile'] for g in groups], 'limit': MAX_FILES, 'overLimit': over_limit, 'metadataSkipped': unverified, 'impact': IMPACT, 'skipped': skipped}


def fresh(plan, plan_id):
    now = int(time.time())
    if (plan.get('version') != 1 or plan.get('id') != plan_id or plan.get('browser') not in BROWSERS
            or not plan['created'] <= now < plan['expires'] or plan['expires'] - plan['created'] != TTL
            or not 0 < plan['count'] <= MAX_FILES):
        raise ValueError('计划过期或身份无效，请重新预览')


def validate_scope(plan):
    total = count = 0
    seen = set()
    for group in plan['groups']:
        root = rules.browser_profile_root(plan['browser'], group['profile'])
        if str(root) != group['root'] or group['ruleId'] != plan['browser'] + '-web-cache-v1':
            raise ValueError('计划范围与当前规则不一致')
        for entry in group['files']:
            name = entry['name']
            if not rules.safe_cached_filename(name) or (root, name) in seen:
                raise ValueError('计划文件名称重复或不符合规则')
            seen.add((root, name))
            total += entry['identity']['bytes']
            count += 1
    if (total, count) != (plan['bytes'], plan['count']):
        raise ValueError('清理文件数或大小与计划不一致')


def terminal_confirm(plan, digest, review_path):
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        raise ValueError('执行需要用户在自己的交互终端确认。不接受管道、命令行或网页预填同意。')
    phrase = f"CLEAN {plan['count']} {digest[:8]}"
    print(f"待清理 {plan['browser']} 网页缓存，共 {plan['count']} 个文件，逻辑大小 {plan['bytes']} 字节。")
    for group in plan['groups']:
        print(f"  {group['root']}  ({len(group['files'])} 项)")
    print(f"完整逐文件清单：{review_path}\n{IMPACT}")
    return input(f"请核对以上范围，继续时手动输入 {phrase}，其他输入取消：") == phrase


def execute(plan_id):
    handles = win.WindowsHandles()
    if not re.fullmatch('[0-9a-f]{32}', plan_id):
        raise ValueError('计划 ID 无效')
    directory = store_root() / plan_id
    with handles.directory(directory):
        return _consume(handles, directory, plan_id)


def _consume(handles, directory, plan_id):
    sealed = directory / 'plan.sealed'
    claimed = directory / 'plan.used'
    if claimed.exists():
        raise ValueError('计划已使用，请重新预览')
    original = handles.read_private(sealed)
    raw = win.crypt(original, False)
    plan = json.loads(raw)
    fresh(plan, plan_id)
    validate_scope(plan)
    review_path = directory / 'review.json'
    if handles.read_private(review_path) != encode(review(plan)):
        raise ValueError('预览清单已更改，请重新生成')
    browser = plan['browser']
    assert_closed(browser)
    if not terminal_confirm(plan, hashlib.sha256(raw).hexdigest(), review_path):
        result = {'status': 'cancelled', 'deleted': 0}
        return attach_receipt(result, plan, '用户取消本次逐文件清理。')
    fresh(plan, plan_id)
    assert_closed(browser)
    if handles.read_private(review_path) != encode(review(plan)):
        raise ValueError('确认期间预览清单已改变，请重新生成')
    # Windows rename never replaces an existing destination. One process wins.
    os.rename(sealed, claimed)
    if handles.read_private(claimed) != original:
        raise ValueError('认领时计划已改变，请重新生成')
    try:
        with care_state.protected_changes() as prefs:
            result = _apply(handles, directory, plan, prefs)
        return attach_receipt(result, plan, f"已处理 {result['deleted']} 项，跳过 {result['skipped']} 项。")
    except OSError as exc:
        raise OSError(f'执行中断，计划已消费。请查看逐项记录 {directory / "result.jsonl"}，尚未记录结果的项目需重新体检。') from exc


def attach_receipt(result, plan, reason):
    try:
        result['careEvent'] = care_state.record_event(
            result['status'], 'browser', plan['browser'] + ' 网页缓存', reason,
            scope='、'.join(group['root'] for group in plan['groups']),
            logical_bytes=result.get('deletedLogicalBytes', 0), estimated_bytes=result.get('estimatedBytes'),
            volume_delta=result.get('volumeFreeDeltaBytes'), recoverable=False,
            result_path=result.get('receipt'), items=result.pop('items', None))
    except (OSError, ValueError) as exc:
        result['historyWarning'] = str(exc)
    return result


def _apply(handles, directory, plan, prefs):
    browser, deleted, logical = plan['browser'], 0, 0
    before = shutil.disk_usage('C:\\').free
    receipt = directory / 'result.jsonl'
    items, estimated = [], 0
    with receipt.open('x', encoding='utf-8', buffering=1) as log:
        def record(path, status, reason='', size=None):
            entry = {'path': str(path), 'status': status, 'reason': reason}
            if size is not None:
                entry['bytes'] = size
            log.write(json.dumps(entry, ensure_ascii=False) + '\n')
            if status != 'attempting':
                items.append(entry)
        for group in plan['groups']:
            profile = group['profile']
            try:
                root = Path(rules.browser_profile_root(browser, profile))
                if str(root) != group['root'] or group['ruleId'] != browser + '-web-cache-v1':
                    raise ValueError('规则或缓存位置已改变')
                with handles.directory(root):
                    if not rules.trusted_profile(browser, profile):
                        raise ValueError('资料目录不再受信任')
                    if not rules.supported_cache_layout(root):
                        raise ValueError('缓存布局已变化')
                    for item in group['files']:
                        fresh(plan, plan['id'])
                        assert_closed(browser)
                        name = item['name']
                        if not rules.safe_cached_filename(name):
                            raise ValueError('文件名称不符合当前规则')
                        path = root / name
                        if care_state.is_ignored('web-cache-' + browser, path, prefs):
                            record(path, 'skipped', '命中当前忽略设置')
                            continue
                        record(path, 'attempting')
                        try:
                            handles.delete_checked(path, item['identity'])
                        except (OSError, ValueError) as exc:
                            record(path, 'skipped', str(exc))
                            continue
                        deleted += 1
                        logical += item['identity']['bytes']
                        allocated = item.get('allocated')
                        estimated = estimated + allocated if estimated is not None and allocated is not None else None
                        record(path, 'deleted', size=item['identity']['bytes'])
            except (OSError, ValueError) as exc:
                record(group['root'], 'group-stopped', str(exc))
        os.fsync(log.fileno())
    after = shutil.disk_usage('C:\\').free
    return {'status': 'finished' if deleted == plan['count'] else 'partial', 'deleted': deleted,
            'skipped': plan['count'] - deleted, 'deletedLogicalBytes': logical,
            'volumeFreeDeltaBytes': after - before, 'estimatedBytes': estimated, 'items': items, 'receipt': str(receipt),
            'note': '卷可用空间变化也会受到其他进程影响。'}


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, 'reconfigure'):
            stream.reconfigure(encoding='utf-8')
    parser = argparse.ArgumentParser(description='预览并逐文件确认本机 Chromium 网页缓存清理')
    commands = parser.add_subparsers(dest='command', required=True)
    preview_cmd = commands.add_parser('preview')
    preview_cmd.add_argument('--browser', choices=BROWSERS, required=True)
    preview_cmd.add_argument('--profile')
    execute_cmd = commands.add_parser('execute')
    execute_cmd.add_argument('--plan-id', required=True)
    args = parser.parse_args(argv)
    try:
        result = preview(args.browser, args.profile) if args.command == 'preview' else execute(args.plan_id)
        print(json.dumps(result, ensure_ascii=False))
        return 0 if result['status'] != 'partial' else 2
    except (OSError, ValueError, RuntimeError, KeyError, EOFError) as exc:
        print(json.dumps({'error': str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
