import { useState } from 'react';
import { decideLifecycleMail, editLifecycleMail, loadLifecycleMail, prepareExitNotice, reviewLifecycleMail,
  type ExitNoticeInput, type ExitNoticeOptions, type ExitNoticeTopic, type LifecycleDraft, type LifecycleItem, type LifecycleMail } from './onboardingChat';

const STATUSES: Record<LifecycleItem['state'], string> = {
  awaiting_review: '승인 대기', needs_data: '원장·양식 확인 필요', approved: '발송 예약',
  rejected: '반려', withdrawn: '원장 변경·취소', queued: '발송 대기', sending: '발송 중',
  preview: '시연 처리 완료', accepted: 'Gmail 발송 요청 접수', failed: '발송 실패', uncertain: '발송 여부 확인 필요',
};
const APPROVAL_LABELS: Record<LifecycleDraft['mode'], string> = {
  preview: '시연 처리 승인', test: '승인하고 테스트 메일 보내기', live: '승인하고 발송 예약',
};

function ExitNoticeEditor({ options, disabled, prepare }: {
  options: ExitNoticeOptions; disabled: boolean; prepare: (values: ExitNoticeInput) => void;
}) {
  const [employee, setEmployee] = useState(options.source_event_id);
  const [topic, setTopic] = useState(options.topic);
  const [details, setDetails] = useState(options.details);
  const [editing, setEditing] = useState(false);
  if (!options.employees.length) return <p role="status">인사 원장에서 선택할 수 있는 확정 퇴사자를 찾지 못했어요.</p>;
  const person = options.employees.find(entry => entry.source_event_id === options.source_event_id);
  const askEmployee = editing || !person;
  const askTopic = editing || !options.topic;
  const askDetails = editing || !options.details.trim() || options.details.length > 2400;
  return <form className="employee-work-form" aria-label="퇴사자 안내 메일 작성표" onSubmit={event => {
    event.preventDefault();
    if (employee && topic && details.trim()) prepare({ source_event_id: employee, topic, details });
  }}>
    {(!askEmployee || !askTopic || !askDetails) && <div className="employee-work-preview">
      <dl className="offboarding-draft-summary">
        {!askEmployee && person && <div><dt>퇴사자</dt><dd>{person.employee_name} · {person.effective_date}</dd></div>}
        {!askTopic && topic && <div><dt>안내 종류</dt><dd>{options.topics[topic]}</dd></div>}
        {!askDetails && <div><dt>안내 내용</dt><dd>{details}</dd></div>}
      </dl>
    </div>}
    <div className="employee-work-fields">
      {askEmployee && <label>퇴사자<select required value={employee} disabled={disabled} onChange={event => setEmployee(event.target.value)}>
        <option value="">퇴사자 선택</option>
        {options.employees.map(person => <option key={person.source_event_id} value={person.source_event_id}>
          {person.employee_name} · {person.effective_date}
        </option>)}
      </select></label>}
      {askTopic && <label>안내 종류<select required value={topic} disabled={disabled}
        onChange={event => setTopic(event.target.value as ExitNoticeTopic | '')}>
        <option value="">안내 종류 선택</option>
        {Object.entries(options.topics).map(([id, name]) => <option key={id} value={id}>{name}</option>)}
      </select></label>}
      {askDetails && <label className="employee-work-wide">안내 메모<textarea required rows={4} maxLength={2400} value={details}
        placeholder="예: 노트북·출입증 / 12월 18일 15시까지 / IT 데스크"
        disabled={disabled} onChange={event => setDetails(event.target.value)} /></label>}
    </div>
    {details.length > 2400 && <p role="status">안내 내용을 2,400자 이내로 줄여 주세요.</p>}
    <div className="employee-work-actions">
      <button type="submit" className="employee-work-button employee-work-primary"
        disabled={disabled || !employee || !topic || !details.trim() || details.length > 2400}>메일 미리보기</button>
      {(!askEmployee || !askTopic || !askDetails) && <button type="button" className="employee-work-button"
        disabled={disabled} onClick={() => setEditing(true)}>채운 내용 수정</button>}
    </div>
  </form>;
}

