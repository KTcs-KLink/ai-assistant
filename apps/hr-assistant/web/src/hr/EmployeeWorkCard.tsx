import { downloadFilledForm } from './downloadFilledForm';
import { Fragment, useCallback, useEffect, useId, useImperativeHandle, useRef, useState, type Ref } from 'react';
import { Check, Download, Paperclip, Pencil } from 'lucide-react';
import { Link } from 'react-router-dom';
import { request } from './api';
import { CompanyWelfareApplication } from './CompanyWelfareApplication';
import { OffboardingCard } from './OffboardingCard';
import { ReferenceFormCard } from './ReferenceFormCard';
import { PublicFormEvidence, publicFormLabel } from './publicForm';
import { WelfareProfileForm } from './WelfareProfileForm';
import { WelfareProgramChoices } from './WelfareProgramChoices';
import {
  WORK, type WorkDraftConversation, type WorkDraft, type WorkItem, type WorkPreview, type WorkPurpose, type WorkReply,
  type WorkTable, isAnnualLeaveDraft, workDownload, workSource, workStatusLabel,
} from './employeeWork';
import {LeavePlannerCard} from './LeavePlannerCard';
import {LeaveExecutionCard} from './LeaveExecutionCard';
import {AbsenceJourneyCard} from './AbsenceJourneyCard';
import { ProfileChangeCheck, ProfileReturnFeedback } from './ProfileChangeCheck';
import './employee-work.css';
import { isCommonDraftTarget } from './commonWork';
import { startsWithFormField } from './formDraft';
import { isMemoReportId } from './memoReport';

function errorText(reason: unknown) {
  return reason instanceof Error ? reason.message : '업무 요청을 완료하지 못했어요.';
}

export function ResultTable({ table }: { table: WorkTable }) {
  const { title, columns, rows } = table;
  return <div className="employee-work-table" role="region" aria-label={title} tabIndex={0}>
    <table>
      <caption>{title}</caption>
      <thead><tr>{columns.map(column => <th key={column} scope="col">{column}</th>)}</tr></thead>
      <tbody>{rows.length ? rows.map((row, index) => <tr key={index}>{row.map((cell, column) =>
        column ? <td key={column}>{cell}</td> : <th key={column} scope="row">{cell}</th>)}</tr>) :
        <tr><td colSpan={columns.length}>조회된 항목이 없습니다.</td></tr>}</tbody>
    </table>
  </div>;
}

export function DownloadLink({ item }: { item: WorkItem; compact?: boolean }) {
  const href = workDownload(item.id);
  const label = item.download_kind === 'filled_xlsx' ? '원본에 작성한 Excel' : item.download_kind === 'filled_hwp' ? '원본에 작성한 HWP'
    : item.download_kind === 'filled_pdf' || item.public_form_pdf ? '공개 원본 기입본 PDF'
    : item.download_kind === 'original' ? '공개 서식 원본 받기' : null;
  const memoReport = isMemoReportId(item.template);
  return href && <>
    {label && <a className="employee-work-button" href={item.status === 'issued' && item.download_kind === 'filled_pdf' ? href + '?format=public-pdf' : href} download><Download size={15} />{label}</a>}
    {memoReport && item.memo_original_word && <a className="employee-work-button employee-work-primary" href={href} download>
      <Download size={15} />Word 양식 기입본
    </a>}
    {memoReport && item.memo_original_hwp && <a className="employee-work-button" href={href + '?format=source-hwp'} download>
      <Download size={15} />원본 한글 양식 기입본
    </a>}
    {item.status === 'issued' && item.template !== 'payroll_inquiry' && <a className="employee-work-button" href={href + '?format=receipt'} download>
      <Download size={15} />시연 발급 처리 내역</a>}
  </>;
}

