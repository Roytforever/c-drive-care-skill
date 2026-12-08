"""Interactive, local follow-through for a fresh care report."""
import argparse
from datetime import datetime
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from uuid import uuid4
import webbrowser

from . import browser_cache, care_report, care_state, cleanup_executor, cleanup_windows
from .care_rules import readable_size


ACTION = {'preview': '可生成预览', 'native': '系统或应用管理', 'review': '人工核对', 'keep': '保护'}
STATUS = {'opened-pending': '已打开，待复查', 'review': '已展示核对说明', 'cancelled': '已取消',
          'finished': '已完成', 'partial': '部分完成', 'skipped': '已跳过', 'failed': '失败',
          'rescanned': '已复查'}


def selectable(row):
    return row['action'] in ('preview', 'native', 'review') and not row.get('ignored')


def select_rows(rows, choice):
    if choice.casefold() == 'r':
        return [row for row in rows if selectable(row) and row['action'] == 'preview' and row.get('count', 0) > 0]
    if not choice.isascii() or not choice.isdecimal() or not 1 <= int(choice) <= len(rows):
        raise ValueError('请输入一个项目编号，或 R 选择可预览的推荐项。')
    row = rows[int(choice) - 1]
    if not selectable(row):
        raise ValueError('这个项目已受保护或忽略。')
    return [row]


def read_checklist(path):
    path = Path(path)
    if not path.is_absolute() or str(path).startswith(('\\\\', '//')) or '..' in path.parts:
        raise ValueError('请选择本地复核清单的绝对路径。')
    if os.name == 'nt':
        handles = cleanup_windows.WindowsHandles()
        with handles.directory(path.parent):
            raw = handles.read_private(path, limit=4 * 1024 * 1024)
    else:
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 4 * 1024 * 1024:
            raise ValueError('清单文件无效。')
        raw = path.read_bytes()
    data = json.loads(raw.decode('utf-8-sig'))
    if (not isinstance(data, dict) or data.get('format') != 'liubai-care-review-v1'
            or data.get('execution') != 'none' or not isinstance(data.get('items'), list)):
        raise ValueError('请选择留白导出的复核清单。')
    return data


def matching_rows(data, fresh_rows):
    ids = {item['id'] for item in data['items'] if isinstance(item, dict) and isinstance(item.get('id'), str)}
    rows = [r for r in fresh_rows if r['id'] in ids and selectable(r)]
    return rows, len(ids) - len(rows)


def import_choices(path, fresh_rows):
    return matching_rows(read_checklist(path), fresh_rows)


def review_imported_duplicates(data, ask=input):
    from . import file_organizer
    groups = data.get('duplicateGroups', [])
    if not isinstance(groups, list) or len(groups) > 1000:
        raise ValueError('复核清单中的重复组超出支持范围。')
    for group in groups:
        if not isinstance(group, dict):
            continue
        keeper, copies, root = group.get('keeper'), group.get('selectedPaths'), group.get('root')
        if not (isinstance(keeper, str) and isinstance(root, str) and isinstance(copies, list)
                and 1 <= len(copies) <= 256 and all(isinstance(p, str) for p in copies)):
            print('这组历史清单只记录了重复路径，可按 M 重新选择保留件和副本。')
            continue
        print(f'重新核对目录 {root}\n保留 {keeper}\n拟核对副本 ' + '\n'.join(copies))
        if ask('1 对上述文件重新计算完整哈希，回车跳过：').strip() == '1':
            plan = file_organizer.preview_duplicates(root, keeper, copies)
            file_organizer.print_result(file_organizer.start(plan))


