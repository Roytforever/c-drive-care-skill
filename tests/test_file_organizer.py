"""All organizer inputs, state and source/destination fixtures are test-owned."""
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch


@unittest.skipUnless(os.name == 'nt', 'Windows file IDs and Recycle Bin')
class OrganizerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='liubai-organize-', dir=Path(__file__).resolve().parents[1])
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        prefs = patch('scripts.care_state.state_dir', return_value=self.root / 'private-prefs')
        prefs.start()
        self.addCleanup(prefs.stop)
        self.scope = self.root / 'fixtures'
        self.scope.mkdir()
        self.keep = self.scope / 'keep.txt'
        self.copy = self.scope / 'copy.txt'
        self.other = self.scope / 'other.txt'
        for file, data in ((self.keep, b'same'), (self.copy, b'same'), (self.other, b'work')):
            file.write_bytes(data)

    def test_preview_requires_explicit_independent_equal_files_and_preserves_all_files(self):
        from scripts import file_organizer as org
        valid = org.preview_duplicates(self.scope, self.keep, [self.copy])
        self.assertEqual(valid['keeper']['sha256'], hashlib.sha256(b'same').hexdigest())
        self.assertEqual([i['path'] for i in valid['copies']], [str(self.copy)])
        self.assertEqual(valid['immediateReclaimedBytes'], 0)
        for choices in ([], [self.keep], [self.copy, self.copy], [self.other]):
            with self.subTest(choices=choices), self.assertRaises(ValueError):
                org.preview_duplicates(self.scope, self.keep, choices)
        with self.assertRaises(ValueError):
            org.preview_duplicates(self.scope, self.keep, [self.copy], [self.scope])
        alias = self.scope / 'alias.txt'
        os.link(self.copy, alias)
        with self.assertRaises(ValueError):
            org.preview_duplicates(self.scope, self.keep, [alias])
        from scripts.duplicate_scan import inspect_duplicates
        group = inspect_duplicates(self.scope)['groups'][0]
        self.assertEqual(len(group['files']), 2)
        self.assertTrue(all(file['modifiedAt'] for file in group['files']))
        self.assertEqual([file['protected'] for file in group['files']].count(True), 1)
        self.assertEqual(self.copy.read_bytes(), b'same')

    def test_cancelled_or_stale_keeper_and_copy_never_reach_recycle(self):
        from scripts import file_organizer as org
        plan = org.preview_duplicates(self.scope, self.keep, [self.copy])
        with patch.object(org, 'confirm', return_value=False), patch.object(org, 'history'):
            self.assertEqual(org.start(plan)['status'], 'cancelled')
        with patch.object(org.store, 'root', return_value=self.root / 'state'), \
                patch.object(org, 'confirm', return_value=True), patch.object(org, 'history'), \
                patch.object(org.native, 'recycle') as recycle:
            self.keep.write_bytes(b'changed')
            result = org.start(plan)
            self.assertIn(result['status'], ('failed', 'partial'))
            self.assertTrue(self.copy.exists())
            self.keep.write_bytes(b'same')
            plan = org.preview_duplicates(self.scope, self.keep, [self.copy])
            self.copy.rename(self.scope / 'old-copy.txt')
            self.copy.write_bytes(b'same')
            result = org.start(plan)
            self.assertIn(result['status'], ('failed', 'partial'))
            self.assertTrue(self.copy.exists())
            recycle.assert_not_called()

    def test_native_handoff_failure_restores_original_and_protected_pref_blocks_change(self):
        from scripts import file_organizer as org
        plan = org.preview_duplicates(self.scope, self.keep, [self.copy])
        with patch.object(org.store, 'root', return_value=self.root / 'state'), \
                patch.object(org, 'confirm', return_value=True), patch.object(org, 'history'), \
                patch.object(org.native, 'recycle', side_effect=OSError('fixture shell refused')):
            result = org.start(plan)
            self.assertIn(result['status'], ('failed', 'partial'))
            self.assertEqual(self.copy.read_bytes(), b'same')
            self.assertEqual(self.keep.read_bytes(), b'same')
            self.assertEqual(org.store.load(result['id'])['immediateReclaimedBytes'], 0)
            with patch('scripts.care_state.is_ignored', return_value=True):
                result = org.start(plan)
                self.assertIn(result['status'], ('failed', 'partial'))
                self.assertTrue(self.copy.exists())

    def test_shell_callback_vetoes_every_permanent_delete_fallback(self):
        from scripts.organizer_shell import pre_delete
        for flags in (0, 1, 0x4000, 0x1000):
            self.assertLess(pre_delete(None, flags, None), 0)
        self.assertEqual(pre_delete(None, 0x80, None), 0)
        self.assertEqual(pre_delete(None, 0x80 | 1, None), 0)

    def test_unattended_cli_cannot_mutate(self):
        from scripts import file_organizer as org
        with patch.object(org.sys.stdin, 'isatty', return_value=False), self.assertRaises(ValueError):
            org.confirm('复制', [str(self.copy)])

    def check_interruption_before_id(self, missing):
        from scripts import file_organizer as org
        class PowerLoss(BaseException):
            pass
        source = self.scope / 'restart-fixture.zip'
        source.write_bytes(b'resumable fixture')
        dest = self.other_volume()
        real_save = org.store.save
        identifiers = []
        def interrupt(state):
            if missing in state:
                identifiers.append(state['id'])
                raise PowerLoss
            real_save(state)
        with patch.object(org, 'download_root', return_value=self.scope), \
                patch.object(org.store, 'root', return_value=self.root / 'private'), \
                patch.object(org, 'confirm', return_value=True), patch.object(org, 'history'):
            plan = org.preview_move(source, dest)
            with patch.object(org.store, 'save', side_effect=interrupt), self.assertRaises(PowerLoss):
                org.start(plan)
            operation_id, = identifiers
            pending = org.store.load(operation_id)
            self.assertNotIn(missing, pending)
            self.assertIn('copyDirName', pending, 'The private receipt must name the directory before creating it')
            previous_dir = dest / pending['copyDirName']
            if missing == 'copyDir':
                marker = previous_dir / 'unknown-occupant'
            else:
                self.assertIn('partName', pending, 'The private receipt must name the part before creating it')
                marker = previous_dir / pending['partName']
                self.assertTrue(marker.is_file())
            marker.write_bytes(b'preserve this unverified item')
            completed = org.perform(operation_id, org.copy_file, 'continue synthetic operation')
            self.assertEqual(completed['status'], 'finished', completed)
            self.assertEqual(completed['id'], operation_id)
            self.assertEqual((dest / source.name).read_bytes(), source.read_bytes())
            self.assertEqual(marker.read_bytes(), b'preserve this unverified item')
            self.assertNotEqual(completed['copyDirName'] if missing == 'copyDir' else completed['partName'],
                                pending['copyDirName'] if missing == 'copyDir' else pending['partName'])

    def test_crash_after_stage_directory_creation_before_id_preserves_unknown_directory(self):
        self.check_interruption_before_id('copyDir')

    def test_crash_after_empty_part_creation_before_id_preserves_unknown_file(self):
        self.check_interruption_before_id('partId')

    def other_volume(self):
        from scripts.cleanup_windows import WindowsHandles
        for letter in 'DECFGH':
            volume = letter + ':\\'
            if self.root.drive.lower() == volume[:2].lower() or WindowsHandles().drive_type(volume) != 3:
                continue
            try:
                fixture = tempfile.TemporaryDirectory(prefix='liubai-transfer-test-', dir=volume)
            except OSError:
                continue
            self.addCleanup(fixture.cleanup)
            return Path(fixture.name)
        self.skipTest('No other writable fixed volume available for integration')

    @unittest.skipUnless(os.environ.get('LIUBAI_TEST_NATIVE_RECYCLE') == '1',
                         'Opt in to Windows Shell recycling/restoring a single synthetic test file')
    def test_real_cross_volume_copy_recycle_restore_and_original_name_conflict(self):
        from scripts import file_organizer as org, care_state
        dest = self.other_volume()
        source = self.scope / 'synthetic-download.zip'
        content = b'created solely for the Windows Shell integration test'
        source.write_bytes(content)
        original_id = source.stat().st_ino
        with patch.object(org, 'download_root', return_value=self.scope), \
                patch.object(org.store, 'root', return_value=self.root / 'private'), \
                patch.object(org, 'confirm', return_value=True), patch.object(org, 'reveal'):
            copied = org.start(org.preview_move(source, dest))
            self.assertEqual(copied['status'], 'finished', copied)
            self.assertTrue(source.exists())
            result = org.move_followup(copied)
            self.assertEqual(result['status'], 'finished', result)
            row = result['items'][0]
            self.assertEqual(row['status'], 'recycled')
            self.assertFalse(source.exists())
            self.assertEqual((dest / source.name).read_bytes(), content)
            self.assertEqual(result['immediateReclaimedBytes'], 0)
            self.assertEqual(care_state.read_state()['history'][0]['logicalBytes'], len(content))
            # Ask Explorer to restore only the new item returned by PostDeleteItem.
            # Never enumerate the user's bin or call an empty/purge API.
            staged = Path(row['stagedPath'])
            restore = """
$ErrorActionPreference = 'Stop'
$bin = (New-Object -ComObject Shell.Application).NameSpace(10)
$item = $bin.ParseName($env:LIUBAI_FIXTURE_ITEM)
if (-not $item -or $item.Path -ne $env:LIUBAI_FIXTURE_ITEM -or
    $item.ExtendedProperty('System.Recycle.DeletedFrom') -ne [IO.Path]::GetDirectoryName($env:LIUBAI_FIXTURE_STAGE) -or
    (Test-Path -LiteralPath $env:LIUBAI_FIXTURE_STAGE)) { throw 'Unexpected fixture selection' }
$item.InvokeVerb('undelete')
$deadline = [DateTime]::UtcNow.AddSeconds(12)
while (-not (Test-Path -LiteralPath $env:LIUBAI_FIXTURE_STAGE) -and [DateTime]::UtcNow -lt $deadline) {
    Start-Sleep -Milliseconds 100
}
if (-not (Test-Path -LiteralPath $env:LIUBAI_FIXTURE_STAGE)) { throw 'Windows did not restore the synthetic file' }
"""
            powershell = Path(os.environ['SystemRoot']) / 'System32/WindowsPowerShell/v1.0/powershell.exe'
            subprocess.run([str(powershell), '-NoProfile', '-NonInteractive', '-Command', restore], check=True,
                           capture_output=True, timeout=25, env=dict(os.environ, LIUBAI_FIXTURE_ITEM=row['binItem'],
                                                                   LIUBAI_FIXTURE_STAGE=str(staged)))
            source.write_bytes(b'new occupant')
            blocked = org.perform(result['id'], org.recover, 'test restoration')
            self.assertEqual(blocked['status'], 'partial')
            self.assertEqual(source.read_bytes(), b'new occupant')
            self.assertEqual(staged.read_bytes(), content)
            source.unlink()  # Only the occupant this test just created.
            restored = org.perform(result['id'], org.recover, 'test restoration')
            self.assertEqual(restored['status'], 'finished', restored)
            self.assertEqual(source.stat().st_ino, original_id)
            self.assertEqual(source.read_bytes(), content)
            self.assertEqual(care_state.read_state()['history'][0]['logicalBytes'], len(content))

    def test_copy_interruption_resume_preserves_source_mark_and_refuses_a_replaced_destination(self):
        from scripts import file_organizer as org
        source = self.scope / '安装样本.zip'
        content = bytes(range(251)) * 6000
        source.write_bytes(content)
        mark = b'[ZoneTransfer]\r\nZoneId=3\r\n'
        Path(str(source) + ':Zone.Identifier').write_bytes(mark)
        dest = self.other_volume()
        target = dest / source.name
        with patch.object(org, 'download_root', return_value=self.scope), \
                patch.object(org.store, 'root', return_value=self.root / 'private'), \
                patch.object(org, 'confirm', return_value=True):
            with self.assertRaisesRegex(ValueError, '另一个'):
                org.preview_move(source, self.root)
            target.write_bytes(b'collision')
            with self.assertRaisesRegex(ValueError, '同名'):
                org.preview_move(source, dest)
            target.unlink()
            with patch.object(shutil, 'disk_usage', return_value=shutil._ntuple_diskusage(2, 1, 1)):
                with self.assertRaisesRegex(ValueError, '空间不足'):
                    org.preview_move(source, dest)
            plan = org.preview_move(source, dest)
            with patch.object(shutil, 'disk_usage',
                              return_value=shutil._ntuple_diskusage(10_000_000, 1, len(content) + len(mark))):
                self.assertEqual(org.preview_move(source, dest)['source']['zoneBytes'], len(mark))
            def interrupt(original, output, *_):
                output.write(original.read(1400))
                raise OSError('simulated disconnection')
            with patch.object(org, 'copy_blocks', side_effect=interrupt):
                interrupted = org.start(plan)
            self.assertEqual(interrupted['status'], 'partial')
            self.assertEqual(interrupted['copiedBytes'], 1400)
            journal = org.store.load(interrupted['id'])
            with self.assertRaisesRegex(ValueError, '待复位'):
                org.perform(interrupted['id'], org.recover, 'invalid recovery')
            self.assertEqual(org.store.load(interrupted['id']), journal)
            self.assertFalse(target.exists())
            self.assertEqual(source.read_bytes(), content)
            resumed = org.perform(interrupted['id'], org.copy_file, 'test resume')
            self.assertEqual(resumed['status'], 'finished', resumed)
            from scripts.care_state import read_state
            latest = read_state()['history'][0]
            self.assertEqual(latest['logicalBytes'], len(content))
            self.assertEqual(latest['estimatedBytes'], 0)
            self.assertEqual(latest['items'][0]['path'], str(target))
            self.assertEqual(target.read_bytes(), content)
            self.assertEqual(sorted(p.name for p in dest.iterdir()), [source.name])
            self.assertEqual(Path(str(target) + ':Zone.Identifier').read_bytes(), mark)
            self.assertEqual(target.stat().st_mtime_ns, source.stat().st_mtime_ns)
            with patch.object(org, 'reveal') as show, patch.object(org, 'confirm', return_value=False):
                self.assertEqual(org.move_followup(resumed)['status'], 'cancelled')
                show.assert_called_once_with(target)
            self.assertEqual(source.read_bytes(), content)
            target.rename(dest / 'reviewed.zz')
            target.write_bytes(content)
            with self.assertRaisesRegex(ValueError, '变化'):
                org.move_followup(resumed)
            self.assertTrue(source.exists())

    def test_resume_after_rename_records_tunneled_creation_time_only_on_publication(self):
        from scripts import file_organizer as org
        source = self.scope / 'download.zip'
        source.write_bytes(b'synthetic download')
        dest = self.other_volume()
        target = dest / source.name
        rename = org.native.rename_handle

        def stop_after_rename(handle, destination):
            rename(handle, destination)
            raise OSError('interrupted after rename')

        with patch.object(org, 'download_root', return_value=self.scope), \
                patch.object(org.store, 'root', return_value=self.root / 'private'), \
                patch.object(org, 'confirm', return_value=True):
            with patch.object(org.native, 'rename_handle', side_effect=stop_after_rename):
                pending = org.start(org.preview_move(source, dest))
            self.assertEqual((pending['status'], pending['phase']), ('partial', 'publishing'))
            actual = org.native.inspect(target)
            # Model a pre-rename receipt even on volumes with NTFS tunneling disabled.
            staged = {**pending['targetFile'], 'created': actual['created'] - 10_000_000}
            for field, different in [('fileId', '0' * 32), ('sha256', '0' * 64),
                                     ('modified', actual['modified'] - 1), ('zoneSha256', '0' * 64)]:
                with self.subTest(field=field), self.assertRaisesRegex(ValueError, '变化'):
                    org.copy_file({**pending, 'targetFile': {**staged, field: different}})
            org.store.save({**pending, 'targetFile': staged})
            resumed = org.perform(pending['id'], org.copy_file, 'resume a published copy')
            self.assertEqual(resumed['status'], 'finished', resumed.get('reason'))
            saved = org.store.load(pending['id'])
            self.assertEqual(saved['phase'], 'copied')
            self.assertEqual(saved['targetFile'], actual)
            with self.assertRaisesRegex(ValueError, '变化'):
                org.copy_file({**saved, 'targetFile': staged})
            self.assertEqual(source.read_bytes(), target.read_bytes())

    def test_protected_system_locations_and_outside_downloads_are_excluded(self):
        from scripts import file_organizer as org
        self.assertTrue(org.safety_reason(org.DUPLICATES, Path('C:/Windows/System32/data.txt')))
        with patch.object(org, 'download_root', return_value=self.root / 'Downloads'):
            with self.assertRaisesRegex(ValueError, '下载'):
                org.preview_move(self.copy, self.scope)

    def test_recovery_is_unavailable_for_empty_copies_or_items_already_rolled_back(self):
        from scripts import file_organizer as org
        for items in ([], [{'path':str(self.copy), 'status':'skipped', 'stagedPath':str(self.copy)}],
                      [{'path':str(self.copy), 'status':'restored', 'stagedPath':str(self.copy)}]):
            state = {'version':1, 'id':'a' * 32, 'kind':org.MOVE, 'status':'partial', 'copiedBytes':12,
                     'phase':'copying', 'source':{'path':str(self.copy), 'bytes':100}, 'target':str(self.other), 'items':items}
            with self.subTest(items=items):
                with self.assertRaisesRegex(ValueError, '待复位'):
                    org.recover(state)
                prompts = []
                def choose(text):
                    prompts.append(text)
                    return '4'
                with patch('builtins.input', side_effect=choose), patch('builtins.print'), \
                        patch.object(org, 'confirm') as challenge, patch.object(org, 'perform') as perform:
                    org.resume_menu(state)
                self.assertNotIn('将已还原文件复位', prompts[0])
                challenge.assert_not_called()
                perform.assert_not_called()
                self.assertEqual((state['status'], state['phase'], state['copiedBytes']), ('partial', 'copying', 12))

    def test_user_protected_or_hardlinked_keeper_is_read_only_and_sensitive_copies_are_blocked(self):
        from scripts import file_organizer as org, care_state
        protected = self.scope / 'keep here'
        protected.mkdir()
        reference = protected / self.keep.name
        self.keep.rename(reference)
        os.link(reference, protected / 'alias.txt')
        care_state.add_ignore(path=protected)
        plan = org.preview_duplicates(self.scope, reference, [self.copy], [protected])
        with patch.object(org.store, 'root', return_value=self.root / 'private'), \
                patch.object(org, 'confirm', return_value=True), patch.object(org, 'history'), \
                patch.object(org.native, 'recycle', side_effect=OSError('synthetic shell')) as handoff:
            org.start(plan)
            handoff.assert_called_once()
        self.assertEqual(reference.read_bytes(), self.copy.read_bytes())
        for name in ('account.sqlite-wal', 'session.vhdx', 'uninstall.db', 'wx.dat-shm'):
            with self.subTest(name=name):
                file = self.scope / name
                file.write_bytes(self.copy.read_bytes())
                with self.assertRaises(ValueError):
                    org.preview_duplicates(self.scope, self.copy, [file])
        chat = self.scope / 'WeChat Files' / 'test-account' / 'FileStorage'
        chat.mkdir(parents=True)
        attachment = chat / 'report.txt'
        attachment.write_bytes(self.copy.read_bytes())
        with self.assertRaises(ValueError):
            org.preview_duplicates(self.scope, self.copy, [attachment])


if __name__ == '__main__':
    unittest.main()
