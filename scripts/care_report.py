"""Generate the offline cleaning centre from versioned, local scan findings."""
import argparse
from collections import Counter
import json
import os
from pathlib import Path
import sys
from time import monotonic
import webbrowser

from .generate_report import PROJECT, atomic_write, read_template, render_report, utc_now
from .quick_report import fresh_output
from . import care_state


CATEGORIES = {'browser': '浏览器', 'system': 'Windows 系统', 'software': '应用软件',
              'development': '开发与 AI 工具', 'chat': '聊天软件', 'personal': '个人文件'}
RULESET = '0.7.0'


def recycle_finding():
    from .cleanup_windows import recycle_bin_totals
    row = {'id': 'system-recycle-bin', 'ruleId': 'system-recycle-bin', 'ruleVersion': '0.5.0',
           'supportedVersions': ['Windows 10/11 本地固定卷'], 'evidence': ['Windows Shell 按用户及卷统计'],
           'impact': '原位置和还原操作可在 Windows 回收站查看，清空后无法通过回收站还原。',
           'category': 'system', 'action': 'native',
           'title': 'C 盘回收站', 'path': 'C:\\$Recycle.Bin', 'logicalBytes': None,
           'estimatedBytes': None, 'count': 0, 'partial': True, 'samples': [],
           'reason': 'Windows 暂时无法读取此卷回收站的统计。',
           'guidance': '用“更多工具 → 查看回收站”查看原位置，恢复要保留的项目后，再选择要永久清理的文件。'}
    try:
        size, count = recycle_bin_totals('C:\\')
        row.update(logicalBytes=size, count=count, partial=False,
                   reason='Windows 返回的本用户 C 盘回收站统计。这里的文件仍可通过回收站恢复。')
    except OSError:
        pass
    return row


def build_snapshot(duplicate_root, progress, category=None):
    started_at, start = utc_now(), monotonic()
    if duplicate_root is None:
        from .care_rules import collect_findings
        scope = CATEGORIES[category] + '专项体检' if category else '当前用户的系统和软件专项目录'
        recycle = recycle_finding() if os.name == 'nt' and category in (None, 'system') else None
        if recycle is not None and recycle['logicalBytes'] is not None:
            progress(f"已核对 C 盘回收站，{recycle['count']} 项，占 {recycle['logicalBytes']:,} 字节，可查看或恢复。")
        result = collect_findings(on_progress=progress, category=category)
        findings, warnings = result['findings'], result['warnings']
        coverage = result.get('coverageByCategory', {})
        if recycle is not None:
            findings.append(recycle)
        duplicates = None
    else:
        from .duplicate_scan import inspect_duplicates
        progress('正在所选文件夹按大小分组，并对可能重复的文件计算 SHA-256')
        duplicates = inspect_duplicates(duplicate_root)
        scope = duplicates['root']
        findings, warnings = [], []
        coverage = {}
    try:
        local = care_state.read_state()
        for row in findings:
            row['ignored'] = care_state.scope_protected(row.get('ruleId', row['id']), row['path'], local['ignored'])
    except (ValueError, OSError) as exc:
        local = {'ignored': [], 'history': []}
        warnings.append(f'忽略设置或历史无法读取，本次所有处理项目均已排除。{exc}')
        for row in findings:
            row['ignored'] = True
    finished_at = utc_now()
    report = {'version': 1, 'ruleVersion': RULESET, **local, 'category': category, 'startedAt': started_at, 'finishedAt': finished_at,
              'elapsedMs': round((monotonic() - start) * 1000), 'findings': findings,
              'warnings': warnings, 'duplicates': duplicates, 'coverageByCategory': coverage}
    return {'version': '2.0-static', 'sourceMode': 'care', 'generatedAt': finished_at,
            'scan': {'root': scope, 'startedAt': started_at, 'finishedAt': finished_at,
                     'status': 'completed', 'complete': False, 'largeFiles': [],
                     'directories': [{'id': 'scope', 'parentId': None, 'path': scope, 'name': scope,
                                      'bytes': 0, 'ownBytes': 0}]},
            'drives': [], 'caches': [], 'operations': [], 'history': [], 'careReport': report}


def save_snapshot(state, output, template=None):
    template = read_template(PROJECT / 'report-assets' / 'template.html') if template is None else template
    encoded = json.dumps(state, ensure_ascii=False, allow_nan=False, separators=(',', ':'))
    html = render_report(template, state, serialized=encoded)
    fresh_output(output, 'care').mkdir(parents=True, exist_ok=False)
    index_path, report_path = output / 'index.json', output / 'report.html'
    atomic_write(index_path, encoded)
    atomic_write(report_path, html)
    return index_path, report_path


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, 'reconfigure'):
            stream.reconfigure(encoding='utf-8')
    parser = argparse.ArgumentParser(description='生成离线清理中心报告，包含应用专项、可复核项目与受保护数据')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--duplicates', metavar='本地绝对目录', help='仅在指定文件夹比较非空文件的完整主数据流')
    mode.add_argument('--category', choices=CATEGORIES, help='只扫描所选类别')
    parser.add_argument('--out-dir', type=Path, help='新的本地输出目录，默认 report/runs 下的独立目录')
    parser.add_argument('--open', action='store_true', help='完成后打开离线报告')
    args = parser.parse_args(argv)
    try:
        output = fresh_output(args.out_dir, 'care')
        template = read_template(PROJECT / 'report-assets' / 'template.html')
        state = build_snapshot(args.duplicates, lambda message: print(message, file=sys.stderr, flush=True), args.category)
        index_path, report_path = save_snapshot(state, output, template)
        report = state['careReport']
        rows, duplicates = report['findings'], report['duplicates']
        measured = [row['estimatedBytes'] for row in rows if row['action'] == 'preview' and not row.get('ignored')
                    and row['estimatedBytes'] is not None]
        summary = {'status': 'completed', 'sourceMode': 'care', 'category': args.category, 'report': str(report_path),
                   'index': str(index_path), 'elapsedMs': report['elapsedMs'],
                   'actions': dict(Counter(row['action'] for row in rows)),
                   'ignoredCount': sum(bool(row.get('ignored')) for row in rows), 'ruleVersion': RULESET,
                   'knownEstimatedBytes': sum(measured) if measured else None,
                   'duplicateGroups': len(duplicates['groups']) if duplicates is not None else None,
                   'partial': bool(report['warnings'] or any(row['partial'] for row in rows)
                                   or (duplicates and duplicates['partial']))}
        print(json.dumps(summary, ensure_ascii=False))
        if args.open:
            webbrowser.open(report_path.as_uri(), new=2)
        return 0
    except (OSError, RuntimeError, ValueError) as exc:
        print(json.dumps({'error': str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1
