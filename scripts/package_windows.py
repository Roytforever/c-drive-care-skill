"""Build the standalone Windows x64 ZIP. Run `python scripts/package_windows.py --help`."""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import urllib.request
import zipfile

if __package__:
    from .package_skill import FILES, LICENSE_FILES, PROJECT, no_reparse, within
else:
    from package_skill import FILES, LICENSE_FILES, PROJECT, no_reparse, within


ROOT = 'liubai-storage-windows-x64/'
RUNTIME_VERSION = '3.14.10'
RUNTIME_NAME = f'python-{RUNTIME_VERSION}-embed-amd64.zip'
RUNTIME_URL = f'https://www.python.org/ftp/python/{RUNTIME_VERSION}/{RUNTIME_NAME}'
RELEASE_PAGE = 'https://www.python.org/downloads/release/python-31410/'
# Published for the Windows embeddable package (64-bit) in the release table
# and in its .sigstore messageSignature.messageDigest (base64-encoded SHA2_256).
RUNTIME_SHA256 = '90905e64a840557d8c1bc4f5b74db3d7ee85e3ffb217611cac1c7813acea4159'
PTH_NAME = 'python314._pth'


def publish_new(destination, content):
    """Publish complete bytes without replacing an existing file, even on a concurrent build."""
    descriptor, temporary = tempfile.mkstemp(dir=destination.parent, prefix='.liubai-', suffix='.tmp')
    try:
        with os.fdopen(descriptor, 'wb') as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        if os.name == 'nt':
            os.rename(temporary, destination)  # Windows rename refuses an existing destination.
        else:
            os.link(temporary, destination)
    finally:
        Path(temporary).unlink(missing_ok=True)


def verify_runtime(data):
    if hashlib.sha256(data).hexdigest() != RUNTIME_SHA256:
        raise ValueError(f'嵌入式 Python 的 SHA-256 不匹配。请核对 {RELEASE_PAGE}')
    return data


def read_runtime(supplied):
    if supplied is not None:
        no_reparse(supplied)
        return verify_runtime(Path(supplied).read_bytes())
    directory = PROJECT / 'dist' / 'runtime-cache'
    for folder in (directory.parent, directory):
        no_reparse(folder.parent)
        folder.mkdir(exist_ok=True)
        no_reparse(folder)
    cache = directory / RUNTIME_NAME
    if not os.path.lexists(cache):
        with urllib.request.urlopen(RUNTIME_URL, timeout=60) as response:
            data = verify_runtime(response.read(32 * 1024 * 1024))
        try:
            publish_new(cache, data)
            return data
        except FileExistsError:
            pass  # A concurrent build populated the cache. Verify its file below.
    no_reparse(cache)
    return verify_runtime(cache.read_bytes())


def entries(runtime):
    files = {target.removeprefix('runtime/'): source for source, target in FILES.items()
             if target.startswith('runtime/') or target in LICENSE_FILES}
    files.update({'scripts/launch_report.py': 'scripts/launch_report.py', 'start-liubai.cmd': 'start-liubai.cmd',
                  '开始体检.cmd': 'start-liubai.cmd', '更多工具.cmd': '更多工具.cmd',
                  'start-liubai.ps1': 'start-liubai.ps1'})
    for target, source in files.items():
        path = PROJECT / source
        no_reparse(path)
        # Package text consistently whether Git checked the source out with LF or CRLF.
        data = path.read_bytes().replace(b'\r\n', b'\n')
        if target == 'report-assets/template.html' and data.count(b'<!--LIUBAI_REPORT_DATA-->') != 1:
            raise ValueError('报告模板无效，请先执行 npm run build:report')
        if target.endswith(('.cmd', '.ps1')):
            data = data.replace(b'\n', b'\r\n')
        yield target, data

    with zipfile.ZipFile(io.BytesIO(runtime)) as archive:
        names = archive.namelist()
        if not {'python.exe', 'python314.zip', PTH_NAME, 'LICENSE.txt'}.issubset(names):
            raise ValueError('Python ZIP 缺少解释器、标准库、隔离路径配置或许可证')
        for name in sorted(names):
            if Path(name).name != name or any(char in name for char in '/\\:') or name in ('.', '..'):
                raise ValueError('Python ZIP 中出现非预期条目')
            data = archive.read(name)
            if name == PTH_NAME:
                # Embedded Python (also its -I child) ignores cwd, PATH and PYTHONPATH.
                # The project root resolves scripts.* and keeps site-packages disabled.
                data += b'\r\n..\r\n'
            yield 'python/' + name, data
    provenance = (f'CPython {RUNTIME_VERSION} for Windows x64\r\n{RELEASE_PAGE}\r\n{RUNTIME_URL}\r\n'
                  f'Upstream ZIP SHA-256: {RUNTIME_SHA256}\r\n'
                  f'The application adds its parent directory (..) to {PTH_NAME}.\r\n'
                  'Python and bundled component license text: LICENSE.txt\r\n')
    yield 'python/SOURCE.txt', provenance.encode('ascii')


def build(output, runtime_zip=None):
    output = Path(os.path.abspath(output))
    if str(output).startswith(('\\\\', '//')) or output.suffix.lower() != '.zip':
        raise ValueError('请选择本地 .zip 输出文件')
    if within(output, PROJECT) and not within(output, PROJECT / 'dist'):
        raise ValueError('项目内的便携包仅可放在 dist 目录')
    if output.parent == PROJECT / 'dist':
        no_reparse(PROJECT)
        output.parent.mkdir(exist_ok=True)
    no_reparse(output.parent)
    if os.path.lexists(output):
        raise FileExistsError(f'输出已存在，请选择新的文件名：{output}')
    runtime = read_runtime(runtime_zip)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w') as archive:
        for name, data in sorted(entries(runtime)):
            info = zipfile.ZipInfo(ROOT + name, date_time=(1980, 1, 1, 0, 0, 0))
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            archive.writestr(info, data, compress_type=zipfile.ZIP_DEFLATED, compresslevel=6)
    data = buffer.getvalue()
    publish_new(output, data)
    return {'archive': str(output), 'sha256': hashlib.sha256(data).hexdigest(), 'bytes': len(data),
            'pythonVersion': RUNTIME_VERSION, 'runtimeSha256': RUNTIME_SHA256}


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, 'reconfigure'):
            stream.reconfigure(encoding='utf-8')
    parser = argparse.ArgumentParser(description='从文件白名单与 Python 官方嵌入包构建 Windows x64 便携版')
    parser.add_argument('--output', type=Path, help='新 ZIP 路径，默认为 dist 中的版本化文件名')
    parser.add_argument('--runtime-zip', type=Path,
                        help=f'离线构建可指定 {RUNTIME_NAME}。默认从 python.org 下载并缓存到 dist/runtime-cache')
    args = parser.parse_args(argv)
    try:
        output = args.output
        if output is None:
            version = json.loads((PROJECT / 'package.json').read_text(encoding='utf-8'))['version']
            output = PROJECT / 'dist' / f'liubai-storage-windows-x64-v{version}.zip'
        print(json.dumps(build(output, args.runtime_zip), ensure_ascii=False))
        return 0
    except (OSError, ValueError, zipfile.BadZipFile) as exc:
        print(json.dumps({'error': str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
