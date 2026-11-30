import { useState } from 'react';
import { Download } from 'lucide-react';
import { prepareOffboardingPdf, reviewOffboardingDraft, type OffboardingDraft, type OffboardingPlan, type OffboardingPreparation } from './offboarding';

function saveFile(blob: Blob, name: string) {
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = name;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

const ACTION_LABELS: Record<string, string> = {
  settlement: '퇴직월 보수 규정 보기',
};
const DRAFT_TITLES = { resignation: '사직원 초안', handover: '업무 인수인계서 초안' };

function Checklist({ plan, disabled, send }: {
  plan: OffboardingPlan; disabled: boolean; send: (question: string) => void;
}) {
  const [exitDay, setExitDay] = useState(plan.exit_day);
  const [lastDay, setLastDay] = useState(plan.last_day);
  const [checked, setChecked] = useState<Record<string, boolean>>({});
  const checkedCount = plan.steps.filter(step => checked[step.key]).length;

  function download() {
    const lines = ['퇴사 준비 목록', `퇴사일 ${exitDay || '미입력'}`, `마지막 근무일 ${lastDay || '미입력'}`, '',
      ...plan.steps.map(step => `${checked[step.key] ? '[확인]' : '[미확인]'} ${step.title} — ${step.detail}`)];
    saveFile(new Blob([lines.join('\n')], { type: 'text/plain;charset=utf-8' }), '퇴사-준비-목록.txt');
  }

  return <section className="employee-work-form" aria-label="퇴사 준비 체크리스트">
    <div className="employee-work-fields">
      <label>퇴사일<input type="date" value={exitDay} onChange={event => setExitDay(event.target.value)} /></label>
      <label>마지막 근무일<input type="date" value={lastDay} onChange={event => setLastDay(event.target.value)} /></label>
    </div>
    <div className="employee-work-form-header">
      <h4>퇴사 준비 체크리스트</h4>
      <span role="status">내가 확인한 항목 {checkedCount}/{plan.steps.length}</span>
    </div>
    <ul className="offboarding-checklist">
      {plan.steps.map(step => <li key={step.key}>
        <label className="employee-work-checkbox">
          <input type="checkbox" checked={checked[step.key] === true}
            onChange={event => setChecked(previous => ({ ...previous, [step.key]: event.target.checked }))} />
          <span><strong>{step.title}</strong><small>{step.detail}</small></span>
        </label>
        {step.prompt && <button type="button" className="employee-work-button" disabled={disabled} onClick={() => {
          const prompt = step.prompt!;
          send(prompt);
        }}>{ACTION_LABELS[step.key] || step.title}</button>}
      </li>)}
    </ul>
    <section aria-label="퇴사 서류 초안">
      <h4>퇴사 서류 초안</h4>
      {plan.drafts.map(draft => <details className="chat-rule-basis offboarding-plan-draft" key={draft.template}>
        <summary>{DRAFT_TITLES[draft.template]}</summary>
        <DocumentDraft draft={draft} disabled={disabled} suggestedDay={draft.template === 'resignation' ? exitDay : undefined} />
      </details>)}
    </section>
    <button type="button" className="employee-work-button" onClick={download}><Download size={15} /> 준비 목록 다운로드</button>
  </section>;
}

function DocumentValues({ fields, values }: { fields: OffboardingDraft['fields']; values: Record<string, string> }) {
  return <dl className="offboarding-draft-summary">
    {fields.filter(field => values[field.key]).map(field => <div key={field.key}>
      <dt>{field.label}</dt><dd>{values[field.key]}</dd>
    </div>)}
  </dl>;
}

function DocumentDraft({ draft, disabled, suggestedDay }: { draft: OffboardingDraft; disabled: boolean; suggestedDay?: string }) {
  const [edits, setEdits] = useState<Record<string, string>>({});
  const [reviewed, setReviewed] = useState<Record<string, string> | null>(null);
  const [processing, setProcessing] = useState<'review' | 'download' | null>(null);
  const [error, setError] = useState('');
  const [editing, setEditing] = useState(false);
  const base = (field: OffboardingDraft['fields'][number]) => field.key === 'day' ? suggestedDay ?? field.value : field.value;
  const values = Object.fromEntries(draft.fields.map(field =>
    [field.key, edits[field.key] ?? base(field)]));
  const filling = editing ? draft.fields : draft.fields.filter(field => field.required && !base(field).trim());
  const filled = editing ? [] : draft.fields.filter(field => !filling.includes(field) && values[field.key]);
  const missing = draft.fields.filter(field => field.required && !values[field.key].trim());
  const reviewCurrent = reviewed && draft.fields.every(field => (reviewed[field.key] ?? '') === values[field.key]);

  function change(key: string, value: string) {
    setEdits(previous => ({ ...previous, [key]: value }));
    setReviewed(null);
    setError('');
  }

  async function review() {
    if (disabled || processing || missing.length) return;
    setProcessing('review');
    setError('');
    try {
      const prepared = await reviewOffboardingDraft(draft.template, values);
      const changed = draft.fields.filter(field => (prepared[field.key] ?? '') !== values[field.key]);
      setEdits(previous => ({ ...previous, ...Object.fromEntries(changed.map(field => [field.key, prepared[field.key] ?? ''])) }));
      setEditing(false);
      setReviewed(prepared);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : '작성 내용을 확인하지 못했어요.');
    } finally {
      setProcessing(null);
    }
  }

  async function download() {
    if (!reviewed || !reviewCurrent || processing || disabled) return;
    setProcessing('download');
    setError('');
    try {
      const file = await prepareOffboardingPdf(draft.template, reviewed);
      saveFile(file, draft.template === 'resignation' ? '사직원-작성초안.pdf' : '업무-인수인계서-작성초안.pdf');
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'PDF를 다운로드하지 못했어요.');
    } finally {
      setProcessing(null);
    }
  }

  if (reviewCurrent) return <section className="employee-work-preview" aria-label="퇴사 서류 작성 내용">
    <h4>작성 내용</h4>
    <DocumentValues fields={draft.fields} values={values} />
    <div className="employee-work-actions">
      <button type="button" className="employee-work-button" disabled={disabled || !!processing}
        onClick={() => { setReviewed(null); setEditing(true); setError(''); }}>수정</button>
      <button type="button" className="employee-work-button" onClick={() => void download()} disabled={disabled || !!processing}>
        <Download size={15} /> {processing === 'download' ? 'PDF 준비 중' : '공개 원본 기입본 PDF 다운로드'}
      </button>
    </div>
    {error && <p className="employee-work-error" role="alert">{error}</p>}
  </section>;

  return <form className="employee-work-form" aria-label="퇴사 문서 작성표" onSubmit={event => {
    event.preventDefault();
    void review();
  }}>
    {!!filled.length && <div className="employee-work-preview"><DocumentValues fields={filled} values={values} /></div>}
    {missing.length > 0 && <p role="status">더 필요한 항목 {missing.map(field => field.label).join(' · ')}</p>}
    {!!filling.length && <div className="employee-work-fields">
      {filling.map(field => <label key={field.key} className={field.kind === 'multiline' ? 'employee-work-wide' : ''}>
        <span>{field.label}{field.required && <small>필수</small>}</span>
        {field.kind === 'multiline'
          ? <textarea rows={3} required={field.required} maxLength={1600} value={values[field.key]}
              onChange={event => change(field.key, event.target.value)} disabled={!!processing} />
          : <input type={field.kind} required={field.required} maxLength={250} value={values[field.key]}
              onChange={event => change(field.key, event.target.value)} disabled={!!processing} />}
      </label>)}
    </div>}
    <div className="employee-work-actions">
      <button type="submit" className="employee-work-button employee-work-primary" disabled={disabled || !!processing || !!missing.length}>
        {processing === 'review' ? '확인 중' : '작성 내용 확인'}
      </button>
      {!!filled.length && <button type="button" className="employee-work-button" disabled={disabled || !!processing}
        onClick={() => setEditing(true)}>채운 내용 수정</button>}
    </div>
    {error && <p className="employee-work-error" role="alert">{error}</p>}
  </form>;
}

export function OffboardingCard({ preparation, disabled, send }: {
  preparation: OffboardingPreparation; disabled: boolean; send: (question: string) => void;
}) {
  return preparation.kind === 'plan' ? <Checklist plan={preparation} disabled={disabled} send={send} />
    : <DocumentDraft draft={preparation} disabled={disabled} />;
}
