import { useRef, useState, type FormEvent } from 'react';
import { ResultTable } from './EmployeeWorkCard';
import { ControlError, useControl } from './operations';
import { LifecycleMailCard } from './LifecycleMailCard';
import { connectOnboarding, FIRST_DAY_FIELDS, ONBOARDING_CHAT_API, registerNewHires, saveWelcomeDetails,
  type DeliveryState, type FirstDayContext, type FirstDayUpdate, type NewHire, type OnboardingReply, type RegistrationEntry } from './onboardingChat';

const REGISTRATION_FIELDS: { name: keyof RegistrationEntry; label: string; type: string; maxLength?: number; pattern?: string; optional?: boolean }[] = [
  { name: 'hire_number', label: '관리번호', type: 'text', maxLength: 32, pattern: '[A-Za-z0-9][A-Za-z0-9\\-]{0,31}' },
  { name: 'name', label: '이름', type: 'text', maxLength: 80 },
  { name: 'recipient', label: '이메일', type: 'email', maxLength: 254 },
  { name: 'starts_on', label: '입사일', type: 'date' },
  { name: 'department', label: '부서', type: 'text', maxLength: 80 },
  { name: 'job_title', label: '직무', type: 'text', maxLength: 80, optional: true },
];

const MAIL_STATES: Record<Exclude<DeliveryState, 'accepted'>, string> = {
  queued: '발송 대기', sending: '발송 중', preview: '시연 처리 완료',
  failed: '발송 실패', uncertain: '발송 여부 확인 필요',
};

function mailStatus(hire: NewHire) {
  if (hire.welcome?.state === 'queued' && hire.welcome.mode === 'preview') return '시연 처리 대기';
  if (hire.welcome?.state === 'accepted') return hire.welcome.provider === 'gmail' ? 'Gmail 발송 요청 접수' : 'Microsoft 365 발송 요청 접수';
  if (hire.welcome) return MAIL_STATES[hire.welcome.state];
  return hire.recipient ? '발송 요청 전' : '이메일 필요';
}

function DeliveryStatus({ delivery, active }: { delivery: NonNullable<OnboardingReply['delivery']>; active: boolean }) {
  const targetRows = (data: { items: NewHire[] } | null) => data?.items.filter(item => delivery.hireNumbers.includes(item.hire_number)) ?? [];
  const { data, error } = useControl<{ items: NewHire[] }>(
    `${ONBOARDING_CHAT_API}/status?starts_on=${encodeURIComponent(delivery.date)}`,
    true,
    active ? result => targetRows(result).some(item => item.welcome?.state === 'queued' || item.welcome?.state === 'sending') ? 3000 : 0 : 0,
  );
  if (error) return <p role="status">메일 상태를 불러오지 못했어요. 명단을 다시 조회해 주세요.</p>;
  if (!data) return <p role="status">메일 상태를 확인하고 있어요.</p>;
  const rows = targetRows(data).map(item => [item.name, item.recipient ?? '—', mailStatus(item)]);
  return <div aria-live="polite"><ResultTable table={{ title: '입사 안내 메일 처리 상태', columns: ['이름', '이메일', '상태'], rows }} /></div>;
}

function AccessForm({ disabled, retry }: { disabled: boolean; retry: () => void }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  async function authorize(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy || disabled) return;
    const form = event.currentTarget;
    const code = new FormData(form).get('access');
    form.reset();
    if (typeof code !== 'string' || !code) return;
    setBusy(true);
    setError('');
    try {
      await connectOnboarding(code);
      retry();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : '입사 안내에 연결하지 못했어요.');
    } finally {
      setBusy(false);
    }
  }
  return <form className="employee-work-form" onSubmit={authorize}>
    <div className="employee-work-fields"><label>입사 안내 접속 키
      <input type="password" name="access" autoComplete="current-password" required maxLength={128} disabled={busy || disabled} />
    </label></div>
    {error && <p className="employee-work-error" role="alert">{error}</p>}
    <button type="submit" className="employee-work-button employee-work-primary" disabled={busy || disabled}>입사 안내 연결</button>
  </form>;
}

