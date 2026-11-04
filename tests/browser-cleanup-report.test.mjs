import test from 'node:test';
import assert from 'node:assert/strict';
import { cleanupTotals, filterCleanupGroups } from '../src/browser-cleanup-model.js';
import { readReportData } from '../src/read-report-data.js';
import { compareSnapshots } from '../src/report-model.js';

const path = 'C:\\Synthetic\\Cache_Data';
const group = () => ({ browser: 'edge', profile: 'Default', path, ruleId: 'edge-web-cache-v1', status: 'ready', count: 1, bytes: 17, skipped: 1,
  files: [{ name: 'entry_0', path: `${path}\\entry_0`, bytes: 17 }] });
const unsupported = () => ({ ...group(), browser: 'chrome', status: 'unsupported', ruleId: 'chrome-web-cache-v1', count: 0, bytes: null,
  knownBytes: 8192, knownFileCount: 3, files: [] });
const disk = () => ({ scan: { status: 'completed', root: 'C:\\', directories: [{ id: 'root', parentId: null, path: 'C:\\', bytes: 0 }], largeFiles: [] } });
const preview = () => ({ ...disk(), browserCleanup: { version: 1, kind: 'browser-cache-preview', status: 'partial', createdAt: '2026-11-04T10:00:00Z', groups: [group(), unsupported()] } });

test('quick snapshots retain unsupported bytes as separate evidence and refuse disk comparison', async () => {
  const data = await readReportData(JSON.stringify(preview()), 'json', true);
  const groups = data.browserCleanup.groups;
  assert.equal(groups[1].knownBytes, 8192);
  assert.deepEqual(cleanupTotals(groups), { bytes: 17, files: 1, measured: 1, skipped: 2, managedBytes: 8192, managedKnown: 1, managedUnknown: 0 });
  assert.equal(cleanupTotals([groups[1]]).bytes, null);
  assert.equal(compareSnapshots(data, disk()).compatible, false);
  assert.equal(compareSnapshots(disk(), data).compatible, false);
});

test('managed totals separate partial evidence, explicit zero, unknown and executable files', () => {
  const unknown = { ...unsupported(), status: 'unknown', knownBytes: null };
  const partial = { ...unsupported(), status: 'partial', knownBytes: 129 };
  const runnable = { ...group(), knownBytes: 17 };
  const totals = cleanupTotals([runnable, unknown, partial]);
  assert.equal(totals.managedBytes, 129);
  assert.equal(totals.managedUnknown, 1);
  assert.equal(totals.bytes, 17);
  assert.equal(cleanupTotals([unknown]).managedBytes, null);
  assert.equal(cleanupTotals([{...partial, knownBytes: 0}]).managedBytes, 0);
});

test('unknown scopes cannot claim a file count or bytes and totals must match the evidence', async () => {
  for (const change of [{ bytes: 1 }, { count: 2 }, { status: 'running' }, { skipReasons: { unreadable: -1 } }]) {
    const data = preview(); Object.assign(data.browserCleanup.groups[0], change);
    await assert.rejects(readReportData(JSON.stringify(data)));
  }
  const legacy = disk();
  assert.deepEqual(await readReportData(JSON.stringify(legacy)), legacy);
});

test('file search narrows displayed evidence while leaving report totals unchanged', () => {
  const groups = [group(),unsupported()];
  assert.deepEqual(filterCleanupGroups(groups, 'chrome', 'entry_0'), []);
  const matches = filterCleanupGroups(groups, 'edge', 'ENTRY');
  assert.deepEqual(matches[0].files, groups[0].files);
  assert.equal(cleanupTotals(groups).bytes, 17);
});
