import { useEffect, useRef, useState } from 'react';
import { ArrowLeft, ArrowUpRight, ChevronRight, FileText, Mic, Search, Square } from 'lucide-react';
import { request } from './api';
import { WorkspaceDialog } from './HrWorkspaceShell';
import { checkedWorkReply, WORK, type WorkCatalog, type WorkPurpose, type WorkReply } from './employeeWork';
import { FORM_TEXT_LIMIT, prepareFormDraft, type FormDraftResult } from './formDraft';
import './work-directory.css';
import { PdfRagUpload, type UploadedPdf } from './PdfRag';

const PURPOSES: Record<WorkPurpose, string> = {
  rag_document: 'PDF 등록·내용 질문',
  form_draft: '파일로 양식 작성',
  ocr: '서류 OCR·개인정보 마스킹', contract: '근로계약과 참고 규정 비교',
  allowance: '수당 증빙 확인', tax: '연말정산 서류 점검', benefit: '복리후생 증빙 확인', expense: '출장비 증빙 확인', leave: '휴가 증빙 확인',
  minutes: '회의록', meeting_report: '회의 결과보고서', work_report: '업무 보고서',
};
const REPORTS = new Set<WorkPurpose>(['minutes', 'meeting_report', 'work_report']);
const TEXT_FILES = '.txt,.docx,.pdf,.json,.png,.jpg,.jpeg,.bmp';
const AUDIO_FILES = '.wav,.mp3,.m4a,.mp4,.webm,.ogg,.flac,.mpeg,.mpga';
const AUDIO_EXT = /\.(wav|mp3|m4a|mp4|webm|ogg|flac|mpeg|mpga)$/i;

