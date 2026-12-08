import React, { useDeferredValue, useEffect, useMemo, useRef, useState } from 'react';
import {
  AppWindow, ArrowRight, ChevronDown, ClipboardList, Clock3, Code2, Database, Download, Files,
  Folder, FolderSearch, Globe2, HardDrive, Layers3, LockKeyhole, MessageSquare, Monitor,
  Search, ShieldCheck, TriangleAlert, X,
} from 'lucide-react';
import { applyCareIgnores, buildCareChecklist, careActions, careCategories, collectCareAttachments,
  duplicateMembers, filterCareFindings, maxDuplicateTargets, recommendedCareIds, summarizeCare } from './care-report-model.js';
import { AttachmentRecords, HistoryRecords, IgnoreRecords, RuleEvidence } from './CareRecords.jsx';
import { browserName } from './browser-cleanup-model.js';
import { BrowserInstructions, CopyText } from './BrowserCleanupReport.jsx';
import SnapshotActions, { downloadReportJson } from './SnapshotActions.jsx';
import { dateLabel, formatBytes } from './ui-model.js';
import './care-report.css';

const categoryIcons = { browser: Globe2, system: Monitor, software: AppWindow, development: Code2, chat: MessageSquare, personal: Folder };
const previewCommands = { edge: 'python run.py cleanup preview --browser edge', chrome: 'python run.py cleanup preview --browser chrome' };
const actionNames = Object.keys(careActions);
const number = value => value.toLocaleString('zh-CN');
const logicalSize = bytes => bytes === null ? '未测量' : formatBytes(bytes);
const basename = path => path.split(/[\\/]/).at(-1) || path;

function elapsedTime(ms) {
  if (ms < 1000) return '少于 1 秒';
  if (ms < 60000) return number(Math.floor(ms / 1000)) + ' 秒';
  return number(Math.floor(ms / 60000)) + ' 分 ' + number(Math.floor(ms % 60000 / 1000)) + ' 秒';
}

function DailyOverview({ summary, count, onFilter }) {
  const measured = summary.counts.preview - summary.unknownEstimates;
  return <section className="care-overview" aria-label="体检摘要">
    <div className="care-estimate">
      <h2><HardDrive size={18}/>可复核释放估算</h2>
      <strong>{summary.estimate === null ? '未估算' : formatBytes(summary.estimate)}</strong>
      <p>{number(measured)} 项有分配空间估算{summary.unknownEstimates > 0 && '，另有 ' + number(summary.unknownEstimates) + ' 项未测量'}。</p>
      {summary.counts.preview > 0 && <button type="button" onClick={() => onFilter('preview')}>查看预览范围<ArrowRight size={15}/></button>}
    </div>
    <div className="care-breakdown">
      <div className="care-breakdown-heading"><h2>检查位置</h2><span>纳入 <b>{number(count - summary.ignoredCount)}</b> 项
        {summary.ignoredCount > 0 && <button className="text-button care-ignore-link" onClick={()=>onFilter('ignored')}>已忽略 {summary.ignoredCount} 项</button>}</span></div>
      <div className="care-meter" aria-hidden="true">{actionNames.filter(action => summary.counts[action] > 0).map(action =>
        <i key={action} className={'care-color-' + action} style={{flexGrow: summary.counts[action]}}/>)}</div>
      <div className="care-mix">{actionNames.map(action =>
        <button key={action} type="button" onClick={() => onFilter(action)} aria-label={'查看' + careActions[action] + '项目'}>
          <i className={'care-color-' + action}/><span>{careActions[action]}</span><strong>{number(summary.counts[action])}</strong>
        </button>)}</div>
    </div>
  </section>;
}

function DuplicateOverview({ result }) {
  return <section className="care-overview care-dup-overview" aria-label="重复文件检查摘要">
    <div className="care-estimate"><h2><Files size={18}/>内容相同的文件组</h2>
      <strong>{number(result.groups.length)}<small> 组</small></strong>
      <p>按主数据流的完整 SHA-256 哈希值比对。</p>
    </div>
    <div className="care-dup-scope"><h2>本次检查目录</h2><code>{result.root}</code>
      <div><span>完成哈希核对 <b>{number(result.filesChecked)} 个文件</b></span><span>哈希读取量 <b>{formatBytes(result.bytesHashed)}</b></span></div>
    </div>
  </section>;
}

