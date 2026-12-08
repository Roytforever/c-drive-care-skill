import test from 'node:test';
import assert from 'node:assert/strict';
import { readReportData } from '../src/read-report-data.js';
import { compareSnapshots } from '../src/report-model.js';
import * as care from '../src/care-report-model.js';

const fixtureRoot = 'C:\\fixture';
const stamp = '2026-11-30T03:04:05Z';
const disk = () => ({
  scan: { status: 'completed', root: fixtureRoot, directories: [], largeFiles: [] },
});
const finding = (overrides = {}) => ({
  id: 'edge-cache', title: 'Edge 网页缓存', path: fixtureRoot + '\\cache', category: 'browser',
  action: 'preview', logicalBytes: 125, estimatedBytes: 64, count: 2, partial: false,
  reason: '已核验独立缓存条目', guidance: '先关闭浏览器，再生成新预览。',
  samples: [{ path: 'entry_0', bytes: 25 }], browser: 'edge', ...overrides,
});
const duplicates = () => ({
  root: fixtureRoot, groups: [{ bytes: 12, paths: [fixtureRoot + '\\first', fixtureRoot + '\\second'] }],
  filesChecked: 4, bytesHashed: 24, partial: true, warnings: ['有文件在读取期间变化'],
});
const snapshot = () => ({
  ...disk(), sourceMode: 'care', careReport: {
    version: 1, startedAt: stamp, finishedAt: stamp, elapsedMs: 12.5,
    findings: [finding()], warnings: [], duplicates: null,
  },
});

test('care and explicit duplicate snapshots import by payload, preserving known zero, unknown and partial evidence', async () => {
  const data = snapshot();
  data.careReport.findings.push(finding({
    id: 'chat', category: 'chat', action: 'keep', logicalBytes: 0,
    estimatedBytes: null, partial: true, count: 0, samples: [],
  }));
  data.careReport.duplicates = duplicates();
  const imported = await readReportData(JSON.stringify(data), 'json', true);
  assert.equal(imported.sourceMode, 'snapshot');
  assert.deepEqual(imported.careReport, data.careReport);
  for (const [a, b] of [[imported, disk()], [disk(), imported], [imported, imported]]) {
    assert.equal(compareSnapshots(a, b).compatible, false);
  }
  assert.equal(compareSnapshots(disk(), disk()).compatible, true);
});

test('the reader rejects malformed care evidence even when wrapped in a valid legacy disk envelope', async () => {
  const edits = [
    state => { state.careReport = null; },
    state => { state.careReport.version = 2; },
    state => { state.careReport.finishedAt = 'yesterday'; },
    state => { state.careReport.elapsedMs = -1; },
    state => { state.careReport.warnings = [null]; },
    state => { state.careReport.findings.push(finding()); },
    state => { state.careReport.findings[0].category = 'other'; },
    state => { state.careReport.findings[0].category = ['browser']; },
    state => { state.careReport.findings[0].action = 'delete'; },
    state => { state.careReport.findings[0].action = ['preview']; },
    state => { state.careReport.findings[0].logicalBytes = '300'; },
    state => { state.careReport.findings[0].estimatedBytes = -5; },
    state => { state.careReport.findings[0].count = null; },
    state => { state.careReport.findings[0].partial = 0; },
    state => { state.careReport.findings[0].samples[0].bytes = {}; },
    state => { state.careReport.findings[0].samples[0].relativePath = {}; },
    state => { state.careReport.findings[0].browser = 'unsafe:address'; },
    state => { state.careReport.duplicates = { ...duplicates(), bytesHashed: -1 }; },
    state => { state.careReport.duplicates = { ...duplicates(), warnings: [{}] }; },
    state => { state.careReport.duplicates = { ...duplicates(), groups: [{ bytes: 7, paths: ['only-one'] }] }; },
    state => { state.careReport.duplicates = { ...duplicates(), groups: [{ bytes: 7, paths: ['C:\\A', 'c:/a'] }] }; },
  ];
  for (const edit of edits) {
    const data = snapshot();
    edit(data);
    await assert.rejects(readReportData(JSON.stringify(data), 'json', true), /体检|重复/);
  }
});