function MailReviewEditor({ draft, disabled, save, cancel }: {
  draft: LifecycleDraft; disabled: boolean; save: (subject: string, body: string, rephrase: boolean) => void; cancel: () => void;
}) {
  const [subject, setSubject] = useState(draft.subject);
  const [body, setBody] = useState(draft.body);
  const [rephrase, setRephrase] = useState(false);
  return <form className="employee-work-form" aria-label="메일 제목과 본문 수정" onSubmit={event => {
    event.preventDefault();
    if (subject.trim() && body.trim()) save(subject, body, rephrase);
  }}>
    <div className="employee-work-fields">
      <label className="employee-work-wide">제목<input required maxLength={300} value={subject}
        disabled={disabled} onChange={event => setSubject(event.target.value)} /></label>
      <label className="employee-work-wide">본문<textarea required rows={8} maxLength={20000} value={body}
        disabled={disabled} onChange={event => setBody(event.target.value)} /></label>
    </div>
    <label className="employee-work-checkbox"><input type="checkbox" checked={rephrase} disabled={disabled}
      onChange={event => setRephrase(event.target.checked)} />메모를 문장으로 다듬기</label>
    <div className="employee-work-actions">
      <button type="submit" className="employee-work-button employee-work-primary"
        disabled={disabled || !subject.trim() || !body.trim()}>수정 내용 확인</button>
      <button type="button" className="employee-work-button" disabled={disabled} onClick={cancel}>취소</button>
    </div>
  </form>;
}

