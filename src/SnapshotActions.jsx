import React, { useRef, useState } from 'react';
import { Download, Upload } from 'lucide-react';
import { loadReportData } from './report-loader.js';
import { safeReportExport } from './report-model.js';

export function downloadReportJson(value, filename) {
  const blob = new Blob([JSON.stringify(safeReportExport(value), null, 2)], { type: 'application/json;charset=utf-8' });
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = filename;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1500);
}

export default function SnapshotActions({ snapshot, onImport }) {
  const fileRef = useRef(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  async function importFile(event) {
    const file = event.currentTarget.files?.[0];
    event.currentTarget.value = '';
    if (!file) return;
    setLoading(true);
    setError('');
    try {
      const data = await loadReportData(await file.text(), 'json', true);
      onImport(data);
    } catch (problem) {
      setError(problem.message || '无法读取所选快照。');
    } finally {
      setLoading(false);
    }
  }
  return <div className="snapshot-tools">
    <div>
      <button type="button" className="btn btn-secondary" disabled={loading} onClick={() => fileRef.current?.click()}>
        <Upload size={15}/>{loading ? '正在读取…' : '导入快照'}
      </button>
      <button type="button" className="btn btn-secondary" onClick={() => downloadReportJson(snapshot, 'liubai-snapshot.json')}>
        <Download size={15}/>导出快照
      </button>
      <input hidden ref={fileRef} type="file" accept=".json,application/json" aria-label="导入 JSON 快照" onChange={importFile}/>
    </div>
    {error && <p role="alert">导入失败。{error}</p>}
  </div>;
}