def open_native(row):
    """Only fixed OS/app routes and fresh scanner-issued directories reach the shell."""
    if os.name != 'nt':
        raise ValueError('系统入口需要 Windows 桌面。')
    explorer = Path(os.environ['SystemRoot']) / 'explorer.exe'
    if row['id'] == 'system-recycle-bin':
        subprocess.Popen([str(explorer), 'shell:RecycleBinFolder'])
        return 'Windows 回收站'
    if row['category'] == 'system':
        os.startfile('ms-settings:storagesense')
        return 'Windows 存储设置'
    if row['category'] == 'chat':
        # There is no stable URI for the messaging clients' storage settings.
        # App Paths from HKLM identifies machine-installed executables. An absent
        # registration falls back to the installed-application picker in Explorer.
        import winreg
        names = ('QQ.exe',) if 'qq' in row['ruleId'] else ('Weixin.exe', 'WeChat.exe')
        for name in names:
            for flags in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
                try:
                    key_name = 'SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\App Paths\\' + name
                    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key_name, 0, winreg.KEY_READ | flags) as key:
                        program = Path(winreg.QueryValueEx(key, '')[0].strip('"'))
                    if program.name.casefold() != name.casefold() or not program.is_file():
                        continue
                    handles = cleanup_windows.WindowsHandles()
                    with handles.directory(program.parent), handles._handle(program, 0x80, 1) as handle:
                        if handles._query(handle, 0, cleanup_windows.BasicInfo).attrs & handles.BAD_DIR:
                            continue
                        subprocess.Popen([str(program)])
                    return name + '，请在客户端设置中选择“存储空间”或“文件管理”'
                except FileNotFoundError:
                    continue
        subprocess.Popen([str(explorer), 'shell:AppsFolder'])
        return 'Windows 应用列表，请启动对应聊天软件并进入设置里的存储管理'
    if row['category'] == 'browser':
        browser, profile = row.get('browser'), row.get('profile')
        if browser not in browser_cache.BROWSERS or not browser_cache.PROFILE.fullmatch(profile or ''):
            raise ValueError('浏览器配置身份无效，请重新体检。')
        vendor, product, binary = browser_cache.BROWSERS[browser]
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r'SOFTWARE\Microsoft\Windows\CurrentVersion',
                            0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as key:
            bases = []
            for field in ('ProgramFilesDir', 'ProgramFilesDir (x86)'):
                try:
                    bases.append(Path(winreg.QueryValueEx(key, field)[0]))
                except FileNotFoundError:
                    pass
        handles = cleanup_windows.WindowsHandles()
        for base in bases:
            executable = base / vendor / product / 'Application' / binary
            if executable.is_file():
                with handles.directory(executable.parent):
                    subprocess.Popen([str(executable), '--profile-directory=' + profile,
                                      browser + '://settings/clearBrowserData'])
                return product + ' 的清除浏览数据页面'
        raise ValueError('未找到标准安装位置，请在对应浏览器按 Ctrl+Shift+Delete，然后返回复查。')
    path = Path(row['path'])
    folder = path if path.is_dir() else path.parent
    with cleanup_windows.WindowsHandles().directory(folder):
        subprocess.Popen([str(explorer), str(folder)])
    return '文件资源管理器中的核对目录'


def record(row, status, reason, **details):
    return care_state.record_event(status, row['category'], row['title'], reason, scope=row['path'], **details)


def native_review(row, ask):
    print(row.get('guidance', ''))
    if row['category'] == 'browser':
        print('请核对浏览器显示的账号、时间范围及勾选项，只选“缓存的图片和文件”。')
    if ask('1 打开管理或核对入口，回车取消：').strip() != '1':
        return record(row, 'cancelled', '用户取消，本项未打开。')
    with care_state.protected_changes() as prefs:
        if care_state.scope_protected(row['ruleId'], row['path'], prefs):
            label = None
        else:
            label = open_native(row)
    if label is None:
        return record(row, 'skipped', '确认前已命中忽略设置。')
    return record(row, 'opened-pending', f'已打开{label}，可返回留白按 S 复查。')


