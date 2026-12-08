import React, { useDeferredValue, useMemo, useState } from 'react';
import { ChevronDown, Clock3, Folder, History, LockKeyhole, Search } from 'lucide-react';
import { careCategories, filterCareAttachments, filterCareHistory, formatVolumeDelta } from './care-report-model.js';
import { CopyText } from './BrowserCleanupReport.jsx';
import { dateLabel, formatBytes } from './ui-model.js';

const names = {
  finished: '已完成', partial: '部分完成', skipped: '已跳过', cancelled: '已取消', failed: '失败',
  'opened-pending': '已打开，待复查', review: '已展示核对说明', rescanned: '已复查', deleted: '已处理',
  attempting: '处理中', 'group-stopped': '组已停止', recycled: '已送入回收站', restored: '已还原',
  'awaiting-restore': '等待还原', pending: '等待处理', staging: '准备中', recycling: '正在送入回收站',
};
const label = (map, key) => Object.hasOwn(map, key) ? map[key] : key;
const size = value => value == null ? '未测量' : formatBytes(value);
const updateStates = {pending:'待安装或更新中',current:'当前版本',older:'旧版本',rollback:'修复或回滚包',unverified:'待核验'};
const describe = value => Array.isArray(value) ? value.join('、') : value;

export function RuleEvidence({ item, reportVersion }) {
  const fields = [
    ['规则标识', item.ruleId], ['规则版本', item.ruleVersion || (item.ruleId && reportVersion)],
    ['适用版本', describe(item.supportedVersions)], ['识别依据', describe(item.evidence)],
    ['可能影响', describe(item.impact)], ['客户端布局', item.clientLayout], ['账号', item.account],
    ['已识别安装版本', item.installedVersion], ['更新状态', item.updateState && label(updateStates, item.updateState)],
  ].filter(([,value]) => value);
  if (!fields.length) return null;
  return <details className="care-rule-evidence"><summary>规则与适配依据<ChevronDown size={14}/></summary>
    <dl>{fields.map(([key, value]) => <div key={key}><dt>{key}</dt><dd>{value}</dd></div>)}</dl>
  </details>;
}

export function AttachmentRecords({ collection }) {
  const [query,setQuery] = useState('');
  const [min,setMin] = useState('');
  const [from,setFrom] = useState('');
  const [to,setTo] = useState('');
  const [sort,setSort] = useState('size');
  const [limit,setLimit] = useState(25);
  const term = useDeferredValue(query);
  const files = useMemo(() => filterCareAttachments(collection.files, {
    query: term, minBytes: Math.max(0, Number(min) || 0) * 1024 ** 2, from, to, sort,
  }), [collection, term, min, from, to, sort]);
  function reset() { setQuery(''); setMin(''); setFrom(''); setTo(''); setSort('size'); setLimit(25); }
  const invalidRange = from && to && from > to;
  return <section className="care-results" aria-label="附件明细">
    <div className="care-section-heading"><h2>聊天附件</h2><span aria-live="polite">{files.length} / {collection.files.length} 个文件</span></div>
    <p className="care-explanation">按账号核对收录的附件。日期按本机日历筛选，缺少修改时间的文件只在未限定日期时显示。</p>
    {collection.truncatedScopes > 0 && <p className="care-inline-note">{collection.truncatedScopes} 个位置仅收录了部分附件。</p>}
    <div className="care-record-filters"><label className="care-search"><Search size={16}/><input aria-label="搜索聊天附件" placeholder="搜索文件、账号或相对路径"
      value={query} onChange={e=>{setQuery(e.target.value); setLimit(25);}}/></label>
      <div className="care-record-controls">
        <label>最小大小（MiB）<input type="number" min="0" step="any" value={min} placeholder="0" onChange={e=>{setMin(e.target.value);setLimit(25);}}/></label>
        <label>起始日期<input type="date" value={from} onChange={e=>{setFrom(e.target.value);setLimit(25);}}/></label>
        <label>截止日期<input type="date" value={to} onChange={e=>{setTo(e.target.value);setLimit(25);}}/></label>
        <label>排序<select value={sort} onChange={e=>{setSort(e.target.value);setLimit(25);}}><option value="size">大小优先</option><option value="time">最近修改优先</option></select></label>
      </div>
    </div>
    {invalidRange && <p className="care-inline-note" role="alert">截止日期应为起始日期当天或之后。</p>}
    <ul className="care-attachments">{files.slice(0,limit).map((file,index)=>
      <li key={file.scope+'|'+file.path+'|'+index}><div><strong>{file.path}</strong>
        <small>{[file.layout || file.title,file.account].filter(Boolean).join(' · ')}</small>
        <details><summary>查看位置<ChevronDown size={12}/></summary>
          <div className="care-attachment-location"><span>检查目录</span><code>{file.scope}</code><span>相对路径</span><code>{file.relativePath || file.path}</code></div></details>
      </div><div><b>{formatBytes(file.bytes)}</b><small>{file.modifiedAt ? dateLabel(file.modifiedAt) : '修改时间未记录'}</small></div></li>)}</ul>
    {files.length > limit && <button type="button" className="care-more" onClick={()=>setLimit(limit+25)}>再显示 25 个附件</button>}
    {!files.length && <div className="care-empty"><Folder size={22}/><strong>{collection.files.length ? '没有匹配的附件' : '本次未收录附件明细'}</strong>
      {collection.files.length > 0 && <button type="button" className="text-button" onClick={reset}>清空附件筛选</button>}</div>}
    <p className="care-record-note"><LockKeyhole size={14}/>在对应账号的客户端空间管理中逐项查看附件和备份。</p>
  </section>;
}

