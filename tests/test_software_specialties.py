from datetime import datetime
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from scripts.care_rules import collect_findings


class SpecialtyTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='liubai-specialty-')
        self.addCleanup(temporary.cleanup)
        self.drive = Path(temporary.name).resolve()
        self.home = self.drive / 'Users' / 'user'
        self.local = self.home / 'AppData' / 'Local'
        self.roaming = self.home / 'AppData' / 'Roaming'

    def put(self, where, data=b'x'):
        where.parent.mkdir(parents=True, exist_ok=True)
        where.write_bytes(data)
        return where

    def collect(self, category):
        return collect_findings(category=category, roots={'drive': self.drive, 'home': self.home},
                                env={}, browser_inventory={'rules': [], 'warnings': []})

    def test_chat_account_layout_separates_message_attachments_backup_and_reports_unknowns(self):
        base = self.home / 'Documents' / 'Tencent Files' / '12345678'
        self.put(base / 'Msg3.0.db')
        self.put(base / 'FileRecv' / 'letter.pdf')
        self.put(base / 'nt_qq' / 'nt_db' / 'nt_msg.db')
        self.put(base / 'nt_qq' / 'nt_data' / 'File' / '2026-09' / 'contract.pdf', b'12345')
        self.put(base / 'nt_qq' / 'nt_data' / 'Pic' / 'only.jpg')
        self.put(base / 'nt_qq' / 'backup' / 'archive.bin')
        self.put(base / 'future-layout' / 'unknown.bin')
        result = self.collect('chat')
        by_name = {s['path']: r for r in result['findings'] for s in r['samples']}
        for name in ('Msg3.0.db', 'nt_msg.db', 'only.jpg', 'archive.bin', 'unknown.bin'):
            self.assertEqual(by_name[name]['action'], 'keep')
        self.assertEqual(by_name['letter.pdf']['ruleId'], 'qq-classic-attachments')
        row = by_name['contract.pdf']
        self.assertEqual((row['ruleId'], row['account']), ('qqnt-attachments', '12345678'))
        sample = next(s for s in row['attachments'] if s['path'] == 'contract.pdf')
        self.assertEqual(sample['bytes'], 5)
        self.assertIn('2026-09', sample['relativePath'])
        self.assertIsNotNone(datetime.fromisoformat(sample['modifiedAt'].replace('Z','+00:00')).utcoffset())
        self.assertFalse(row['attachmentsTruncated'])
        self.assertTrue(any('布局' in w for w in result['warnings']))
        self.assertEqual(sum(r['count'] for r in result['findings']), 7)
        for r in result['findings']:
            for key in ('ruleId','ruleVersion','supportedVersions','evidence','impact'):
                self.assertTrue(r[key])

    def test_unregistered_software_workspace_database_and_virtual_disk_are_protected(self):
        base = self.roaming / 'WorkBuddy'
        for path in ('workspaceStorage/ab/original.py', 'databases/messages.sqlite', 'vm/volume.vhdx'):
            self.put(base / path)
        self.put(self.local / 'Claude-3p' / 'vm_bundles' / 'claudevm.bundle' / 'rootfs.vhdx')
        self.put(self.local / 'Claude' / 'vm_bundles' / 'runtime.bundle' / 'disk.vhdx')
        rows = self.collect('software')['findings']
        self.assertEqual(sum(r['count'] for r in rows if r['action'] == 'keep'), 5)
        self.assertTrue(all(r['estimatedBytes'] is None for r in rows))

    def test_electron_product_versions_pending_and_identical_download_evidence(self):
        base=self.local/'Programs'/'Obsidian'
        self.put(base/'Obsidian.exe')
        self.put(base/'resources'/'app-update.yml',b'updaterCacheDirName: obsidian-updater\n')
        installer=self.put(self.local/'obsidian-updater'/'installer.exe',b'versioned-payload')
        twin=self.put(self.home/'Downloads'/'Obsidian-1.4.0.exe',b'versioned-payload')
        def version(path,product):
            return '1.4.0' if path in (installer,twin) else '1.5.0'
        with patch('scripts.care_specialties.product_file_version',side_effect=version,create=True):
            rows=self.collect('software')['findings']
        row=next(row for row in rows if row['path']==str(installer.parent))
        self.assertEqual((row['installedVersion'],row['packageVersion'],row['updateState']),('1.5.0','1.4.0','older'))
        self.assertTrue(any('SHA-256' in reason for reason in row['evidence']))
        self.put(installer.parent/'pending'/'update-info.json',b'{}')
        with patch('scripts.care_specialties.product_file_version',side_effect=version,create=True):
            rows=self.collect('software')['findings']
        pending=next(row for row in rows if row['path']==str(installer.parent/'pending'))
        self.assertEqual((pending['action'],pending['updateState']),('keep','pending'))

    def test_updater_distinguishes_older_cached_package_and_installed_rollback(self):
        base = self.local / 'Discord'
        self.put(base / 'Update.exe')
        self.put(base / 'app-2.0.0' / 'Discord.exe')
        self.put(base / 'app-1.5.0' / 'Discord.exe')
        packages = base / 'packages'
        for ver in ['1.4.0','1.5.0','2.0.0']:
            self.put(packages / f'Discord-{ver}-full.nupkg', b'package')
        import hashlib
        digest = hashlib.sha1(b'package').hexdigest()
        self.put(packages / 'RELEASES', '\n'.join(f'{digest} Discord-{v}-full.nupkg 7' for v in ['1.4.0','1.5.0','2.0.0']).encode())
        rows = self.collect('software')['findings']
        states = {s['path']: r for r in rows for s in r['samples']}
        self.assertEqual(states['Discord-1.4.0-full.nupkg']['updateState'], 'older')
        self.assertEqual(states['Discord-1.5.0-full.nupkg']['updateState'], 'rollback')
        self.assertEqual(states['Discord-2.0.0-full.nupkg']['action'], 'keep')

    def test_pip_http_is_separate_and_known_gradle_distribution_retains_runtime(self):
        cache = self.local / 'pip' / 'Cache'
        self.put(cache / 'http-v2' / 'bucket' / 'response.body')
        self.put(cache / 'wheels' / 'aa' / 'builder.whl')
        installed = self.home / '.gradle' / 'wrapper' / 'dists' / 'gradle-8.7-bin' / 'abc123'
        self.put(installed / 'gradle-8.7-bin.zip')
        self.put(installed / 'gradle-8.7-bin.zip.ok')
        self.put(installed / 'gradle-8.7' / 'bin' / 'gradle.bat')
        self.put(self.home / '.ollama' / 'models' / 'blobs' / 'private-model')
        rows = self.collect('development')['findings']
        by_name = {s['path']: r for r in rows for s in r['samples']}
        self.assertEqual(by_name['response.body']['ruleId'], 'pip-http')
        self.assertEqual(by_name['builder.whl']['ruleId'], 'pip-wheel-package')
        self.assertEqual(by_name['gradle-8.7-bin.zip']['action'], 'review')
        self.assertEqual(by_name['gradle.bat']['action'], 'keep')
        self.assertEqual(by_name['private-model']['action'], 'keep')

    def test_ai_ref_snapshots_distinguish_current_older_and_private_model_blob(self):
        repo=self.home/'.cache'/'huggingface'/'hub'/'models--demo--model'
        current,older='a'*40,'b'*40
        self.put(repo/'refs'/'main',current.encode())
        self.put(repo/'snapshots'/current/'used.json')
        self.put(repo/'snapshots'/older/'archive.json')
        self.put(repo/'blobs'/'local-model')
        rows=self.collect('development')['findings']
        by_name={s['path']:r for r in rows for s in r['samples']}
        self.assertEqual(by_name['used.json']['action'],'keep')
        self.assertEqual(by_name['archive.json']['ruleId'],'hf-historical')
        self.assertEqual(by_name['local-model']['action'],'keep')
