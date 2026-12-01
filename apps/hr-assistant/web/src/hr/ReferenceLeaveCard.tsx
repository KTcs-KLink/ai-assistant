import { useEffect, useRef, useState, type FormEvent } from 'react';
import { ArrowUpRight, BookOpen, Calculator, ClipboardCheck, Download, FileText, GitCompareArrows, RotateCcw } from 'lucide-react';
import { Link } from 'react-router-dom';
import { workSource } from './employeeWork';
import { PublicFormEvidence } from './publicForm';
import { checkLeaveInputs, downloadLeaveDraft, LEAVE_TEMPLATES, type LeaveFileFormat,
  type LeaveTemplate, type ReferenceLeaveDraft } from './referenceLeave';
import './reference-leave.css';

const actions = [
  { title: '연차 계산', detail: '입력한 부여일수와 사용량으로 계산', question: '연차 계산해줘', Icon: Calculator },
  { title: '신청 조건 확인', detail: '휴가·휴직 유형과 기간 점검', question: '휴가 신청 조건 확인해줘', Icon: ClipboardCheck },
  { title: '한전 규정 안내', detail: '답변과 함께 관련 원문 확인', question: '휴가는 미리 허가받아야 하나요?', Icon: BookOpen },
  { title: '휴가 신청서', detail: '연차·반차·시간 연차 등 초안', question: '휴가 신청서 작성해줘', Icon: FileText },
  { title: '휴직 신청서', detail: '유형·기간·사유를 넣어 초안 작성', question: '휴직 신청서 작성해줘', Icon: FileText },
  { title: '복직 신청서', detail: '복직일과 사유를 직접 입력', question: '복직 신청서 작성해줘', Icon: RotateCcw },
];

export function ReferenceLeaveFeatures({ ask, disabled }: { ask: (question: string) => void; disabled: boolean }) {
  return <section className="reference-leave-features" aria-label="휴가·휴직 기능">
    <Link className="reference-leave-reconcile" to="/hr/leave-reconciliation">
      <GitCompareArrows size={21} aria-hidden="true" />
      <span><strong>휴가·근태 대조</strong><small>승인 내역과 근태 파일에서 반영 오류 확인</small></span>
      <ArrowUpRight size={16} aria-hidden="true" />
    </Link>
    <div className="reference-leave-actions">
      {actions.map(({ title, detail, question, Icon }) => <button key={title} type="button" disabled={disabled} onClick={() => ask(question)}>
        <Icon size={19} aria-hidden="true" />
        <span><strong>{title}</strong><small>{detail}</small></span>
        <ArrowUpRight size={14} aria-hidden="true" />
      </button>)}
    </div>
    <dl className="reference-leave-connections">
      <dt>잔여 연차·맞춤 일정</dt><dd>본인 연차 원장과 근무표 연결 필요</dd>
      <dt>신청 접수·결재·후속 업무</dt><dd>회사 업무 시스템 연결 필요</dd>
    </dl>
  </section>;
}

const units = ['종일', '오전 반차', '오후 반차', '시간 연차'];
const valuesOf = (draft: ReferenceLeaveDraft) => Object.fromEntries(draft.fields.map(field => [field.key, field.value]));

