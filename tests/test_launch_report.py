"""Safety tests for convenience launchers; use only synthetic temporary data."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock


PROJECT = Path(__file__).resolve().parents[1]
LAUNCHER = PROJECT / 'scripts' / 'launch_report.py'


class LaunchReportTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='liubai-launch-test-')
        self.root = Path(self.tmp.name)
        self.input = self.root / 'synthetic-input'
        self.input.mkdir()
        (self.input / 'fixture.txt').write_text('synthetic', encoding='utf-8')
        self.output = self.root / 'reports'

    def tearDown(self):
        self.tmp.cleanup()

    def launch(self, *extra):
        return subprocess.run([sys.executable, str(LAUNCHER), '--report-dir', str(self.output), *extra],
                              cwd=self.root, capture_output=True, text=True, encoding='utf-8', timeout=60)

    def instrument_launcher(self):
        # Record the runtime boundary without scanning this machine's personal folders.
        package = self.root / '提取目录 with spaces'
        (package / 'scripts').mkdir(parents=True)
        launcher = package / 'scripts' / 'launch_report.py'
        shutil.copyfile(LAUNCHER, launcher)
        (package / 'run.py').write_text(
            "import json, sys\nfrom pathlib import Path\n"
            "args = sys.argv[1:]\n"
            "with Path(__file__).with_name('calls.jsonl').open('a', encoding='utf-8') as stream:\n"
            "    stream.write(json.dumps(args) + '\\n')\n"
            "if args[:2] == ['cleanup', 'preview']:\n"
            "    print(json.dumps({'status':'awaiting-user','planId':'abcd','files':1,"
            "'logicalBytes':12,'review':'fixture-review.json','impact':'Fixture impact'}))\n"
            "else:\n    print(json.dumps(args))\n", encoding='utf-8')
        return launcher

    def test_default_runs_targeted_care_and_duplicate_folder_is_passed_intact(self):
        launcher = self.instrument_launcher()
        folder = self.root / '目录 with spaces'
        folder.mkdir()
        for options, expected in [([], ['care']), (['--duplicates', str(folder)], ['care', '--duplicates', str(folder)]),
                                  (['--category', 'chat'], ['care', '--category', 'chat'])]:
            with self.subTest(options=options):
                result = subprocess.run([sys.executable, str(launcher), '--report-dir', str(self.output),
                                         '--open', *options], cwd=self.root, capture_output=True,
                                        text=True, encoding='utf-8', timeout=15)
                self.assertEqual(result.returncode, 0, result.stderr)
                args = json.loads(result.stdout)
                self.assertEqual(args[:-3], expected)
                self.assertEqual(args[-3], '--out-dir')
                self.assertEqual(Path(args[-2]).parent, self.output / 'runs')
                self.assertEqual(args[-1], '--open')

    def test_cancelling_browser_preview_never_calls_execution(self):
        launcher = self.instrument_launcher()
        result = subprocess.run([sys.executable, str(launcher), '--tools'], cwd=self.root,
                                input='5\n0\n0\n', capture_output=True, text=True, encoding='utf-8', timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr)
        calls = (launcher.parents[1] / 'calls.jsonl').read_text(encoding='utf-8').splitlines()
        self.assertEqual([json.loads(line) for line in calls], [['cleanup', 'preview', '--browser', 'edge']])
        self.assertIn('fixture-review.json', result.stdout)

    def test_interactive_double_click_keeps_daily_session_in_the_same_console(self):
        from scripts import launch_report
        argv = [str(LAUNCHER),'--open','--report-dir',str(self.output)]
        with mock.patch.object(sys, 'argv', argv), mock.patch.object(sys.stdin,'isatty',return_value=True), \
                mock.patch.object(sys.stdout,'isatty',return_value=True), \
                mock.patch.object(subprocess, 'run',return_value=subprocess.CompletedProcess([],0)) as child:
            self.assertEqual(launch_report.main(),0)
        child.assert_called_once_with(launch_report.runtime_command('daily','--report-dir',str(self.output),'--open'))

    def test_folder_selected_in_menu_stays_within_the_duplicate_command(self):
        launcher = self.instrument_launcher()
        result = subprocess.run([sys.executable, str(launcher), '--tools', '--report-dir', str(self.output)],
                                cwd=self.root, input='3\n"' + str(self.input) + '"\n0\n',
                                capture_output=True, text=True, encoding='utf-8', timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr)
        calls = (launcher.parents[1] / 'calls.jsonl').read_text(encoding='utf-8').splitlines()
        self.assertEqual(len(calls), 1)
        self.assertEqual(json.loads(calls[0])[:4], ['care', '--duplicates', str(self.input), '--out-dir'])

    def test_category_menu_runs_only_the_selected_group_and_cancels_without_scanning(self):
        launcher = self.instrument_launcher()
        result = subprocess.run([sys.executable, str(launcher), '--tools', '--report-dir', str(self.output)],
                                cwd=self.root, input='8\n0\n8\n4\n0\n',
                                capture_output=True, text=True, encoding='utf-8', timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr)
        journal = launcher.parents[1] / 'calls.jsonl'
        self.assertTrue(journal.is_file(), 'Expected the final category selection to start a scan')
        calls = journal.read_text(encoding='utf-8').splitlines()
        self.assertEqual(len(calls), 1)
        self.assertEqual(json.loads(calls[0])[:4], ['care', '--category', 'development', '--out-dir'])

    def test_folder_argument_cannot_silently_switch_a_deep_scan_to_duplicate_search(self):
        result = self.launch('--root', str(self.input), '--duplicates', str(self.input))
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(self.output.exists())

    @unittest.skipUnless(os.name == 'nt', 'Tests the Windows Shell integration')
    def test_system_actions_only_open_the_native_storage_and_recycle_bin_views(self):
        from scripts import launch_report
        with mock.patch('builtins.input', side_effect=['4', '7', '0']), mock.patch('builtins.print'), \
                mock.patch.object(os, 'startfile') as settings, mock.patch.object(subprocess, 'Popen') as explorer:
            self.assertEqual(launch_report.tools_menu(self.output, True), 0)
        settings.assert_called_once_with('ms-settings:storagesense')
        explorer.assert_called_once_with([str(Path(os.environ['SystemRoot']) / 'explorer.exe'), 'shell:RecycleBinFolder'])
        self.assertFalse(self.output.exists())

    def test_repeated_scans_use_new_directories_without_overwriting_existing_files(self):
        self.output.mkdir()
        old_html = self.output / 'report.html'
        old_index = self.output / 'index.json'
        old_html.write_text('existing report', encoding='utf-8')
        old_index.write_text('existing index', encoding='utf-8')
        results = []
        for _ in range(2):
            run = self.launch('--root', str(self.input))
            self.assertEqual(run.returncode, 0, run.stderr)
            result = json.loads(run.stdout)
            self.assertEqual(result['filesCount'], 1)
            self.assertTrue(Path(result['report']).is_file())
            self.assertTrue(Path(result['report']).resolve().is_relative_to((self.output / 'runs').resolve()))
            results.append(result)
        self.assertNotEqual(results[0]['report'], results[1]['report'])
        self.assertEqual(old_html.read_text(encoding='utf-8'), 'existing report')
        self.assertEqual(old_index.read_text(encoding='utf-8'), 'existing index')

    def test_preview_rebuilds_latest_snapshot_in_new_directory_and_preserves_source(self):
        first = self.launch('--root', str(self.input))
        self.assertEqual(first.returncode, 0, first.stderr)
        (self.input / 'second.txt').write_text('another synthetic file', encoding='utf-8')
        second = self.launch('--root', str(self.input))
        self.assertEqual(second.returncode, 0, second.stderr)
        prior = json.loads(second.stdout)
        original = Path(prior['index']).read_bytes()
        preview = self.launch('--preview')
        self.assertEqual(preview.returncode, 0, preview.stderr)
        result = json.loads(preview.stdout)
        self.assertEqual(result['sourceMode'], 'snapshot')
        self.assertEqual(result['filesCount'], 2)
        self.assertEqual(result['scanFinishedAt'], prior['scanFinishedAt'])
        self.assertNotEqual(result['report'], prior['report'])
        self.assertEqual(Path(prior['index']).read_bytes(), original)

    def test_preview_without_snapshot_explains_the_problem_without_creating_output(self):
        result = self.launch('--preview')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('快照', result.stderr)
        self.assertFalse(self.output.exists())

    def test_preview_rejects_linked_runs_directory(self):
        self.output.mkdir()
        target = self.root / 'outside-runs'
        target.mkdir()
        link = self.output / 'runs'
        try:
            os.symlink(target, link, target_is_directory=True)
        except OSError as error:
            if os.name != 'nt':
                self.skipTest('Cannot create temporary link: ' + str(error))
            created = subprocess.run(['cmd.exe', '/c', 'mklink', '/J', str(link), str(target)],
                                     capture_output=True, timeout=20)
            self.assertEqual(created.returncode, 0)
        self.assertTrue(link.resolve().is_relative_to(self.root.resolve()))
        result = self.launch('--preview')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('链接', result.stderr)
        self.assertEqual(list(target.iterdir()), [])

    def test_preview_ignores_linked_run_directory(self):
        first = self.launch('--root', str(self.input))
        self.assertEqual(first.returncode, 0, first.stderr)
        target = self.root / 'outside-run'
        target.mkdir()
        (target / 'index.json').write_text('must not be read', encoding='utf-8')
        link = self.output / 'runs' / 'linked-run'
        try:
            os.symlink(target, link, target_is_directory=True)
        except OSError as error:
            if os.name != 'nt':
                self.skipTest('Cannot create temporary link: ' + str(error))
            created = subprocess.run(['cmd.exe', '/c', 'mklink', '/J', str(link), str(target)],
                                     capture_output=True, timeout=20)
            self.assertEqual(created.returncode, 0)
        result = self.launch('--preview')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)['filesCount'], 1)


if __name__ == '__main__':
    unittest.main()
