"""Labeled acceptance fixtures for the public Windows care layouts."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from scripts import browser_cache, care_rules, cleanup_executor, cleanup_windows


# category, relative scope, human-assigned expected rule and handling
APP_LABELS = [
    ('system','Windows/SoftwareDistribution/Download/update.bin','windows-update','native'),
    ('system','Users/test/AppData/Local/D3DSCache/source.bin','directx-shaders','native'),
    ('system','ProgramData/Microsoft/Windows/WER/ReportArchive/dump.bin','wer-archive','native'),
    ('system','ProgramData/Microsoft/Windows/WER/ReportQueue/queue.bin','wer-queue','native'),
    ('chat','Users/test/Documents/WeChat Files/wxid_test/FileStorage/Cache/thumb.dat','wechat-classic-cache','native'),
    ('chat','Users/test/Documents/xwechat_files/wxid_test/cache/cache.dat','wechat4-cache','native'),
    ('chat','Users/test/Documents/Tencent Files/123456/nt_qq/cache/list.dat','qqnt-cache','native'),
    ('development','Users/test/AppData/Local/npm-cache/_cacache/content-v2/blob','npm','native'),
    ('development','Users/test/AppData/Local/pip/Cache/wheels/sample.whl','pip-wheel-package','native'),
    ('development','Users/test/AppData/Local/pnpm/store/v3/files/blob','pnpm','native'),
    ('personal','Users/test/Downloads/image.iso','large-downloads','review'),
    ('system','Users/test/AppData/Local/Temp/codex-index-001/index','temp-protected','keep'),
    ('system','Users/test/AppData/Local/Temp/JLPPortable-case/chronicle.db','temp-protected','keep'),
    ('system','Users/test/AppData/Local/Temp/build/private.jar','temp-protected','keep'),
    ('system','Users/test/AppData/Local/Temp/ocr/pages/scan.png','temp-protected','keep'),
    ('development','Users/test/.codex/thread_history_1.sqlite','codex','keep'),
    ('development','Users/test/.codex/thread_history_1.sqlite-wal','codex','keep'),
    ('development','Users/test/.m2/repository/local/private.jar','maven','keep'),
    ('development','Users/test/.ollama/models/blobs/unique-model','ollama','keep'),
    ('development','Users/test/AppData/Local/pip/Cache/http-v2/aa/body','pip-http','keep'),
    ('software','ProgramData/Package Cache/repair.msi','installer-repair','keep'),
    ('software','Users/test/AppData/Local/Claude-3p/vm_bundles/claudevm.bundle/rootfs.vhdx','product-residue-disk','keep'),
    ('chat','Users/test/Documents/WeChat Files/wxid_test/FileStorage/File/agreement.pdf','wechat-classic-attachments','keep'),
    ('chat','Users/test/Documents/xwechat_files/wxid_test/db_storage/message.db','wechat4-db','keep'),
    ('chat','Users/test/Documents/xwechat_files/wxid_test/backup/copy.dat','wechat4-backup','keep'),
    ('chat','Users/test/Documents/Tencent Files/123456/nt_qq/nt_data/pic/only.jpg','qqnt-attachments','keep'),
    ('chat','Users/test/Documents/Tencent Files/123456/FileRecv/only.zip','qq-classic-attachments','keep'),
    ('personal','Users/test/Desktop/notes.txt','desktop','keep'),
]


class AccuracyTests(unittest.TestCase):
    def test_each_application_sample_has_its_labeled_rule_and_action(self):
        for category, relative, rule, expected in APP_LABELS:
            with self.subTest(rule=rule, sample=relative), tempfile.TemporaryDirectory(prefix='liubai-label-') as temp:
                drive = Path(temp).resolve()
                file = drive / relative
                file.parent.mkdir(parents=True)
                file.write_bytes(b'synthetic')
                report = care_rules.collect_findings(category=category, roots={'drive':drive,'home':drive/'Users/test'},
                            env={},browser_inventory={'rules':[],'warnings':[]},large_file_bytes=1)
                matched = [(row['ruleId'],row['action']) for row in report['findings']
                           if any(sample['path'] == file.name for sample in row['samples'])]
                self.assertEqual(matched, [(rule, expected)])
                self.assertEqual(file.read_bytes(), b'synthetic')

    @unittest.skipUnless(os.name == 'nt','DPAPI and NTFS identities')
    def test_browser_plan_matches_all_marked_entries_and_no_private_lookalike(self):
        for browser in ('chrome','edge'):
            with self.subTest(browser=browser), tempfile.TemporaryDirectory(prefix='liubai-label-') as temp:
                local = Path(temp).resolve()
                with patch.object(cleanup_windows, 'local_app_data', return_value=local), \
                        patch.object(browser_cache, '_local_app_data', return_value=local), \
                        patch.object(browser_cache, 'browser_running', return_value=False):
                    root = browser_cache.browser_profile_root(browser, 'Default')
                    root.mkdir(parents=True)
                    (root.parents[2]/'Local State').write_text('{"profile":{"info_cache":{"Default":{}}}}')
                    (root.parents[1]/'Preferences').write_text('{}')
                    expected = {root / f'{n:016x}_0' for n in range(10)}
                    protected = [root/'thread_history_1.sqlite',root/'001234abcd_0',root/'personal.jar',
                                 root.parents[1]/'History',root.parents[1]/'Cookies']
                    for index, file in enumerate([*expected,*protected]):
                        file.write_bytes(b'x'*(index+1))
                    plan = cleanup_executor.preview(browser,'Default')
                    reviewed = json.loads(Path(plan['review']).read_text(encoding='utf-8'))
                    actual = {Path(f['path']) for group in reviewed['profiles'] for f in group['files']}
                    self.assertEqual(actual, expected)
                    self.assertTrue(all(file.is_file() for file in protected))
