import { formatBytes } from './ui-model.js';

export const careCategories = {
  browser: '浏览器', system: 'Windows 系统', software: '应用软件',
  development: '开发工具', chat: '聊天软件', personal: '个人文件',
};

export const careActions = {
  preview: '可生成预览', native: '系统或应用管理', review: '人工核对', keep: '建议保留',
};

const isCount = value => Number.isSafeInteger(value) && value >= 0;
const isSize = value => value === null || isCount(value);
const hasText = value => typeof value === 'string' && value.trim().length > 0;
const isTextList = value => Array.isArray(value) && value.every(item => typeof item === 'string');
const isTime = value => typeof value === 'string' && Number.isFinite(Date.parse(value));
const optionalBool = value => value == null || typeof value === 'boolean';
const optionalText = value => value == null || typeof value === 'string';
const textOrList = value => value == null || typeof value === 'string' || isTextList(value);
const validSample = sample => sample && hasText(sample.path) && isCount(sample.bytes) &&
  (sample.relativePath == null || hasText(sample.relativePath)) && (sample.modifiedAt == null || isTime(sample.modifiedAt));

function pathKey(path) {
  const normal = path.replaceAll('\\', '/').replace(/\/+$/, '');
  return /^[a-z]:|^\/\//i.test(normal) ? normal.toLowerCase() : normal || '/';
}

function containsPath(parent, child) {
  const root = pathKey(parent), location = pathKey(child);
  return root === location || location.startsWith(root === '/' ? '/' : root + '/');
}

export function applyCareIgnores(findings, ignored = []) {
  if (!ignored.length) return findings;
  return findings.map(item => {
    if (item.ignored) return item;
    const matched = ignored.some(rule =>
      (rule.ruleId && rule.ruleId === item.ruleId) || (rule.path &&
        (containsPath(rule.path, item.path) || containsPath(item.path, rule.path))));
    return matched ? {...item, ignored: true} : item;
  });
}

export const recommendedCareIds = findings => findings
  .filter(item => item.action === 'preview' && item.count > 0 && !item.ignored).map(item => item.id);

function validateSessionEvidence(report) {
  if (report.ignored !== undefined && (!Array.isArray(report.ignored) ||
      report.ignored.some(rule => !rule || !hasText(rule.id) || !isTime(rule.createdAt) ||
        (!hasText(rule.ruleId) && !hasText(rule.path)) || !optionalText(rule.path) || !optionalText(rule.ruleId)))) {
    throw new Error('体检快照的忽略规则无效。');
  }
  if (report.history === undefined) return;
  if (!Array.isArray(report.history)) throw new Error('体检历史不是有效列表。');
  for (const entry of report.history) {
    if (!entry || !hasText(entry.id) || !isTime(entry.at) || !hasText(entry.status) ||
        !hasText(entry.category) || !hasText(entry.title) || !optionalText(entry.reason) ||
        (entry.logicalBytes != null && !isCount(entry.logicalBytes)) ||
        (entry.estimatedBytes != null && !isCount(entry.estimatedBytes)) ||
        (entry.volumeFreeDeltaBytes != null && !Number.isSafeInteger(entry.volumeFreeDeltaBytes)) ||
        !optionalBool(entry.recoverable) || !optionalText(entry.resultPath) || !optionalText(entry.scope) ||
        (entry.totalItems != null && (!isCount(entry.totalItems) || entry.totalItems < (entry.items?.length || 0))) ||
        (entry.items != null && (!Array.isArray(entry.items) || entry.items.some(item =>
          !item || !hasText(item.path) || !hasText(item.status) || !optionalText(item.reason) ||
          (item.bytes != null && !isCount(item.bytes)))))) {
      throw new Error('体检历史中的时间、处理范围、计量或逐文件结果无效。');
    }
  }
}