test('overview sums disjoint known preview estimates, never logical review sizes or duplicate directory scopes', () => {
  const rows = [
    finding({ path: 'C:\\cache', estimatedBytes: 30, partial: true }),
    finding({ id: 'same', path: 'c:/CACHE/', estimatedBytes: 25 }),
    finding({ id: 'child', path: 'C:\\cache\\profile', estimatedBytes: 15 }),
    finding({ id: 'sibling', path: 'C:\\cache-old', estimatedBytes: 40 }),
    finding({ id: 'unknown', path: 'C:\\other', estimatedBytes: null, logicalBytes: 1024 }),
    finding({ id: 'native', action: 'native', logicalBytes: 1048576, estimatedBytes: null }),
    finding({ id: 'review', action: 'review', logicalBytes: 9000000, estimatedBytes: null }),
    finding({ id: 'keep', action: 'keep', logicalBytes: 15000000, estimatedBytes: null }),
  ];
  const summary = care.summarizeCare(rows);
  assert.equal(summary.estimate, 70);
  assert.equal(summary.unknownEstimates, 1);
  assert.equal(summary.partialCount, 1);
  assert.deepEqual(summary.counts, { preview: 5, native: 1, review: 1, keep: 1 });
  assert.equal(care.summarizeCare([finding({estimatedBytes: null, logicalBytes: 500})]).estimate, null);
  assert.equal(care.summarizeCare([finding({estimatedBytes: 0})]).estimate, 0);
  assert.equal(care.summarizeCare([rows[5], rows[6], rows[7]]).estimate, null);
  assert.equal(care.summarizeCare([]).estimate, null);
});

test('ranking puts actionable steps first, and combined filters can find a case-insensitive sample name', () => {
  const rows = [
    finding({ id: 'keep', action: 'keep', logicalBytes: 1000 }),
    finding({ id: 'native', action: 'native', logicalBytes: 0 }),
    finding({ id: 'unknown', category: 'software', action: 'review', logicalBytes: null }),
    finding({ id: 'other', category: 'personal', action: 'review', logicalBytes: 800, samples: [{path: 'Review-A.bin', bytes: 9}] }),
    finding({ id: 'preview', estimatedBytes: 10, logicalBytes: 30 }),
    finding({ id: 'large-preview', estimatedBytes: 13, logicalBytes: 20 }),
  ];
  const ids = options => care.filterCareFindings(rows, options).map(item => item.id);
  assert.deepEqual(ids({}), ['large-preview', 'preview', 'native', 'other', 'unknown', 'keep']);
  assert.deepEqual(ids({ sort: 'logical' }), ['keep', 'other', 'preview', 'large-preview', 'native', 'unknown']);
  assert.deepEqual(ids({ category: 'personal', action: 'review', query: '  REVIEW-a  ' }), ['other']);
  assert.deepEqual(ids({ category: 'personal', action: 'preview', query: 'review' }), []);
  assert.equal(rows[0].id, 'keep');
});

test('nested evidence keeps its location in sample searches and the review export', async () => {
  const data = snapshot();
  data.careReport.findings[0].samples[0].relativePath = 'staging\\project\\entry_0';
  const imported = await readReportData(JSON.stringify(data), 'json', true);
  const [item] = care.filterCareFindings(imported.careReport.findings, {query: 'STAGING\\PROJECT'});
  assert.equal(item?.id, 'edge-cache');
  const list = care.buildCareChecklist(imported, new Set(['edge-cache']), new Set());
  assert.deepEqual(list.items[0].samples, [{path: 'entry_0', bytes: 25, relativePath: 'staging\\project\\entry_0'}]);
});

