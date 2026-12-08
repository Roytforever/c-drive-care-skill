#!/usr/bin/env python3
"""Launch each scan or snapshot preview in its own report directory."""
import argparse
from datetime import datetime
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
from uuid import uuid4


PROJECT = Path(__file__).resolve().parents[1]
REPARSE_POINT = 0x400
CATEGORY_MENU = {
    '1': ('browser', '浏览器网页缓存'), '2': ('system', 'Windows 系统与临时文件'),
    '3': ('software', '常用软件'), '4': ('development', '开发工具和 AI 存储'),
    '5': ('chat', '微信和 QQ 聊天资料'), '6': ('personal', '个人文件与下载'),
}


def is_link(info):
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, 'st_file_attributes', 0) & REPARSE_POINT)


def reject_link_ancestors(path):
    """Do not read from or write through an existing link or junction."""
    path = Path(os.path.abspath(path))
    for component in (path, *path.parents):
        if os.path.lexists(component) and is_link(os.lstat(component)):
            raise ValueError(f'报告路径包含链接或重解析目录：{component}')


def latest_snapshot(report_dir):
    runs = report_dir / 'runs'
    reject_link_ancestors(runs)
    candidates = []

    def consider(index):
        try:
            info = os.lstat(index)
        except FileNotFoundError:
            return
        if not is_link(info) and stat.S_ISREG(info.st_mode):
            candidates.append((info.st_mtime_ns, str(index), index))

    consider(report_dir / 'index.json')
    if os.path.lexists(runs):
        if not stat.S_ISDIR(os.lstat(runs).st_mode):
            raise ValueError(f'报告运行目录不是文件夹：{runs}')
        with os.scandir(runs) as entries:
            for entry in entries:
                info = entry.stat(follow_symlinks=False)
                if not is_link(info) and stat.S_ISDIR(info.st_mode):
                    consider(Path(entry.path) / 'index.json')
    if not candidates:
        raise ValueError('没有可预览的扫描快照，请先生成一次报告。')
    return max(candidates)[2]


def runtime_command(*args):
    return [sys.executable, '-B', '-X', 'utf8', str(PROJECT / 'run.py'), *args]


def launch_scan(report_dir, scan_args, open_report):
    report_dir = Path(os.path.abspath(report_dir))
    reject_link_ancestors(report_dir / 'runs')
    run_id = datetime.now().strftime('%Y%m%d-%H%M%S') + '-' + uuid4().hex
    output = report_dir / 'runs' / run_id
    reject_link_ancestors(output)
    command = runtime_command(*scan_args, '--out-dir', str(output))
    if open_report:
        command.append('--open')
    print(f'报告输出目录：{output}', file=sys.stderr, flush=True)
    if open_report and sys.stdout.isatty():
        result = subprocess.run(command, stdout=subprocess.PIPE, text=True, encoding='utf-8')
        if result.returncode == 0:
            print(f'报告已生成。也可以在文件资源管理器中打开 {output / "report.html"}')
        elif result.stdout:
            print(result.stdout)
        return result.returncode
    return subprocess.run(command).returncode


def choose_duplicate_folder():
    if os.name == 'nt' and sys.stdin.isatty():
        powershell = Path(os.environ['SystemRoot']) / 'System32/WindowsPowerShell/v1.0/powershell.exe'
        script = """$ErrorActionPreference='Stop'
Add-Type -AssemblyName System.Windows.Forms
$dialog = New-Object System.Windows.Forms.FolderBrowserDialog
$dialog.Description = '选择要查找重复文件的文件夹'
$dialog.ShowNewFolderButton = $false
try {
    if ($dialog.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK) {
        [Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
        [Console]::WriteLine($dialog.SelectedPath)
    }
} finally { $dialog.Dispose() }"""
        try:
            result = subprocess.run([str(powershell), '-NoProfile', '-NonInteractive', '-STA', '-Command', script],
                                    stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, encoding='utf-8')
            if result.returncode == 0:
                return result.stdout.strip()
        except OSError:
            pass
    return input('输入或拖入要查找的本地文件夹，回车取消：').strip().strip('"')


def review_browser(browser):
    result = subprocess.run(runtime_command('cleanup', 'preview', '--browser', browser),
                            capture_output=True, encoding='utf-8')
    if result.returncode:
        print(json.loads(result.stderr)['error'], file=sys.stderr)
        return
    plan = json.loads(result.stdout)
    if plan['status'] != 'awaiting-user':
        print(plan['message'])
        return
    print(f"本次预览包含 {plan['files']} 个网页缓存文件，共 {plan['logicalBytes']:,} 字节。\n"
          f"逐文件清单：{plan['review']}\n{plan['impact']}")
    while True:
        choice = input('1 用记事本查看清单   2 进入终端最终确认   0 返回 [默认]：').strip()
        if choice in ('', '0'):
            return
        if choice == '1':
            notepad = Path(os.environ['SystemRoot']) / 'System32/notepad.exe'
            subprocess.Popen([str(notepad), plan['review']])
        elif choice == '2':
            # Execute inherits the real console. Only the executor can request the
            # fresh, per-plan confirmation phrase and decide whether to apply it.
            subprocess.run(runtime_command('cleanup', 'execute', '--plan-id', plan['planId']))
            return