function validateDuplicates(data) {
  if (data === null) return;
  if (!data || !hasText(data.root) || !Array.isArray(data.groups) ||
      !isCount(data.filesChecked) || !isCount(data.bytesHashed) ||
      typeof data.partial !== 'boolean' || !isTextList(data.warnings)) {
    throw new Error('重复文件检查记录无效。');
  }
  const seen = new Set();
  for (const group of data.groups) {
    if (!group || !isCount(group.bytes) || !Array.isArray(group.paths) ||
        group.paths.length < 2 || !group.paths.every(hasText)) {
      throw new Error('重复文件组缺少大小或文件位置。');
    }
    const paths = new Set();
    for (const path of group.paths) {
      const key = pathKey(path);
      if (seen.has(key)) throw new Error('重复文件组多次收录了同一位置。');
      seen.add(key);
      paths.add(key);
    }
    if (group.fullDigest != null && (typeof group.fullDigest !== 'string' || !/^[0-9a-f]{64}$/i.test(group.fullDigest))) {
      throw new Error('重复文件组的 SHA-256 摘要无效。');
    }
    if (group.files !== undefined) {
      if (!Array.isArray(group.files)) throw new Error('重复文件组明细无效。');
      for (const file of group.files) {
        if (!file || !hasText(file.path) || !paths.delete(pathKey(file.path)) ||
            (file.bytes != null && file.bytes !== group.bytes) || !optionalBool(file.protected) || !optionalBool(file.canKeep) ||
            !optionalText(file.protectionReason) || (file.modifiedAt != null && !isTime(file.modifiedAt))) {
          throw new Error('重复文件的路径、证据或保护状态无效。');
        }
      }
    }
  }
}

export function validateCareReport(report) {
  if (!report || report.version !== 1 || !isTime(report.startedAt) || !isTime(report.finishedAt) ||
      !Number.isFinite(report.elapsedMs) || report.elapsedMs < 0 ||
      !optionalText(report.ruleVersion) ||
      (report.category != null && (typeof report.category !== 'string' || !Object.hasOwn(careCategories, report.category))) ||
      !Array.isArray(report.findings) || !isTextList(report.warnings)) {
    throw new Error('清理体检快照的版本、时间或项目列表无效。');
  }
  const ids = new Set();
  for (const item of report.findings) {
    if (!item || !hasText(item.id) || ids.has(item.id) || !hasText(item.title) || !hasText(item.path) ||
        typeof item.category !== 'string' || !Object.hasOwn(careCategories, item.category) ||
        typeof item.action !== 'string' || !Object.hasOwn(careActions, item.action) ||
        !isSize(item.logicalBytes) || !isSize(item.estimatedBytes) || !isCount(item.count) ||
        typeof item.partial !== 'boolean' || typeof item.reason !== 'string' || typeof item.guidance !== 'string' ||
        (item.browser != null && !['edge', 'chrome'].includes(item.browser)) ||
        (item.profile != null && typeof item.profile !== 'string') ||
        !optionalBool(item.ignored) || !optionalBool(item.attachmentsTruncated) ||
        ![item.ruleId,item.ruleVersion,item.account,item.clientLayout,item.installedVersion,item.updateState].every(optionalText) ||
        ![item.evidence,item.supportedVersions,item.impact].every(textOrList) ||
        (item.attachments != null && (!Array.isArray(item.attachments) || !item.attachments.every(validSample))) ||
        !Array.isArray(item.samples) || !item.samples.every(validSample)) {
      throw new Error('清理体检项目的标识、分类、数量或依据无效。');
    }
    ids.add(item.id);
  }
  validateDuplicates(report.duplicates);
  validateSessionEvidence(report);
}

// Equal paths and nested preview scopes can describe the same bytes in an imported report.
// For overlapping scopes retain the larger of the parent estimate and its disjoint children.
function disjointEstimate(measured) {
  if (!measured.size) return null;
  const children = new Map();
  let total = 0;
  for (const path of [...measured.keys()].sort((a, b) => b.length - a.length)) {
    const bytes = Math.max(measured.get(path), children.get(path) || 0);
    let parent = path;
    while (parent !== '/' && parent.includes('/')) {
      parent = parent.slice(0, parent.lastIndexOf('/')) || '/';
      if (measured.has(parent)) break;
    }
    if (parent !== path && measured.has(parent)) {
      children.set(parent, (children.get(parent) || 0) + bytes);
    } else {
      total += bytes;
    }
  }
  return total;
}

