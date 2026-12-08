"""Exercise portable builds without downloading anything from the network."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
import zipfile


PROJECT = Path(__file__).resolve().parents[1]
PACKAGER = PROJECT / 'scripts' / 'package_windows.py'
RUNTIME_NAME = 'python-3.14.10-embed-amd64.zip'
OFFICIAL_CACHE = PROJECT / 'dist' / 'runtime-cache' / RUNTIME_NAME
PREFIX = 'liubai-storage-windows-x64/'


class WindowsPackageTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='liubai-win-')
        self.root = Path(self.tmp.name).resolve()
        self.addCleanup(self.tmp.cleanup)

    def package(self, output, runtime):
        return subprocess.run([sys.executable, '-B', str(PACKAGER), '--output', str(output),
                               '--runtime-zip', str(runtime)], capture_output=True, cwd=self.root,
                              text=True, encoding='utf-8', timeout=60)

    def test_mismatched_runtime_hash_creates_no_output(self):
        runtime = self.root / RUNTIME_NAME
        with zipfile.ZipFile(runtime, 'w') as archive:
            archive.writestr('python.exe', b'unverified fixture')
        output = self.root / 'app.zip'
        result = self.package(output, runtime)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('SHA-256', result.stderr)
        self.assertFalse(output.exists())

    def test_existing_archive_wins_even_if_runtime_is_unavailable(self):
        output = self.root / 'app.zip'
        output.write_bytes(b'preserve this file')
        result = self.package(output, self.root / 'absent-runtime.zip')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('已存在', result.stderr)
        self.assertEqual(output.read_bytes(), b'preserve this file')

    @unittest.skipUnless(os.name == 'nt', 'Windows launchers')
    def test_incomplete_portable_package_reports_extraction_error_without_invoking_host_python(self):
        for filename in ('start-liubai.cmd', 'start-liubai.ps1'):
            shutil.copyfile(PROJECT / filename, self.root / filename)
        (self.root / 'scripts').mkdir()
        (self.root / 'scripts' / 'launch_report.py').write_text(
            "from pathlib import Path\nPath('host-was-run').touch()\n", encoding='ascii')
        powershell = Path(os.environ['SystemRoot']) / 'System32/WindowsPowerShell/v1.0/powershell.exe'
        for command in ([os.environ['COMSPEC'], '/d', '/c', 'start-liubai.cmd', '--help'],
                        [str(powershell), '-NoProfile', '-File', str(self.root / 'start-liubai.ps1'), '--help']):
            with self.subTest(command=command[0]):
                result = subprocess.run(command, cwd=self.root, env=dict(os.environ, PATH=str(Path(sys.executable).parent)),
                                        capture_output=True, timeout=20)
                self.assertNotEqual(result.returncode, 0)
                self.assertFalse((self.root / 'host-was-run').exists())

    def test_reproducible_allowlisted_archive_and_licenses(self):
        from scripts import package_windows
        runtime = self.root / 'fixture-runtime.zip'
        with zipfile.ZipFile(runtime, 'w') as archive:
            archive.writestr('python.exe', b'fixture interpreter')
            archive.writestr('python314.zip', b'fixture stdlib')
            archive.writestr('python314._pth', 'python314.zip\r\n.\r\n#import site\r\n')
            archive.writestr('LICENSE.txt', 'official fixture license')
        digest = hashlib.sha256(runtime.read_bytes()).hexdigest()
        outputs = [self.root / 'first.zip', self.root / 'second.zip']
        with mock.patch.object(package_windows, 'RUNTIME_SHA256', digest):
            for output in outputs:
                info = package_windows.build(output, runtime)
                self.assertEqual(info['sha256'], hashlib.sha256(output.read_bytes()).hexdigest())
        self.assertEqual(outputs[0].read_bytes(), outputs[1].read_bytes())
        with zipfile.ZipFile(outputs[0]) as archive:
            names = set(archive.namelist())
            self.assertTrue(all(name.startswith(PREFIX) for name in names))
            # Check top-level entries independently of the runtime allowlist.
            self.assertEqual({name.removeprefix(PREFIX).split('/')[0] for name in names}, {
                'scripts', 'run.py', 'doctor.py', 'server', 'report-assets', 'python',
                '开始体检.cmd', '更多工具.cmd', 'start-liubai.cmd', 'start-liubai.ps1',
                'LICENSE', 'THIRD_PARTY_NOTICES.md'})
            self.assertFalse(any(part in {'report', '.liubai', '.git', 'node_modules', '__pycache__'}
                                 for name in names for part in name.split('/')))
            self.assertEqual(archive.read(PREFIX + 'python/LICENSE.txt'), b'official fixture license')
            self.assertEqual(archive.read(PREFIX + 'report-assets/template.html').count(b'<!--LIUBAI_REPORT_DATA-->'), 1)
            paths = [line.strip() for line in archive.read(PREFIX + 'python/python314._pth').decode().splitlines()
                     if line.strip() and not line.startswith('#')]
            self.assertEqual(paths, ['python314.zip', '.', '..'])
            self.assertTrue(archive.read(PREFIX + 'scripts/cleanup_executor.py'))
            self.assertIn(digest, archive.read(PREFIX + 'python/SOURCE.txt').decode())

    @unittest.skipUnless(os.name == 'nt' and OFFICIAL_CACHE.is_file(),
                         'Build once to cache the official Windows runtime for this offline integration test')
    def test_extracted_launcher_and_isolated_worker_run_without_a_system_python(self):
        output = self.root / 'portable.zip'
        result = self.package(output, OFFICIAL_CACHE)
        self.assertEqual(result.returncode, 0, result.stderr)
        extracted = self.root / '解压 with spaces'
        with zipfile.ZipFile(output) as archive:
            archive.extractall(extracted)
        app = extracted / PREFIX.rstrip('/')
        data = self.root / '测试 files'
        data.mkdir()
        fixture = data / '内容.txt'
        fixture.write_bytes(b'read only')
        before = (fixture.stat().st_mtime_ns, fixture.read_bytes())
        reports = self.root / '输出 reports'
        env = dict(os.environ, PATH='', PYTHONPATH=str(self.root / 'unrelated'), PYTHONHOME=str(self.root / 'unrelated'))
        command = [os.environ['COMSPEC'], '/d', '/c', 'start-liubai.cmd', '--root', str(data),
                   '--report-dir', str(reports)]
        run = subprocess.run(command, cwd=app, env=env, capture_output=True, text=True, encoding='utf-8', timeout=60)
        self.assertEqual(run.returncode, 0, run.stderr)
        info = json.loads(run.stdout)
        self.assertEqual(info['filesCount'], 1)
        self.assertTrue(Path(info['report']).is_file())
        self.assertEqual((fixture.stat().st_mtime_ns, fixture.read_bytes()), before)
        duplicate = data / '同内容.txt'
        duplicate.write_bytes(fixture.read_bytes())
        command = [os.environ['COMSPEC'], '/d', '/c', '开始体检.cmd', '--duplicates', str(data),
                   '--report-dir', str(reports)]
        compare = subprocess.run(command, cwd=app, env=env, capture_output=True, text=True, encoding='utf-8', timeout=60)
        self.assertEqual(compare.returncode, 0, compare.stderr)
        summary = json.loads(compare.stdout)
        self.assertEqual((summary['sourceMode'], summary['duplicateGroups']), ('care', 1))
        snapshot = json.loads(Path(summary['index']).read_text(encoding='utf-8'))
        self.assertEqual(set(snapshot['careReport']['duplicates']['groups'][0]['paths']), {str(fixture), str(duplicate)})
        self.assertEqual((fixture.stat().st_mtime_ns, fixture.read_bytes()), before)
        menu = subprocess.run([os.environ['COMSPEC'], '/d', '/c', '更多工具.cmd'], input='0\n',
                              cwd=app, env=env, capture_output=True, text=True, encoding='utf-8', timeout=15)
        self.assertEqual(menu.returncode, 0, menu.stderr)
        self.assertIn('选择文件夹查找重复文件', menu.stdout)
        preview = subprocess.run([str(app / 'python' / 'python.exe'), '-I', str(app / 'run.py'),
                                  'cleanup', 'execute', '--help'], env=env, cwd=self.root, capture_output=True,
                                 text=True, encoding='utf-8', timeout=15)
        self.assertEqual(preview.returncode, 0, preview.stderr)
        # Observe the final CLI invocation of a no-argument double click. Substitute
        # only this disposable copy's scanner so CI never reads a user's live folders.
        (app / 'run.py').write_text("import json, sys\nprint(json.dumps(sys.argv[1:]))\n", encoding='ascii')
        default = subprocess.run([os.environ['COMSPEC'], '/d', '/c', '开始体检.cmd'], cwd=app, env=env,
                                 capture_output=True, text=True, encoding='utf-8', timeout=15)
        self.assertEqual(default.returncode, 0, default.stderr)
        args = json.loads(default.stdout)
        self.assertEqual(args[:2], ['care', '--out-dir'])
        self.assertEqual(Path(args[2]).parent, app / 'report' / 'runs')
        self.assertEqual(args[3:], ['--open'])


if __name__ == '__main__':
    unittest.main()
