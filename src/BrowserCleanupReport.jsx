import React, { useDeferredValue, useMemo, useState } from 'react';
import { CheckCircle2, Copy, Database, FileSearch, Info, Search, ShieldCheck } from 'lucide-react';
import { browserName, cleanupTotals, filterCleanupGroups } from './browser-cleanup-model.js';
import { dateLabel, formatBytes } from './ui-model.js';
import SnapshotActions from './SnapshotActions.jsx';
import './browser-cleanup.css';

const statusNames = {
  ready: '已检查', running: '浏览器使用中', unknown: '状态待核验',
  missing: '未发现位置', partial: '检查不完整', unsupported: '需用浏览器处理',
};
const reasonNames = {
  'not-cache-entry': '规则范围之外', 'unsafe-entry': '链接、特殊项或状态变化', unreadable: '无法读取',
  'unsafe-or-unreadable': '特殊项、状态变化或无法读取',
};

export function CopyText({ value, label }) {
  const [message, setMessage] = useState('');
  async function copy() {
    try {
      await navigator.clipboard.writeText(value);
      setMessage('已复制');
    } catch {
      setMessage('请选中上方文字，按 Ctrl+C 复制');
    }
  }
  return <div className="qc-copy"><code>{value}</code><button type="button" className="text-button" aria-label={label} onClick={copy}><Copy size={14}/>复制</button>{message && <small role="status">{message}</small>}</div>;
}

export function QuickCheckGuide() {
  return <details className="panel qc-guide"><summary><FileSearch size={18}/><span>快速检查 Edge 和 Chrome 网页缓存</span></summary>
    <div><p>在包含 run.py 的运行目录执行以下命令，生成独立的只读缓存体检报告。报告会注明浏览器配置、命中文件和跳过原因。</p>
      <CopyText value="python run.py quick" label="复制快速体检命令"/>
    </div>
  </details>;
}

const browserSettings = { edge: 'edge://settings/clearBrowserData', chrome: 'chrome://settings/clearBrowserData' };

export function BrowserInstructions({ browser }) {
  const address = browserSettings[browser];
  return <aside className="qc-native"><strong>用 {browserName(browser)} 自带的清理功能</strong>
    <p>把下面的地址粘贴到该浏览器，或按 Ctrl+Shift+Delete。核对时间范围，只勾选“缓存的图片和文件”，保留 Cookie、历史记录和密码。</p>
    <CopyText value={address} label={`复制 ${browserName(browser)} 缓存设置地址`}/>
  </aside>;
}

function GroupDetails({ group, files, search }) {
  const [expanded, setExpanded] = useState(false), [limit, setLimit] = useState(40);
  const ready = group.status === 'ready';
  return <article className="qc-group">
    <header><div><h3>{browserName(group.browser)}{group.profile && <small>{group.profile}</small>}</h3>
      <span className={`qc-status ${ready ? 'qc-ready' : ''}`}>{statusNames[group.status]}</span></div>
      <div className="qc-size"><strong>{ready ? formatBytes(group.bytes) : '未测量'}</strong><small>可复核规则命中量</small></div>
    </header>
    {group.path && <code className="qc-path">{group.path}</code>}
    {group.message && <p>{group.message}</p>}
    {!ready && group.knownBytes != null && <p className="qc-known">已识别占用 <strong>{formatBytes(group.knownBytes)}</strong>{group.knownFileCount != null && `（${group.knownFileCount.toLocaleString()} 个文件）`}。这部分仅供调查，由浏览器管理，不计入规则命中量。</p>}
    {!ready && (group.knownBytes != null || group.status === 'unsupported' || group.status === 'running') && <BrowserInstructions browser={group.browser}/>}
    <div className="qc-group-foot"><span>规则 <code>{group.ruleId}</code></span><span>已跳过 {group.skipped.toLocaleString()} 项</span></div>
    {group.skipReasons && Object.keys(group.skipReasons).length > 0 && <ul className="qc-reasons">{Object.entries(group.skipReasons).map(([reason, count]) => <li key={reason}>{reasonNames[reason] || reason} · {count.toLocaleString()}</li>)}</ul>}
    {ready && group.count > 0 && <>
      <button type="button" className="text-button qc-toggle" aria-expanded={expanded} onClick={() => setExpanded(!expanded)}>{expanded ? '收起' : '查看'}文件明细（{search ? `匹配 ${files.length.toLocaleString()} / ` : ''}{group.count.toLocaleString()} 项）</button>
      {expanded && <><ol className="qc-files">{files.slice(0,limit).map(file => <li key={file.path}><div><strong>{file.name}</strong><code>{file.path}</code></div><span>{formatBytes(file.bytes)}</span></li>)}</ol>
        {files.length > limit && <button className="btn btn-secondary" onClick={() => setLimit(limit + 40)}>再显示 40 项</button>}</>}
    </>}
    {ready && group.count === 0 && <p>本次检查没有命中这条规则的缓存文件。</p>}
  </article>;
}

