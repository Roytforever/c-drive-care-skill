"""The public report carries evidence, never local execution authority."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from scripts.quick_report import main, public_snapshot


def inventory():
    return {'warnings': [], 'rules': [
        {'ruleId': 'edge-web-cache-v1', 'browser': 'edge', 'profile': 'Default',
         'root': 'C:/example/Cache_Data', 'status': 'ready', 'skipped': 0,
         'bytes': 40, 'files': [{'name': '0123456789abcdef_0', 'path': 'C:/example/Cache_Data/0123456789abcdef_0',
                                'bytes': 40, 'inode': 'private-execution-evidence'}]},
        {'ruleId': 'chrome-web-cache-v1', 'browser': 'chrome', 'profile': 'Default',
         'root': 'C:/another/Cache_Data', 'status': 'unsupported', 'skipped': 0,
         'knownBytes': 4000, 'knownFileCount': 5, 'bytes': None, 'files': []},
    ]}


class QuickReportTests(unittest.TestCase):
    def test_block_cache_observation_is_not_added_to_actionable_total(self):
        preview = public_snapshot(inventory())['browserCleanup']
        self.assertEqual(preview['status'], 'partial')
        self.assertEqual(preview['groups'][0]['bytes'], 40)
        self.assertIsNone(preview['groups'][1]['bytes'])
        self.assertEqual(preview['groups'][1]['knownBytes'], 4000)
        self.assertNotIn('private-execution-evidence', json.dumps(preview))

    def test_standalone_output_refuses_collision_before_discovery(self):
        with tempfile.TemporaryDirectory(prefix='quick-fixture-') as temp:
            output = Path(temp) / 'report'
            with patch('scripts.browser_cache.discover_browser_cache', return_value=inventory()) as scan:
                self.assertEqual(main(['--out-dir', str(output)]), 0)
                self.assertEqual(main(['--out-dir', str(output)]), 1)
                scan.assert_called_once_with('all')
            state = json.loads((output / 'index.json').read_text(encoding='utf-8'))
            self.assertEqual(state['sourceMode'], 'browser-quick')
            self.assertTrue((output / 'report.html').is_file())