def handle_row(row, ask=input):
    prefs = care_state.read_state()['ignored']
    if not selectable(row) or care_state.scope_protected(row['ruleId'], row['path'], prefs):
        return record(row, 'skipped', '保护规则或当前忽略设置排除了此项。')
    print(f"\n{row['title']}\n{row['path']}\n{row.get('reason', '')}")
    if row['ruleId'] == 'pip-wheel-package':
        from . import pip_care
        if ask('1 在已安装的 Python 虚拟环境中按包名生成 wheel 清单，回车取消：').strip() == '1':
            pip_care.menu()
            return record(row, 'review', '已返回体检。已确认的 wheel 处理结果见本机历史。')
        return record(row, 'cancelled', '用户取消本次 wheel 专清。')
    if row['action'] != 'preview' or row['category'] != 'browser':
        return native_review(row, ask)
    browser, profile = row['browser'], row['profile']
    if browser_cache.browser_running(browser) is not False:
        print('浏览器正在运行或进程状态未知，可进入浏览器设置。')
        return native_review(row, ask)
    try:
        plan = cleanup_executor.preview(browser, profile)
    except ValueError:
        if browser_cache.browser_running(browser) is not False:
            return native_review(row, ask)
        raise
    if plan['status'] != 'awaiting-user':
        if any(s.get('reason') in ('unsupported', 'browser-running') for s in plan.get('skipped', [])):
            return native_review(row, ask)
        return record(row, 'skipped', plan['message'])
    print(f"{plan['files']} 个文件，逻辑大小 {readable_size(plan['logicalBytes'])}。\n"
          f"{plan['impact']}\n逐文件预览保存在 {plan['review']}")
    while True:
        choice = ask('1 查看逐文件清单　2 进入最终确认　回车取消：').strip()
        if choice == '1':
            subprocess.Popen([str(Path(os.environ['SystemRoot']) / 'System32' / 'notepad.exe'), plan['review']])
        elif choice == '2':
            result = cleanup_executor.execute(plan['planId'])
            if 'careEvent' in result:
                return result['careEvent']
            return {**result, 'title': row['title'], 'reason': result.get('historyWarning', '')}
        elif choice in ('', '0'):
            return record(row, 'cancelled', '已查看本次预览，用户取消。')


def print_rows(rows):
    print('\n本次体检')
    for i, row in enumerate(rows, 1):
        size = row.get('logicalBytes')
        label = '已忽略' if row.get('ignored') else ACTION[row['action']]
        print(f" {i:2d}  {label}  {row['title']}  {readable_size(size) if size is not None else '大小未知'}")


def show_event(event):
    print(f"{event.get('title', '')}　{STATUS.get(event['status'], event['status'])}　{event.get('reason', '')}")
    if 'logicalBytes' in event:
        estimate = event.get('estimatedBytes')
        delta = event.get('volumeFreeDeltaBytes')
        print(f" 本工具已处理 {readable_size(event['logicalBytes'])}；核验预计释放 "
              f"{readable_size(estimate) if estimate is not None else '未知'}；"
              f"C 盘可用空间净变化 {format(delta, '+,') + ' B' if delta is not None else '未测量'}。")
    if event.get('resultPath'):
        print(' 完整回执 ' + event['resultPath'])


def show_history():
    offset = 0
    while offset is not None:
        page = care_state.history_page(offset, 12)
        if not page['history']:
            print('本机还没有操作回执。')
        for event in page['history']:
            print(event['at'], end='  ')
            show_event(event)
        offset = page['nextOffset']
        if offset is not None and input('1 查看更早的回执，回车返回：').strip() != '1':
            break


def preferences(rows, ask=input):
    prefs = care_state.read_state()['ignored']
    for i, item in enumerate(prefs, 1):
        print(f" {i}  {item.get('ruleId') or item['path']}")
    choice = ask('1 保护一个目录　2 忽略体检规则　3 撤销忽略　回车返回：').strip()
    if choice == '1':
        value = ask('输入要保护的本地目录，回车取消：').strip().strip('"')
        if value:
            care_state.add_ignore(path=value)
    elif choice == '2':
        print_rows(rows)
        value = ask('输入要忽略的规则所对应的项目编号：').strip()
        if value.isdecimal() and 1 <= int(value) <= len(rows):
            care_state.add_ignore(rule_id=rows[int(value)-1]['ruleId'])
    elif choice == '3':
        value = ask('输入上述忽略设置的编号：').strip()
        if value.isdecimal() and 1 <= int(value) <= len(prefs):
            care_state.remove_ignore(prefs[int(value)-1]['id'])


def scan_view(report_dir, category=None):
    return care_report.build_snapshot(None, lambda message: print(message, flush=True), category)


def publish(view, report_dir, open_report):
    stamp = datetime.now().strftime('%Y%m%d-%H%M%S') + '-' + uuid4().hex
    location = Path(os.path.abspath(report_dir)) / 'runs' / stamp
    _, report = care_report.save_snapshot(view, location)
    print(f'本次报告 {report}', flush=True)
    if open_report:
        webbrowser.open(report.as_uri(), new=2)


def disk_free():
    try:
        return shutil.disk_usage('C:\\').free
    except OSError:
        return None


def refresh_local_view(view):
    report = view['careReport']
    local = care_state.read_state()
    report.update(local)
    for row in report['findings']:
        row['ignored'] = care_state.scope_protected(row['ruleId'], row['path'], local['ignored'])