test('a focused category scan retains its scope in a review export, even with no findings', async () => {
  const data = snapshot();
  data.careReport.category = 'development';
  data.careReport.findings = [];
  const imported = await readReportData(JSON.stringify(data), 'json', true);
  assert.equal(care.buildCareChecklist(imported, new Set(), new Set()).source.category, 'development');
  data.careReport.category = ['development'];
  await assert.rejects(readReportData(JSON.stringify(data)), /体检/);
});

test('export binds review to its snapshot, preserves evidence and has no execution or protected selection', () => {
  const data = snapshot();
  data.careReport.findings = [
    finding({ id: 'selected', estimatedBytes: null, partial: true, command: 'untrusted field' }),
    finding({ id: 'retained', action: 'keep' }),
  ];
  data.careReport.duplicates = duplicates();
  const result = care.buildCareChecklist(data, new Set(['selected', 'retained', 'stale-id']), new Set([0, 3]));
  assert.equal(result.execution, 'none');
  assert.equal(result.requiresFreshReview, true);
  assert.deepEqual(result.source, {
    kind: 'care', version: 1, root: fixtureRoot, startedAt: stamp, finishedAt: stamp, duplicateRoot: fixtureRoot,
  });
  assert.deepEqual(result.items.map(row => row.id), ['selected']);
  assert.equal(result.items[0].estimatedBytes, null);
  assert.equal(result.items[0].partial, true);
  assert.deepEqual(result.items[0].samples, [{path: 'entry_0', bytes: 25}]);
  assert.equal(Object.hasOwn(result.items[0], 'command'), false);
  assert.deepEqual(result.duplicateGroups, [{bytesPerFile: 12, paths: [fixtureRoot + '\\first', fixtureRoot + '\\second']}]);
  const empty = care.buildCareChecklist(data, new Set(), new Set());
  assert.deepEqual(empty.items, []);
  assert.deepEqual(empty.duplicateGroups, []);
});

const receipt = (extra = {}) => ({
  id: 'r-1', at: stamp, status: 'partial', category: 'browser', title: '浏览器缓存复核',
  reason: '另有文件正在使用', logicalBytes: 1024, estimatedBytes: null, volumeFreeDeltaBytes: -512,
  recoverable: false, resultPath: fixtureRoot + '\\receipt.json', scope: '当前本机用户',
  items: [{path: fixtureRoot + '\\one.bin', status: 'skipped', reason: '文件身份已变化', bytes: 129}], ...extra,
});
const preciseDupes = () => {
  const paths = ['Keep', 'Other', 'Protected', 'Guarded'].map(name => fixtureRoot + '\\' + name + '\\same.bin');
  return {...duplicates(), groups: [{
    bytes: 12, paths, fullDigest: 'a'.repeat(64), files: paths.map((path, index) =>
      ({path, bytes: 12, modifiedAt: stamp, protected: index === 2, canKeep: true, protectionReason: index === 2 ? '配置的保护位置' : ''})),
  }]};
};
const modern = () => {
  const data = snapshot();
  Object.assign(data.careReport, {
    ruleVersion: '0.6.0', history: [receipt()], ignored: [{id: 'keep-folder', path: fixtureRoot + '\\Guarded', createdAt: stamp}],
    duplicates: preciseDupes(),
  });
  Object.assign(data.careReport.findings[0], {
    ruleId: 'edge-web', ruleVersion: '0.6.0', supportedVersions: ['标准独立文件布局'],
    evidence: ['名称、位置、文件身份匹配'], impact: '重新下载', ignored: false,
  });
  data.careReport.findings[0].samples[0].modifiedAt = stamp;
  return data;
};

