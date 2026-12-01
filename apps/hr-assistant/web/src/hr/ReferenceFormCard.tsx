import { useState } from 'react';
import { Download } from 'lucide-react';
import BusinessLineItems from './business/BusinessLineItems';
import './business/business.css';
import { PublicFormEvidence } from './publicForm';
import { FORM_TEXT_LIMIT } from './formDraft';
import {
  downloadReferenceForm, prepareReferenceForm, reviewReferenceForm,
  type FormChoice, type FormGroup, type ReferenceDraft, type ReferenceField, type ReferenceForm,
} from './referenceForms';

const GROUPS: Record<FormGroup, string> = { employee: '직원용 양식', report: '보고서', approval: '전자결재 서식' };
const REQUIRED_GROUPS: Record<string, { keys: string[]; label: string }> = {
  'employee:attendance_fix': { keys: ['check_in', 'check_out', 'end_day', 'break_minutes'], label: '정정할 근태 항목 중 하나' },
  'employee:profile_change': { keys: ['address', 'phone'], label: '새 주소 또는 새 연락처' },
};

function fieldsToValues(fields: ReferenceField[]) {
  return Object.fromEntries(fields.map(field => [field.key, field.value]));
}

function hasValue(value: string) {
  return !!value.trim() && value.trim() !== '[]';
}

function FormPicker({ choice, disabled, onPrepared }: {
  choice: FormChoice; disabled: boolean; onPrepared: (draft: ReferenceDraft) => void;
}) {
  const [selected, setSelected] = useState('');
  const [notes, setNotes] = useState(choice.text);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  async function prepare() {
    setBusy(true);
    setError('');
    try {
      onPrepared(await prepareReferenceForm(selected, notes));
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : '양식 초안을 만들지 못했어요.');
    } finally {
      setBusy(false);
    }
  }
  return <form className="employee-work-form" aria-label="작성할 양식 고르기" onSubmit={event => {
    event.preventDefault();
    if (selected && !busy && !disabled) void prepare();
  }}>
    <div className="employee-work-fields">
      <label className="employee-work-wide">
        양식
        <select required value={selected} disabled={busy || disabled} onChange={event => setSelected(event.target.value)}>
          <option value="">양식을 선택하세요</option>
          {Object.entries(GROUPS).map(([group, label]) => {
            const rows = choice.options.filter(option => option.group === group);
            return rows.length > 0 && <optgroup key={group} label={`${label} ${rows.length}종`}>
              {rows.map(option => <option key={option.target} value={option.target}>{option.title}</option>)}
            </optgroup>;
          })}
        </select>
      </label>
      <label className="employee-work-wide">
        작성할 글이나 메모
        <textarea rows={3} value={notes} maxLength={FORM_TEXT_LIMIT} disabled={busy || disabled}
          onChange={event => setNotes(event.target.value)} />
      </label>
    </div>
    <button type="submit" className="employee-work-button employee-work-primary" disabled={!selected || busy || disabled}>
      {busy ? '작성 중' : '초안 작성'}
    </button>
    {error && <p className="employee-work-error" role="alert">{error}</p>}
  </form>;
}

function FieldInput({ field, value, disabled, onChange }: {
  field: ReferenceField; value: string; disabled: boolean; onChange: (value: string) => void;
}) {
  const label = <span>{field.label}{field.required && <small>필수</small>}</span>;
  if (field.kind === 'line_items') return <div className="employee-work-wide">
    <strong>{label}</strong>
    <BusinessLineItems field={field} value={value} onChange={onChange} disabled={disabled} readOnly={false} />
  </div>;
  return <label className={field.kind === 'multiline' ? 'employee-work-wide' : undefined}>
    {label}
    {field.kind === 'select'
      ? <select required={field.required} disabled={disabled} value={value} onChange={event => onChange(event.target.value)}>
        <option value="">선택하세요</option>
        {field.options.map(option => <option key={option}>{option}</option>)}
      </select>
      : field.kind === 'multiline'
        ? <textarea rows={3} required={field.required} disabled={disabled} maxLength={field.max_length}
          value={value} onChange={event => onChange(event.target.value)} />
        : <input type={field.kind} required={field.required} disabled={disabled} maxLength={field.max_length}
          value={value} onChange={event => onChange(event.target.value)} />}
  </label>;
}

function DocumentContent({ fields, sections }: { fields: ReferenceField[]; sections: ReferenceDraft['sections'] }) {
  const listed = fields.filter(field => field.key !== 'transcript' && hasValue(field.value));
  return <>
    {listed.length > 0 && <dl className="reference-form-values">{listed.map(field => <div key={field.key}>
      <dt>{field.label}</dt>
      <dd>{field.kind === 'line_items'
        ? <BusinessLineItems field={field} value={field.value} disabled readOnly onChange={() => {}} />
        : field.kind === 'datetime-local' ? field.value.replace('T', ' ') : field.value}</dd>
    </div>)}</dl>}
    {sections.map(section => <div key={section.title}>
      <h5>{section.title}</h5>
      <ul>{section.lines.map((line, index) => <li key={index}>{line}</li>)}</ul>
    </div>)}
  </>;
}