export function LifecycleMailCard({ initial, initialDraft, disabled, exitNotice }: {
  initial: LifecycleMail; initialDraft?: LifecycleDraft; disabled: boolean; exitNotice?: ExitNoticeOptions;
}) {
  const [queue, setQueue] = useState(initial);
  const [draft, setDraft] = useState<LifecycleDraft | null>(initialDraft ?? null);
  const [editing, setEditing] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');

  async function run(action: () => Promise<void>, keepDraft = false) {
    if (busy || disabled) return;
    setBusy(true);
    setError('');
    setNotice('');
    try { await action(); }
    catch (reason) {
      if (!keepDraft) { setDraft(null); setEditing(false); }
      setError(reason instanceof Error ? reason.message : '입·퇴사 안내 메일을 확인하지 못했어요.');
    } finally { setBusy(false); }
  }

  function openDraft(item: LifecycleDraft) {
    setDraft(item);
    setEditing(false);
  }

  function decide(decision: 'approve' | 'reject') {
    if (!draft?.review || editing) return;
    void run(async () => {
      const { state } = await decideLifecycleMail(draft, decision);
      setQueue(previous => ({ ...previous, items: previous.items.map(item => item.id === draft.id ? { ...item, state } : item) }));
      setDraft({ ...draft, state, review: undefined });
      setNotice(decision === 'approve'
        ? draft.mode === 'test' ? '테스트 발송을 승인했습니다. 상태를 새로고침해 발송 결과를 확인할 수 있어요.'
          : '승인했습니다. 지정한 발송 시각에 처리됩니다.'
        : '반려했습니다.');
    });
  }

  return <section className="employee-work-result" aria-label="입퇴사 메일 승인" aria-busy={busy}>
    <div className="employee-work-actions">
      <button type="button" className="employee-work-button" disabled={busy || disabled}
        onClick={() => void run(async () => {
          setQueue(await loadLifecycleMail());
          if (draft) openDraft(await reviewLifecycleMail(draft.id));
        })}>상태 새로고침</button>
      {queue.enabled && queue.mode === 'preview' && <span>시연 모드</span>}
      {queue.enabled && queue.mode === 'test' && <span>테스트 수신함으로 실제 발송</span>}
    </div>
    {exitNotice && !draft && <ExitNoticeEditor options={exitNotice} disabled={busy || disabled}
      prepare={values => void run(async () => {
        const prepared = await prepareExitNotice(values);
        setQueue(await loadLifecycleMail());
        openDraft(prepared);
      })} />}
    {!queue.enabled && <p role="status">{queue.message}</p>}
    {queue.enabled && !queue.items.length && <p>DB에서 확인된 입·퇴사 메일이 없어요.</p>}
    {!exitNotice && !!queue.items.length && <div className="employee-work-table"><table>
      <caption>DB에서 준비한 입·퇴사 메일</caption>
      <thead><tr>{['구분', '직원', '입·퇴사일', '상태', '검토'].map(label => <th key={label} scope="col">{label}</th>)}</tr></thead>
      <tbody>{queue.items.map(item => <tr key={item.id}>
        <td>{item.notice_label ?? (item.kind === 'hire' ? '입사' : item.kind === 'exit' ? '퇴사' : '확인 필요')}</td>
        <th scope="row">{item.employee_name || '이름 미확인'}</th>
        <td>{item.effective_date || '미확인'}</td><td>{STATUSES[item.state]}</td>
        <td><button type="button" className="employee-work-button" disabled={disabled || busy || item.state === 'withdrawn'}
          aria-label={item.employee_name + ' 메일 미리보기'} onClick={() => void run(async () => openDraft(await reviewLifecycleMail(item.id)))}>미리보기</button></td>
      </tr>)}</tbody>
    </table></div>}
    {draft && <section className="employee-work-form" aria-label="메일 미리보기">
      <h4>메일 미리보기</h4>
      <p>받는 사람 {draft.recipient || '미확인'}</p>
      <p>보내는 사람 {draft.sender || '미확인'}</p>
      <p>{draft.notice_label ? '승인 후 발송' : '발송 예정 ' + (draft.scheduled_at?.replace('T', ' ') || '미확인')} · {STATUSES[draft.state]}</p>
      {editing && draft.review ? <MailReviewEditor key={draft.revision} draft={draft} disabled={busy || disabled}
        cancel={() => { setEditing(false); setError(''); }} save={(subject, body, rephrase) => void run(async () => {
          openDraft(await editLifecycleMail(draft, subject, body, rephrase));
          setNotice('수정한 제목과 본문을 확인해 주세요.');
        }, true)} /> : <>
        <p>제목 {draft.subject || '미확인'}</p>
        <pre className="employee-work-preview">{draft.body}</pre>
      </>}
      {!!draft.missing.length && <p role="status">확인 필요 {draft.missing.join(' · ')}</p>}
      <small>인사 원장 버전 {draft.source_version || '미확인'} · 양식 버전 {draft.template_version || '미확인'}</small>
      {draft.public_source && <details className="chat-rule-basis">
        <summary>근거 및 출처</summary>
        <p>{draft.public_source.publisher} · 공개 메일 양식 발췌 번역 · 시연{draft.review_edited ? ' · 담당자 수정본' : ''}</p>
        <a href={draft.public_source.url} target="_blank" rel="noreferrer">{draft.public_source.title}</a>
      </details>}
      {draft.review && !editing && <div className="employee-work-actions">
        <button type="button" className="employee-work-button" disabled={busy || disabled}
          onClick={() => { setNotice(''); setEditing(true); }}>수정</button>
        <button type="button" className="employee-work-button employee-work-primary" disabled={busy || disabled}
          onClick={() => decide('approve')}>{APPROVAL_LABELS[draft.mode]}</button>
        <button type="button" className="employee-work-button" disabled={busy || disabled} onClick={() => decide('reject')}>반려</button>
      </div>}
    </section>}
    {notice && <p role="status">{notice}</p>}
    {error && <p className="employee-work-error" role="alert">{error}</p>}
  </section>;
}