def rescan(report_dir, category, rows, before):
    view = scan_view(report_dir, category)
    after = disk_free()
    fresh = {r['id']: r for r in view['careReport']['findings']}
    items = []
    for old in rows:
        new = fresh.get(old['id'])
        description = ('本次专项未再次识别此项' if new is None else
                       f"本次识别 {new['count']} 项，逻辑大小 "
                       + (readable_size(new['logicalBytes']) if new['logicalBytes'] is not None else '未知'))
        items.append({'path': old['path'], 'status': 'rescanned', 'reason': description})
    event = care_state.record_event('rescanned', category, care_report.CATEGORIES[category] + '复查',
             '已重新体检。系统和其他进程都可能改变卷可用空间。', scope='、'.join(r['path'] for r in rows),
             volume_delta=after - before if before is not None and after is not None else None, items=items)
    view['careReport']['history'] = care_state.read_state()['history']
    show_event(event)
    return view


def daily(report_dir, open_report, settings=False):
    view = scan_view(report_dir)
    publish(view, report_dir, open_report and not settings)
    pending = {}
    while True:
        rows = view['careReport']['findings']
        if settings:
            preferences(rows)
            settings = False
        refresh_local_view(view)
        print_rows(rows)
        choice = input('R 预览推荐项　编号 单项处理　S 复查　A 全部体检　I 忽略设置　H 历史　'
                       'L 导入清单　P 软件专清　M 文件整理　0 退出：').strip().lower()
        try:
            if choice in ('', '0'):
                return 0
            if choice == 'i':
                preferences(rows)
                refresh_local_view(view)
                publish(view, report_dir, False)
                continue
            if choice == 'h':
                show_history()
                continue
            if choice == 'p':
                from . import pip_care
                pip_care.menu()
                refresh_local_view(view)
                publish(view, report_dir, False)
                continue
            if choice == 'm':
                from . import file_organizer
                file_organizer.menu()
                refresh_local_view(view)
                publish(view, report_dir, False)
                continue
            if choice == 'a':
                view = scan_view(report_dir)
                publish(view, report_dir, open_report)
                continue
            if choice == 's':
                if not pending:
                    print('当前没有待复查的操作。可以按 A 重新体检。')
                for category in list(pending):
                    before, targets = pending[category]
                    view = rescan(report_dir, category, targets, before)
                    publish(view, report_dir, open_report)
                    del pending[category]
                continue
            if choice == 'l':
                path = input('复核清单 JSON 的绝对路径，回车取消：').strip().strip('"')
                if not path:
                    continue
                data = read_checklist(path)
                if data.get('duplicateGroups'):
                    review_imported_duplicates(data)
                    if not data['items']:
                        refresh_local_view(view)
                        publish(view, report_dir, False)
                        continue
                view = scan_view(report_dir)
                selected, missing = matching_rows(data, view['careReport']['findings'])
                print(f'当前仍可复核 {len(selected)} 项，跳过 {missing} 个过期或受保护的标识。')
            else:
                selected = select_rows(rows, choice)
            if not selected:
                print('当前没有已核验的可选项目。可按编号查看系统或应用管理项。')
            for row in selected:
                category = row['category']
                if category not in pending:
                    pending[category] = (disk_free(), [])
                if row not in pending[category][1]:
                    pending[category][1].append(row)
                try:
                    event = handle_row(row, input)
                except (OSError, ValueError, RuntimeError) as exc:
                    event = record(row, 'failed', str(exc))
                show_event(event)
            if selected:
                print('在外部窗口完成或取消后按 S，仅复查刚才的类别。')
                refresh_local_view(view)
                publish(view, report_dir, False)
        except (OSError, ValueError, RuntimeError) as exc:
            print(str(exc), file=sys.stderr)


def main(argv=None):
    parser = argparse.ArgumentParser(description='在本机完成体检、预览、确认、回执和专项复查。')
    parser.add_argument('--report-dir', type=Path, default=care_report.PROJECT / 'report')
    parser.add_argument('--open', action='store_true')
    parser.add_argument('--settings', action='store_true')
    args = parser.parse_args(argv)
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        print('日常处理需要本机交互终端。自动化体检可运行 run.py care。', file=sys.stderr)
        return 1
    try:
        return daily(args.report_dir, args.open, args.settings)
    except (EOFError, KeyboardInterrupt):
        return 0
    except (OSError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