function Coverage({ report, partialCount }) {
  const warnings = [...new Set([...report.warnings, ...(report.duplicates?.warnings || [])])];
  if (!warnings.length && !partialCount && !report.duplicates?.partial) return null;
  const status = [];
  if (partialCount) status.push(number(partialCount) + ' 个位置部分可读');
  if (report.duplicates?.partial) status.push('目录比对有遗漏');
  if (warnings.length) status.push(number(warnings.length) + ' 条说明');
  return <details className="care-coverage">
    <summary><TriangleAlert size={16}/><strong>检查范围与遗漏</strong><span>{status.join(' · ')}</span><ChevronDown size={15}/></summary>
    <div><p>大小只覆盖本次读取的文件。加密、离线占位、权限限制或检查预算可能使部分位置保持未知。</p>
      {warnings.length > 0 && <ul>{warnings.map(warning => <li key={warning}>{warning}</li>)}</ul>}
    </div>
  </details>;
}

function Finding({ item, selected, onToggle, ruleVersion }) {
  const Icon = categoryIcons[item.category];
  const [limit, setLimit] = useState(10);
  return <details className="care-finding">
    <summary>
      <span className={'care-item-icon care-icon-' + item.category}><Icon size={19}/></span>
      <span className="care-identity">
        <small><span>{careCategories[item.category]}</span><span className={'care-badge care-badge-' + (item.ignored ? 'keep' : item.action)}>{item.ignored ? '已忽略' : careActions[item.action]}</span></small>
        <strong>{item.title}{item.profile && !item.title.includes(item.profile) && <span className="care-profile">{item.profile}</span>}</strong>
        <code title={item.path}>{item.path}</code>
      </span>
      <span className="care-size"><b>{logicalSize(item.logicalBytes)}</b><small>{item.partial ? '已读部分' : '逻辑大小'}</small></span>
      <ChevronDown className="care-chevron" size={16}/>
    </summary>
    <div className="care-detail">
      <dl className="care-facts">
        <div><dt>{item.id === 'system-recycle-bin' ? '回收站项目' : '文件数'}</dt><dd>{number(item.count)} {item.id === 'system-recycle-bin' ? '项' : '个'}{item.partial && '（已记录）'}</dd></div>
        <div><dt>逻辑大小</dt><dd>{logicalSize(item.logicalBytes)}{item.partial && item.logicalBytes !== null && '（已读部分）'}</dd></div>
        {!item.ignored && item.action === 'preview' && <div><dt>释放估算</dt><dd>{item.estimatedBytes === null ? '未估算' : formatBytes(item.estimatedBytes)}</dd></div>}
      </dl>
      <h4>检查位置</h4><CopyText value={item.path} label={'复制 ' + item.title + ' 路径'}/>
      {item.reason && <><h4>判断依据</h4><p>{item.reason}</p></>}
      <RuleEvidence item={item} reportVersion={ruleVersion}/>
      {item.samples.length > 0 && <><h4>文件样本</h4><ul className="care-samples">{item.samples.slice(0, limit).map((sample, index) =>
        <li key={index}><div><code>{sample.relativePath ?? sample.path}</code>{sample.modifiedAt && <small>{dateLabel(sample.modifiedAt)}</small>}</div><span>{formatBytes(sample.bytes)}</span></li>)}</ul>
        {item.samples.length > limit && <button type="button" className="text-button" onClick={() => setLimit(limit + 20)}>显示更多样本</button>}</>}
      <h4>{item.ignored ? '忽略设置' : item.action === 'keep' ? '保留建议' : '如何复核'}</h4>
      {item.ignored ? <p>本次规则或目录已被忽略。可在「更多工具.cmd → 忽略设置与历史」核对或撤销。</p> : item.guidance && <p>{item.guidance}</p>}
      {!item.ignored && item.action === 'preview' && item.browser && <div className="care-native"><strong>在本机生成新的 {browserName(item.browser)} 预览</strong>
        <p>关闭浏览器，在「开始体检.cmd」的本次会话中选中对应项目，查看新的文件清单。已安装 Python 的环境也可在工具目录运行下方命令。</p>
        <CopyText value={previewCommands[item.browser]} label={'复制 ' + browserName(item.browser) + ' 预览命令'}/>
      </div>}
      {!item.ignored && item.action === 'native' && item.browser && <BrowserInstructions browser={item.browser}/>}
      {!item.ignored && item.action === 'native' && item.category === 'system' && item.id !== 'system-recycle-bin' && <div className="care-native">
        <strong>Windows 存储设置</strong><p>从「更多工具.cmd」打开 Windows 存储设置，或前往「设置 → 系统 → 存储 → 临时文件」。逐项查看说明，尤其留意「下载」中的个人文件。</p>
      </div>}
      {!item.ignored && item.ruleId === 'pip-wheel-package' && <div className="care-native"><strong>按包核验 wheel 缓存</strong>
        <p>在「更多工具.cmd → pip wheel 缓存」选择实际 Python 环境和完整包名，预览该环境中命中的所有 wheel。HTTP 缓存由独立规则展示。</p></div>}
      {!item.ignored && item.category === 'personal' && item.action === 'review' && /(?:^|[\\/])downloads(?:[\\/]|$)/i.test(item.path) &&
        <div className="care-native"><strong>下载文件跨盘复制</strong><p>在「更多工具.cmd → 重复文件整理与跨盘搬家」核对文件、目标盘余量和同名冲突。复制并校验后先在资源管理器查看目标副本，原件去留另行确认。中断后可在「恢复与继续」查看进度。</p></div>}
      <div className="care-detail-foot">{item.action === 'keep' || item.ignored ? <span className="care-protected"><LockKeyhole size={15}/>{item.ignored ? '已排除在本次审核之外' : '此项已标记保留'}</span> :
        <label className="care-check"><input type="checkbox" aria-label={'加入审核清单 ' + item.title} checked={selected} onChange={onToggle}/>
          {selected ? '已加入审核清单' : '加入审核清单'}</label>}
        {selected && <a href="#care-checklist">查看清单<ArrowRight size={13}/></a>}
      </div>
    </div>
  </details>;
}