test('extended report evidence round trips and rejects unusable fields before rendering', async () => {
  const good = modern();
  assert.deepEqual((await readReportData(JSON.stringify(good), 'json', true)).careReport, good.careReport);
  for (const edit of [
    r => {r.ignored[0].path = {};}, r => {r.history[0].volumeFreeDeltaBytes = '512';},
    r => {r.history[0].items[0].path = null;}, r => {r.history[0].totalItems = -1;}, r => {r.findings[0].impact = {command:'x'};},
    r => {r.findings[0].ignored = 'true';}, r => {r.findings[0].samples[0].modifiedAt = 'invalid';},
    r => {r.findings[0].attachments = [{path:'x',bytes:-2}];}, r => {r.findings[0].supportedVersions = ['x', false];},
    r => {r.duplicates.groups[0].files[0].path = 'C:\\unrelated';},
    r => {r.duplicates.groups[0].files[0].protected = 'false';}, r => {r.duplicates.groups[0].files[0].canKeep = 'true';},
    r => {r.duplicates.groups[0].fullDigest = '18';},
  ]) {
    const bad = modern(); edit(bad.careReport);
    await assert.rejects(readReportData(JSON.stringify(bad)), /体检|重复|忽略|历史/);
  }
});

test('bulk review and estimates skip ignored rules, protected directories and unverified or personal rows', () => {
  const data = modern(), report = data.careReport;
  report.ignored.push({id:'rule',ruleId:'edge-web',createdAt:stamp});
  report.findings.push(
    finding({id:'child',path:fixtureRoot+'\\Guarded\\Cache'}),
    finding({id:'parent',path:fixtureRoot}),
    finding({id:'native-parent',path:fixtureRoot,action:'native'}),
    finding({id:'flag',ignored:true}),
    finding({id:'sibling',path:fixtureRoot+'\\Guarded-backup',partial:true,estimatedBytes:null}),
    finding({id:'empty',count:0,estimatedBytes:0}),
    finding({id:'native',action:'native'}), finding({id:'review',action:'review'}), finding({id:'keep',action:'keep'})
  );
  const rows = care.applyCareIgnores(report.findings,report.ignored);
  assert.deepEqual(care.recommendedCareIds(rows),['sibling']);
  assert.equal(care.summarizeCare(rows).estimate,0);
  assert.deepEqual(care.filterCareFindings(rows,{action:'ignored'}).map(x=>x.id).sort(),['child','edge-cache','flag','native-parent','parent']);
  assert.ok(care.filterCareFindings(rows,{}).every(row=>!row.ignored));
  const exported = care.buildCareChecklist(data,new Set(['sibling','child','flag','edge-cache','keep','native']),new Set());
  assert.deepEqual(exported.items.map(row=>row.id),['sibling','native']);
  assert.equal(exported.source.ruleVersion,'0.6.0');
});

test('attachment filters combine account, size and inclusive local dates while preserving unknown modification time', () => {
  const t = (day,hour) => new Date(2026,10,day,hour,0).toISOString();
  const row = finding({id:'wx',category:'chat',action:'keep',title:'聊天附件',account:'业务账号',clientLayout:'微信 4',
    ruleId:'wechat4-attachments',attachmentsTruncated:true,attachments:[
      {path:'a.pdf',relativePath:'work\\a.pdf',bytes:1048576,modifiedAt:t(29,23)},
      {path:'b.pdf',relativePath:'work\\b.pdf',bytes:524288,modifiedAt:t(29,8)},
      {path:'c.pdf',relativePath:'work\\c.pdf',bytes:2097152,modifiedAt:t(30,0)},
      {path:'unknown.pdf',relativePath:'old\\unknown.pdf',bytes:4194304},
    ]});
  const collected = care.collectCareAttachments([row,finding()]);
  assert.equal(collected.files.length,4);
  assert.equal(collected.truncatedScopes,1);
  assert.deepEqual(care.filterCareAttachments(collected.files,{query:'业务账号',minBytes:1048576,from:'2026-11-29',to:'2026-11-29'}).map(x=>x.path),['a.pdf']);
  assert.deepEqual(care.filterCareAttachments(collected.files,{minBytes:3000000}).map(x=>x.path),['unknown.pdf']);
  assert.deepEqual(care.filterCareAttachments(collected.files,{query:'WORK/C.PDF'}).map(x=>x.path),['c.pdf']);
  const dated = [{path:'old',bytes:1,modifiedAt:'1961-01-01T00:00:00Z'},{path:'missing date',bytes:9}];
  assert.deepEqual(care.filterCareAttachments(dated,{sort:'time'}).map(x=>x.path),['old','missing date']);
  assert.equal(row.action,'keep');
});