export function EmployeeWorkCatalog({ close, fill, chooseTemplate, startOnForms, disabled = false }: {
  close?: () => void; fill: (value: string) => void; chooseTemplate: (id: string) => Promise<void>; startOnForms: boolean; disabled?: boolean;
}) {
  const [value, setValue] = useState<WorkCatalog | null>(null);
  const [mode, setMode] = useState(startOnForms ? 'forms' : 'examples');
  const [domain, setDomain] = useState('');
  const [query, setQuery] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    const controller = new AbortController();
    void request<WorkCatalog>(WORK + '/catalog', 'GET', undefined, controller.signal)
      .then(setValue).catch(reason => { if (!controller.signal.aborted) setError(reason.message); });
    return () => controller.abort();
  }, []);
  const selected = value?.domains.find(item => item.id === domain);
  const normalize = (text: string) => text.toLocaleLowerCase().replace(/\s/g, '');
  const search = normalize(query.trim());
  const match = (text: string) => !search || normalize(text).includes(search);
  async function openTemplate(id: string) {
    setBusy(true);
    setError('');
    try { await chooseTemplate(id); }
    catch (reason) { setError(reason instanceof Error ? reason.message : '양식을 열지 못했어요.'); }
    finally { setBusy(false); }
  }
  const content = <section className="hr-work-directory" aria-label="인사 업무 모음">
    <label className="hr-directory-search"><Search size={17} aria-hidden="true"/>
      <input type="search" value={query} placeholder="업무·양식 검색" aria-label="업무·양식 검색"
        onChange={event=>setQuery(event.target.value)} /></label>
    {value && <>
      {!selected && !search && <div className="hr-directory-domains" aria-label="업무 분류">
        {value.domains.map(item=><button type="button" key={item.id} onClick={()=>setDomain(item.id)}>
          <strong>{item.title}</strong><ChevronRight size={17} aria-hidden="true"/>
        </button>)}
      </div>}
      {(selected || search) && <>
        <div className="hr-directory-heading">
          <button type="button" onClick={()=>{setDomain('');setQuery('');}}><ArrowLeft size={16}/>전체 업무</button>
          <strong>{search ? '검색 결과' : selected?.title}</strong>
        </div>
        {!search && <div className="employee-work-actions" aria-label="업무 보기 선택">
          <button className="employee-work-button" type="button" aria-pressed={mode === 'examples'} onClick={()=>setMode('examples')}>업무 시작</button>
          <button className="employee-work-button" type="button" aria-pressed={mode === 'forms'} onClick={()=>setMode('forms')}>작성 양식</button>
        </div>}
        {value.domains.filter(group=>search || group.id===domain).map(group=>{
          const groupMatches = !!search && match(group.title);
          const actions = (value.workspace_actions?.[group.id] ?? []).filter(item=>groupMatches || match(item.title+' '+item.question));
          const forms = value.templates.filter(form=>form.domain===group.id && (groupMatches || match(form.title)));
          const examples = group.examples.filter(text=>(groupMatches || match(text)) && !actions.some(action=>action.question===text));
          const showTasks = !!search || mode==='examples';
          const showForms = !!search || mode==='forms';
          if (!actions.length && !forms.length && !examples.length) return null;
          return <section className="hr-directory-group" key={group.id} aria-label={group.title}>
            {search && <h4>{group.title}</h4>}
            {showTasks && <div className="hr-directory-actions">
              {actions.map(action=><button key={action.question} type="button" disabled={disabled || busy} onClick={()=>fill(action.question)}>
                {action.title}<ArrowUpRight size={15} aria-hidden="true"/></button>)}
            </div>}
            {showForms && <div className="hr-directory-actions">
              {forms.map(form=><button key={form.id} type="button" disabled={disabled || busy} onClick={()=>void openTemplate(form.id)}>
                <FileText size={15} aria-hidden="true"/>{form.title}</button>)}
            </div>}
            {showTasks && !!examples.length && <details open={search ? true : undefined}><summary>채팅 질문 {examples.length}개</summary>
              <div className="hr-directory-questions">{examples.map(question=><button key={question} type="button" disabled={disabled || busy}
                onClick={()=>fill(question)}>{question}</button>)}</div></details>}
            {showTasks && !search && group.id==='D01-06' && !!value.calculation_examples?.length && <details><summary>수당 계산 사례</summary>
              <div className="hr-directory-questions">{value.calculation_examples.map(example=><button type="button" key={example.question}
                disabled={disabled || busy} onClick={()=>fill(example.question)}>{example.title}</button>)}</div></details>}
          </section>;
        })}
        {search && !value.domains.some(group=>match(group.title) || group.examples.some(match)
          || (value.workspace_actions?.[group.id] ?? []).some(action=>match(action.title+' '+action.question)))
          && !value.templates.some(form=>match(form.title)) && <p role="status">일치하는 업무나 양식이 없습니다.</p>}
      </>}
    </>}
    {!value && !error && <p role="status">업무 목록을 불러오는 중입니다.</p>}
    {error && <p className="employee-work-error" role="alert">{error}</p>}
  </section>;
  return close ? <WorkspaceDialog title="인사 업무 모음" close={close}>{content}</WorkspaceDialog> : content;
}