export function DraftEditor({ draft, onChanged, draftRef, onSelect, onPrepared, onPreview }: {
  draft: WorkDraft; onChanged: () => void; draftRef?: Ref<WorkDraftConversation>; onSelect?: () => void; onPrepared?:(reply:WorkReply)=>void;
  onPreview?: (preview: WorkPreview) => void;
}) {
  const formId = useId();
  const [values, setValues] = useState(() => Object.fromEntries(draft.fields.map(field => [field.key, field.value])));
  const [revision, setRevision] = useState(draft.revision);
  const [preview, setPreview] = useState<WorkPreview | null>(null);
  const [submitted, setSubmitted] = useState<WorkItem | null>(null);
  const [confirmed, setConfirmed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const working = useRef(false);
  const autoReviewed = useRef(false);
  const annualLeave = isAnnualLeaveDraft(draft);
  const attendanceFix = draft.template === 'attendance_fix';
  const payrollInquiry = draft.template === 'payroll_inquiry';
  const syncSubmitted=useCallback((status:string,nextRevision:number)=>setSubmitted(previous=>
    previous && (previous.status!==status || previous.revision!==nextRevision)
      ? {...previous,status,status_label:workStatusLabel(status),revision:nextRevision}:previous),[]);
  const common = isCommonDraftTarget('employee:' + draft.template);
  const report = ['minutes', 'meeting_report', 'work_report'].includes(draft.template);
  const memoReport = isMemoReportId(draft.template);

  function update(key: string, value: string) {
    setValues(previous => ({ ...previous, [key]: value }));
    setPreview(null);
    setConfirmed(false);
    setError('');
  }

  const prepare = useCallback(async (chatText?: string, signal?: AbortSignal) => {
    if (working.current) return null;
    working.current = true;
    setBusy(true);
    setError('');
    try {
      const result = await request<WorkPreview>(WORK + '/preview', 'POST', {
        id: draft.id, template: draft.template, binding: draft.binding, revision, values,
        ...(chatText ? attendanceFix ? { attendance_text: chatText } : { leave_text: chatText } : {}),
      }, signal);
      if (signal?.aborted) return null;
      setPreview(result);
      setRevision(result.item.revision);
      if (chatText || common || memoReport) {
        setValues(Object.fromEntries(draft.fields.map(field => [field.key, result.item.values[field.key] ?? ''])));
      }
      setConfirmed(false);
      onPreview?.(result);
      onChanged();
      return result;
    } catch (reason) {
      if (signal) throw reason;
      setError(errorText(reason));
      return null;
    } finally {
      working.current = false;
      setBusy(false);
    }
  }, [draft, revision, values, onChanged, attendanceFix, onPreview, common, memoReport]);

  useEffect(() => {
    if (draft.review_on_open === false || autoReviewed.current || !annualLeave || draft.revision
      || !draft.fields.every(field => !field.required || field.value.trim())) return;
    autoReviewed.current = true;
    void prepare();
  }, [annualLeave, draft, prepare]);

  const originalStatus = draft.public_form?.asset_status;
  const event = values.event ?? '';
  const canDownloadDraft = draft.template === 'insurance'
    ? event.includes('취득') !== event.includes('상실')
    : originalStatus?.startsWith('fillable_');
  async function downloadDraft() {
    const saved = preview ?? await prepare();
    if (!saved) return;
    const href = workDownload(saved.item.id);
    if (!href || !saved.item.download_kind?.startsWith('filled_')) {
      setError('입력 조건에 맞는 배포 원본을 확인하지 못했어요. 업무 구분과 귀속연도를 확인해 주세요.');
      return;
    }
    try {
      await downloadFilledForm(href, draft.template + '-filled');
    } catch (reason) {
      setError(errorText(reason));
    }
  }

  async function submit(confirmedInChat = false, signal?: AbortSignal) {
    if (working.current || !preview?.submittable || !(confirmed || confirmedInChat)) return null;
    working.current = true;
    setBusy(true);
    setError('');
    try {
      const item = await request<WorkItem>(`${WORK}/items/${draft.id}/submit`, 'POST', { revision, confirmed: true }, signal);
      if (signal?.aborted) return null;
      setSubmitted(item);
      onChanged();
      return item;
    } catch (reason) {
      if (signal) throw reason;
      setError(errorText(reason));
      return null;
    } finally {
      working.current = false;
      setBusy(false);
    }
  }

  useImperativeHandle(draftRef, () => ({
    title: draft.title,
    target: 'employee:' + draft.template,
    values: common || draft.review_on_open === false ? () => ({ ...values }) : undefined,
    acceptsField: text => !submitted && startsWithFormField(text, draft.fields),
    apply(incoming) {
      if (submitted || working.current || !Object.keys(incoming).length
        || Object.keys(incoming).some(key => !draft.fields.some(field => field.key === key))
        || (payrollInquiry && Object.keys(incoming).some(key => key !== 'note'))
        || (incoming.leave_kind && annualLeave !== (incoming.leave_kind === '연차'))) return false;
      setValues(previous => ({ ...previous, ...incoming }));
      setPreview(null);
      setConfirmed(false);
      setError('');
      return true;
    },
    annualLeave,
    input: annualLeave || attendanceFix ? async (question, signal) => {
      if (submitted) return '이미 제출한 신청서예요. 변경이 필요하면 신청 상태를 확인해 주세요.';
      if (working.current) return '신청서 확인이 끝나면 날짜나 사유를 다시 보내 주세요.';
      const result = await prepare(question, signal);
      if (!result) return '신청서 확인이 끝나면 다시 보내 주세요.';
      if (!result.submittable) return '신청서를 업데이트했어요. ' + result.issues.join(' · ');
      if (attendanceFix) {
        const value = result.item.values;
        return value.day + ' 근태 정정 신청서를 업데이트했어요. '
          + (value.check_in ? '출근 ' + value.check_in + ' · ' : '')
          + (value.check_out ? '퇴근 ' + (value.end_day ? value.end_day + ' ' : '') + value.check_out + ' · ' : '')
          + '신청 사유는 ‘' + value.reason + '’입니다. 내용이 맞으면 ‘이대로 제출해줘’라고 보내세요.';
      }
      const { start, end, reason } = result.item.values;
      const period = start === end ? start : start + ' ~ ' + end;
      return period + ' ' + (result.item.values.leave_unit || '종일') + ' 연차 신청으로 업데이트했어요. 신청 사유는 ‘' + reason
        + '’입니다. 내용이 맞으면 ‘이대로 제출해줘’라고 보내세요.';
    } : undefined,
    async review(signal) {
      if (submitted) return '이미 제출한 신청서예요. ‘내 신청 상태 보여줘’로 확인할 수 있어요.';
      const result = await prepare(undefined, signal);
      if (!result) return '작성 내용 확인이 끝난 뒤 다시 시도해 주세요.';
      if (result.issues.length) return '확인할 항목이 있어요. ' + result.issues.join(' · ');
      if (!result.submittable) return '작성 내용을 확인했어요. 채팅에서 작성한 원본을 내려받을 수 있어요.';
      return '작성 내용을 확인했어요. 내용이 맞으면 ‘이대로 제출해줘’라고 보내세요.';
    },
    async submit(signal) {
      if (submitted) return '이미 결재 요청을 보냈어요. ‘내 신청 상태 보여줘’로 확인할 수 있어요.';
      if (working.current) return '신청서 확인이 끝나면 ‘이대로 제출해줘’라고 다시 보내 주세요.';
      if (!draft.approval_line.length) return '이 문서는 작성 내용 확인 후 저장하고 Word·PDF로 내려받을 수 있어요. ‘작성 내용 확인해줘’라고 보내 주세요.';
      if (preview?.issues.length) return '제출 전에 다음 항목을 확인해 주세요. ' + preview.issues.join(' · ');
      if (!preview?.submittable) {
        const missing = draft.fields.filter(field => field.required && !values[field.key]?.trim()).map(field => field.label);
        return missing.length ? '양식에 다음 항목을 먼저 입력해 주세요. ' + missing.join(' · ')
          : '‘작성 내용 확인해줘’라고 보내 내용을 확인한 다음 제출해 주세요.';
      }
      const item = await submit(true, signal);
      if (item?.status === 'submitted') {
        return (annualLeave ? '연차 신청서를' : '작성한 문서를') + ' 제출하고 결재를 요청했어요. 현재 상태는 검토 대기입니다.';
      }
      return item ? '신청 상태는 ‘' + item.status_label + '’입니다.' : '신청 상태를 확인해 주세요.';
    },
  }));

  async function refreshSubmitted() {
    if (!submitted || working.current) return;
    working.current = true;
    setBusy(true);
    setError('');
    try {
      setSubmitted(await request<WorkItem>(WORK + '/items/' + submitted.id));
      onChanged();
    } catch (reason) {
      setError(errorText(reason));
    } finally {
      working.current = false;
      setBusy(false);
    }
  }

  if (submitted) return <section className="employee-work-form" aria-label={draft.title}>
    <h4>{draft.title}</h4>
    <p role="status"><Check size={16} /> {submitted.status_label}</p>
    {submitted.events && <ol className="employee-work-events">{submitted.events.map((event, index) => <li key={index}>{event.label}</li>)}</ol>}
    {submitted.return_feedback && <ProfileReturnFeedback feedback={submitted.return_feedback} />}
    {submitted.profile_change && <ProfileChangeCheck check={submitted.profile_change} />}
    <div className="employee-work-actions">
      <DownloadLink item={submitted} />
      {draft.template === 'profile_change' && <button type="button" className="employee-work-button"
        disabled={busy} onClick={() => void refreshSubmitted()}>결재·반영 상태 확인</button>}
    </div>
    {error && <p className="employee-work-error" role="alert">{error}</p>}
    {submitted.leave_execution_available && <LeaveExecutionCard item={submitted} onState={syncSubmitted}/>}
    {submitted.leave_journey_available && <AbsenceJourneyCard item={submitted} onState={syncSubmitted} onPrepared={onPrepared}/>}
  </section>;

  return <form className="employee-work-form" aria-label={draft.title} onFocus={onSelect} onSubmit={event => { event.preventDefault(); void prepare(); }}>
    <div className="employee-work-form-header"><h4>{draft.title}</h4><span>{draft.public_form ? publicFormLabel(draft.public_form) : '작성 양식 · 원본 미연결'}</span></div>
    {canDownloadDraft && <button className="employee-work-button" type="button" disabled={busy}
      onClick={() => void downloadDraft()}><Download size={15} />작성한 원본 받기</button>}
    {draft.return_feedback && <ProfileReturnFeedback feedback={draft.return_feedback} />}
    <div className="employee-work-fields">
      {draft.fields.map((field, index) => {
        const id = `${formId}-${field.key}`;
        const readOnly = payrollInquiry && field.key !== 'note';
        const fromProfile = memoReport && (field.key === 'department' || field.key === 'author');
        return <Fragment key={field.key}>
          {field.section && field.section !== draft.fields[index - 1]?.section && <h5 className="employee-work-wide employee-work-section">{field.section}</h5>}
          <label htmlFor={id} className={field.kind === 'multiline' ? 'employee-work-wide' : undefined}>
          <span>{field.label}{field.required && <small>필수</small>}
            {draft.return_feedback?.fields.some(item => item.key === field.key) && <small className="profile-return-field">보완</small>}
          {fromProfile && <small>개인 DB</small>}</span>
          {field.kind === 'multiline' ?
            <textarea id={id} value={values[field.key]} rows={field.key === 'transcript' ? 5 : 3} disabled={busy} readOnly={readOnly || (report && field.key === 'note')}
              onChange={event => update(field.key, event.target.value)} maxLength={field.key === 'transcript' ? 6000 : 1600} /> :
            <input id={id} value={values[field.key]} type={field.kind} disabled={busy} readOnly={readOnly || fromProfile} autoComplete="off"
              onChange={event => update(field.key, event.target.value)} min={field.kind === 'number' ? field.key === 'break_minutes' ? 0 : 1 : undefined} maxLength={250} />}
          </label></Fragment>;
      })}
    </div>
    <div className="employee-work-actions"><button className="employee-work-button" type="submit" disabled={busy}>
      {busy ? '확인 중…' : memoReport ? '내용 확인하고 저장' : '작성 내용 확인'}</button>
      {preview && (!memoReport || !preview.issues.length) && <DownloadLink item={preview.item} />}
    </div>
    {preview && <div className="employee-work-preview" role="status">
      {preview.issues.length ? <><strong>확인할 항목</strong><ul>{preview.issues.map(issue => <li key={issue}>{issue}</li>)}</ul></> : <strong>필수 항목을 확인했어요.</strong>}
      {preview.item.approval_line.length > 0 && <p>시연 결재선 · {preview.item.approval_line.join(' → ')}</p>}
      {preview.item.profile_change && <ProfileChangeCheck check={preview.item.profile_change} />}
      {preview.submittable && draftRef && <p>내용이 맞으면 채팅에 ‘이대로 제출해줘’라고 보내세요.</p>}
    </div>}
    {preview?.submittable && <div className="employee-work-submit">
      <label><input type="checkbox" checked={confirmed} onChange={event => setConfirmed(event.target.checked)} disabled={busy} /> 작성 내용을 확인했습니다.</label>
      <button className="employee-work-button employee-work-primary" type="button" onClick={() => void submit()} disabled={busy || !confirmed}>{draft.return_feedback ? '보완한 신청서 다시 제출'
        : draft.template === 'benefit_request' ? '검토 요청' : payrollInquiry ? '시연 문의 제출' : '시연 신청 제출'}
      </button>
    </div>}
    {preview?.item.leave_execution_available && <LeaveExecutionCard item={preview.item}/>}
    {preview?.item.leave_journey_available && <AbsenceJourneyCard item={preview.item} onPrepared={onPrepared}/>}
    {error && <p className="employee-work-error" role="alert">{error}</p>}
  </form>;
}

function ItemRow({ start, onEdit, onChanged, onPrepared }: { start: WorkItem; onEdit: (id: string) => Promise<void>; onChanged: () => void; onPrepared?:(reply:WorkReply)=>void }) {
  const [item, setItem] = useState(start);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [cancel, setCancel] = useState(false);
  const [expanded,setExpanded]=useState(false);
  const syncItem=useCallback((status:string,revision:number)=>setItem(previous=>previous.status!==status || previous.revision!==revision
    ? {...previous,status,status_label:workStatusLabel(status),revision}:previous),[]);

  async function act(action: 'view' | 'cancel' | 'edit') {
    if (busy) return;
    setBusy(true);
    setError('');
    try {
      if (action === 'edit') await onEdit(item.id);
      else if (action === 'view') { setItem(await request<WorkItem>(`${WORK}/items/${item.id}`));setExpanded(true); }
      else {
        setItem(await request<WorkItem>(`${WORK}/items/${item.id}/cancel`, 'POST', { revision: item.revision, confirmed: true }));
        setCancel(false);
        onChanged();
      }
    } catch (reason) { setError(errorText(reason)); }
    finally { setBusy(false); }
  }

  return <li>
    <div className="employee-work-item-header"><strong>{item.title}</strong><span>{item.status_label}</span></div>
    <small>{new Date(item.updated_at).toLocaleString('ko-KR', { dateStyle: 'medium', timeStyle: 'short' })}</small>
    <div className="employee-work-actions">
      <button type="button" className="employee-work-button" disabled={busy} onClick={() => void act('view')}>{item.leave_journey_available ? '휴직·복직 진행 보기' : item.leave_execution_available ? '승인·반영 과정 보기'
        : item.template === 'profile_change' ? '결재·반영 상태 확인' : '상태 확인'}
      </button>
      {['draft', 'returned'].includes(item.status) && <button type="button" className="employee-work-button" disabled={busy} onClick={() => void act('edit')}><Pencil size={14} /> 수정</button>}
      <DownloadLink item={item} compact />
      {item.cancellable && <button type="button" className="employee-work-button" disabled={busy} onClick={() => setCancel(!cancel)}>신청 취소</button>}
      {cancel && item.cancellable && <button type="button" className="employee-work-button employee-work-primary" disabled={busy} onClick={() => void act('cancel')}>취소 확인</button>}
    </div>
    {item.events && <ol className="employee-work-events">{item.events.map((event, index) => <li key={index}>{event.label}</li>)}</ol>}
    {expanded && item.leave_execution_available && <LeaveExecutionCard item={item} onState={syncItem}/>}
    {expanded && item.leave_journey_available && <AbsenceJourneyCard item={item} onState={syncItem} onPrepared={onPrepared}/>}
    {item.return_feedback && <ProfileReturnFeedback feedback={item.return_feedback} />}
    {item.profile_change && <ProfileChangeCheck check={item.profile_change} />}
    {error && <p className="employee-work-error" role="alert">{error}</p>}
  </li>;
}

export function EmployeeWorkCard({ reply, disabled, send, attach, children, onEdit, onChanged, draftRef, onDraftSelect, onPrepared }: {
  reply: WorkReply; disabled: boolean; send: (value: string) => void;
  attach: (purpose: WorkPurpose) => void; children?: React.ReactNode;
  onEdit: (id: string) => Promise<void>; onChanged: () => void; draftRef?: Ref<WorkDraftConversation>;
  onDraftSelect: () => void;
  onPrepared?:(reply:WorkReply)=>void;
}) {
  const [localPrepared,setLocalPrepared]=useState<WorkReply|null>(null);
  const acceptPrepared=(prepared:WorkReply)=>{ if(onPrepared) onPrepared(prepared);else setLocalPrepared(prepared); };
  const chart = reply.chart ?? [];
  const chartMax = Math.max(1, ...chart.map(row => row.minutes));
  return <section className="employee-work-result" aria-label={reply.title}>
    <h3>{reply.title}</h3>
    <p>{reply.text}</p>
    {reply.welfare_groups && <WelfareProgramChoices groups={reply.welfare_groups} disabled={disabled} send={send} />}
    {reply.planner && <LeavePlannerCard initial={reply.planner} disabled={disabled} onPrepared={acceptPrepared}/>}
    {chart.length > 0 && <figure className="employee-work-chart">
      <figcaption>주별 마감 실근로시간</figcaption>
      {chart.map(row => <div key={row.label}><span>{row.label}</span><meter value={row.minutes} max={chartMax} aria-label={`${row.label} 주 마감 실근로시간`} /><span>{row.value}</span></div>)}
    </figure>}
    {reply.tables.map(table => <ResultTable key={table.title} table={table} />)}
    {reply.access_scope === 'REFERENCE' && reply.data_source === 'KEPCO_ORIGINAL'
      && <Link className="employee-work-button" to="/hr/benefits">복지 조건 비교·신청 초안 열기</Link>}
    {reply.welfare_profile && <WelfareProfileForm disabled={disabled} onSaved={() => send('내 복지혜택 추천해줘')} />}
    {reply.items && reply.items.length > 0 && <ul className="employee-work-items">
      {reply.items.map(item => <ItemRow key={item.id} start={item} onEdit={onEdit} onChanged={onChanged} onPrepared={acceptPrepared}/>)}
    </ul>}
    {reply.excerpt && <details className="chat-rule-basis"><summary>마스킹한 추출 본문</summary><pre>{reply.excerpt}</pre></details>}
    {reply.attachment && <button type="button" className="employee-work-button" disabled={disabled} onClick={() => attach(reply.attachment!)}><Paperclip size={15} /> 파일 첨부</button>}
    {children}
    {reply.welfare_application && <CompanyWelfareApplication application={reply.welfare_application} disabled={disabled} />}
    {reply.draft && <DraftEditor key={reply.draft.id} draft={reply.draft} onChanged={onChanged} draftRef={draftRef} onSelect={onDraftSelect} onPrepared={acceptPrepared}/>}
    {localPrepared?.draft && <DraftEditor key={localPrepared.draft.id} draft={localPrepared.draft} onChanged={onChanged} draftRef={draftRef} onSelect={onDraftSelect} onPrepared={acceptPrepared}/>}
    {reply.offboarding && <OffboardingCard preparation={reply.offboarding} disabled={disabled} send={send} />}
    {reply.reference_form && <ReferenceFormCard initial={reply.reference_form} disabled={disabled} />}
    {reply.followups && reply.followups.length > 0 && <div className="employee-work-actions">{reply.followups.map(prompt =>
      <button type="button" className="employee-work-button" disabled={disabled} key={prompt} onClick={() => send(prompt)}>{prompt}</button>)}</div>}
    {(reply.sources.length > 0 || reply.draft?.public_form || reply.offboarding) && <details className="chat-rule-basis"><summary>근거 및 출처</summary>
      {reply.draft?.public_form && <PublicFormEvidence form={reply.draft.public_form} />}
      {reply.offboarding?.forms.map(form => <PublicFormEvidence key={form.title} form={form} />)}
      {reply.sources.length > 0 && <ul>{reply.sources.map((source, index) => {
        const href = workSource(source.path);
        return <li key={index}>{href ? <a href={href} target="_blank" rel="noreferrer">{source.title} · 원문 보기</a> : source.title}</li>;
      })}</ul>}</details>}
  </section>;
}