export function summarizeCare(findings) {
  const counts = { preview: 0, native: 0, review: 0, keep: 0 };
  const measured = new Map();
  let unknownEstimates = 0;
  let partialCount = 0;
  let ignoredCount = 0;
  for (const item of findings) {
    if (item.partial) partialCount++;
    if (item.ignored) { ignoredCount++; continue; }
    counts[item.action]++;
    if (item.action !== 'preview') continue;
    if (item.estimatedBytes === null) {
      unknownEstimates++;
    } else {
      const key = pathKey(item.path);
      measured.set(key, Math.max(measured.get(key) || 0, item.estimatedBytes));
    }
  }
  return { estimate: disjointEstimate(measured), counts, unknownEstimates, partialCount, ignoredCount };
}

const priority = { preview: 0, native: 1, review: 2, keep: 3 };
const bySize = (a, b) => (b ?? -1) - (a ?? -1);
const compareName = new Intl.Collator('zh-CN', { numeric: true }).compare;
const searchText = value => value.toLowerCase().replaceAll('\\', '/');

export function filterCareFindings(findings, { query = '', category = 'all', action = 'all', sort = 'priority' } = {}) {
  const term = searchText(query.trim());
  return findings.filter(item => {
    if (category !== 'all' && item.category !== category) return false;
    if (action === 'ignored' ? !item.ignored : item.ignored || (action !== 'all' && item.action !== action)) return false;
    if (!term) return true;
    const fields = [item.title, item.path, careCategories[item.category], careActions[item.action],
      item.reason, item.guidance, item.browser, item.profile, item.ruleId, item.account, item.clientLayout,
      ...[item.evidence, item.supportedVersions, item.impact].flat()];
    return fields.some(field => field && searchText(field).includes(term)) ||
      item.samples.some(sample => searchText(sample.relativePath ?? sample.path).includes(term) || searchText(sample.path).includes(term));
  }).sort((a, b) => {
    if (sort === 'name') return compareName(a.title, b.title);
    if (sort === 'priority') {
      const order = priority[a.action] - priority[b.action];
      if (order) return order;
      if (a.action === 'preview' && a.estimatedBytes !== b.estimatedBytes) return bySize(a.estimatedBytes, b.estimatedBytes);
    }
    return bySize(a.logicalBytes, b.logicalBytes) || compareName(a.title, b.title);
  });
}

export function collectCareAttachments(findings) {
  const files = [];
  let truncatedScopes = 0;
  let scopes = 0;
  for (const item of findings) {
    if (item.category !== 'chat' || item.ignored || (!item.attachments && !item.ruleId?.endsWith('-attachments'))) continue;
    scopes++;
    if (item.partial || item.attachmentsTruncated || (!item.attachments && item.count > item.samples.length)) truncatedScopes++;
    for (const file of item.attachments ?? item.samples) {
      files.push({...file, scope: item.path, title: item.title, account: item.account, layout: item.clientLayout});
    }
  }
  return {files, scopes, truncatedScopes};
}

function localDay(time) {
  if (!time) return '';
  const date = new Date(time);
  return [date.getFullYear(), String(date.getMonth() + 1).padStart(2,'0'), String(date.getDate()).padStart(2,'0')].join('-');
}

const modificationTime = file => file.modifiedAt ? Date.parse(file.modifiedAt) : -Infinity;

export function filterCareAttachments(files, {query = '', minBytes = 0, from = '', to = '', sort = 'size'} = {}) {
  const term = searchText(query.trim());
  return files.filter(file => {
    if (file.bytes < minBytes) return false;
    if (from || to) {
      const day = localDay(file.modifiedAt);
      if (!day || (from && day < from) || (to && day > to)) return false;
    }
    return !term || [file.path,file.relativePath,file.scope,file.account,file.layout,file.title]
      .some(value => value && searchText(value).includes(term));
  }).sort((a,b) => (sort === 'time' ? modificationTime(b) - modificationTime(a) : 0) ||
    b.bytes - a.bytes || compareName(a.path,b.path));
}

export function filterCareHistory(entries, {status = 'all', query = ''} = {}) {
  const term = searchText(query.trim());
  return entries.filter(entry => {
    if (status !== 'all' && entry.status !== status) return false;
    if (!term) return true;
    const matches = values => values.some(value => value && searchText(value).includes(term));
    return matches([entry.at,entry.title,entry.reason,entry.category,entry.scope,entry.resultPath]) ||
      entry.items?.some(item => matches([item.path,item.status,item.reason]));
  });
}