export function EmployeeWorkAttachment({ initial, close, complete, formDraft, pdfReady }: {
  initial: WorkPurpose; close: () => void; complete: (purpose: WorkPurpose, result: WorkReply) => void;
  formDraft: {text: string; target: string; previous?: Record<string, string>; complete: (result: FormDraftResult) => void};
  pdfReady: (document: UploadedPdf) => void;
}) {
  const [purpose, setPurpose] = useState(initial);
  const [scope, setScope] = useState('unknown');
  const [file, setFile] = useState<File | null>(null);
  const [formText, setFormText] = useState(formDraft.text);
  const [consent, setConsent] = useState(false);
  const [analysis, setAnalysis] = useState(false);
  const [busy, setBusy] = useState(false);
  const [recording, setRecording] = useState(false);
  const [error, setError] = useState('');
  const [seconds, setSeconds] = useState(0);
  const recorder = useRef<MediaRecorder | null>(null);
  const stream = useRef<MediaStream | null>(null);
  const currentRequest = useRef<AbortController | null>(null);
  const alive = useRef(true);
  const report = REPORTS.has(purpose);
  const audio = !!file && AUDIO_EXT.test(file.name);

  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
      currentRequest.current?.abort();
      if (recorder.current?.state === 'recording') recorder.current.stop();
      stream.current?.getTracks().forEach(track => track.stop());
    };
  }, []);
  useEffect(() => {
    if (!recording) return;
    const timer = window.setInterval(() => setSeconds(count => count + 1), 1000);
    const limit = window.setTimeout(() => recorder.current?.state === 'recording' && recorder.current.stop(), 180000);
    return () => { window.clearInterval(timer); window.clearTimeout(limit); };
  }, [recording]);

  async function record() {
    if (recorder.current?.state === 'recording') { recorder.current.stop(); return; }
    if (!navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === 'undefined') {
      setError('이 브라우저에서 녹음할 수 없어요. 녹음 파일을 첨부해 주세요.'); return;
    }
    setError(''); setBusy(true);
    try {
      const media = await navigator.mediaDevices.getUserMedia({ audio: true });
      if (!alive.current) { media.getTracks().forEach(track => track.stop()); return; }
      stream.current = media;
      const capture = new MediaRecorder(media);
      recorder.current = capture;
      const chunks: Blob[] = [];
      capture.ondataavailable = event => { if (event.data.size) chunks.push(event.data); };
      capture.onstop = () => {
        media.getTracks().forEach(track => track.stop());
        if (!alive.current) return;
        const mime = capture.mimeType;
        const ext = mime.includes('mp4') ? '.m4a' : mime.includes('ogg') ? '.ogg' : '.webm';
        setFile(new File(chunks, `meeting-recording${ext}`, { type: mime }));
        setConsent(false); setRecording(false);
      };
      capture.onerror = () => {
        media.getTracks().forEach(track => track.stop());
        setRecording(false); setError('녹음 중 문제가 생겼어요.');
      };
      setSeconds(0); capture.start(); setRecording(true);
    } catch {
      stream.current?.getTracks().forEach(track => track.stop());
      if (alive.current) setError('마이크 권한을 확인해 주세요. 기존 녹음 파일도 첨부할 수 있어요.');
    } finally { if (alive.current) setBusy(false); }
  }

  async function upload(selected = file) {
    if (!selected || busy || recording) return;
    const recordingFile = AUDIO_EXT.test(selected.name);
    if (recordingFile && !consent) return;
    if (selected.size > (recordingFile ? 8 : 5) * 1024 * 1024) { setError('파일 크기 한도를 넘었어요.'); return; }
    const controller = new AbortController();
    currentRequest.current = controller;
    setBusy(true); setError('');
    try {
      const signal = AbortSignal.any([controller.signal, AbortSignal.timeout(160000)]);
      if (purpose === 'form_draft') {
        const result = await prepareFormDraft(formText, formDraft.target, signal, selected, formDraft.previous);
        if (controller.signal.aborted) return;
        if (result.kind === 'clarification') setError(result.text);
        else formDraft.complete(result);
      } else {
        const form = new FormData();
        form.set('file', selected); form.set('purpose', purpose); form.set('scope', scope);
        form.set('consent', consent ? 'yes' : 'no'); form.set('analysis_consent', analysis ? 'yes' : 'no');
        const result = checkedWorkReply(await request<WorkReply>(WORK + '/attachment', 'POST', form, signal));
        if (!controller.signal.aborted) complete(purpose, result);
      }
    } catch (reason) {
      if (!controller.signal.aborted) setError(reason instanceof Error ? reason.message : '첨부 파일을 분석하지 못했어요.');
    } finally { if (alive.current) setBusy(false); }
  }

  if (purpose === 'rag_document') return <WorkspaceDialog title="파일 첨부·녹음" close={close}>
    <div className="pdf-rag-dialog employee-work-dialog">
    <label>어떤 업무에 사용할까요?<select value={purpose} onChange={event => setPurpose(event.target.value as WorkPurpose)}>
      {Object.entries(PURPOSES).map(([key,label]) => <option value={key} key={key}>{label}</option>)}
    </select></label><PdfRagUpload ready={pdfReady} />
    </div>
  </WorkspaceDialog>;
  return <WorkspaceDialog title="파일 첨부·녹음" close={close}>
    <form className="employee-work-dialog" onSubmit={event => { event.preventDefault(); void upload(); }}>
      <label>어떤 업무에 사용할까요?<select value={purpose} disabled={busy || recording} onChange={event => {
        setPurpose(event.target.value as WorkPurpose); setFile(null); setConsent(false); setAnalysis(false); setError('');
      }}>{Object.entries(PURPOSES).map(([key, label]) => <option value={key} key={key}>{label}</option>)}</select></label>
      {purpose === 'contract' && <label>계약 적용 대상<select value={scope} onChange={event => setScope(event.target.value)} disabled={busy}>
        <option value="unknown">적용 대상 미확인</option><option value="non_regular">비정규직</option><option value="part_time">단시간 비정규직</option>
      </select></label>}
      {purpose === 'tax' && <p>귀속연도와 신청 항목, 항목별 제출 상태가 적힌 서류를 첨부해 주세요. 예: ‘귀속연도: 2025’, ‘신청 항목: 의료비, 기부금’, ‘의료비 증빙: 제출’, ‘기부금 영수증: 미제출’. 기재 내용과 누락 여부를 점검하며 공제 가능 여부·세액·서류 진위는 담당자 확인이 필요합니다.</p>}
      {purpose === 'form_draft' && <label>양식 이름 또는 추가 내용
        <textarea value={formText} onChange={event => setFormText(event.target.value)} rows={3}
          maxLength={FORM_TEXT_LIMIT} placeholder="예: 출장신청서에 첨부 내용으로 작성해줘" disabled={busy} />
      </label>}
      <label>첨부 파일<input key={purpose} type="file" accept={report ? TEXT_FILES + ',' + AUDIO_FILES : TEXT_FILES}
        aria-describedby="employee-file-help" disabled={busy || recording} onChange={event => {
          const selected=event.target.files?.[0] ?? null;
          setFile(selected); setConsent(false); setError('');
          if (purpose==='form_draft' && selected && !AUDIO_EXT.test(selected.name)) void upload(selected);
        }} /></label>
      <small id="employee-file-help">문서·이미지 5MB, 녹음 8MB까지 첨부할 수 있어요. 시연 자료를 사용해 주세요.</small>
      {report && <div className="employee-work-actions">
        <button type="button" className="employee-work-button" disabled={busy} onClick={() => void record()}>
          {recording ? <Square size={15} /> : <Mic size={15} />}{recording ? `녹음 종료 (${seconds}초)` : '회의 녹음 시작'}
        </button>
        {audio && <span>{file?.name}</span>}
      </div>}
      {audio && <label className="employee-work-checkbox"><input type="checkbox" checked={consent} onChange={event => setConsent(event.target.checked)} disabled={busy} /> 음성을 텍스트로 바꾸기 위해 이 녹음 파일을 OpenAI에 전송합니다.</label>}
      {report && <label className="employee-work-checkbox"><input type="checkbox" checked={analysis} onChange={event => setAnalysis(event.target.checked)} disabled={busy} /> 마스킹한 전사문을 OpenAI에 보내 회의 요약에 사용합니다.</label>}
      {error && <p className="employee-work-error" role="alert">{error}</p>}
      <button className="employee-work-button employee-work-primary" type="submit" disabled={busy || recording || !file || (audio && !consent)}>{busy ? '분석 중…' : purpose === 'form_draft' ? '첨부 내용으로 작성' : '첨부 내용 확인'}</button>
    </form>
  </WorkspaceDialog>;
}
