"""Compare fresh portable launches with rescans in a single process on the same Windows PC."""
import argparse
from collections import Counter
import json
import math
import os
from pathlib import Path
import subprocess
import tempfile
import time


REPEAT = """
import sys
from pathlib import Path
from scripts.care_report import main
for index in range(int(sys.argv[2])):
    print('BEGIN', flush=True)
    code = main(['--out-dir', str(Path(sys.argv[1]) / str(index))])
    if code: sys.exit(code)
"""


def observe(command, cwd, progress=None):
    start, first, stages = time.monotonic(), None, 0
    run = subprocess.Popen(command, cwd=cwd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT, encoding='utf-8', text=True)
    records = []
    with run:
        for line in run.stdout:
            line = line.strip()
            if line == 'BEGIN':
                start, first, stages = time.monotonic(), None, 0
            elif line.startswith(('已检查','已核对 C 盘回收站')):
                if first is None:
                    first = time.monotonic() - start
                stages += int(line.startswith('已检查'))
            elif line.startswith('{'):
                elapsed = time.monotonic() - start
                summary = json.loads(line)
                if summary.get('status') != 'completed' or stages != 6 or first is None:
                    raise ValueError('专项结果、六类进度或产物不完整。')
                index = Path(summary['index'])
                if not Path(summary['report']).is_file():
                    raise ValueError('没有生成可打开的 HTML。')
                report = json.loads(index.read_text(encoding='utf-8'))['careReport']
                warnings = report['warnings']
                records.append(dict(firstMs=round(first*1000), readyMs=round(elapsed*1000),
                    rules=summary['ruleVersion'], findings=len(report['findings']), warnings=len(warnings),
                    partialByCategory=dict(Counter(row['category'] for row in report['findings'] if row['partial'])),
                    budgetWarningsByCategory={k:v['budgetWarnings'] for k,v in report['coverageByCategory'].items()},
                    budgetWarnings=sum(any(s in w for s in ('预算', '扫描上限', '时间上限')) for w in warnings)))
                if progress is not None:
                    progress(len(records))
        if run.wait() != 0:
            raise ValueError('便携版体检进程未正常完成。')
    return records


def summarize(rows):
    index = math.ceil(len(rows)*0.95) - 1
    return {**{key+'P95': sorted(row[key] for row in rows)[index] for key in ('firstMs','readyMs')},
            'count': len(rows), 'runsWithBudgetWarnings': sum(r['budgetWarnings'] > 0 for r in rows),
            'samples': rows}


def main():
    parser = argparse.ArgumentParser(description='用已解压便携包在本机测量六类只读体检。')
    parser.add_argument('--portable', type=Path, required=True)
    parser.add_argument('--runs', type=int, default=20)
    parser.add_argument('--output', type=Path, required=True, help='全新匿名汇总 JSON')
    args = parser.parse_args()
    app = args.portable.resolve(strict=True)
    if args.runs < 1 or not (app/'开始体检.cmd').is_file() or not (app/'python/python.exe').is_file():
        parser.error('请选择完整的 Windows 便携包，并使用正数轮次。')
    measuring = {'fresh': [], 'repeat': []}
    # The benchmark's own reports must stay outside the C: Temp scope it is measuring.
    work_parent = args.output.resolve().parent
    if not work_parent.is_dir():
        parser.error('请选择现有的输出父目录。建议位于本次体检范围之外。')
    with tempfile.TemporaryDirectory(prefix='liubai-benchmark-', dir=work_parent) as scratch:
        temp = Path(scratch).resolve()
        for i in range(args.runs):
            measuring['fresh'].extend(observe([os.environ['COMSPEC'], '/d', '/c', '开始体检.cmd',
                '--report-dir', str(temp / ('fresh-' + str(i)))], app))
            print(f'首次启动 {i+1}/{args.runs}', flush=True)
        measuring['repeat'] = observe([str(app/'python/python.exe'), '-B','-u','-X','utf8','-c',REPEAT,
                                       str(temp/'repeat'),str(args.runs)], app,
                                      lambda n: print(f'同一进程复扫 {n}/{args.runs}',flush=True))
    if any(len(rows) != args.runs for rows in measuring.values()):
        raise ValueError('两组都必须完成全部轮次。')
    result = {key: summarize(rows) for key, rows in measuring.items()}
    with args.output.open('x', encoding='utf-8') as stream:
        json.dump(result, stream, ensure_ascii=False, indent=2)
    for key, group in result.items():
        print(key, {k:v for k,v in group.items() if k != 'samples'})


if __name__ == '__main__':
    main()