function DuplicateGroup({ group, selected, onToggle, ignored, draft, onDraft, index, root }) {
  const [limit, setLimit] = useState(12);
  const [open,setOpen] = useState(false);
  const name = basename(group.paths[0]);
  const members = useMemo(()=>open ? duplicateMembers(group,ignored,root) : [],[group,ignored,root,open]);
  function chooseKeeper(path) {
    onDraft({keeper:path,selectedPaths:(draft?.selectedPaths || []).filter(other=>other !== path)});
  }
  function chooseTarget(path,checked) {
    const selectedPaths = new Set(draft?.selectedPaths || []);
    if (checked) selectedPaths.add(path);
    else selectedPaths.delete(path);
    onDraft({keeper:draft.keeper,selectedPaths:[...selectedPaths]});
  }
  return <details className="care-finding" onToggle={event=>setOpen(event.currentTarget.open)}>
    <summary><span className="care-item-icon"><Files size={19}/></span>
      <span className="care-identity"><small>{number(group.paths.length)} 个独立文件</small><strong>{name}</strong></span>
      <span className="care-size"><b>{formatBytes(group.bytes)}</b><small>每份逻辑大小</small></span><ChevronDown className="care-chevron" size={16}/>
    </summary>
    {open && <div className="care-detail"><h4>组内全部位置</h4>
      {!!group.files?.length && <p>先标记一份明确保留的文件，再逐份选择要在本机复核的副本。每次最多可选 {maxDuplicateTargets} 份。</p>}
      <ul className="care-dupe-paths">{members.slice(0, limit).map(file => <li key={file.path}>
        <CopyText value={file.path} label={'复制路径 ' + file.path}/>
        {file.hasEvidence && <div className="care-dupe-controls"><small>{formatBytes(file.bytes)} · {file.modifiedAt ? dateLabel(file.modifiedAt) : '修改时间未记录'}</small>
          <label><input type="radio" name={'care-keeper-'+index} aria-label={'保留副本 '+file.path} disabled={!file.canKeep} checked={draft?.keeper === file.path} onChange={()=>chooseKeeper(file.path)}/>保留此份</label>
          {file.protected ? <span className="care-protected" title={file.protectionReason}><LockKeyhole size={13}/>{file.protectionReason || '受保护'}</span> :
            <label><input type="checkbox" aria-label={'复核副本 '+file.path} disabled={!draft?.keeper || draft.keeper === file.path ||
              (draft.selectedPaths.length >= maxDuplicateTargets && !draft.selectedPaths.includes(file.path))}
              checked={draft?.selectedPaths.includes(file.path) || false} onChange={event=>chooseTarget(file.path,event.target.checked)}/>复核送入回收站</label>}
        </div>}
      </li>)}</ul>
      {group.paths.length > limit && <button type="button" className="text-button" onClick={() => setLimit(limit + 24)}>显示更多位置（还有 {number(group.paths.length - limit)} 个）</button>}
      {group.fullDigest && <details className="care-rule-evidence"><summary>完整 SHA-256<ChevronDown size={13}/></summary><code>{group.fullDigest}</code></details>}
      <p>同卷送入回收站的即时释放量为 0 B。本机预览会重新核验保留副本和所选文件。要恢复时，先在 Windows 回收站还原，再到「文件整理 → 恢复与继续」按整理编号将文件复位到原位置。</p>
      <div className="care-detail-foot"><label className="care-check">
        <input type="checkbox" aria-label={'加入重复组审核清单 ' + name} checked={selected} onChange={onToggle}/>
        {selected ? '已加入审核清单' : '整组加入审核清单'}</label>
        {selected && <a href="#care-checklist">查看清单<ArrowRight size={13}/></a>}
      </div>
    </div>}
  </details>;
}

