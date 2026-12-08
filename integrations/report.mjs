import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { execFile } from 'node:child_process';
import { promisify } from 'node:util';

const run = promisify(execFile);
const project = fileURLToPath(new URL('..', import.meta.url));

function localFolder(value) {
  if (!path.isAbsolute(value) || value.startsWith('\\\\') || value.startsWith('//')
      || (process.platform === 'win32' && !/^[A-Za-z]:[\\/]/.test(value))) {
    throw new Error('扫描仅支持本地绝对目录，不支持网络或设备路径');
  }
  return value;
}

/** One-shot, service-free report generation. Inputs remain argv data; no shell is involved. */
export async function generateStaticReport(input = {}) {
  const reportOnly = input.reportOnly ?? false;
  const quick = input.quick ?? false;
  if (typeof quick !== 'boolean') throw new Error('quick 必须为布尔值');
  const care = input.care ?? !(quick || input.root || input.index || reportOnly || input.measureAllocated || input.overwrite);
  if (typeof care !== 'boolean') throw new Error('care 必须为布尔值');
  if (care && (quick || input.root || input.index || reportOnly || input.measureAllocated || input.overwrite)) {
    throw new Error('care 专项体检接受新的 outDir 和可选的重复文件目录 duplicateRoot');
  }
  if (input.duplicateRoot && !care) throw new Error('duplicateRoot 仅用于 care 专项体检');
  if (input.category && (!care || input.duplicateRoot)) throw new Error('category 仅用于 care 专项体检，与重复文件目录互斥');
  if (quick && (input.root || input.index || reportOnly || input.measureAllocated || input.overwrite)) {
    throw new Error('quick 快速体检只接受新的 outDir，范围由内置浏览器规则决定');
  }
  const overwrite = input.overwrite ?? false;
  const measureAllocated = input.measureAllocated ?? false;
  if (typeof reportOnly !== 'boolean') throw new Error('reportOnly 必须为布尔值');
  if (typeof overwrite !== 'boolean') throw new Error('overwrite 必须为布尔值');
  if (typeof measureAllocated !== 'boolean') throw new Error('measureAllocated 必须为布尔值');
  if (reportOnly && measureAllocated) throw new Error('快照重建不能请求当前分配量测量');
  if (reportOnly && !input.index) throw new Error('reportOnly 必须提供 index 索引路径');
  if (reportOnly && input.root) throw new Error('快照重建不能同时指定 root 扫描路径');
  if (input.index && !reportOnly) throw new Error('读取已有 index 时请设置 reportOnly:true，避免误启动扫描');
  const args = [fileURLToPath(new URL('../run.py', import.meta.url))];
  if (care) {
    args.push('care');
    if (input.category) args.push('--category', input.category);
    if (input.duplicateRoot) args.push('--duplicates', localFolder(input.duplicateRoot));
  } else if (quick) args.push('quick');
  else if (reportOnly) args.push('--report-only', '--index', path.resolve(input.index));
  else {
    const root = input.root || 'C:\\';
    args.push(localFolder(root));
  }
  if ((!quick && !care) || input.outDir) args.push('--out-dir', input.outDir ? path.resolve(input.outDir) : path.join(project, 'report'));
  if (overwrite) args.push('--overwrite');
  if (measureAllocated) args.push('--measure-allocated');
  const summary = await runLocal(args);
  if (!summary.report || !summary.index || !summary.status) throw new Error('报告生成器未提供可验证的产物路径');
  return { ...summary, fileUri: pathToFileURL(summary.report).href, static: true,
    requiresLocalService: false, note: summary.status === 'completed'
      ? '离线报告已生成。在报告中复核范围，在留白本机窗口确认和复查。'
      : '已保留部分扫描的静态报告，覆盖范围见报告。' };
}

export function localPreview(input) {
  const args = [fileURLToPath(new URL('../run.py', import.meta.url))];
  switch (input.kind) {
    case 'history':
      args.push('history','--offset',String(input.offset ?? 0),'--limit',String(input.limit ?? 50));
      break;
    case 'browser':
      args.push('cleanup','preview','--browser',input.browser);
      if (input.profile) args.push('--profile',input.profile);
      break;
    case 'pip-list': args.push('pip-care','list','--python',localFolder(input.python)); break;
    case 'pip': args.push('pip-care','preview','--python',localFolder(input.python),'--package',input.package); break;
    case 'duplicates':
      args.push('organize','preview-duplicates','--root',localFolder(input.root),'--keep',localFolder(input.keeper));
      for (const copy of input.copies) args.push('--copy',localFolder(copy));
      break;
    case 'move': args.push('organize','preview-move','--source',localFolder(input.source),
      '--destination',localFolder(input.destination)); break;
    default: throw new Error('不支持的预览类型');
  }
  return runLocal(args);
}

// Windows FILETIME and some volume identities have more than 53 bits. Keep their
// original decimal tokens verbatim in CLI stdout and MCP structured/text results.
export function parseLocalResult(text) {
  return JSON.parse(text, (_key, value, context) => {
    if (typeof value === 'number' && Number.isInteger(value) && !Number.isSafeInteger(value)
        && /^-?\d+$/.test(context.source)) return JSON.rawJSON(context.source);
    return value;
  });
}

async function runLocal(args) {
  let output;
  try {
    output = await run('python', ['-B', '-X', 'utf8', ...args], { cwd: project, windowsHide: true, encoding: 'utf8',
      timeout: 33 * 60 * 1000, maxBuffer: 4 * 1024 * 1024 });
  } catch (error) {
    if (error.code === 2 && error.stdout?.trim().startsWith('{')) output = error;
    else {
      let message = error.code === 'ENOENT' ? '未找到 Python，请安装 Python 3 并加入 PATH。' : error.stderr?.trim().split('\n').at(-1) || error.message;
      try { message = JSON.parse(message).error || message; } catch {}
      throw new Error(String(message).slice(0, 2000));
    }
  }
  try { return parseLocalResult(output.stdout.trim()); }
  catch { throw new Error('报告生成器没有返回有效的 JSON 结果'); }
}
