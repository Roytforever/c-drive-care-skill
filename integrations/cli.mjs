#!/usr/bin/env node
import { createClient } from './client.mjs';

const commands = { report: 'liubai_report', preview: 'liubai_preview', status: 'liubai_status', caches: 'liubai_caches', files: 'liubai_files', scan: 'liubai_scan', cancel: 'liubai_cancel_scan', plan: 'liubai_plan' };
const usage = 'node integrations/cli.mjs report [--care true] [--duplicateRoot <本地绝对目录>] | report --quick true | report --root C:\\ [--outDir report] [--measureAllocated true] | report --index index.json --reportOnly true | status | caches | files [--limit 25] | scan --root C:\\ | cancel | plan --kind migrate --cacheId npm --driveId E:';

try {
  const [command, ...parts] = process.argv.slice(2);
  if (command === '--help' || command === 'help') {
    console.log(JSON.stringify({ usage, preview: 'preview --kind history|browser|pip-list|pip|duplicates|move；duplicates 用 --copies 传 JSON 路径数组。',
      note: 'report 和 preview 均可离线使用。六个旧版工具连接可选 HTTP 服务。' }, null, 2));
  } else {
    const name = commands[command];
    if (!name) throw new Error(`不支持的命令。${usage}`);
    const input = {};
    for (let index = 0; index < parts.length; index += 2) {
      const flag = parts[index], value = parts[index + 1];
      if (!/^--[A-Za-z][A-Za-z0-9]*$/.test(flag) || value === undefined || Object.hasOwn(input, flag.slice(2))) throw new Error('参数必须成对提供，且不能重复，例如 --root "C:\\Users"');
      const key = flag.slice(2);
      if (['care', 'quick', 'reportOnly', 'overwrite', 'measureAllocated'].includes(key)) {
        if (!['true','false'].includes(value)) throw new Error(`--${key} 必须为 true 或 false`);
        input[key] = value === 'true';
      } else if (key === 'copies') input[key] = JSON.parse(value);
      else input[key] = ['offset', 'limit'].includes(key) ? Number(value) : value;
    }
    const result = await createClient().callTool(name, input);
    console.log(JSON.stringify(result, null, 2));
  }
} catch (error) {
  console.error(JSON.stringify({ error: error.message }));
  process.exitCode = 1;
}
