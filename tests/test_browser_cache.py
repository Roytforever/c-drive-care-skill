"""Synthetic browser fixtures. No test opens a real browser profile."""
from pathlib import Path
import json
import os
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from scripts import browser_cache as cache


class BrowserCacheTests(unittest.TestCase):
    def setUp(self):
        area = tempfile.TemporaryDirectory(prefix='liubai-browser-inventory-')
        self.addCleanup(area.cleanup)
        self.area = Path(area.name)
        folder = patch.object(cache, '_local_app_data', return_value=self.area)
        state = patch.object(cache, 'browser_running', return_value=False)
        folder.start()
        self.running = state.start()
        self.addCleanup(folder.stop)
        self.addCleanup(state.stop)
        self.base = self.area / 'Google' / 'Chrome' / 'User Data'
        self.profile = self.base / 'Default'
        self.root = self.profile / 'Cache' / 'Cache_Data'
        self.root.mkdir(parents=True)
        (self.profile / 'Preferences').write_text('{}', encoding='utf-8')
        self.state_file = self.base / 'Local State'
        self.state_file.write_text(json.dumps({'profile': {'info_cache': {'Default': {}}}}), encoding='utf-8')

    def scan(self, **kw):
        report = cache.discover_browser_cache('chrome', **kw)
        self.assertEqual(len(report['rules']), 1)
        return report['rules'][0]

    def test_only_registered_profile_and_immediate_simple_cache_files(self):
        entry = self.root / '0123456789abcdef_0'
        entry.write_bytes(b'synthetic')
        (self.root / 'index').write_bytes(b'index')
        (self.profile / 'Cookies').write_bytes(b'protected')
        child = self.root / 'nested'
        child.mkdir()
        (child / '0123456789abcdef_1').write_bytes(b'protected')
        self.state_file.write_text(json.dumps({'profile': {'info_cache': {
            'Default': {}, '../Documents': {}, 'Profile 1\\Injected': {}, 'Default:alternate': {}}}}))
        group = self.scan()
        self.assertTrue(cache.trusted_profile('chrome', 'Default'))
        self.assertFalse(cache.trusted_profile('chrome', '../Documents'))
        self.assertFalse(cache.trusted_profile('chrome', 'Profile 2'))
        self.assertEqual(group['status'], 'ready')
        self.assertEqual([r['path'] for r in group['files']], [str(entry)])
        self.assertEqual(group['files'][0], cache.cache_identity(entry))
        self.assertEqual(group['bytes'], len(b'synthetic'))

    def test_running_or_unknown_is_observation_only(self):
        (self.root / '0123456789abcdef_0').write_bytes(b'still in use')
        for result, status in [(True, 'running'), (None, 'unknown')]:
            with self.subTest(status=status):
                self.running.return_value = result
                group = self.scan()
                self.assertEqual(group['knownBytes'], len(b'still in use'))
                self.assertEqual(group['status'], status)
                self.assertIsNone(group['bytes'])
                self.assertEqual(group['files'], [])

    def test_browser_opened_while_scanning_invalidates_results(self):
        (self.root / '0123456789abcdef_0').write_bytes(b'synthetic')
        self.running.side_effect = [False, True]
        group = self.scan()
        self.assertNotEqual(group['status'], 'ready')
        self.assertEqual(group['files'], [])

    def test_blockfile_and_mixed_layout_never_create_execution_rows(self):
        for name in ['data_0', 'f_000123', '0123456789abcdef_0']:
            (self.root / name).write_bytes(b'abc')
        group = self.scan()
        self.assertEqual(group['status'], 'unsupported')
        self.assertEqual(group['knownBytes'], 9)
        self.assertIsNone(group['bytes'])
        self.assertEqual(group['files'], [])

    def test_limits_discard_partial_rule(self):
        (self.root / '0123456789abcdef_0').write_bytes(b'1')
        (self.root / '0123456789abcdef_1').write_bytes(b'2')
        group = self.scan(max_files=1)
        self.assertEqual(group['status'], 'partial')
        self.assertEqual(group['files'], [])
        with patch.object(cache, 'MAX_ENTRIES', 1):
            self.assertEqual(self.scan()['status'], 'partial')

    def test_care_budget_can_bound_browser_discovery_without_authorizing_partial_groups(self):
        for name in ('0123456789abcdef_0', '0123456789abcdef_1'):
            (self.root / name).write_bytes(b'cache')
        group = self.scan(max_seconds=0.75, max_entries=1)
        self.assertEqual(group['status'], 'partial')
        self.assertEqual(group['files'], [])
        summary = cache.discover_browser_cache('chrome', max_entries=10)
        self.assertEqual(summary['limits']['visitedEntries'], 2)
        for limits in ({'max_entries': 0}, {'max_seconds': float('nan')}, {'max_seconds': -1}):
            with self.subTest(limits=limits), self.assertRaises(ValueError):
                self.scan(**limits)

    def test_hardlinks_rejected(self):
        external = self.area / 'protected.txt'
        external.write_bytes(b'protected')
        os.link(external, self.root / '0123456789abcdef_0')
        group = self.scan()
        self.assertEqual(group['status'], 'partial')
        self.assertEqual(group['files'], [])
        self.assertEqual(external.read_bytes(), b'protected')

    def test_redirected_cache_directory_never_scanned(self):
        self.root.rmdir()
        external = self.area / 'external'
        external.mkdir()
        (external / '0123456789abcdef_0').write_bytes(b'protected')
        try:
            os.symlink(external, self.root, target_is_directory=True)
        except OSError:
            if os.name != 'nt':
                raise
            subprocess.run(['cmd', '/c', 'mklink', '/J', str(self.root), str(external)],
                           check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        group = self.scan()
        self.assertEqual(group['status'], 'unknown')
        self.assertEqual(group['files'], [])

    def test_corrupt_registry_does_not_fall_back_to_directory_glob(self):
        self.state_file.write_text('partial JSON')
        group = self.scan()
        self.assertEqual(group['status'], 'unknown')
        self.assertFalse(cache.trusted_profile('chrome', 'Default'))
        self.assertIsNone(group['bytes'])

    def test_unregistered_browser_has_a_missing_group(self):
        group = cache.discover_browser_cache('edge')['rules'][0]
        self.assertEqual(group['status'], 'missing')
        self.assertIsNone(group['knownBytes'])

    def test_unrecognized_layout_is_not_zero_safe_bytes(self):
        (self.root / 'shard.sqlite').write_bytes(b'synthetic')
        group = self.scan()
        self.assertEqual(group['status'], 'unsupported')
        self.assertIsNone(group['bytes'])
        self.assertFalse(group['files'])

    def test_execution_layout_recheck_detects_mixed_layout_and_links(self):
        item = self.root / '0123456789abcdef_0'
        item.write_bytes(b'synthetic')
        self.assertTrue(cache.supported_cache_layout(self.root))
        block = self.root / 'data_0'
        block.write_bytes(b'shared')
        self.assertFalse(cache.supported_cache_layout(self.root))
        block.unlink()
        os.link(item, self.area / 'other-link')
        self.assertFalse(cache.supported_cache_layout(self.root))