function DuplicateResults({ result, selected, onToggle, showScope, ignored, drafts, changeDraft }) {
  const [query, setQuery] = useState('');
  const [limit, setLimit] = useState(24);
  const term = useDeferredValue(query).trim().toLowerCase();
  const groups = useMemo(() => result.groups.map((group, index) => ({group, index}))
    .filter(({group}) => !term || group.paths.some(path => path.toLowerCase().includes(term)))
    .sort((a, b) => b.group.bytes - a.group.bytes), [result, term]);
  return <section className="care-results" aria-label="重复文件组">
    <div className="care-section-heading"><h2>重复文件组</h2><span>按每份大小降序</span></div>
    {showScope && <p className="care-explanation">本次比对目录 <code>{result.root}</code>，{number(result.filesChecked)} 个文件完成哈希核对。</p>}
    <p className="care-explanation">每组列出主数据流内容相同的独立文件。硬链接按同一文件核对，其他数据流与权限需另行检查。</p>
    {result.groups.length > 0 && <label className="care-search"><Search size={16}/>
      <input aria-label="搜索重复文件路径" placeholder="搜索重复文件的名称或路径" value={query} onChange={event => {setQuery(event.target.value); setLimit(24);}}/></label>}
    <div className="care-rows">{groups.slice(0, limit).map(({group, index}) =>
      <DuplicateGroup key={index} index={index} group={group} selected={selected.has(index)} onToggle={() => onToggle(index)}
        ignored={ignored} root={result.root} draft={drafts.get(index)} onDraft={value=>changeDraft(index,value)}/>)}</div>
    {groups.length > limit && <button type="button" className="care-more" onClick={() => setLimit(limit + 24)}>再显示 24 组</button>}
    {!groups.length && <div className="care-empty"><Files size={23}/><strong>{query ? '没有匹配的文件组' : '在已比对的文件中未发现相同内容'}</strong>
      {query ? <button type="button" className="text-button" onClick={() => setQuery('')}>清空搜索</button> :
        result.partial && <p>部分文件未能完成比对，可在「检查范围与遗漏」查看原因。</p>}</div>}
  </section>;
}

