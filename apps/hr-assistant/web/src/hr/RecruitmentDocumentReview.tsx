import { useEffect, useRef, useState, type FormEvent } from 'react';
import { request } from './api';
import { EMAIL_HOLD_LABELS, INTAKE_CHANNELS, REVIEW, checkedApplication, checkedAssessment, getReviewCatalog,
  type RecruitmentApplication, type RecruitmentAssessment, type RecruitmentReviewCatalog,
  type RecruitmentSupplementEmail } from './recruitmentReview';
import { RecruitmentTriage } from './RecruitmentTriage';
import './recruitment-review.css';

const FILE_STATES = {readable:'본문 판독', partial:'일부 판독·확인 필요', unreadable:'판독 실패'};
const CHECK_STATES = {received:'접수됨·종류 확인 필요', missing:'미제출', partial:'일부 판독', unreadable:'판독 실패'};
const ITEM_STATES = {supported:'대조 근거 있음', contradicted:'반대 근거 있음', needs_review:'확인 필요'};
const RECEIPT_TIME = new Intl.DateTimeFormat('ko-KR', {
  timeZone: 'Asia/Seoul', dateStyle: 'short', timeStyle: 'short',
});

const MAIL_STATUS = {
  accepted: '메일 서버에 발송했어요.',
  sending: '메일을 발송하고 있어요. 결과를 새로고침해 확인해 주세요.',
  failed: '메일 서버가 요청을 받지 못했어요. 주소와 연결을 확인한 뒤 다시 시도해 주세요.',
  unknown: '메일 서버의 수락 여부를 확인하지 못했어요. 발송 기록을 확인해 주세요.',
};

function SupplementEmailPanel({draft, disabled, canConfirm, onSend}: {
  draft: RecruitmentSupplementEmail;
  disabled: boolean;
  canConfirm: boolean;
  onSend: (recipient: string) => void;
}) {
  const [recipient, setRecipient] = useState(draft.delivery?.recipient ?? draft.recipient_hint ?? '');
  const status = draft.delivery?.status;
  const canSend = draft.sender !== null && (!status || status === 'failed');

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (canSend && !disabled && canConfirm && recipient.trim()) {
      onSend(recipient.trim());
    }
  }

  return <section className="rr-basis rr-mail" aria-label="누락 서류 보완 메일">
    <h5>누락 서류 보완 메일</h5>
    <p>요청할 서류: {draft.missing_documents.map(row => row.document_type).join(', ')}</p>
    <details>
      <summary>메일 내용 보기</summary>
      <strong>{draft.subject}</strong>
      <p className="rr-mail-body">{draft.body}</p>
    </details>
    {draft.delivery && <p role="status">{MAIL_STATUS[draft.delivery.status]} 수신 주소 {draft.delivery.recipient}</p>}
    {!draft.sender && (!status || status === 'failed') && <p className="rr-note">메일 발송 서버를 연결하면 보완 요청을 보낼 수 있어요.</p>}
    {canSend && <form onSubmit={submit}>
      <label>지원자 이메일<input type="email" required value={recipient} maxLength={254} autoComplete="off"
        disabled={disabled} onChange={event => setRecipient(event.target.value)} /></label>
      <p className="rr-note">회신 주소 {draft.reply_to}</p>
      {!canConfirm && <p className="rr-note">검토 결과 확인란을 선택하면 확인 기록과 메일 발송을 한 번에 진행할 수 있어요.</p>}
      <button type="submit" disabled={disabled || !canConfirm || !recipient.trim()}>
        {status === 'failed' ? '보완 요청 메일 다시 보내기' : '확인하고 보완 요청 메일 보내기'}
      </button>
    </form>}
  </section>;
}

function AttachmentAssignment({requirements, disabled, assign}: {
  requirements: RecruitmentApplication['criteria']['required_documents'];
  disabled: boolean;
  assign: (requirement: string) => void;
}) {
  const [requirement, setRequirement] = useState('');
  return <form className="rr-assignment" onSubmit={event => {
    event.preventDefault();
    if (requirement) assign(requirement);
  }}>
    <label>원본에서 확인한 서류 종류
      <select value={requirement} disabled={disabled} required onChange={event => setRequirement(event.target.value)}>
        <option value="">서류 종류 선택</option>
        {requirements.map(document => <option key={document.requirement_id} value={document.requirement_id}>
          {document.document_type}
        </option>)}
        <option value="OTHER">기타 참고서류</option>
      </select>
    </label>
    <button type="submit" disabled={disabled || !requirement}>서류 종류 저장</button>
  </form>;
}