test('history search includes per-file evidence and net volume changes keep signs as well as unknowns', () => {
  const records=[receipt(),receipt({id:'native',status:'opened-pending',category:'system',items:[],volumeFreeDeltaBytes:null})];
  assert.deepEqual(care.filterCareHistory(records,{status:'partial',query:'文件身份'}).map(x=>x.id),['r-1']);
  assert.deepEqual(care.filterCareHistory(records,{status:'opened-pending',query:'one.bin'}),[]);
  assert.equal(care.formatVolumeDelta(-512),'−512 B');
  assert.equal(care.formatVolumeDelta(1024),'+1 KiB');
  assert.equal(care.formatVolumeDelta(0),'0 B');
  assert.equal(care.formatVolumeDelta(null),'未测量');
});

test('duplicate preview intents require an explicit keeper and specific unprotected peers in the same snapshot', () => {
  const data=modern(), group=data.careReport.duplicates.groups[0], [keeper,other,protectedFile,guarded] = group.paths;
  const exportChoice = choice => care.buildCareChecklist(data,new Set(),new Set([0]),new Map([[0,choice]])).duplicateGroups[0];
  const choice = exportChoice({keeper,selectedPaths:[keeper,other,other,protectedFile,guarded,'C:\\outside']});
  assert.equal(choice.root,fixtureRoot);
  assert.equal(choice.keeper,keeper);
  assert.deepEqual(choice.selectedPaths,[other]);
  assert.equal(choice.immediateReleasedBytes,0);
  assert.equal(choice.fullDigest,'a'.repeat(64));
  assert.equal(exportChoice({keeper:null,selectedPaths:[other]}).selectedPaths,undefined);
  assert.equal(exportChoice({keeper:'C:\\another',selectedPaths:[other]}).keeper,undefined);
  assert.equal(exportChoice({keeper:other,selectedPaths:[other,protectedFile,guarded]}).selectedPaths,undefined);
  assert.equal(exportChoice({keeper:protectedFile,selectedPaths:[other]}).keeper,protectedFile);
  group.files[2].canKeep = false;
  assert.equal(exportChoice({keeper:protectedFile,selectedPaths:[other]}).keeper,undefined);
  const list=care.buildCareChecklist(data,new Set(['edge-cache']),new Set());
  assert.equal(list.items[0].ruleId,'edge-web');
  assert.equal(list.items[0].samples[0].modifiedAt,stamp);
});

test('duplicate intents never leave a chosen folder, use globally ignored rules or exceed the local per-preview limit', () => {
  const data=modern(), group=data.careReport.duplicates.groups[0], first=group.paths[0];
  group.paths[1]='D:\\unrelated\\same.bin';
  group.files[1].path=group.paths[1];
  const proposal = targets=>care.buildCareChecklist(data,new Set(),new Set([0]),
    new Map([[0,{keeper:first,selectedPaths:targets}]])).duplicateGroups[0];
  assert.equal(proposal([group.paths[1]]).selectedPaths,undefined);
  const paths=Array.from({length:257},(_,i)=>fixtureRoot+'\\group\\copy-'+i);
  group.paths.push(...paths); group.files.push(...paths.map(path=>({path,bytes:12,protected:false,canKeep:true})));
  assert.equal(proposal(paths).selectedPaths,undefined);
  assert.deepEqual(proposal(paths.slice(0,2)).selectedPaths,paths.slice(0,2));
  data.careReport.ignored.push({id:'rule-dup',ruleId:'duplicate-organizer',createdAt:stamp});
  assert.equal(proposal(paths.slice(0,2)).selectedPaths,undefined);
});