function Checklist({ snapshot, findings, selected, selectedGroups, drafts, recommendations, selectRecommended, toggleFinding, toggleGroup }) {
  const [lastExport, setLastExport] = useState(null);
  const report = snapshot.careReport;
  const chosen = findings.filter(item => item.action !== 'keep' && !item.ignored && selected.has(item.id));
  const groups = report.duplicates?.groups || [];
  const chosenGroups = [...selectedGroups].filter(index => groups[index]);
  const count = chosen.length + chosenGroups.length;
  function exportList() {
    downloadReportJson(buildCareChecklist(snapshot, selected, selectedGroups, drafts), 'liubai-care-review.json');
    setLastExport({selected, selectedGroups, drafts});
  }
  return <section id="care-checklist" className="care-side-card care-checklist" aria-label="本次审核清单" tabIndex={-1}>
    <header><ClipboardList size={18}/><h2>审核清单</h2><b>{number(count)}</b></header>
    {recommendations.length > 0 && <button type="button" className="btn btn-secondary care-select-recommended"
      aria-label="选中已核验推荐项" disabled={recommendations.every(id=>selected.has(id))} onClick={selectRecommended}>
      {recommendations.every(id=>selected.has(id)) ? '已选中全部推荐项' : '选中已核验推荐项'}（{recommendations.length}）</button>}
    {count > 0 ? <ul>{chosen.map(item => <li key={'finding-' + item.id}>
      <span>{item.title}</span><button className="icon-button" type="button" aria-label={'移出清单 ' + item.title} onClick={() => toggleFinding(item.id)}><X size={14}/></button></li>)}
      {chosenGroups.map(index => <li key={'group-' + index}><span>{basename(groups[index].paths[0])} <small>· {drafts.get(index)?.selectedPaths.length ? drafts.get(index).selectedPaths.length+' 份待核对' : '整组'}</small></span>
        <button type="button" className="icon-button" aria-label={'移出重复组 ' + basename(groups[index].paths[0])} onClick={() => toggleGroup(index)}><X size={14}/></button></li>)}</ul> :
      <p>人工复核项可展开后逐项勾选。保留项和已忽略位置会自动排除。</p>}
    <button type="button" className="btn btn-primary" disabled={!count} onClick={exportList}><Download size={15}/>导出审核清单</button>
    <small>JSON 包含本次快照时间、路径和所选证据。可交给智能体复核，或在本次体检中导入旧清单，按当前文件重新生成预览。</small>
    {lastExport?.selected === selected && lastExport.selectedGroups === selectedGroups && lastExport.drafts === drafts && <small role="status">已生成审核清单文件。</small>}
  </section>;
}

function DuplicateGuide() {
  return <section className="care-side-card care-dup-guide"><header><FolderSearch size={18}/><h2>在本机继续</h2></header>
    <p>切回本次体检窗口，或双击「开始体检.cmd」。按 R 预览推荐项，输入编号复核单项，确认后按 H 查看回执，按 S 复查刚处理的类别。</p>
    <details><summary>指定目录查重与跨盘搬家<ChevronDown size={14}/></summary>
      <p>从「更多工具.cmd」选择文件夹查找重复文件。进入「重复文件整理与跨盘搬家」可复核副本、复制下载文件，或从「恢复与继续」查看中断的操作。</p></details>
    <details><summary>命令行入口<ChevronDown size={14}/></summary>
      <p>已安装 Python 的环境可在工具目录运行下方命令查看帮助。使用 <code>care --duplicates</code> 时，请将选定目录的绝对路径作为单独参数传入。</p>
      <CopyText value="python run.py care --help" label="复制体检帮助命令"/>
    </details>
  </section>;
}

