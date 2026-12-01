import { useEffect, useRef, useState } from 'react';
import { FileText, LoaderCircle } from 'lucide-react';
import { HR, request } from './api';
import './employee-work.css';
import './pdf-rag.css';

export interface UploadedPdf {
  id: string;
  name: string;
  status: 'queued' | 'extracting' | 'chunking' | 'embedding' | 'ready' | 'needs_review' | 'error';
  stage: string;
  pages: number;
  source_count: number;
  window_count: number;
  completed: number;
  review_count: number;
  error: string;
  access_scope: 'SELF';
  source_file_sha256: string;
  model: string;
  dimension: number;
}

function checkedPdf(value: UploadedPdf): UploadedPdf {
  if (!value || !/^[a-f0-9]{32}$/.test(value.id) || value.access_scope !== 'SELF'
      || !['queued','extracting','chunking','embedding','ready','needs_review','error'].includes(value.status)
      || typeof value.name !== 'string' || !value.name || typeof value.stage !== 'string'
      || !/^[a-f0-9]{64}$/.test(value.source_file_sha256) || value.model !== 'BAAI/bge-m3' || value.dimension !== 1024
      || ![value.pages,value.source_count,value.window_count,value.completed].every(n => Number.isSafeInteger(n) && n >= 0)
      || value.completed > value.window_count || (value.status === 'ready' && (!value.source_count || !value.pages)))
    throw new Error('업로드 PDF의 처리 상태를 확인하지 못했어요.');
  return value;
}

export function PdfRagUpload({ ready }: { ready: (value: UploadedPdf) => void }) {
  const [items, setItems] = useState<UploadedPdf[]>([]);
  const [current, setCurrent] = useState<UploadedPdf | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const controller = useRef<AbortController | null>(null);
  useEffect(() => {
    const load = new AbortController();
    void request<{items:UploadedPdf[]}>(HR+'/documents','GET',undefined,load.signal)
      .then(value => setItems(value.items.map(checkedPdf))).catch(reason => {
        if (!load.signal.aborted) setError(reason.message);
      });
    return () => { load.abort(); controller.current?.abort(); };
  }, []);
  useEffect(() => {
    if (!current || !['queued','extracting','chunking','embedding'].includes(current.status)) return;
    const polling = new AbortController();
    const timer = window.setTimeout(() => {
      void request<UploadedPdf>(HR+'/documents/'+current.id,'GET',undefined,polling.signal)
        .then(value => setCurrent(checkedPdf(value))).catch(reason => {
          if (!polling.signal.aborted) { setError(reason.message); setBusy(false); }
        });
    }, 1200);
    return () => { window.clearTimeout(timer); polling.abort(); };
  }, [current]);
  useEffect(() => {
    if (!current || ['queued','extracting','chunking','embedding'].includes(current.status)) return;
    setBusy(false);
    setItems(previous => [current, ...previous.filter(item => item.id !== current.id)]);
  }, [current]);
  async function upload(file: File | null) {
    if (!file || busy) return;
    if (!file.name.toLowerCase().endsWith('.pdf') || file.size > 5 * 1024 * 1024) {
      setError('PDF 파일을 5MB 이하로 올려 주세요.'); return;
    }
    const active = new AbortController(); controller.current = active;
    setBusy(true); setError(''); setCurrent(null);
    const form = new FormData(); form.set('file',file);
    try { setCurrent(checkedPdf(await request<UploadedPdf>(HR+'/documents','POST',form,active.signal))); }
    catch (reason) { if (!active.signal.aborted) { setError(reason instanceof Error ? reason.message : 'PDF 업로드에 실패했어요.'); setBusy(false); } }
  }
  async function retry(value: UploadedPdf) {
    const active = new AbortController(); controller.current=active;
    setBusy(true); setError('');
    try { setCurrent(checkedPdf(await request<UploadedPdf>(HR+'/documents/'+value.id+'/retry','POST',undefined,active.signal))); }
    catch (reason) { if (!active.signal.aborted) { setError(reason instanceof Error ? reason.message : 'PDF를 다시 처리하지 못했어요.'); setBusy(false); } }
  }
  return <section className="employee-work-dialog" aria-label="PDF 규정 등록">
    <p>PDF를 올리면 본문·OCR 추출, 조문·페이지 청킹, 임베딩과 검색 색인을 자동으로 진행합니다.</p>
    <label>RAG에 연결할 PDF<input type="file" accept=".pdf,application/pdf" disabled={busy}
      onChange={event => { void upload(event.target.files?.[0] ?? null); event.target.value=''; }} /></label>
    <small>본인 계정에서만 조회합니다. PDF 5MB·20쪽 이하, 스캔 PDF는 4쪽까지 지원합니다.</small>
    {current && <div className="employee-work-readiness" role="status" aria-live="polite">
      <strong>{current.name}</strong>
      <p>{busy && <LoaderCircle size={15} />} {current.stage}
        {current.status === 'embedding' && ` (${current.completed}/${current.window_count})`}</p>
      {current.status === 'ready' && <>
        <p>{current.pages}쪽 · 본문 {current.source_count}개 · 검색 조각 {current.window_count}개를 연결했습니다.</p>
        {current.review_count > 0 && <p>표·서식·부칙 {current.review_count}개 구간은 추가 검토 대상으로 보류했습니다.</p>}
        <button type="button" className="employee-work-button employee-work-primary" onClick={() => ready(current)}>이 PDF로 질문하기</button>
      </>}
      {current.error && <p className="employee-work-error">{current.error}</p>}
      {['error','needs_review'].includes(current.status) && <button type="button" className="employee-work-button" disabled={busy} onClick={() => void retry(current)}>다시 처리</button>}
    </div>}
    {error && <p role="alert" className="employee-work-error">{error}</p>}
    {!!items.length && <div><h3>내가 등록한 PDF</h3>{items.filter(item => item.id !== current?.id).map(item =>
      <div key={item.id} className="employee-work-actions"><FileText size={16}/><span>{item.name} · {item.stage}</span>
        {item.status === 'ready' ? <button type="button" className="employee-work-button" disabled={busy} onClick={() => ready(item)}>이 PDF로 질문하기</button>
          : <button type="button" className="employee-work-button" disabled={busy} onClick={() => setCurrent(item)}>처리 상태 보기</button>}
      </div>)}</div>}
  </section>;
}
