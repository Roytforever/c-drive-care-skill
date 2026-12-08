import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from scripts import generate_report


PROJECT = Path(__file__).resolve().parents[1]


class CareCommandTests(unittest.TestCase):
    def test_category_report_preserves_selected_scope_and_only_adds_bin_for_system(self):
        from scripts.care_report import build_snapshot
        with patch('scripts.care_rules.collect_findings', return_value={'findings': [], 'warnings': []}):
            report = build_snapshot(None, lambda _: None, 'chat')
        self.assertEqual(report['careReport']['category'], 'chat')
        self.assertIn('聊天', report['scan']['root'])
        self.assertEqual(report['careReport']['findings'], [])

    @unittest.skipUnless(os.name == 'nt', 'Windows Shell')
    def test_recycle_bin_uses_native_management_and_does_not_count_as_guaranteed_gain(self):
        from scripts.care_report import recycle_finding
        with patch('scripts.cleanup_windows.recycle_bin_totals', return_value=(10240, 4)):
            row = recycle_finding()
        self.assertEqual((row['action'], row['logicalBytes'], row['count']), ('native', 10240, 4))
        self.assertIsNone(row['estimatedBytes'])
        with patch('scripts.cleanup_windows.recycle_bin_totals', side_effect=OSError('unavailable')):
            unknown = recycle_finding()
        self.assertIsNone(unknown['logicalBytes'])
        self.assertTrue(unknown['partial'])

    def test_explicit_duplicate_inspection_groups_only_equal_independent_files(self):
        with tempfile.TemporaryDirectory(prefix='liubai-duplicates-') as folder:
            area = Path(folder).resolve()
            source = area / 'input with spaces'
            source.mkdir()
            for name, data in [('first.bin', b'work'), ('second.bin', b'work'),
                               ('different.bin', b'nope'), ('only.txt', b'longer'),
                               ('empty-a', b''), ('empty-b', b'')]:
                (source / name).write_bytes(data)
            os.link(source / 'first.bin', source / 'alias.bin')
            output = area / 'output'
            command = [sys.executable, '-B', str(PROJECT / 'run.py'), 'care', '--duplicates',
                       str(source), '--out-dir', str(output)]
            result = subprocess.run(command, capture_output=True, text=True, encoding='utf-8')
            self.assertEqual(result.returncode, 0, result.stderr)
            summary = json.loads(result.stdout)
            self.assertEqual(summary['sourceMode'], 'care')
            self.assertTrue(Path(summary['report']).is_file())
            state = json.loads(Path(summary['index']).read_text(encoding='utf-8'))
            report = state['careReport']
            self.assertEqual(report['findings'], [])
            duplicate = report['duplicates']
            self.assertEqual(duplicate['root'], str(source))
            self.assertEqual(duplicate['bytesHashed'], 12)
            self.assertEqual(len(duplicate['groups']), 1)
            group = duplicate['groups'][0]
            self.assertEqual(group['bytes'], 4)
            self.assertEqual(len(group['paths']), 2)
            self.assertIn(str(source / 'second.bin'), group['paths'])
            self.assertFalse(duplicate['partial'])
            self.assertEqual((source / 'first.bin').read_bytes(), b'work')
            again = subprocess.run(command, capture_output=True, text=True, encoding='utf-8')
            self.assertNotEqual(again.returncode, 0)
            self.assertEqual(json.loads(Path(summary['index']).read_text(encoding='utf-8')), state)
            rebuilt = area / 'rebuilt'
            render = subprocess.run([sys.executable, '-B', str(PROJECT / 'run.py'), '--report-only',
                                     '--index', summary['index'], '--out-dir', str(rebuilt)],
                                    capture_output=True, text=True, encoding='utf-8')
            self.assertEqual(render.returncode, 0, render.stderr)
            self.assertEqual(json.loads((rebuilt / 'index.json').read_text(encoding='utf-8'))['careReport'], report)

    def test_hash_budget_never_labels_an_unread_match_as_duplicate(self):
        from scripts.duplicate_scan import inspect_duplicates

        with tempfile.TemporaryDirectory(prefix='liubai-hash-budget-') as folder:
            source = Path(folder).resolve()
            for name in ('one.bin', 'two.bin'):
                (source / name).write_bytes(b'x' * 256)
            scan = inspect_duplicates(source, max_bytes=100)
            self.assertTrue(scan['partial'])
            self.assertEqual(scan['groups'], [])
            self.assertLessEqual(scan['bytesHashed'], 100)
            self.assertTrue(scan['warnings'])

    def test_no_implicit_content_scope(self):
        from scripts.duplicate_scan import inspect_duplicates

        for name in ('.', '..', '//example.invalid/share', ''):
            with self.subTest(name=name), self.assertRaises(ValueError):
                inspect_duplicates(name)

    def test_linked_directory_is_never_used_for_content_comparison(self):
        from scripts.duplicate_scan import inspect_duplicates

        with tempfile.TemporaryDirectory(prefix='liubai-link-fixture-') as folder:
            area = Path(folder).resolve()
            source, other = area / 'scope', area / 'elsewhere'
            source.mkdir()
            other.mkdir()
            (source / 'a').write_bytes(b'same')
            (other / 'b').write_bytes(b'same')
            link = source / 'link'
            if os.name == 'nt':
                subprocess.run(['cmd.exe', '/d', '/c', 'mklink', '/J', str(link), str(other)],
                               capture_output=True, check=True)
            else:
                link.symlink_to(other, target_is_directory=True)
            scan = inspect_duplicates(source)
            self.assertTrue(scan['partial'])
            self.assertEqual(scan['bytesHashed'], 0)
            self.assertEqual(scan['groups'], [])
            with self.assertRaises((OSError, ValueError)):
                inspect_duplicates(link)

    def test_full_snapshot_private_field_filter_preserves_display_and_input(self):
        original = {'rows': [{'Confirmation_Token': 'session', 'aPi-Key': 'secret',
                              'fileName': 'my-api-keys.txt', 'bytes': 12}]}
        result = generate_report.sanitize(original)
        self.assertEqual(result, {'rows': [{'fileName': 'my-api-keys.txt', 'bytes': 12}]})
        self.assertIn('Confirmation_Token', original['rows'][0])
