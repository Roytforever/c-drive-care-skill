const groupStatuses = new Set(['ready', 'running', 'unknown', 'missing', 'partial', 'unsupported']);
const reportStatuses = new Set(['ready', 'partial', 'empty', 'blocked']);
const isCount = value => Number.isSafeInteger(value) && value >= 0;
const isTextList = value => Array.isArray(value) && value.every(item => typeof item === 'string');

export function validateBrowserCleanup(report) {
  if (!report || report.version !== 1 || report.kind !== 'browser-cache-preview' ||
      !reportStatuses.has(report.status) || typeof report.createdAt !== 'string' ||
      !Number.isFinite(Date.parse(report.createdAt)) || !Array.isArray(report.groups) ||
      (report.warnings !== undefined && !isTextList(report.warnings))) {
    throw new Error('浏览器体检快照格式无效，请使用生成器重新创建报告。');
  }
  for (const group of report.groups) {
    if (!group || !['edge', 'chrome'].includes(group.browser) || !groupStatuses.has(group.status) ||
        typeof group.ruleId !== 'string' || !Array.isArray(group.files) ||
        !isCount(group.count) || group.count !== group.files.length || !isCount(group.skipped) ||
        [group.profile, group.path, group.message].some(value => value != null && typeof value !== 'string')) {
      throw new Error('浏览器体检分组无效。');
    }
    if (group.skipReasons != null && (typeof group.skipReasons !== 'object' || Array.isArray(group.skipReasons) ||
        Object.values(group.skipReasons).some(value => !isCount(value)))) throw new Error('浏览器体检跳过原因无效。');
    if ([group.knownBytes, group.knownFileCount].some(value => value != null && !isCount(value))) {
      throw new Error('浏览器块缓存识别量无效。');
    }
    let bytes = 0;
    for (const file of group.files) {
      if (!file || typeof file.name !== 'string' || typeof file.path !== 'string' || !isCount(file.bytes)) {
        throw new Error('浏览器体检文件明细无效。');
      }
      bytes += file.bytes;
    }
    if (group.status === 'ready') {
      if (!group.profile || !group.path || !isCount(group.bytes) || group.bytes !== bytes) throw new Error('浏览器体检命中量与明细不符。');
    } else if (group.count !== 0 || group.bytes != null) {
      throw new Error('未完成核验的浏览器分组不能列为已匹配文件。');
    }
  }
}

export const browserName = browser => browser === 'edge' ? 'Microsoft Edge' : 'Google Chrome';

export function cleanupTotals(groups) {
  const measured = groups.filter(group => group.status === 'ready');
  const managedGroups = groups.filter(group => group.status !== 'ready' && group.status !== 'missing');
  const known = managedGroups.filter(group => group.knownBytes != null);
  return {
    bytes: measured.length ? measured.reduce((total, group) => total + group.bytes, 0) : null,
    files: measured.reduce((total, group) => total + group.count, 0),
    measured: measured.length,
    skipped: groups.reduce((total, group) => total + group.skipped, 0),
    managedBytes: known.length ? known.reduce((total, group) => total + group.knownBytes, 0) : null,
    managedKnown: known.length,
    managedUnknown: managedGroups.length - known.length,
  };
}

export function filterCleanupGroups(groups, browser, query) {
  const term = query.trim().toLowerCase();
  return groups.flatMap(group => {
    if (browser !== 'all' && group.browser !== browser) return [];
    const label = [browserName(group.browser), group.profile, group.path].join(' ').toLowerCase();
    if (!term || label.includes(term)) return [{ group, files: group.files }];
    const files = group.files.filter(file => file.path.toLowerCase().includes(term) || file.name.toLowerCase().includes(term));
    return files.length ? [{ group, files }] : [];
  });
}