function RegistrationForm({ disabled, onRegistered }: { disabled: boolean; onRegistered: (reply: OnboardingReply) => void }) {
  const [rows, setRows] = useState([0]);
  const nextRow = useRef(1);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [needsAccess, setNeedsAccess] = useState(false);

  function addRow() {
    const id = nextRow.current++;
    setRows(previous => [...previous, id]);
  }

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy || disabled || needsAccess) return;
    const values = new FormData(event.currentTarget);
    const value = (row: number, field: keyof RegistrationEntry) => String(values.get(`${row}-${field}`) ?? '').trim();
    const entries = rows.map(row => ({
      hire_number: value(row, 'hire_number'), name: value(row, 'name'), recipient: value(row, 'recipient'),
      starts_on: value(row, 'starts_on'), department: value(row, 'department'), job_title: value(row, 'job_title'),
    }));
    setBusy(true);
    setError('');
    try {
      onRegistered(await registerNewHires(entries));
    } catch (reason) {
      if (reason instanceof ControlError && reason.status === 401) setNeedsAccess(true);
      else setError(reason instanceof Error ? reason.message : '신규 입사자 명단을 등록하지 못했어요.');
    } finally {
      setBusy(false);
    }
  }

  return <>
    <form className="employee-work-form" aria-label="신규 입사자 등록 양식" aria-busy={busy} onSubmit={save}>
      {rows.map((row, index) => <fieldset className="employee-work-hire" key={row} disabled={busy || disabled}>
        <legend>입사자 {index + 1}</legend>
        <div className="employee-work-fields">
          {REGISTRATION_FIELDS.map(field => <label key={field.name}>
            <span>{field.label}{field.optional && <small>선택</small>}</span>
            <input name={`${row}-${field.name}`} type={field.type} required={!field.optional} maxLength={field.maxLength}
              pattern={field.pattern} title={field.pattern ? '영문 또는 숫자로 시작하고 하이픈을 포함할 수 있습니다.' : undefined} />
          </label>)}
        </div>
        {rows.length > 1 && <button type="button" className="employee-work-button" aria-label={`입사자 ${index + 1} 삭제`}
          onClick={() => setRows(previous => previous.filter(id => id !== row))}>삭제</button>}
      </fieldset>)}
      {error && <p className="employee-work-error" role="alert">{error}</p>}
      <div className="employee-work-actions">
        <button type="button" className="employee-work-button" onClick={addRow} disabled={busy || disabled}>입사자 추가</button>
        <button type="submit" className="employee-work-button employee-work-primary" disabled={busy || disabled || needsAccess}>
          {busy ? '등록 중' : '등록'}
        </button>
      </div>
    </form>
    {needsAccess && <AccessForm disabled={busy || disabled} retry={() => setNeedsAccess(false)} />}
  </>;
}

function FirstDayForm({ context, disabled, onUpdated }: {
  context: FirstDayContext; disabled: boolean; onUpdated: (reply: OnboardingReply) => void;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy || disabled) return;
    const form = new FormData(event.currentTarget);
    const updates = context.needed.flatMap(({ hire_number, fields }) => {
      const update: FirstDayUpdate = { hire_number };
      for (const field of fields) {
        const value = String(form.get(`${hire_number}-${field}`) ?? '').trim();
        if (value) update[field] = value;
      }
      return fields.some(field => update[field]) ? [update] : [];
    });
    if (!updates.length) {
      setError('반영할 항목을 입력해 주세요.');
      return;
    }
    setBusy(true);
    setError('');
    try {
      onUpdated(await saveWelcomeDetails(context, updates));
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : '첫 출근 정보를 저장하지 못했어요.');
    } finally {
      setBusy(false);
    }
  }

  return <form className="employee-work-form" aria-label="입사 안내 보완 양식" aria-busy={busy} onSubmit={save}>
    {context.needed.length === 1 && <p>채팅에 ‘첫 출근 시간은 오전 9시’처럼 항목과 값을 적어도 돼요.</p>}
    {context.needed.map(hire => <fieldset className="employee-work-hire" disabled={busy || disabled} key={hire.hire_number}>
      <legend>{hire.name} · {hire.hire_number}</legend>
      <div className="employee-work-fields">
        {hire.fields.map(field => {
          const { label, example, maxLength } = FIRST_DAY_FIELDS[field];
          const props = { name: `${hire.hire_number}-${field}`, placeholder: example, maxLength };
          return <label key={field}>
            <span>{label}</span>
            {field === 'preparation' ? <textarea {...props} rows={3} /> : <input {...props} />}
          </label>;
        })}
      </div>
    </fieldset>)}
    {error && <p className="employee-work-error" role="alert">{error}</p>}
    <button type="submit" className="employee-work-button employee-work-primary" disabled={busy || disabled}>
      {busy ? '저장 중' : '입력 반영'}
    </button>
  </form>;
}

