"""Exercise real NTFS metadata/disposition and DPAPI using exclusively synthetic files."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from scripts import cleanup_executor as cleanup


@unittest.skipUnless(os.name == 'nt', 'Windows handle disposition and DPAPI required')
class CleanupExecutorTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='cdrive-executor-test-')
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.assertTrue(self.base.is_relative_to(Path(tempfile.gettempdir()).resolve()))
        self.addCleanup(patch.stopall)
        patch.object(cleanup.win, 'local_app_data', return_value=self.base).start()
        patch.object(cleanup.rules, '_local_app_data', return_value=self.base).start()
        self.running = patch.object(cleanup.rules, 'browser_running', return_value=False).start()
        self.root = cleanup.rules.browser_profile_root('edge', 'Default')
        self.root.mkdir(parents=True)
        (self.root.parents[2] / 'Local State').write_text('{"profile":{"info_cache":{"Default":{}}}}', encoding='utf-8')
        (self.root.parents[1] / 'Preferences').write_text('{}', encoding='utf-8')
        self.cache = self.root / '0123456789abcdef_0'
        self.cache.write_bytes(b'synthetic-cache')
        self.keep = self.root / 'unrecognized.txt'
        self.keep.write_bytes(b'preserve')

    def plan(self):
        result = cleanup.preview('edge', 'Default')
        self.assertEqual(result['files'], 1, result)
        self.assertTrue(Path(result['review']).resolve().is_relative_to(self.base))
        return result

    def approve(self, result):
        with patch.object(cleanup, 'terminal_confirm', return_value=True):
            return cleanup.execute(result['planId'])

    def test_reviewed_file_only_deleted_and_receipt_and_replay(self):
        plan = self.plan()
        after = self.root / 'aaaaaaaaaaaaaaaa_1'
        after.write_text('arrived after the review')
        result = self.approve(plan)
        self.assertEqual((result['deleted'], result['skipped']), (1, 0), result)
        self.assertFalse(self.cache.exists())
        self.assertTrue(after.exists())
        self.assertTrue(self.keep.exists())
        first = json.loads(Path(result['receipt']).read_text(encoding='utf-8').splitlines()[0])
        self.assertEqual(first['path'], str(self.cache))
        with self.assertRaisesRegex(ValueError, '已使用'):
            self.approve(plan)

    def test_review_tampering_blocked(self):
        plan = self.plan()
        Path(plan['review']).write_text('{}')
        with self.assertRaisesRegex(ValueError, '清单已更改'):
            self.approve(plan)
        self.assertTrue(self.cache.exists())

    def test_dpapi_tampering_blocked(self):
        plan = self.plan()
        sealed = Path(plan['review']).with_name('plan.sealed')
        data = bytearray(sealed.read_bytes())
        data[len(data)//2] ^= 8
        sealed.write_bytes(data)
        with self.assertRaises((OSError, ValueError)):
            self.approve(plan)
        self.assertTrue(self.cache.exists())

    def test_cancellation_or_pipe_never_deletes(self):
        plan = self.plan()
        with patch.object(cleanup, 'terminal_confirm', return_value=False):
            self.assertEqual(cleanup.execute(plan['planId'])['status'], 'cancelled')
        with patch.object(cleanup.sys.stdin, 'isatty', return_value=False):
            with self.assertRaisesRegex(ValueError, '交互终端'):
                cleanup.execute(plan['planId'])
        self.assertTrue(self.cache.exists())

    def test_same_name_replacement_with_preserved_size_and_mtime_skipped(self):
        plan = self.plan()
        original = self.cache.stat()
        self.cache.rename(self.root / 'saved-old-file')
        self.cache.write_bytes(b'X' * original.st_size)
        os.utime(self.cache, ns=(original.st_atime_ns, original.st_mtime_ns))
        result = self.approve(plan)
        self.assertEqual((result['deleted'], result['skipped']), (0, 1))
        self.assertTrue(self.cache.exists())

    def test_ignore_added_after_browser_review_preserves_file_and_records_the_reason(self):
        from scripts import care_state
        plan = self.plan()
        care_state.add_ignore(path=str(self.root))
        self.assertEqual(cleanup.preview('edge', 'Default')['files'], 0)
        result = self.approve(plan)
        self.assertEqual(result['deleted'], 0)
        self.assertTrue(self.cache.exists())
        event = care_state.read_state()['history'][0]
        self.assertEqual(event['status'], 'partial')
        self.assertTrue(any('忽略' in item.get('reason','') for item in event['items']))

    def test_hardlink_added_after_review_is_protected(self):
        plan = self.plan()
        alias = self.base / 'important.txt'
        os.link(self.cache, alias)
        self.assertEqual(self.approve(plan)['deleted'], 0)
        self.assertTrue(alias.exists())
        self.assertTrue(self.cache.exists())

    def test_named_stream_is_protected(self):
        with open(str(self.cache) + ':extra', 'wb') as stream:
            stream.write(b'keep stream')
        result = cleanup.preview('edge')
        self.assertEqual(result['files'], 0)
        self.assertTrue(self.cache.exists())

    def test_process_unknown_or_running_fails_closed(self):
        plan = self.plan()
        for state in (True, None):
            self.running.return_value = state
            with self.assertRaises(ValueError):
                self.approve(plan)
        self.assertTrue(self.cache.exists())

    def test_occupied_or_layout_changed_skips(self):
        plan = self.plan()
        with self.cache.open('rb'):
            self.assertEqual(self.approve(plan)['deleted'], 0)
        second = self.plan()
        (self.root / 'data_0').write_bytes(b'unsupported')
        self.assertEqual(self.approve(second)['deleted'], 0)
        self.assertTrue(self.cache.exists())

    def test_plan_expiry_is_enforced_after_confirmation(self):
        plan = self.plan()
        def late(*args):
            patch.object(cleanup.time, 'time', return_value=plan['expiresAtUnix'] + 1).start()
            return True
        with patch.object(cleanup, 'terminal_confirm', side_effect=late), self.assertRaisesRegex(ValueError, '过期'):
            cleanup.execute(plan['planId'])
        self.assertTrue(self.cache.exists())

    def test_concurrent_confirmation_only_consumes_once(self):
        from concurrent.futures import ThreadPoolExecutor
        import threading
        plan = self.plan()
        both = threading.Barrier(2)
        def approve(*args):
            both.wait(timeout=5)
            return True
        def run():
            try:
                return cleanup.execute(plan['planId'])['deleted']
            except (OSError, ValueError):
                return 0
        with patch.object(cleanup, 'terminal_confirm', side_effect=approve), ThreadPoolExecutor(2) as pool:
            results = list(pool.map(lambda _: run(), range(2)))
        self.assertEqual(sorted(results), [0, 1])
        self.assertTrue(self.keep.is_file())

    def test_swapped_ancestor_cannot_redirect_deletion(self):
        import subprocess
        plan = self.plan()
        cache_parent = self.root.parent
        original = self.base / 'saved-cache'
        target = self.base / 'other-directory'
        for location in (cache_parent, original, target):
            self.assertTrue(location.resolve().is_relative_to(self.base))
        cache_parent.rename(original)
        (target / 'Cache_Data').mkdir(parents=True)
        other = target / 'Cache_Data' / self.cache.name
        other.write_bytes(b'synthetic-cache')
        subprocess.run(['cmd.exe', '/d', '/c', 'mklink', '/J', str(cache_parent), str(target)],
                       check=True, capture_output=True)
        try:
            self.assertEqual(self.approve(plan)['deleted'], 0)
            self.assertTrue(other.is_file())
            self.assertTrue((original / 'Cache_Data' / self.cache.name).is_file())
        finally:
            cache_parent.rmdir()  # junction itself, never recurse through it

    def test_scope_manifest_mismatch_refuses_even_valid_dpapi_envelope(self):
        plan = self.plan()
        sealed = Path(plan['review']).with_name('plan.sealed')
        payload = json.loads(cleanup.win.crypt(sealed.read_bytes(), False))
        payload['count'] = 2
        sealed.write_bytes(cleanup.win.crypt(cleanup.encode(payload), True))
        with self.assertRaisesRegex(ValueError, '不一致'):
            self.approve(plan)
        self.assertTrue(self.cache.exists())