export const formatVolumeDelta = bytes => bytes == null ? '未测量' :
  (bytes > 0 ? '+' : bytes < 0 ? '−' : '') + formatBytes(Math.abs(bytes));

export const maxDuplicateTargets = 256;
export function duplicateMembers(group, ignored = [], root) {
  const details = new Map((group.files || []).map(file => [pathKey(file.path), file]));
  const ruleIgnored = ignored.some(rule => rule.ruleId === 'duplicate-organizer');
  return group.paths.map(path => {
    const file = details.get(pathKey(path));
    const protectedFolder = ignored.find(rule => rule.path && containsPath(rule.path, path));
    const outside = !containsPath(root, path) || pathKey(root) === pathKey(path) ||
      path.replaceAll('\\','/').split('/').includes('..');
    return {path, bytes: group.bytes, modifiedAt: file?.modifiedAt, hasEvidence: !!file,
      canKeep: !!file && !outside && !ruleIgnored && (file.canKeep ?? !file.protected),
      protected: outside || ruleIgnored || !!file?.protected || !!protectedFolder,
      protectionReason: outside ? '位于本次范围外' : ruleIgnored ? '已忽略重复文件整理规则' :
        file?.protectionReason || (protectedFolder ? '位于保护目录 ' + protectedFolder.path : '')};
  });
}

function reviewDuplicate(group, root, ignored, draft) {
  const review = {bytesPerFile: group.bytes, paths: [...group.paths]};
  if (group.fullDigest) review.fullDigest = group.fullDigest;
  if (!draft?.keeper || !Array.isArray(draft.selectedPaths)) return review;
  const members = duplicateMembers(group, ignored, root);
  const keeper = members.find(file => file.canKeep && file.path === draft.keeper);
  if (!keeper) return review;
  const selected = new Set(draft.selectedPaths);
  const selectedPaths = members.filter(file => file.path !== keeper.path && file.hasEvidence &&
    !file.protected && selected.has(file.path)).map(file => file.path);
  return selectedPaths.length && selectedPaths.length <= maxDuplicateTargets
    ? {...review, root, keeper: keeper.path, selectedPaths, immediateReleasedBytes: 0} : review;
}

export function buildCareChecklist(snapshot, selectedIds, selectedGroups, duplicateDrafts = new Map()) {
  const report = snapshot.careReport;
  const rows = applyCareIgnores(report.findings, report.ignored);
  const items = rows.filter(item => item.action !== 'keep' && !item.ignored && selectedIds.has(item.id)).map(item => ({
    id: item.id, title: item.title, path: item.path, category: item.category, action: item.action,
    logicalBytes: item.logicalBytes, estimatedBytes: item.action === 'preview' ? item.estimatedBytes : null,
    count: item.count, partial: item.partial, reason: item.reason, guidance: item.guidance,
    samples: item.samples.map(({path, bytes, relativePath, modifiedAt}) =>
      ({path, bytes, ...(relativePath && {relativePath}), ...(modifiedAt && {modifiedAt})})),
    ...Object.fromEntries(['ruleId','ruleVersion','supportedVersions','evidence','impact','account','clientLayout','installedVersion','updateState']
      .filter(key => item[key] != null).map(key => [key,item[key]])),
    ...(item.browser && {browser: item.browser}), ...(item.profile && {profile: item.profile}),
  }));
  const duplicateGroups = (report.duplicates?.groups || []).flatMap((group, index) => selectedGroups.has(index)
    ? [reviewDuplicate(group, report.duplicates.root, report.ignored, duplicateDrafts.get(index))] : []);
  return {
    format: 'liubai-care-review-v1', execution: 'none', requiresFreshReview: true,
    source: { kind: 'care', version: report.version, root: snapshot.scan.root, ...(report.category && {category: report.category}),
      ...(report.ruleVersion && {ruleVersion: report.ruleVersion}),
      startedAt: report.startedAt, finishedAt: report.finishedAt, duplicateRoot: report.duplicates?.root ?? null },
    items, duplicateGroups,
  };
}