export function OnboardingChatCard({ reply, active, disabled, ask, retry, onRegistered }: {
  reply: OnboardingReply; active: boolean; disabled: boolean; ask: (text: string) => void; retry: () => void;
  onRegistered: (reply: OnboardingReply) => void;
}) {
  const roster = reply.roster;
  const rows = roster?.items.length ? roster.items.map(item => [item.name, item.hire_number, item.department, item.job_title || '—', item.starts_on,
    item.recipient ?? '미등록', mailStatus(item)]) : null;
  const gmail = roster?.date && roster.delivery?.provider === 'gmail' ? roster.delivery : null;
  return <section className="employee-work-result" aria-label={reply.title ?? '신규 입사자 업무 결과'}>
    {reply.title && <h3>{reply.title}</h3>}
    <p>{reply.text}</p>
    {active && reply.needsAccess && <AccessForm disabled={disabled} retry={retry} />}
    {active && !reply.needsAccess && reply.next?.kind === 'registration' &&
      <RegistrationForm disabled={disabled} onRegistered={onRegistered} />}
    {active && reply.lifecycle && <LifecycleMailCard initial={reply.lifecycle} initialDraft={reply.lifecycleDraft}
      exitNotice={reply.exitNotice} disabled={disabled} />}
    {rows && <ResultTable table={{ title: '신규 입사자 목록', columns: ['이름', '관리번호', '부서', '직무', '입사일', '이메일', '메일 상태'], rows }} />}
    {gmail?.sender && <p>Gmail 발신 계정 {gmail.sender}{!gmail.configured && ' · 인증 필요'}</p>}
    {reply.instructions && <p>{reply.instructions}</p>}
    {active && !reply.needsAccess && reply.next?.kind === 'first-day' &&
      <FirstDayForm context={reply.next.context} disabled={disabled} onUpdated={onRegistered} />}
    {roster?.mail && <>
      {roster.mode === 'preview' && <p>시연 모드에서는 메일이 실제로 발송되지 않아요.</p>}
      <details className="chat-rule-basis" open={active && reply.next?.kind === 'confirm'}>
        <summary>메일 미리보기</summary>
        <ul>{roster.mail.drafts.map(draft => <li key={draft.hire_number}>
          <strong>{draft.subject}</strong>
          <p>받는 사람 {draft.recipient}</p>
          <pre>{draft.body}</pre>
        </li>)}</ul>
      </details>
    </>}
    {reply.delivery && <DeliveryStatus delivery={reply.delivery} active={active} />}
    {active && reply.choices && <div className="employee-work-actions">
      {reply.choices.map((choice, index) => <button type="button" key={choice} disabled={disabled}
        className={'employee-work-button' + (index === 0 && reply.next?.kind === 'confirm' ? ' employee-work-primary' : '')}
        onClick={() => ask(choice)}>{choice}</button>)}
    </div>}
    {roster && <details className="chat-rule-basis">
      <summary>근거 및 출처</summary>
      <p>로그인 계정의 신규 입사자 등록 기록{roster.date && ` · 입사일 ${roster.date}`}</p>
    </details>}
  </section>;
}