export default function BrowserCleanupReport({ report, snapshot, onImport }) {
  const [browser, setBrowser] = useState('all'), [query, setQuery] = useState('');
  const term = useDeferredValue(query);
  const groups = useMemo(() => filterCleanupGroups(report.groups, browser, term), [report, browser, term]);
  const totals = useMemo(() => cleanupTotals(report.groups), [report]);
  const browsers = [...new Set(report.groups.filter(group => group.status === 'ready' && group.count > 0).map(group => group.browser))];
  const management = report.groups.filter(group => !['ready','missing'].includes(group.status));
  function showManagement(name) {
    setBrowser(name);
    setQuery('');
    document.getElementById('qc-results')?.scrollIntoView({ block: 'start' });
  }
  return <main className="quick-cleanup">
    <div className="qc-mast"><span><Database size={20}/>留白 · 磁盘空间报告</span><small><ShieldCheck size={15}/>离线只读快照</small></div>
    <div className="qc-content">
      <header className="qc-header"><small>浏览器存储</small><h1>快速清理体检</h1><p>检查当前 Windows 用户的 Edge 和 Chrome 网页缓存。体检时间为 {dateLabel(report.createdAt)}。</p></header>
      {snapshot && <SnapshotActions snapshot={snapshot} onImport={onImport}/>}
      <section className="qc-overview" aria-label="体检摘要"><div><span>由浏览器管理 · 已识别部分</span><strong>{totals.managedBytes == null ? '未测量' : formatBytes(totals.managedBytes)}</strong>
          <small>{totals.managedKnown ? `已统计 ${totals.managedKnown} 组占用` : '暂无可计量的管理分组'}{totals.managedUnknown > 0 && `，另有 ${totals.managedUnknown} 组未测量`}</small>
          {[...new Set(management.map(group => group.browser))].map(name => <button type="button" className="qc-manage" key={name} onClick={() => showManagement(name)}>{browserName(name)} · {[...new Set(management.filter(group => group.browser === name).map(group => statusNames[group.status]))].join(' / ')} →</button>)}
        </div><div><span>规则命中的文件逻辑量</span><strong>{totals.bytes == null ? '未测量' : formatBytes(totals.bytes)}</strong><small>{totals.measured ? `${totals.measured} 个配置，${totals.files.toLocaleString()} 个已列出文件` : '暂无完成核验的缓存范围'}</small></div>
        <div><span>检查中跳过</span><strong>{totals.skipped.toLocaleString()}</strong><small>仅计已记录的项目</small></div></section>
      <p className="qc-note"><Info size={16}/>清理普通网页缓存后，下次访问网站时可能需要重新下载图片和脚本。此规则保留登录信息、书签、密码、浏览历史和下载文件。</p>
      {report.warnings?.length > 0 && <ul className="qc-warnings">{report.warnings.map((warning, index) => <li key={index}>{warning}</li>)}</ul>}
      <section id="qc-results" className="qc-results"><header><h2>按浏览器和配置查看</h2><p>所有大小均来自体检时的文件。执行时会重新核验实际范围。</p></header>
        <div className="qc-filters"><label><Search size={16}/><input value={query} onChange={event => setQuery(event.target.value)} placeholder="搜索文件名、配置或路径" aria-label="搜索缓存文件名、配置或路径"/></label>
          <select value={browser} onChange={event => setBrowser(event.target.value)} aria-label="筛选浏览器"><option value="all">全部浏览器</option><option value="edge">Microsoft Edge</option><option value="chrome">Google Chrome</option></select></div>
        {groups.map(({ group, files }, index) => <GroupDetails key={`${group.browser}|${group.profile}|${group.ruleId}|${index}`} group={group} files={files} search={term.trim()}/>)}
        {groups.length === 0 && <div className="qc-no-match"><h3>{report.groups.length ? '没有匹配的结果' : '没有可展示的浏览器配置'}</h3>{report.groups.length > 0 && <button className="text-button" onClick={() => {setQuery(''); setBrowser('all');}}>清空筛选</button>}</div>}
      </section>
      <section className="qc-next"><CheckCircle2 size={20}/><div><h2>{browsers.length ? '在本机核验并确认' : '下一步'}</h2>
        {browsers.length > 0 ? <><p>选择要处理的浏览器，关闭它，在包含 run.py 的运行目录重新生成清理计划。请让智能体先展示该计划的范围、文件数量和影响，核对后再依据计划编号在本机确认。此网页和 JSON 快照仅用于查看。</p>
          {browsers.map(name => <CopyText key={name} value={`python run.py cleanup preview --browser ${name}`} label={`复制 ${browserName(name)} 本地计划预览命令`}/>)}</> : <p>根据上方状态采用浏览器自带的管理功能，或关闭浏览器后运行 <code>python run.py quick</code> 重新体检。</p>}
      </div></section>
    </div>
  </main>;
}
