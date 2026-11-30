import { useEffect, useState } from 'react';
import { request } from './api';
import { OUTREACH, checkedOutreach, type OutreachCatalog, type OutreachDraft } from './outreach';
import './outreach.css';

export default function OutreachCard({ initial, disabled, changed }: {
  initial: OutreachDraft; disabled: boolean; changed: (draft: OutreachDraft) => void;
}) {
  const [draft, setDraft] = useState(initial);
  const [catalog, setCatalog] = useState<OutreachCatalog | null>(null);
  const [department, setDepartment] = useState(initial.department_id ?? '');
  const [subject, setSubject] = useState(initial.subject);
  const [body, setBody] = useState(initial.body);
  const [reviewedQuestions, setReviewedQuestions] = useState(false);
  const [approved, setApproved] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  useEffect(() => {
    const controller = new AbortController();
    void request<OutreachCatalog>(OUTREACH + '/catalog', 'GET', undefined, controller.signal)
      .then(setCatalog).catch(reason => { if (!controller.signal.aborted) setError(reason.message); });
    return () => controller.abort();
  }, []);
  const editable = ['draft','awaiting_approval','failed'].includes(draft.status);
  const dirty = department !== (draft.department_id ?? '') || subject !== draft.subject || body !== draft.body;
  const recipient = catalog?.departments.find(value => value.id === department);
  const ready = !!catalog?.delivery.ready && !!recipient?.verified && !!recipient?.email;
  const finalReview = !dirty && draft.status === 'awaiting_approval' && !!draft.review_token;
  function accept(next: OutreachDraft) {
    setDraft(next); setDepartment(next.department_id ?? ''); setSubject(next.subject); setBody(next.body);
    changed(next); setApproved(false);
  }
  function edited() { setApproved(false); setReviewedQuestions(false); setError(''); }

  async function review() {
    if (busy || disabled || !reviewedQuestions || !ready) return;
    setBusy(true); setError(''); setApproved(false);
    try {
      let current = draft;
      if (dirty) {
        current = checkedOutreach(await request<OutreachDraft>(OUTREACH + '/drafts/' + draft.id, 'PUT', {
          revision: draft.revision, department_id: department, subject, body,
        }));
        accept(current);
      }
      const result = checkedOutreach(await request<OutreachDraft>(OUTREACH + '/drafts/' + current.id + '/review', 'POST', {
        revision: current.revision, reviewed_open_questions: true,
      }));
      if (!/^[0-9a-f]{64}$/.test(result.review_token ?? '')) throw new Error('최종 승인 화면을 확인하지 못했어요.');
      accept(result);
    } catch (reason) { setError(reason instanceof Error ? reason.message : '최종 확인을 완료하지 못했어요.'); }
    finally { setBusy(false); }
  }
  async function send() {
    if (busy || disabled || !finalReview || !approved) return;
    setBusy(true); setError('');
    try {
      accept(checkedOutreach(await request<OutreachDraft>(OUTREACH + '/drafts/' + draft.id + '/send', 'POST', {
        revision: draft.revision, review_token: draft.review_token, content_digest: draft.content_digest, approved: true,
      })));
    } catch (reason) {
      setApproved(false);
      setError(reason instanceof Error ? reason.message : 'Gmail 접수 결과를 확인하지 못했어요. 다시 전송하지 말고 상태를 확인해 주세요.');
    } finally { setBusy(false); }
  }
  async function refresh() {
    if (busy) return;
    setBusy(true); setError('');
    try { accept(checkedOutreach(await request<OutreachDraft>(OUTREACH + '/drafts/' + draft.id))); }
    catch (reason) { setError(reason instanceof Error ? reason.message : '상태를 확인하지 못했어요.'); }
    finally { setBusy(false); }
  }
  return <section className="outreach-card" aria-label="Gmail 담당자 문의">
    <h3>Gmail 담당자 문의</h3><p role="status">{draft.status_label}</p>
    <p>{draft.reason}</p>
    <p className="outreach-notice">{draft.notice}</p>
    {editable && <>
      <label>담당 부서<select value={department} disabled={disabled || busy} onChange={event => { setDepartment(event.target.value); edited(); }}>
        <option value="">담당 부서를 확인해 주세요</option>
        {(catalog?.departments ?? []).map(value => <option value={value.id} key={value.id}>
          {value.name}{value.contact_name ? ' · ' + value.contact_name : ''}{!value.verified ? ' · 담당자 연결 필요' : ''}
        </option>)}
      </select></label>
      <p>수신자: {recipient?.verified && recipient.email ? `${recipient.contact_name || recipient.name} · ${recipient.email}` : '확인된 담당자 이메일이 아직 연결되지 않았어요.'}</p>
      <label>문의 제목<input value={subject} maxLength={160} disabled={disabled || busy} onChange={event => { setSubject(event.target.value); edited(); }} /></label>
      <label>문의 내용<textarea value={body} maxLength={6000} rows={7} disabled={disabled || busy} onChange={event => { setBody(event.target.value); edited(); }} /></label>
      {!!draft.missing_information.length && <div className="outreach-questions"><strong>확인할 내용</strong><ul>{draft.missing_information.map((value, index) => <li key={index}>{value}</li>)}</ul></div>}
      <label className="outreach-check"><input type="checkbox" checked={reviewedQuestions} disabled={disabled || busy} onChange={event => setReviewedQuestions(event.target.checked)} />문의 내용과 확인할 항목을 검토했습니다.</label>
      {catalog && !catalog.delivery.ready && <p>{catalog.delivery.issues.join(' ')}</p>}
      <button type="button" className="employee-work-button" disabled={disabled || busy || !reviewedQuestions || !ready || !subject.trim() || !body.trim()} onClick={() => void review()}>전송 전 최종 확인</button>
    </>}
    {finalReview && draft.snapshot && <div className="outreach-final" aria-label="전송 전 최종 승인">
      <h4>전송 전 최종 승인</h4>
      <dl><dt>보내는 계정</dt><dd>{draft.snapshot.sender}</dd><dt>수신 담당자</dt><dd>{draft.snapshot.department} · {draft.snapshot.recipient_name} · {draft.snapshot.recipient}</dd><dt>문의 제목</dt><dd>{draft.snapshot.subject}</dd></dl>
      <pre>{draft.snapshot.body}</pre>
      {draft.delivery.mode === 'demo' && <p>시연 모드입니다. 실제 메일은 발송되지 않습니다.</p>}
      <label className="outreach-check"><input type="checkbox" checked={approved} disabled={disabled || busy} onChange={event => setApproved(event.target.checked)} />이 수신자와 최종 내용으로 Gmail 발송을 승인합니다.</label>
      <button className="employee-work-button employee-work-primary" type="button" disabled={disabled || busy || !approved} onClick={() => void send()}>{draft.delivery.mode === 'demo' ? '승인 후 시연 전송' : '승인 후 Gmail 발송'}</button>
      <small>내용·수신자 변경 또는 승인 화면을 연 지 5분이 지나면 다시 확인해야 합니다.</small>
    </div>}
    {['sending','uncertain'].includes(draft.status) && <button className="employee-work-button" type="button" disabled={busy} onClick={() => void refresh()}>전송 상태 확인</button>}
    <details className="chat-rule-basis"><summary>분류 근거와 참고한 대화</summary><ul>{draft.evidence.map((value, index) => <li key={index}>{value.turn_id} · {value.quote}</li>)}</ul><p>담당자 목록: {catalog?.directory_source ?? '확인 중'}</p></details>
    {error && <p role="alert" className="employee-work-error">{error}</p>}
  </section>;
}
