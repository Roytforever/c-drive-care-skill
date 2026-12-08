"""Create a standalone report for the supported local browser cache rules."""
import argparse
import json
import os
from pathlib import Path
import sys
import uuid

from .generate_report import PROJECT, atomic_write, read_template, render_report, utc_now


def public_snapshot(inventory):
    groups = []
    for rule in inventory['rules']:
        files = [{key: entry[key] for key in ('name', 'path', 'bytes')} for entry in rule['files']]
        groups.append({
            'browser': rule['browser'], 'profile': rule['profile'],
            'path': str(rule['root']) if rule['root'] else None,
            'ruleId': rule['ruleId'], 'status': rule['status'],
            'files': files, 'count': len(files), 'bytes': rule['bytes'],
            'skipped': rule['skipped'], 'message': rule.get('message', ''),
            'skipReasons': rule.get('skipReasons', {}),
            'knownBytes': rule.get('knownBytes'), 'knownFileCount': rule.get('knownFileCount'),
        })
    warnings = list(inventory['warnings'])
    has_files = any(group['count'] for group in groups)
    incomplete = bool(warnings) or any(group['status'] not in ('ready', 'missing') for group in groups)
    if has_files:
        status = 'partial' if incomplete else 'ready'
    else:
        status = 'blocked' if incomplete else 'empty'
    stamp = utc_now()
    # The discriminator selects a dedicated view. A synthetic scope node keeps
    # older snapshot readers able to import the envelope without claiming C: was scanned.
    scope = '浏览器网页缓存规则范围'
    return {
        'version': '2.0-static', 'sourceMode': 'browser-quick', 'generatedAt': stamp,
        'scan': {'root': scope, 'status': 'completed', 'finishedAt': stamp, 'complete': False,
                 'directories': [{'id': 'scope', 'parentId': None, 'path': scope,
                                  'name': scope, 'bytes': 0, 'ownBytes': 0}], 'largeFiles': []},
        'drives': [], 'caches': [], 'history': [], 'operations': [],
        'browserCleanup': {'version': 1, 'kind': 'browser-cache-preview', 'status': status,
                           'createdAt': stamp, 'groups': groups, 'warnings': warnings},
    }


def fresh_output(requested, prefix):
    output = Path(os.path.abspath(requested or Path('report/runs') / (prefix + '-' + uuid.uuid4().hex)))
    if str(output).startswith(('\\\\', '//')):
        raise ValueError('请选择本地输出目录')
    for ancestor in (*reversed(output.parents), output):
        if os.path.lexists(ancestor) and (ancestor.is_symlink() or getattr(os.lstat(ancestor), 'st_file_attributes', 0) & 0x400):
            raise ValueError('输出路径包含链接或重解析点')
    if os.path.lexists(output):
        raise ValueError('体检需要新的输出目录，已有路径将保留')
    return output


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, 'reconfigure'):
            stream.reconfigure(encoding='utf-8')
    parser = argparse.ArgumentParser(description='对当前用户标准浏览器网页缓存做只读快速体检')
    parser.add_argument('--browser', choices=('edge', 'chrome', 'all'), default='all')
    parser.add_argument('--out-dir', type=Path, help='一个尚不存在的本地报告目录')
    args = parser.parse_args(argv)
    try:
        from .browser_cache import discover_browser_cache
        output = fresh_output(args.out_dir, 'quick')
        template = read_template(PROJECT / 'report-assets' / 'template.html')
        state = public_snapshot(discover_browser_cache(args.browser))
        serialized = json.dumps(state, ensure_ascii=False, allow_nan=False, separators=(',', ':'))
        html = render_report(template, state, serialized=serialized)
        output.mkdir(parents=True, exist_ok=False)
        atomic_write(output / 'index.json', serialized)
        atomic_write(output / 'report.html', html)
        print(json.dumps({'status': 'completed', 'sourceMode': 'browser-quick',
                          'previewStatus': state['browserCleanup']['status'],
                          'report': str(output / 'report.html'), 'index': str(output / 'index.json')},
                         ensure_ascii=False))
        return 0
    except (OSError, ValueError, RuntimeError) as exc:
        print(json.dumps({'error': str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1