export function RecruitmentReview({catalog: initial, disabled = false}: {catalog: RecruitmentReviewCatalog; disabled?: boolean}) {
  const [catalog, setCatalog] = useState(initial);
  const [view, setView] = useState<'individual' | 'triage'>(initial.initial_view ?? 'individual');
  const [triageRevision, setTriageRevision] = useState(0);
  const [selection, setSelection] = useState('');
  const [candidate, setCandidate] = useState('');
  const [confirmed, setConfirmed] = useState(false);
  const [application, setApplication] = useState<RecruitmentApplication | null>(null);
  const [assessment, setAssessment] = useState<RecruitmentAssessment | null>(null);
  const [requirement, setRequirement] = useState('OTHER');
  const [file, setFile] = useState<File | null>(null);
  const [ai, setAi] = useState(false);
  const [humanConfirmed, setHumanConfirmed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [batchSending, setBatchSending] = useState(false);
  const [error, setError] = useState('');
  const uploadInput = useRef<HTMLInputElement>(null);
  const controller = useRef<AbortController | null>(null);
  useEffect(() => () => controller.current?.abort(), []);
  const blocked = disabled || busy || batchSending;
  const criteria = catalog.criteria.find(c => c.notice_id + ':' + c.notice_revision === selection);

  async function run(action: (signal: AbortSignal) => Promise<void>) {
    if (controller.current || disabled || batchSending) return;
    const current = new AbortController();
    controller.current = current;
    setBusy(true); setError('');
    try { await action(AbortSignal.any([current.signal, AbortSignal.timeout(90000)])); }
    catch (reason) { if (!current.signal.aborted) setError(reason instanceof Error ? reason.message : '채용 검토 연결을 확인해 주세요.'); }
    finally { controller.current = null; if (!current.signal.aborted) setBusy(false); }
  }
  async function acceptApplication(value: RecruitmentApplication, signal: AbortSignal) {
    const current = checkedApplication(value);
    setApplication(current); setHumanConfirmed(false);
    setAssessment(null);
    setRequirement(current.criteria.required_documents[0]?.requirement_id ?? 'OTHER');
    if (current.latest_assessment_id) {
      const result = await request<RecruitmentAssessment>(REVIEW + '/assessments/' + current.latest_assessment_id, 'GET', undefined, signal);
      setAssessment(checkedAssessment(result, current));
    }
  }

  function updateTriage() { setTriageRevision(value => value + 1); }
  function openApplication(id: string) {
    if (!id) { setApplication(null); setAssessment(null); setFile(null); return; }
    void run(async signal => {
      const result = await request<RecruitmentApplication>(REVIEW + '/applications/' + id, 'GET', undefined, signal);
      await acceptApplication(result, signal);
      setFile(null);
      if (uploadInput.current) uploadInput.current.value = '';
      setView('individual');
    });
  }
  function create(event: FormEvent) {
    event.preventDefault();
    if (!criteria || !confirmed) return;
    void run(async signal => {
      const result = await request<RecruitmentApplication>(REVIEW + '/applications', 'POST', {
        notice_id: criteria.notice_id, notice_revision: criteria.notice_revision, criteria_sha256: criteria.criteria_sha256,
        candidate_reference: candidate, confirmed,
      }, signal);
      updateTriage();
      await acceptApplication(result, signal);
      setCatalog(await getReviewCatalog(signal));
    });
  }
  function upload(event: FormEvent) {
    event.preventDefault();
    if (!application || !file) return;
    if (file.size > 5 * 1024 * 1024) { setError('서류는 파일당 5MB 이하로 올려 주세요.'); return; }
    void run(async signal => {
      const body = new FormData();
      body.set('application_id', application.application_id); body.set('requirement_id', requirement);
      body.set('confirmed', 'true'); body.set('file', file);
      const result = await request<RecruitmentApplication>(REVIEW + '/documents', 'POST', body, signal);
      updateTriage();
      await acceptApplication(result, signal);
      setFile(null); if (uploadInput.current) uploadInput.current.value = '';
    });
  }
  function assess() {
    if (!application) return;
    void run(async signal => {
      const current = checkedApplication(await request<RecruitmentApplication>(REVIEW + '/applications/' + application.application_id, 'GET', undefined, signal));
      const result = await request<RecruitmentAssessment>(REVIEW + '/applications/' + current.application_id + '/assessments', 'POST',
        {criteria_sha256: current.criteria.criteria_sha256, use_model: ai && !current.receipt}, signal);
      updateTriage();
      setApplication(current); setAssessment(checkedAssessment(result, current)); setHumanConfirmed(false);
    });
  }
  function assignDocument(documentId: string, requirementId: string) {
    if (!application) return;
    void run(async signal => {
      const path = REVIEW + '/applications/' + application.application_id + '/documents/' + documentId + '/assign';
      const result = await request<RecruitmentApplication>(path, 'POST', {requirement_id: requirementId, confirmed: true}, signal);
      updateTriage();
      await acceptApplication(result, signal);
    });
  }
  function refresh() {
    void run(async signal => {
      const [freshCatalog, freshApplication] = await Promise.all([getReviewCatalog(signal),
        application ? request<RecruitmentApplication>(REVIEW + '/applications/' + application.application_id, 'GET', undefined, signal) : Promise.resolve(null)]);
      setCatalog(freshCatalog);
      updateTriage();
      if (freshApplication) await acceptApplication(freshApplication, signal);
    });
  }
  function sendSupplementEmail(recipient: string) {
    if (!application || !assessment?.supplement_email || assessment.freshness !== 'current') return;
    const draft = assessment.supplement_email;
    void run(async signal => {
      const path = REVIEW + '/assessments/' + assessment.assessment_result.assessment_id + '/supplement-email';
      const result = await request<RecruitmentAssessment>(path, 'POST', {
        input_fingerprint: assessment.input_fingerprint,
        draft_sha256: draft.draft_sha256,
        recipient,
        confirmed: true,
      }, signal);
      updateTriage();
      setAssessment(checkedAssessment(result, application));
      setHumanConfirmed(false);
    });
  }
  return <section className="recruitment-review" aria-label="채용 제출서류 검토" aria-busy={busy || batchSending}>
    <header><div><span className="rr-eyebrow">D01-01 · 채용관리</span><h3>제출서류 검토</h3></div>
      <button type="button" disabled={blocked} onClick={refresh}>목록·결과 새로고침</button></header>
    <p>담당하는 승인 공고와 지원자를 선택해 주세요. 공고 기준·서류 누락·판독 상태와 확인할 요건을 함께 정리합니다.</p>
    <p className="rr-note">로컬 채용 시연입니다. 지원자 번호를 사용하고, 실제 개인정보가 포함된 서류는 가림 처리 후 등록해 주세요.</p>
    {error && <p className="rr-error" role="alert">{error}</p>}
    {busy && <p role="status">서류와 공고 기준을 확인하고 있어요.</p>}
    {Boolean(catalog.email_holds?.length) && <details className="rr-basis">
      <summary>접수 확인이 필요한 메일 · 최근 {catalog.email_holds?.length}건</summary>
      <p>채용 메일함에서 원본을 확인해 주세요.</p>
      <ul>{catalog.email_holds?.map((hold, index) => <li key={hold.received_at + ':' + hold.uid + ':' + index}>
        {RECEIPT_TIME.format(new Date(hold.received_at))} · 메일 번호 {hold.uid} · {EMAIL_HOLD_LABELS[hold.hold_reason]}
      </li>)}</ul>
    </details>}
    <div className="rr-view-switch" role="group" aria-label="서류 검토 방식">
      <button type="button" aria-pressed={view === 'individual'} disabled={blocked} onClick={() => setView('individual')}>지원서 상세</button>
      <button type="button" aria-pressed={view === 'triage'} disabled={blocked} onClick={() => setView('triage')}>일괄 서류 분류</button>
    </div>
    <div hidden={view !== 'triage'}>
      <RecruitmentTriage criteria={catalog.criteria} active={view === 'triage'} disabled={blocked}
        revision={triageRevision} open={openApplication} onBatchBusyChange={setBatchSending} />
    </div>
    <div className="rr-individual" hidden={view !== 'individual'}>
    <label>기존 지원서
      <select value={application?.application_id ?? ''} disabled={blocked} onChange={event => openApplication(event.target.value)}>
        <option value="">새 지원서 준비</option>{catalog.applications.map(a => <option key={a.application_id} value={a.application_id}>
          {a.candidate_reference} · 공고 v{a.notice_revision}
        </option>)}
        {application && !catalog.applications.some(item => item.application_id === application.application_id)
          && <option value={application.application_id}>{application.candidate_reference} · 공고 v{application.notice_revision}</option>}
      </select>
    </label>
    {!application && <form onSubmit={create}>
      <label>승인 공고 버전<select value={selection} disabled={blocked} onChange={e => {setSelection(e.target.value); setConfirmed(false);}}>
        <option value="">공고를 선택해 주세요</option>{catalog.criteria.map(c => <option key={c.notice_id + ':' + c.notice_revision} value={c.notice_id + ':' + c.notice_revision}>{c.title} · v{c.notice_revision}</option>)}
      </select></label>
      {Boolean(catalog.held_notice_versions) && <p className="rr-note" role="status">승인 당시 원본을 확인해야 하는 공고 버전 {catalog.held_notice_versions}건은 검토 목록에서 보류했습니다.</p>}
      {!catalog.criteria.length && !catalog.held_notice_versions && <p className="rr-note">승인된 공고가 없어요. 먼저 채팅에서 공고를 작성하고 기존 결재함의 담당자 승인을 받아 주세요.</p>}
      {criteria && <div className="rr-basis"><strong>{criteria.title} · 승인 v{criteria.notice_revision}</strong>
        <p>필수서류: {criteria.documents_text || '미입력·확인 필요'}</p>
        {!criteria.documents_confirmed && <p role="status">필수서류가 미입력 또는 조건부입니다. 확정된 서류 목록이 있는 승인 공고가 필요해요.</p>}</div>}
      <label>비식별 지원자 번호<input value={candidate} maxLength={60} placeholder="예: 지원자-A01" disabled={blocked} onChange={e => setCandidate(e.target.value)} /></label>
      <label className="rr-check"><input type="checkbox" checked={confirmed} disabled={blocked} onChange={e => setConfirmed(e.target.checked)} />공고 버전과 지원자 번호를 확인했습니다.</label>
      <button type="submit" disabled={blocked || !criteria?.documents_confirmed || !candidate.trim() || !confirmed}>확인한 기준으로 지원서 준비</button>
    </form>}
    {application && <>
      <div className="rr-basis"><strong>{application.candidate_reference} · {application.criteria.title} · 승인 v{application.notice_revision}</strong>
        {application.receipt && <p>{INTAKE_CHANNELS[application.receipt.channel]} · {RECEIPT_TIME.format(new Date(application.receipt.received_at))}</p>}
        <details><summary>검토 기준·출처 보기</summary>
          <p>출처: 담당자가 승인한 시연 공고 · v{application.notice_revision}</p>
          {application.criteria.requirements.map(c => <p key={c.criterion_id}>{c.text}</p>)}
          <p>필수서류: {application.criteria.documents_text}</p>
          <small>이 공고의 조건이며, 한전 규정이나 실제 KTcs 채용 기준의 승인을 뜻하지 않습니다.</small>
        </details></div>
      <form onSubmit={upload} className="rr-upload">
        <label>등록할 서류 종류<select value={requirement} disabled={blocked} onChange={e => setRequirement(e.target.value)}>
          {application.criteria.required_documents.map(d => <option key={d.requirement_id} value={d.requirement_id}>{d.document_type}</option>)}<option value="OTHER">기타 참고서류</option>
        </select></label>
        <label>서류 파일<input ref={uploadInput} type="file" accept=".pdf,.docx,.txt,.png,.jpg,.jpeg" disabled={blocked} onChange={e => setFile(e.target.files?.[0] ?? null)} /></label>
        <small>파일당 5MB · PDF 20쪽 · TXT는 UTF-8. PDF 스캔 페이지는 판독 필요로 표시합니다.</small>
        <button type="submit" disabled={blocked || !file}>선택한 종류로 서류 등록</button>
      </form>
      <ul className="rr-documents">{application.documents.map(d => <li key={d.document_id}>
        <div><strong>{d.requirement_id === 'UNASSIGNED' ? '서류 종류 미확인'
          : application.criteria.required_documents.find(r => r.requirement_id === d.requirement_id)?.document_type ?? '참고서류'}</strong><span>{FILE_STATES[d.extraction_state]}</span></div>
        <div><a href={d.original_url} download>접수 원본 받기</a><button type="button" disabled={blocked} onClick={() => void run(async signal => {
          const result = await request<RecruitmentApplication>(REVIEW + '/applications/' + application.application_id + '/documents/' + d.document_id + '/remove', 'POST', {confirmed:true}, signal);
          updateTriage();
          await acceptApplication(result, signal);
        })}>이 서류를 검토에서 제외</button></div>
        <details><summary>판독 본문 보기</summary>{d.pages.map((page, i) => <div key={i}><small>{page.location}</small><pre>{page.text || '판독할 수 있는 본문이 없어요.'}</pre></div>)}</details>
        {d.requirement_id === 'UNASSIGNED' && <AttachmentAssignment requirements={application.criteria.required_documents}
          disabled={blocked} assign={requirement => assignDocument(d.document_id, requirement)} />}
      </li>)}</ul>
      {!application.receipt && <label className="rr-check"><input type="checkbox" checked={ai} disabled={blocked} onChange={e => setAi(e.target.checked)} />가림 처리한 본문으로 AI 요건 대조 초안도 받겠습니다.</label>}
      {Boolean(application.unassigned_documents) && <p className="rr-note">서류 종류를 확인하면 제출서류 점수와 보완 요청을 계산할 수 있어요.</p>}
      <button type="button" disabled={blocked || Boolean(application.unassigned_documents)} onClick={assess}>현재 서류 검토</button>
    </>}
    {assessment && application && <div className="rr-result" aria-label="제출서류 검토 결과">
      <h4>검토 결과 · 공고 v{assessment.assessment_result.notice_revision}</h4>
      <p className="rr-note">{assessment.notice}</p>
      {assessment.freshness === 'stale' && <p className="rr-error" role="status">서류가 바뀐 이전 결과입니다. 현재 서류를 다시 검토해 주세요.</p>}
      <h5>필수서류 접수 상태</h5>
      {!assessment.document_checks.length && <p>승인 공고에 필수서류 없음이 명시돼 있습니다.</p>}
      <ul>{assessment.document_checks.map(c => <li key={c.requirement_id}><strong>{c.document_type} · {CHECK_STATES[c.state]}</strong><p>{c.reason}</p></li>)}</ul>
      <h5>지원요건 대조</h5>
      {assessment.assessment_result.items.map(item => <article key={item.criterion_id} className="rr-item">
        <strong>{item.text}</strong><span className={'rr-state rr-' + item.state}>{ITEM_STATES[item.state]}</span><p>{item.reason}</p>
        {item.evidence.map((e, i) => <details key={i}><summary>제출서류 근거 · {e.location}</summary><blockquote>{e.quote}</blockquote><small>개인정보 가림 처리 본문 · {e.method === 'local_ocr' ? 'OCR 판독' : '텍스트 판독'}</small></details>)}
      </article>)}
      {assessment.generation.message && <p className="rr-note">{assessment.generation.message}</p>}
      <p>담당자 확인: {assessment.assessment_result.human_review_status === 'reviewed' ? '기록됨' : '대기'}</p>
      {assessment.assessment_result.human_review_status === 'pending' && <>
        <label className="rr-check"><input type="checkbox" disabled={blocked || assessment.freshness !== 'current'} checked={humanConfirmed} onChange={e => setHumanConfirmed(e.target.checked)} />근거와 남은 확인 항목을 직접 확인했습니다.</label>
        <button type="button" disabled={blocked || !humanConfirmed || assessment.freshness !== 'current'} onClick={() => void run(async signal => {
          const result = await request<RecruitmentAssessment>(REVIEW + '/assessments/' + assessment.assessment_result.assessment_id + '/review', 'POST',
            {input_fingerprint:assessment.input_fingerprint, confirmed:humanConfirmed}, signal);
          updateTriage();
          setAssessment(checkedAssessment(result, application)); setHumanConfirmed(false);
        })}>담당자 확인 기록</button>
      </>}
      {assessment.supplement_email && <SupplementEmailPanel key={assessment.assessment_result.assessment_id}
        draft={assessment.supplement_email} disabled={blocked}
        canConfirm={humanConfirmed || assessment.assessment_result.human_review_status === 'reviewed'}
        onSend={sendSupplementEmail} />}
    </div>}
    </div>
  </section>;
}
