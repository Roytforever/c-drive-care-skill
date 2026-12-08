"""Targeted cleaner rules use isolated, synthetic Windows folder layouts."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from scripts import browser_cache
from scripts.care_rules import collect_findings


class CareRulesTests(unittest.TestCase):
    def setUp(self):
        fixture = tempfile.TemporaryDirectory(prefix='liubai-rules-test-')
        self.addCleanup(fixture.cleanup)
        self.drive = Path(fixture.name).resolve()
        self.home = self.drive / 'Users' / 'tester'
        self.local = self.home / 'AppData' / 'Local'
        self.docs = self.home / 'Documents'
        self.roaming = self.home / 'AppData' / 'Roaming'
        self.roots = {'drive': self.drive, 'home': self.home}

    def file(self, path, size):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b'x' * size)
        return path

    def scan(self, **options):
        return collect_findings(roots=self.roots, env=options.pop('env', {}),
                                browser_inventory=options.pop('browser_inventory', {'rules': [], 'warnings': []}),
                                **options)

    def owners(self, result):
        return {sample['path']: row for row in result['findings'] for sample in row['samples']}

    def link_directory(self, target, link):
        link.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.symlink(target, link, target_is_directory=True)
        except OSError:
            if os.name != 'nt':
                raise
            subprocess.run(['cmd', '/c', 'mklink', '/J', str(link), str(target)],
                           check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)

    def test_temp_project_ocr_database_and_unidentified_entries_stay_out_of_cleanup(self):
        tmp = self.local / 'Temp'
        protected = [
            self.file(tmp / 'ocr_batch' / 'page-01.png', 19),
            self.file(tmp / 'build' / 'run-app.jar', 17),
            self.file(tmp / 'JLPPortable-snapshot' / 'chronicle.sqlite-wal', 13),
        ]
        unknown = self.file(tmp / 'old-user-file.tmp', 9)
        known = self.file(self.drive / 'Windows' / 'SoftwareDistribution' / 'Download' / 'payload.bin', 5)
        output = self.scan()
        owners = self.owners(output)
        for item in protected:
            self.assertEqual(owners[item.name]['action'], 'keep')
            sample = next(s for s in owners[item.name]['samples'] if s['path'] == item.name)
            self.assertEqual(Path(sample['relativePath']), item.relative_to(tmp))
        self.assertIn(owners[unknown.name]['action'], ('review', 'keep'))
        self.assertEqual((owners[known.name]['category'], owners[known.name]['action']), ('system', 'native'))
        self.assertTrue(all(row['estimatedBytes'] is None for row in output['findings']))
        for item in protected + [known, unknown]:
            self.assertTrue(item.exists())

    def test_chat_cache_and_user_attachments_do_not_overlap_personal_statistics(self):
        wechat = self.docs / 'WeChat Files' / 'wxid_demo'
        cache = self.file(wechat / 'FileStorage' / 'Cache' / '2024-11' / 'thumb.dat', 3)
        attach = self.file(wechat / 'FileStorage' / 'File' / '2024-11' / 'contract.pdf', 5)
        db = self.file(wechat / 'Msg' / 'Multi' / 'MSG0.db', 7)
        weixin = self.docs / 'xwechat_files' / 'wxid_demo_9c1f'
        media = self.file(weixin / 'msg' / 'attach' / 'video.mp4', 11)
        modern_cache = self.file(weixin / 'cache' / 'cache-image.dat', 13)
        qq = self.docs / 'Tencent Files' / '12345678'
        qq_file = self.file(qq / 'nt_qq' / 'nt_data' / 'File' / 'paper.docx', 17)
        qq_cache = self.file(self.roaming / 'Tencent' / 'QQ' / 'Cache' / 'entry.data', 19)
        personal = self.file(self.docs / 'work' / 'my-project.txt', 23)
        rows = self.scan()
        owners = self.owners(rows)
        for item in (cache, modern_cache, qq_cache):
            self.assertEqual((owners[item.name]['category'], owners[item.name]['action']), ('chat', 'native'))
        for item in (attach, db, media, qq_file):
            self.assertEqual((owners[item.name]['category'], owners[item.name]['action']), ('chat', 'keep'))
        self.assertEqual(owners[personal.name]['category'], 'personal')
        self.assertEqual(sum(row['logicalBytes'] or 0 for row in rows['findings']), 98)

    def test_installed_updater_only_owns_its_packages_and_custom_dev_path_is_preserved(self):
        discord = self.local / 'Discord'
        self.file(discord / 'Update.exe', 1)
        package = self.file(discord / 'packages' / 'Discord-1.0-full.nupkg', 13)
        self.file(discord / 'packages' / 'personal.zip', 15)
        self.file(self.local / 'Postman' / 'packages' / 'lookalike.nupkg', 17)
        self.file(self.local / 'npm-cache' / '_cacache' / 'hash', 41)
        self.file(self.home / '.npmrc', 0).write_text(f'cache={self.docs}\n', encoding='utf-8')
        private = self.file(self.docs / 'only-copy.js', 19)
        history = self.file(self.home / '.codex' / 'thread_history_1.sqlite', 23)
        model = self.file(self.home / '.ollama' / 'models' / 'blobs' / 'model.part', 29)
        result = self.scan()
        owners = self.owners(result)
        self.assertEqual(owners[package.name]['category'], 'software')
        self.assertNotIn('lookalike.nupkg', owners)
        self.assertNotIn('personal.zip', owners)
        self.assertEqual(owners[private.name]['category'], 'personal')
        self.assertEqual((owners[history.name]['category'], owners[history.name]['action']), ('development', 'keep'))
        self.assertIn(owners[model.name]['action'], ('review', 'keep'))
        self.assertTrue(any(row['category'] == 'development' and row['action'] == 'keep' and
                            row['path'] == str(self.docs) and row['logicalBytes'] is None
                            for row in result['findings']))

    def test_electron_installer_requires_product_owner_and_preserves_pending_updates(self):
        updater = self.local / 'obsidian-updater'
        self.file(updater / 'installer.exe', 17)
        self.file(updater / 'random.exe', 13)
        pending = self.file(updater / 'pending' / 'Obsidian-9.9.9.exe', 29)
        self.file(updater / 'pending' / 'update-info.json', 3)
        # Downloaded copies and similarly named cache roots are unrelated.
        self.file(self.home / 'Downloads' / 'Obsidian-9.9.9.exe', 9)
        self.file(self.local / 'unknown-updater' / 'installer.exe', 11)
        no_owner = self.scan()
        self.assertFalse(any('updater' in row['path'] for row in no_owner['findings']))
        app = self.local / 'Programs' / 'Obsidian'
        self.file(app / 'Obsidian.exe', 1)
        config = self.file(app / 'resources' / 'app-update.yml', 0)
        config.write_text('updaterCacheDirName: other-updater\n', encoding='utf-8')
        mismatch = self.scan()
        self.assertFalse(any('updater' in row['path'] for row in mismatch['findings']))
        config.write_text('updaterCacheDirName: obsidian-updater\n', encoding='utf-8')
        progress = []
        owners = self.owners(self.scan(on_progress=progress.append))
        self.assertIn('installer.exe', owners)
        cached = owners['installer.exe']
        self.assertEqual((cached['action'], cached['count'], cached['logicalBytes']), ('review', 1, 17))
        self.assertIsNone(cached['estimatedBytes'])
        self.assertNotIn('random.exe', owners)
        self.assertEqual((owners[pending.name]['action'], owners[pending.name]['logicalBytes']), ('keep', 32))
        self.assertTrue(any('Obsidian' in message and '17 B' in message for message in progress))

    def test_temp_redirect_aliases_do_not_produce_duplicate_ids_or_external_evidence(self):
        destination = self.drive / 'external'
        self.file(destination / 'secret.zip', 9)
        result = self.scan(env={'TEMP': str(destination), 'TMP': str(destination).upper() if os.name == 'nt' else str(destination)})
        ids = [row['id'] for row in result['findings']]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertNotIn('secret.zip', self.owners(result))

    def test_download_threshold_filters_by_size_without_adding_the_same_file_twice(self):
        small = self.file(self.home / 'Downloads' / 'note.pdf', 7)
        big = self.file(self.home / 'Downloads' / 'subfolder' / 'video.mkv', 10)
        progress = []
        first = self.scan(large_file_bytes=10, on_progress=progress.append)
        again = self.scan(large_file_bytes=10)
        owners = self.owners(first)
        self.assertEqual(owners[big.name]['action'], 'review')
        self.assertNotIn(small.name, owners)
        self.assertEqual(owners[big.name]['count'], 1)
        self.assertIsNone(owners[big.name]['estimatedBytes'])
        self.assertGreaterEqual(len(progress), 4)
        self.assertEqual([row['id'] for row in first['findings']], [row['id'] for row in again['findings']])

    def test_selected_category_accesses_only_its_locations_and_emits_its_own_progress(self):
        self.file(self.home / 'Downloads' / 'video.mkv', 11)
        self.file(self.local / 'Temp' / 'business.jar', 15)
        self.file(self.home / '.codex' / 'sessions' / 'history.jsonl', 17)
        self.roots['roaming'] = self.drive / 'unrelated-redirect'
        progress = []
        with patch('scripts.care_rules.browsers', side_effect=AssertionError('browser was probed')), \
                patch('scripts.care_rules.read_config', side_effect=AssertionError('tool config was opened')):
            selected = self.scan(category='personal', on_progress=progress.append, large_file_bytes=1)
        self.assertEqual([row['category'] for row in selected['findings']], ['personal'])
        self.assertEqual(selected['warnings'], [])
        self.assertEqual(len(progress), 1)
        self.assertIn('11 B', progress[0])
        with self.assertRaises(ValueError):
            self.scan(category='unrecognized')

    def test_ancestor_junction_hardlink_and_redirected_downloads_are_not_traversed(self):
        outside = self.drive / 'outside'
        secret = self.file(outside / 'Temp' / 'redirect-target.sql', 23)
        self.link_directory(outside, self.local)
        archive = self.file(self.docs / 'original.txt', 13)
        os.link(archive, self.docs / 'second.txt')
        self.roots['downloads'] = outside
        result = self.scan(large_file_bytes=1)
        owners = self.owners(result)
        for file in (secret, archive):
            self.assertNotIn(file.name, owners)
        self.assertNotIn('second.txt', owners)
        self.assertTrue(any(row['partial'] and row['estimatedBytes'] is None for row in result['findings']))
        self.assertTrue(result['warnings'])
        self.assertEqual(secret.read_bytes(), b'x' * 23)

    def test_scope_and_total_limits_preserve_lower_bounds_and_warn_without_erasing_unknowns(self):
        for i in range(18):
            self.file(self.home / 'Downloads' / f'file-{i}.bin', 10)
        result = self.scan(scope_entries=5, max_entries=65, large_file_bytes=1)
        row = next(row for row in result['findings'] if row['category'] == 'personal' and row['action'] == 'review')
        self.assertTrue(row['partial'])
        self.assertGreater(row['count'], 0)
        self.assertLessEqual(row['count'], 5)
        self.assertEqual(row['logicalBytes'], row['count'] * 10)
        self.assertIsNone(row['estimatedBytes'])
        self.assertTrue(result['warnings'])
        limited = self.scan(max_entries=2, large_file_bytes=1)
        self.assertLessEqual(sum(row['count'] for row in limited['findings']), 2)
        self.assertTrue(limited['warnings'])

    @unittest.skipUnless(os.name == 'nt', 'Windows pinned scope')
    def test_nested_folders_reuse_one_live_ancestor_chain_without_losing_files(self):
        from scripts import care_fs, cleanup_windows
        folder = self.local / 'Temp'
        for index in range(8):
            self.file(folder / str(index) / 'sub' / 'file.txt', 32)
        original = cleanup_windows.WindowsHandles._handle
        opened = []
        def record(obj, path, *args, **kwargs):
            opened.append(path)
            return original(obj,path,*args,**kwargs)
        files = []
        with patch.object(cleanup_windows.WindowsHandles, '_handle', record):
            coverage = care_fs.walk(folder,self.drive,care_fs.Budget(1000,15,1000,10),
                                   lambda path,parts,size: files.append(path))
        self.assertEqual((len(files),len(coverage.issues)),(8,0))
        self.assertEqual(opened.count(folder),1)

    def test_busy_temp_scopes_leave_budget_for_later_categories(self):
        for i in range(85):
            self.file(self.local / 'Temp' / f'local-{i}.tmp', 1)
            self.file(self.drive / 'Windows' / 'Temp' / f'system-{i}.tmp', 1)
        self.file(self.home / '.codex' / 'thread_history_1.sqlite', 19)
        progress = []
        result = self.scan(max_entries=160, scope_entries=200, on_progress=progress.append)
        self.assertTrue(any(row['category'] == 'system' and row['partial'] for row in result['findings']))
        self.assertIn('thread_history_1.sqlite', self.owners(result))
        self.assertEqual(len(progress), 6)

    def test_parallel_survey_preserves_later_category_reservations_and_global_limit(self):
        from scripts.care_fs import SharedEntries
        shared = SharedEntries(120, ('system','browser','chat'))
        self.assertEqual(shared.claim('system',200),80)
        self.assertEqual(shared.claim('system',1),0)
        shared.release('system',20)
        self.assertEqual(shared.claim('browser',99),40)
        shared.finish('browser')
        self.assertEqual(shared.claim('chat',99),20)
        self.assertEqual(shared.claim('system',1),0)

    def browser_group(self, product, files, running):
        vendor, name, _ = browser_cache.BROWSERS[product]
        base = self.local / vendor / name / 'User Data'
        self.file(base / 'Local State', 0).write_text('{"profile":{"info_cache":{"Default":{}}}}', encoding='utf-8')
        self.file(base / 'Default' / 'Preferences', 2)
        for filename, size in files:
            self.file(base / 'Default' / 'Cache' / 'Cache_Data' / filename, size)
        with patch.object(browser_cache, '_local_app_data', return_value=self.local), \
                patch.object(browser_cache, 'browser_running', return_value=running):
            return browser_cache.discover_browser_cache(product)['rules'][0]

    def test_browser_block_running_and_unknown_mean_native_only(self):
        for data, running in (([('data_0', 11)], False), ([('0123456789abcdef_0', 7)], True),
                              ([('0123456789abcdef_0', 7)], None)):
            with self.subTest(running=running, data=data):
                group = self.browser_group('edge', data, running)
                result = self.scan(browser_inventory={'rules': [group], 'warnings': []})
                row = next(row for row in result['findings'] if row.get('browser') == 'edge')
                self.assertEqual(row['action'], 'native')
                self.assertIsNone(row['estimatedBytes'])
                self.assertEqual(row['logicalBytes'], group['knownBytes'])
                for name, _ in data:
                    (Path(group['root']) / name).unlink()

    def test_browser_simple_cache_requires_fresh_preview_and_preserves_allocated_vs_logical(self):
        group = self.browser_group('chrome', [('0123456789abcdef_0', 9761), ('index', 17)], False)
        result = self.scan(browser_inventory={'rules': [group, group], 'warnings': []})
        rows = [row for row in result['findings'] if row.get('browser') == 'chrome']
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual((row['action'], row['count'], row['logicalBytes']), ('preview', 1, 9761))
        self.assertGreater(row['estimatedBytes'], 0)
        self.assertNotEqual(row['estimatedBytes'], row['logicalBytes'])
        self.assertEqual([(s['path'],s['bytes']) for s in row['samples']], [('0123456789abcdef_0',9761)])
        self.assertTrue(row['samples'][0]['modifiedAt'].endswith('Z'))
        json.dumps(result, ensure_ascii=False, allow_nan=False)

    def test_unknown_browser_layout_carries_unknown_size(self):
        group = self.browser_group('edge', [('unrecognized.sqlite', 13)], False)
        result = self.scan(browser_inventory={'rules': [group], 'warnings': []})
        row = next(row for row in result['findings'] if row.get('browser') == 'edge')
        self.assertEqual(row['action'], 'native')
        self.assertTrue(row['partial'])
        self.assertIsNone(row['logicalBytes'])
        self.assertIsNone(row['estimatedBytes'])


if __name__ == '__main__':
    unittest.main()