function HistoryEntry({ entry }) {
  const [limit,setLimit] = useState(20);
  const [expanded,setExpanded] = useState(false);
  return <details className="care-history-row" onToggle={event=>setExpanded(event.currentTarget.open)}>
    <summary><span><small>{label(careCategories,entry.category)} · {dateLabel(entry.at)}</small><strong>{entry.title}</strong></span>
      <span className="care-history-status">{label(names,entry.status)}</span><ChevronDown size={15}/></summary>
    {expanded && <div className="care-detail"><p>{entry.reason}</p>
      {entry.status === 'opened-pending' && <p>系统或应用已接手。返回本次体检窗口按 S，复查刚处理的类别并核对原项目。</p>}
      {entry.scope && <p><strong>处理范围 </strong><code>{entry.scope}</code></p>}
      <dl className="care-history-metrics">
        <div><dt>工具已处理逻辑量</dt><dd>{size(entry.logicalBytes)}</dd></div>
        <div><dt>核验释放估算</dt><dd>{size(entry.estimatedBytes)}</dd></div>
        <div><dt>C 盘可用空间净变化</dt><dd>{formatVolumeDelta(entry.volumeFreeDeltaBytes)}</dd></div>
      </dl>
      <p>卷净变化取自前后两次可用空间读数，期间其他进程也可能读写磁盘。</p>
      {!!entry.items?.length && <><h4>逐项结果（收录 {entry.items.length} / {entry.totalItems ?? entry.items.length} 项）</h4><ul className="care-history-items">
        {entry.items.slice(0,limit).map((file,i)=><li key={i}><div><code>{file.path}</code><span>{label(names,file.status)} · {size(file.bytes)}</span></div>
          {file.reason && <p>{file.reason}</p>}</li>)}</ul>
        {entry.items.length > limit && <button type="button" className="text-button" onClick={()=>setLimit(limit+40)}>显示更多文件结果</button>}</>}
      {entry.resultPath && <><h4>本地结果文件</h4><CopyText value={entry.resultPath} label={'复制结果文件路径 '+entry.title}/></>}
      {entry.recoverable && <p className="care-inline-note">到「更多工具.cmd → 重复文件整理与跨盘搬家 → 恢复与继续」核对整理编号。文件若已送入回收站，先在 Windows 回收站还原，再回到此菜单将已还原的文件复位到原位置。</p>}
    </div>}
  </details>;
}

export function HistoryRecords({ entries }) {
  const [status,setStatus] = useState('all');
  const [query,setQuery] = useState('');
  const [limit,setLimit] = useState(18);
  const term = useDeferredValue(query);
  const matches = useMemo(()=>filterCareHistory(entries,{status,query:term}),[entries,status,term]);
  const statuses = [...new Set(entries.map(entry=>entry.status))];
  return <section className="care-results" aria-label="历史回执">
    <div className="care-section-heading"><h2>处理历史</h2><span aria-live="polite">{matches.length} / {entries.length} 条记录</span></div>
    <p className="care-explanation">展开回执查看处理范围、逐文件结果和 C 盘可用空间变化。</p>
    {entries.length > 0 && <div className="care-filters"><label className="care-search"><Search size={15}/>
      <input aria-label="搜索处理历史" placeholder="搜索时间、路径或处理原因" value={query} onChange={e=>{setQuery(e.target.value);setLimit(18);}}/></label>
      <div className="care-selects"><select aria-label="历史状态" value={status} onChange={e=>{setStatus(e.target.value);setLimit(18);}}>
        <option value="all">全部状态</option>{statuses.map(value=><option key={value} value={value}>{label(names,value)}</option>)}</select></div></div>}
    {matches.slice(0,limit).map((entry,index)=><HistoryEntry key={entry.id+'|'+entry.at+'|'+index} entry={entry}/>)}
    {matches.length > limit && <button type="button" className="care-more" onClick={()=>setLimit(limit+18)}>显示更多历史记录</button>}
    {!matches.length && <div className="care-empty"><History size={24}/><strong>{entries.length ? '没有匹配的回执' : '本次快照尚无历史记录'}</strong>
      {entries.length > 0 && <button type="button" className="text-button" onClick={()=>{setStatus('all');setQuery('');}}>清空历史筛选</button>}</div>}
  </section>;
}

export function IgnoreRecords({ ignored }) {
  const [limit,setLimit] = useState(24);
  return <section className="care-results" aria-label="生效的忽略规则">
    <div className="care-section-heading"><h2>忽略设置</h2><span>{ignored.length} 条规则</span></div>
    <p className="care-explanation">在「开始体检.cmd → 本次体检」选择要忽略的规则或目录，也可从「更多工具.cmd → 忽略设置与历史」撤销。重新体检后，这里的清单会反映新的设置。</p>
    <ul className="care-ignores">{ignored.slice(0,limit).map(rule=><li key={rule.id}><LockKeyhole size={16}/><div>
      <strong>{rule.path ? '保护目录' : '忽略规则'}</strong><code>{rule.path || rule.ruleId}</code>
      <small><Clock3 size={12}/>{dateLabel(rule.createdAt)}</small></div></li>)}</ul>
    {ignored.length > limit && <button type="button" className="care-more" onClick={()=>setLimit(limit+24)}>显示更多忽略规则</button>}
    {!ignored.length && <div className="care-empty"><LockKeyhole size={23}/><strong>本次快照没有生效的忽略规则</strong></div>}
  </section>;
}
