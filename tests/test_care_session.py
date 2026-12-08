"""Daily flow tests using a new private state directory and synthetic findings."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from scripts import care_session as session, care_state as state


class CareSessionTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='liubai-daily-')
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.directory = self.base / 'settings'
        self.addCleanup(patch.stopall)
        patch.object(state, 'state_dir', return_value=self.directory).start()
        self.rows = [
            dict(id='browser-1', ruleId='web-cache-edge', action='preview', category='browser',
                 title='缓存', path=str(self.base / 'cache'), browser='edge', profile='Default', partial=False, count=1),
            dict(id='system-recycle-bin', ruleId='system-recycle-bin', action='native',
                 category='system', title='回收站', path=str(self.base / 'bin'), partial=False),
            dict(id='personal-1', ruleId='personal', action='review',
                 category='personal', title='文件', path=str(self.base), partial=False),
            dict(id='protected-1', ruleId='database', action='keep', category='chat',
                 title='消息', path=str(self.base / 'db'), partial=False)]

    def test_readonly_first_run_leaves_no_state_and_selections_respect_scope(self):
        self.assertEqual(state.read_state(), {'ignored': [], 'history': []})
        self.assertFalse(self.directory.exists())
        self.assertEqual([r['id'] for r in session.select_rows(self.rows, 'r')], ['browser-1'])
        self.assertEqual([r['id'] for r in session.select_rows(self.rows, '2')], ['system-recycle-bin'])
        for invalid in ['4', '1 2', '0', '8']:
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                session.select_rows(self.rows, invalid)
        self.rows[0]['ignored'] = True
        self.assertEqual(session.select_rows(self.rows, 'r'), [])

    def test_ignore_rule_and_nested_directory_durable_distinct_and_reversible(self):
        folder = self.base / 'cache'
        folder.mkdir()
        rule = state.add_ignore(rule_id='web-cache-edge')
        path = state.add_ignore(path=str(folder))
        self.assertEqual(state.add_ignore(path=str(folder))['id'], path['id'])
        self.assertTrue(state.is_ignored('any', folder / 'entry'))
        self.assertFalse(state.is_ignored('any', self.base / 'cache-other'))
        self.assertTrue(state.is_ignored('web-cache-edge', self.base / 'other'))
        self.assertTrue(state.scope_protected('any', self.base, state.read_state()['ignored']))
        for item in [rule, path]:
            state.remove_ignore(item['id'])
        self.assertFalse(state.is_ignored('web-cache-edge', folder / 'entry'))

    def test_stale_import_trusts_only_known_fresh_ids_and_discards_protected(self):
        checklist = self.base / 'import.json'
        checklist.write_text(json.dumps({'format': 'liubai-care-review-v1', 'execution': 'none',
            'items':[{'id':'system-recycle-bin','action':'delete','path':'malicious'}, {'id':'missing'},
                     {'id':'protected-1'}]}))
        rows, missing = session.import_choices(checklist, self.rows)
        self.assertEqual(rows, [self.rows[1]])
        self.assertEqual(missing, 2)

    def test_external_action_and_rescan_preserve_uncertain_reclaim(self):
        row = self.rows[1]
        with patch.object(session, 'open_native', return_value='Windows 回收站') as opened:
            event = session.handle_row(row, lambda _: '1')
        opened.assert_called_once()
        self.assertEqual(event['status'], 'opened-pending')
        self.assertEqual(event['logicalBytes'], 0)
        self.assertIsNone(event['estimatedBytes'])
        with patch.object(session, 'open_native') as closed:
            self.assertEqual(session.handle_row(row, lambda _: '')['status'], 'cancelled')
            closed.assert_not_called()
        self.assertEqual([e['status'] for e in state.read_state()['history']], ['cancelled','opened-pending'])

    def test_changed_ignore_between_selection_and_open_skips_target(self):
        state.add_ignore(rule_id='system-recycle-bin')
        with patch.object(session, 'open_native') as opened:
            event = session.handle_row(self.rows[1], lambda _: '1')
        self.assertEqual(event['status'], 'skipped')
        opened.assert_not_called()

    def test_one_local_session_can_open_external_settings_then_recheck_and_exit(self):
        from copy import deepcopy
        rows = [self.rows[1]]
        self.rows[1].update(logicalBytes=128,count=1,reason='fixture',guidance='fixture')
        def snapshot(_, category=None):
            return {'careReport': {'findings':deepcopy(rows), 'category':category, 'history':[]}}
        with patch.object(session,'scan_view',side_effect=snapshot) as scans, \
                patch.object(session,'publish') as reports, \
                patch.object(session,'open_native',return_value='Windows 回收站') as opened, \
                patch('builtins.input',side_effect=['1','1','s','0']), patch('builtins.print'):
            self.assertEqual(session.daily(self.base,True), 0)
        self.assertEqual([call.args for call in scans.call_args_list], [(self.base,), (self.base,'system')])
        self.assertEqual(opened.call_count, 1)
        self.assertEqual(reports.call_count, 3)
        latest = reports.call_args_list[-1].args[0]['careReport']
        self.assertEqual([e['status'] for e in latest['history']], ['rescanned','opened-pending'])

    def test_busy_browser_switches_to_native_and_rescan_reports_only_requested_scope(self):
        row = self.rows[0]
        with patch.object(session.browser_cache, 'browser_running', return_value=True), \
                patch.object(session.cleanup_executor, 'preview') as preview, \
                patch.object(session, 'open_native', return_value='浏览器设置') as native:
            event = session.handle_row(row, lambda _: '1')
        self.assertEqual(event['status'], 'opened-pending')
        preview.assert_not_called()
        native.assert_called_once_with(row)
        with patch.object(session, 'scan_view', return_value={'careReport':{'findings':[]}}) as scan, \
                patch.object(session, 'disk_free', return_value=1017):
            result = session.rescan(self.base, 'browser', [row], 1000)
        scan.assert_called_once_with(self.base, 'browser')
        checked = result['careReport']['history'][0]
        self.assertEqual((checked['status'],checked['volumeFreeDeltaBytes'],checked['logicalBytes']),
                         ('rescanned',17,0))
        self.assertIsNone(checked['estimatedBytes'])
        self.assertEqual(result['careReport']['history'][1]['status'], 'opened-pending')

    def test_corrupt_preferences_block_actions_instead_of_defaulting_to_clear(self):
        state.add_ignore(rule_id='test')
        (self.directory / 'care.sqlite3').write_bytes(b'damaged settings')
        with self.assertRaises((OSError, ValueError)):
            state.is_ignored('test', self.base)

    def test_history_reads_older_receipts_without_repeating_rows(self):
        for label in ('first', 'second', 'third'):
            state.record_event('review','software',label,'fixture')
        page = state.history_page(0,2)
        self.assertEqual([r['title'] for r in page['history']],['third','second'])
        last = state.history_page(page['nextOffset'],2)
        self.assertEqual([r['title'] for r in last['history']],['first'])
        self.assertIsNone(last['nextOffset'])