function DraftEditor({ draft, disabled }: { draft: ReferenceDraft; disabled: boolean }) {
  const [values, setValues] = useState(() => fieldsToValues(draft.fields));
  const [reviewed, setReviewed] = useState<ReferenceDraft | null>(null);
  const [editing, setEditing] = useState(false);
  const [busy, setBusy] = useState<'review' | 'download' | null>(null);
  const [error, setError] = useState('');
  const group = REQUIRED_GROUPS[draft.target];
  const initialNeedsGroup = group && !group.keys.some(key => draft.fields.some(field => field.key === key && hasValue(field.value)));
  const needsGroup = initialNeedsGroup && !group.keys.some(key => hasValue(values[key] ?? ''));
  const missing = draft.fields.filter(field => field.required && !hasValue(values[field.key])).map(field => field.label);
  if (needsGroup) missing.push(group.label);
  const filling = editing ? draft.fields : draft.fields.filter(field =>
    (field.required && !hasValue(field.value)) || (initialNeedsGroup && group.keys.includes(field.key)));
  const showDraft = draft.fields.some(field => field.key !== 'transcript' && hasValue(field.value)) || draft.sections.length > 0;

  async function review() {
    setBusy('review');
    setError('');
    try {
      const preview = await reviewReferenceForm(draft.target, values);
      setValues(fieldsToValues(preview.fields));
      setReviewed(preview);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : '작성 내용을 확인하지 못했어요.');
    } finally {
      setBusy(null);
    }
  }

  async function download(preview: ReferenceDraft) {
    setBusy('download');
    setError('');
    try {
      const file = await downloadReferenceForm(preview.target, fieldsToValues(preview.fields));
      const href = URL.createObjectURL(file);
      const link = document.createElement('a');
      link.href = href;
      link.download = `${preview.title}-초안.docx`;
      link.click();
      setTimeout(() => URL.revokeObjectURL(href), 1000);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Word 초안을 다운로드하지 못했어요.');
    } finally {
      setBusy(null);
    }
  }

  const locked = disabled || !!busy;
  return <div className="reference-form">
    {reviewed
      ? <section className="employee-work-form" aria-label="서식 미리보기">
        <div className="employee-work-preview"><h4>{reviewed.title} 미리보기</h4><DocumentContent fields={reviewed.fields} sections={reviewed.sections} /></div>
        <div className="employee-work-actions">
          <button type="button" className="employee-work-button" disabled={locked} onClick={() => {
            setReviewed(null);
            setEditing(true);
            setError('');
          }}>수정</button>
          <button type="button" className="employee-work-button" disabled={locked} onClick={() => void download(reviewed)}>
            <Download size={15} /> {busy === 'download' ? '다운로드 준비 중' : 'Word 초안 다운로드'}
          </button>
        </div>
      </section>
      : <form className="employee-work-form" aria-label="서식 작성표" onSubmit={event => {
        event.preventDefault();
        if (!locked && !missing.length) void review();
      }}>
        <h4>{draft.title} 작성 초안</h4>
        {!editing && showDraft && <div className="employee-work-preview"><DocumentContent fields={draft.fields} sections={draft.sections} /></div>}
        {missing.length > 0 && <p role="status">입력할 항목 {missing.join(' · ')}</p>}
        {!!filling.length && <div className="employee-work-fields">
          {filling.map(field => <FieldInput key={field.key} field={field} value={values[field.key]} disabled={locked}
            onChange={value => setValues(previous => ({ ...previous, [field.key]: value }))} />)}
        </div>}
        <div className="employee-work-actions">
          <button type="submit" className="employee-work-button employee-work-primary" disabled={locked || !!missing.length}>
            {busy === 'review' ? '확인 중' : '작성 내용 확인'}
          </button>
          {!editing && <button type="button" className="employee-work-button" disabled={locked} onClick={() => setEditing(true)}>
            전체 항목 편집
          </button>}
        </div>
      </form>}
    {error && <p className="employee-work-error" role="alert">{error}</p>}
    {draft.public_form && <details className="chat-rule-basis"><summary>근거 및 출처</summary>
      <PublicFormEvidence form={draft.public_form} />
    </details>}
  </div>;
}

export function ReferenceFormCard({ initial, disabled }: { initial: ReferenceForm; disabled: boolean }) {
  const [draft, setDraft] = useState(initial.kind === 'draft' ? initial : null);
  if (draft) return <DraftEditor draft={draft} disabled={disabled} />;
  return initial.kind === 'choose' ? <FormPicker choice={initial} disabled={disabled} onPrepared={setDraft} /> : null;
}