def choose_category():
    for key, (_, label) in CATEGORY_MENU.items():
        print(f'{key}  {label}')
    while True:
        choice = input('选择专项，0 或回车返回：').strip()
        if choice in ('', '0'):
            return None
        if choice in CATEGORY_MENU:
            return CATEGORY_MENU[choice][0]
        print('请选择列表中的编号。')


def local_session(report_dir, open_report, *extra):
    args = ['daily', '--report-dir', str(report_dir), *extra]
    if open_report:
        args.append('--open')
    return subprocess.run(runtime_command(*args)).returncode


def tools_menu(report_dir, open_report):
    print('留白 · 更多工具')
    while True:
        print('\n1  常用位置体检\n2  C 盘完整扫描\n3  选择文件夹查找重复文件\n'
              '4  打开 Windows 存储设置（临时文件、清理建议）\n'
              '5  预览与清理 Edge 网页缓存\n6  预览与清理 Chrome 网页缓存\n'
              '7  查看回收站（在资源管理器中还原或清空）\n8  只体检一个类别\n'
              '9  重复文件整理与跨盘搬家\n10  pip wheel 缓存\n11  忽略设置与历史\n0  退出')
        try:
            choice = input('选择操作：').strip()
            if choice in ('', '0'):
                return 0
            if choice == '1':
                if sys.stdin.isatty() and sys.stdout.isatty():
                    local_session(report_dir, open_report)
                else:
                    launch_scan(report_dir, ['care'], open_report)
            elif choice == '2':
                launch_scan(report_dir, ['C:\\'], open_report)
            elif choice == '3':
                folder = choose_duplicate_folder()
                if folder:
                    launch_scan(report_dir, ['care', '--duplicates', folder], open_report)
            elif choice == '4' and os.name == 'nt':
                os.startfile('ms-settings:storagesense')
            elif choice in ('5', '6'):
                review_browser('edge' if choice == '5' else 'chrome')
            elif choice == '7' and os.name == 'nt':
                explorer = Path(os.environ['SystemRoot']) / 'explorer.exe'
                subprocess.Popen([str(explorer), 'shell:RecycleBinFolder'])
            elif choice == '8':
                category = choose_category()
                if category:
                    launch_scan(report_dir, ['care', '--category', category], open_report)
            elif choice in ('9', '10'):
                subprocess.run(runtime_command('organize' if choice == '9' else 'pip-care', 'menu'))
            elif choice == '11':
                local_session(report_dir, open_report, '--settings')
            else:
                print('请选择菜单中的编号。')
        except EOFError:
            return 0
        except (OSError, ValueError) as error:
            print(str(error), file=sys.stderr)


def main():
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, 'reconfigure'):
            stream.reconfigure(encoding='utf-8')
    parser = argparse.ArgumentParser(description='默认只读体检常用位置，每次生成独立报告')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--root', help='对指定本地绝对路径进行完整扫描')
    mode.add_argument('--duplicates', help='查找指定本地文件夹中的重复文件')
    mode.add_argument('--category', help='只体检指定类别', choices=[key for key, _ in CATEGORY_MENU.values()])
    mode.add_argument('--tools', action='store_true', help='打开 Windows 工具菜单')
    mode.add_argument('--preview', action='store_true', help='使用最近的已有快照，重新生成报告')
    parser.add_argument('--report-dir', type=Path, default=PROJECT / 'report', help='报告根目录')
    parser.add_argument('--open', action='store_true', help='生成后打开报告')
    args = parser.parse_args()

    try:
        if args.tools:
            return tools_menu(args.report_dir, args.open)
        if args.preview:
            snapshot = latest_snapshot(Path(os.path.abspath(args.report_dir)))
            print(f'预览使用的快照：{snapshot}', file=sys.stderr, flush=True)
            scan_args = ['--report-only', '--index', str(snapshot)]
        elif args.root is not None:
            scan_args = [args.root]
        elif args.duplicates is not None:
            scan_args = ['care', '--duplicates', args.duplicates]
        elif args.category is not None:
            scan_args = ['care', '--category', args.category]
        else:
            if args.open and sys.stdin.isatty() and sys.stdout.isatty():
                return local_session(args.report_dir, True)
            scan_args = ['care']
            print('正在只读体检常用位置。完整扫描、重复文件和清理选项可从“更多工具.cmd”打开。',
                  file=sys.stderr, flush=True)
        return launch_scan(args.report_dir, scan_args, args.open)
    except (OSError, ValueError) as error:
        print(str(error), file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