function toggleSet(setter, key) {
  setter(previous => {
    const next = new Set(previous);
    if (next.has(key)) next.delete(key);
    else next.add(key);
    return next;
  });
}

export default function CareReport({ snapshot, onImport }) {
  const report = snapshot.careReport;
  const duplicateOnly = report.duplicates !== null && report.findings.length === 0;
  const scanLabel = duplicateOnly ? '重复文件专项' : report.category ? careCategories[report.category] + '专项' : '日常体检';
  useEffect(() => {
    const previous = document.title;
    document.title = '留白 · 清理中心';
    return () => { document.title = previous; };
  }, []);
  const [query, setQuery] = useState('');
  const [category, setCategory] = useState('all');
  const [action, setAction] = useState('all');
  const [sort, setSort] = useState('priority');
  const [limit, setLimit] = useState(24);
  const [selected, setSelected] = useState(() => new Set());
  const [reviewGroups, setReviewGroups] = useState(() => new Set());
  const [drafts,setDrafts] = useState(()=>new Map());
  const [view,setView] = useState(duplicateOnly ? 'duplicates' : 'findings');
  const listRef = useRef(null);
  const term = useDeferredValue(query);
  const findings = useMemo(()=>applyCareIgnores(report.findings,report.ignored),[report]);
  const summary = useMemo(() => summarizeCare(findings), [findings]);
  const recommendations = useMemo(()=>recommendedCareIds(findings),[findings]);
  const attachments = useMemo(()=>collectCareAttachments(findings),[findings]);
  const rows = useMemo(() => filterCareFindings(findings, { query: term, category, action, sort }), [findings, term, category, action, sort]);
  const selectedGroups = useMemo(()=>{
    const groups = new Set(reviewGroups);
    for (const [index,draft] of drafts) if (draft.selectedPaths.length) groups.add(index);
    return groups;
  },[reviewGroups,drafts]);
  const tabs = [
    !duplicateOnly && ['findings','体检项目'], attachments.scopes > 0 && ['attachments','聊天附件'],
    report.duplicates && ['duplicates','重复文件组'], report.history && ['history','处理历史'],
    report.ignored && ['ignored','忽略设置'],
  ].filter(Boolean);
  const toggleFinding = id => toggleSet(setSelected, id);
  function toggleGroup(index) {
    if (selectedGroups.has(index)) {
      setDrafts(previous=>{const next=new Map(previous);next.delete(index);return next;});
      setReviewGroups(previous=>{const next=new Set(previous);next.delete(index);return next;});
    } else {
      setReviewGroups(previous=>new Set(previous).add(index));
    }
  }
  const changeDraft = (index,value) => setDrafts(previous=>new Map(previous).set(index,value));
  function showAction(next) {
    setView('findings');
    setQuery(''); setCategory('all'); setAction(next); setLimit(24); setSort('priority');
    requestAnimationFrame(()=>{
      listRef.current?.focus({preventScroll:true});
      listRef.current?.scrollIntoView({block:'start'});
    });
  }
  return <main className="care-report">
    <div className="care-mast"><div className="care-mast-inner"><div className="care-brand">
      <span className="care-mark"><Database size={22}/></span><strong>留白</strong><i/><span>磁盘空间报告</span>
    </div><span className="care-local"><ShieldCheck size={15}/>离线只读快照</span></div></div>
    <div className="care-content">
      <header className="care-heading"><div><h1>清理中心</h1><p><span>{scanLabel}</span>
        <time dateTime={report.finishedAt}>{dateLabel(report.finishedAt)}</time><span><Clock3 size={13}/>耗时 {elapsedTime(report.elapsedMs)}</span>
        {report.ruleVersion && <span>规则 {report.ruleVersion}</span>}</p></div>
        <SnapshotActions snapshot={snapshot} onImport={onImport}/>
        <a href="#care-checklist" className="care-mobile-checklist"><ClipboardList size={14}/>
          {selected.size + selectedGroups.size ? '查看审核清单（'+(selected.size + selectedGroups.size)+'）' : '选择审核项目'}</a>
      </header>
      {duplicateOnly ? <DuplicateOverview result={report.duplicates}/> : <DailyOverview summary={summary} count={report.findings.length} onFilter={showAction}/>}
      <Coverage report={report} partialCount={summary.partialCount}/>
      <div className="care-columns"><div className="care-main-column">
        {tabs.length > 1 && <nav className="care-record-nav" aria-label="报告内容">{tabs.map(([id,title])=>
          <button type="button" key={id} aria-current={view===id ? 'page' : undefined} onClick={()=>setView(id)}>{title}</button>)}</nav>}
        {view === 'findings' && <section className="care-results" aria-label="体检项目">
          <div className="care-section-heading"><h2 tabIndex={-1} ref={listRef}>体检项目</h2><span aria-live="polite">显示 {number(rows.length)} / {number(report.findings.length)} 项</span></div>
          <p className="care-explanation">每项展示文件的逻辑大小。释放估算只计已核验预览范围，重叠位置单次计入，实际释放量需在本机复核。</p>
          <div className="care-filters">
            <label className="care-search"><Search size={16}/><input aria-label="搜索体检项目" placeholder="搜索名称、路径或文件样本" value={query} onChange={event => {setQuery(event.target.value); setLimit(24);}}/></label>
            <div className="care-selects">
              <select aria-label="项目分类" value={category} onChange={event => {setCategory(event.target.value); setLimit(24);}}>
                <option value="all">全部分类</option>{Object.entries(careCategories).map(([value, label]) => <option value={value} key={value}>{label}</option>)}</select>
              <select aria-label="处理方式" value={action} onChange={event => {setAction(event.target.value); setLimit(24);}}>
                <option value="all">全部处理方式</option>{actionNames.map(value => <option value={value} key={value}>{careActions[value]}</option>)}
                {summary.ignoredCount > 0 && <option value="ignored">已忽略</option>}</select>
              <select aria-label="项目排序" value={sort} onChange={event => {setSort(event.target.value); setLimit(24);}}>
                <option value="priority">建议优先级</option><option value="logical">逻辑大小优先</option><option value="name">按名称排序</option></select>
            </div>
          </div>
          <div className="care-rows">{rows.slice(0, limit).map(item =>
            <Finding item={item} key={item.id} ruleVersion={report.ruleVersion} selected={selected.has(item.id)} onToggle={() => toggleFinding(item.id)}/>)}</div>
          {rows.length > limit && <button type="button" className="care-more" onClick={() => setLimit(limit + 24)}>再显示 24 项</button>}
          {!rows.length && <div className="care-empty"><Search size={23}/><strong>{report.findings.length ? '没有匹配的体检项目' : '本次体检未收录项目'}</strong>
            {report.findings.length > 0 && <button type="button" className="text-button" onClick={() => showAction('all')}>清空筛选</button>}</div>}
        </section>}
        {view === 'attachments' && <AttachmentRecords collection={attachments}/>}
        {view === 'history' && <HistoryRecords entries={report.history}/>}
        {view === 'ignored' && <IgnoreRecords ignored={report.ignored}/>}
        {view === 'duplicates' && <DuplicateResults result={report.duplicates} selected={selectedGroups} onToggle={toggleGroup}
          showScope={!duplicateOnly} ignored={report.ignored} drafts={drafts} changeDraft={changeDraft}/>}
      </div>
        <aside className="care-sidebar">
          <Checklist snapshot={snapshot} findings={findings} selected={selected} selectedGroups={selectedGroups} drafts={drafts}
            recommendations={recommendations} selectRecommended={()=>setSelected(previous=>new Set([...previous,...recommendations]))}
            toggleFinding={toggleFinding} toggleGroup={toggleGroup}/>
          <DuplicateGuide/>
        </aside>
      </div>
      <footer className="care-footer"><Layers3 size={14}/><span>快照范围</span><code>{snapshot.scan.root}</code></footer>
    </div>
  </main>;
}