export function ReferenceLeaveCard({ draft, ask }: { draft: ReferenceLeaveDraft; ask: (question: string) => void }) {
  const [result, setResult] = useState(draft);
  const [values, setValues] = useState(() => valuesOf(draft));
  const [dirty, setDirty] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const controller = useRef<AbortController | null>(null);
  useEffect(() => () => controller.current?.abort(), []);

  async function run(action: (signal: AbortSignal) => Promise<void>) {
    if (controller.current) return;
    const current = new AbortController();
    controller.current = current;
    setBusy(true);
    setError('');
    try {
      await action(AbortSignal.any([current.signal, AbortSignal.timeout(30000)]));
    } catch (reason) {
      if (!current.signal.aborted) setError(reason instanceof Error ? reason.message : '다시 시도해 주세요.');
    } finally {
      controller.current = null;
      if (!current.signal.aborted) setBusy(false);
    }
  }

  function setField(key: string, value: string) {
    setValues(previous => {
      const next = { ...previous, [key]: value };
      if (key === 'leave_kind' && value.trim() !== '연차' && 'leave_unit' in next) {
        next.leave_unit = '';
        next.leave_minutes = '';
      }
      if (key === 'leave_unit' && value !== '시간 연차') next.leave_minutes = '';
      return next;
    });
    setDirty(true);
    setError('');
  }

  async function check(template = result.template) {
    await run(async signal => {
      const next = await checkLeaveInputs({
        template, intent: result.intent, values: template === result.template ? values : {},
      }, signal);
      signal.throwIfAborted();
      setResult(next);
      setValues(valuesOf(next));
      setDirty(false);
    });
  }

  async function download(format: LeaveFileFormat) {
    await run(async signal => {
      const file = await downloadLeaveDraft({ template: result.template, intent: 'draft', values }, format, signal);
      signal.throwIfAborted();
      const url = URL.createObjectURL(file);
      const link = document.createElement('a');
      link.href = url;
      link.download = LEAVE_TEMPLATES[result.template].replaceAll(' ', '-') + '-초안.' + format;
      document.body.append(link);
      link.click();
      link.remove();
      window.setTimeout(() => URL.revokeObjectURL(url), 1000);
    });
  }

  const condition = result.intent === 'check';
  const fields = result.fields.filter(field => {
    if (field.key === 'leave_unit') return values.leave_kind?.trim() === '연차';
    if (field.key === 'leave_minutes') return values.leave_kind?.trim() === '연차' && values.leave_unit === '시간 연차';
    return true;
  });
  const submit = (event: FormEvent<HTMLFormElement>) => { event.preventDefault(); void check(); };
  const policyQuestion = result.template === 'return_to_work' ? '한전 복직 절차와 필요한 서류를 알려줘'
    : result.template === 'leave_of_absence' ? '한전 휴직 신청 절차와 필요한 서류를 알려줘'
    : '한전 휴가 신청 절차와 필요한 서류를 알려줘';

  return <section className="employee-work-result reference-leave-draft" aria-label={condition ? '휴가·휴직 신청 조건 확인' : result.title + ' 초안'}>
    <h3>{condition ? '휴가·휴직 신청 조건 확인' : result.title + ' 초안'}</h3>
    <p>입력한 항목을 점검한 뒤 초안 파일을 받을 수 있어요.</p>
    <form className="employee-work-form" onSubmit={submit}>
      {condition && <label className="reference-leave-template">
        신청 종류
        <select value={result.template} disabled={busy} onChange={event => void check(event.target.value as LeaveTemplate)}>
          {Object.entries(LEAVE_TEMPLATES).map(([key, label]) => <option value={key} key={key}>{label}</option>)}
        </select>
      </label>}
      <div className="employee-work-fields">
        {fields.map(field => <label key={field.key} className={field.kind === 'multiline' ? 'employee-work-wide' : undefined}>
          <span>{field.label}{field.required && (!condition || field.key !== 'reason') && <small>필수</small>}</span>
          {field.key === 'leave_unit'
            ? <select value={values[field.key] ?? ''} disabled={busy} onChange={event => setField(field.key, event.target.value)}>
              <option value="">선택해 주세요</option>
              {values.leave_unit && !units.includes(values.leave_unit) && <option value={values.leave_unit}>{values.leave_unit} (확인 필요)</option>}
              {units.map(unit => <option key={unit}>{unit}</option>)}
            </select>
            : field.kind === 'multiline'
              ? <textarea value={values[field.key] ?? ''} disabled={busy} rows={3} maxLength={1600} onChange={event => setField(field.key, event.target.value)} />
              : <input value={values[field.key] ?? ''} type={field.kind} disabled={busy} autoComplete="off" maxLength={250}
                min={field.kind === 'number' ? 1 : undefined} onChange={event => setField(field.key, event.target.value)} />}
        </label>)}
      </div>
      <div className="employee-work-preview" aria-live="polite">
        {dirty ? <p>입력한 값을 바꿨어요. ‘입력 점검’을 눌러 다시 확인해 주세요.</p> : <>
          {result.missing.length > 0 && <p><strong>입력할 항목</strong> {result.missing.join(' · ')}</p>}
          {result.issues.length > 0 && <ul className="employee-work-error">{result.issues.map(issue => <li key={issue}>{issue}</li>)}</ul>}
          {result.checked.length > 0 && <ul>{result.checked.map(detail => <li key={detail}>{detail}</li>)}</ul>}
        </>}
        <p><strong>추가 자료가 필요한 항목</strong> {result.unverified.join(' · ')}</p>
      </div>
      <div className="employee-work-actions">
        <button className="employee-work-button employee-work-primary" type="submit" disabled={busy}>{busy ? '처리 중…' : '입력 점검'}</button>
        <button className="employee-work-button" type="button" disabled={busy || dirty || result.issues.length > 0} onClick={() => void download('docx')}>
          <Download size={14} /> Word 초안
        </button>
        <button className="employee-work-button" type="button" disabled={busy || dirty || result.issues.length > 0} onClick={() => void download('pdf')}>
          <Download size={14} /> PDF 초안
        </button>
      </div>
      {error && <p role="alert" className="employee-work-error">{error}</p>}
      <p className="reference-leave-note">파일은 미제출 초안입니다. 비어 있는 항목은 직접 채워 주세요.</p>
    </form>
    <details className="chat-rule-basis">
      <summary>근거 및 원본 양식</summary>
      {result.sources.map(source => {
        const path = workSource(source.path);
        return path && <p key={path}><a href={path} target="_blank" rel="noreferrer">{source.title}</a></p>;
      })}
      {result.public_form && <PublicFormEvidence form={result.public_form} />}
      <button className="employee-work-button" type="button" onClick={() => ask(policyQuestion)}>관련 한전 규정 질문</button>
    </details>
  </section>;
}
