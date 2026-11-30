import { useEffect, useRef, useState, type FormEvent } from 'react';
import { saveQualificationWeights, type RecruitmentTriageResult } from './recruitmentReview';

export function RecruitmentQualificationWeights({result, disabled, saved, close}: {
  result: RecruitmentTriageResult; disabled: boolean; saved: () => void; close: () => void;
}) {
  const {criteria, qualification_rules: rules, qualification_weights: plan} = result;
  const [values, setValues] = useState(() => plan.points?.map(entry => String(entry.points))
    ?? rules.map((_, index) => String(Math.floor(100 / rules.length) + (index < 100 % rules.length ? 1 : 0))));
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const pending = useRef<AbortController | null>(null);
  useEffect(() => () => pending.current?.abort(), []);
  const points = values.map(Number);
  const total = points.reduce((sum, point) => sum + point, 0);
  const valid = total === 100 && values.every((value, index) => /^\d{1,3}$/.test(value) && points[index] <= 100);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!valid || disabled || pending.current) return;
    const controller = new AbortController();
    pending.current = controller;
    setSaving(true);
    setError('');
    try {
      const signal = AbortSignal.any([controller.signal, AbortSignal.timeout(30000)]);
      await saveQualificationWeights(criteria, rules, plan, points, signal);
      if (!controller.signal.aborted) saved();
    } catch (reason) {
      if (!controller.signal.aborted) setError(reason instanceof Error ? reason.message : '항목 배점을 저장하지 못했어요.');
    } finally {
      pending.current = null;
      if (!controller.signal.aborted) setSaving(false);
    }
  }

  return <section className="rr-qualification-detail" aria-label="지원요건 항목 배점">
    <header>
      <div>
        <h5>항목 배점 설정</h5>
        <p className="rr-note">{criteria.title} · 승인 v{criteria.notice_revision}</p>
      </div>
      <button type="button" onClick={close} disabled={saving}>닫기</button>
    </header>
    <form onSubmit={event => void submit(event)}>
      {rules.map((rule, index) => <label className="rr-weight-line" key={rule.rule_id}>
        <span>{rule.text}</span>
        <input type="number" min={0} max={100} step={1} required value={values[index]}
          disabled={disabled || saving} onChange={event => {
            const value = event.target.value;
            setValues(previous => previous.map((entry, at) => at === index ? value : entry));
          }} />
      </label>)}
      <p role="status">합계 {total} / 100점</p>
      {error && <p className="rr-error" role="alert">{error}</p>}
      <button type="submit" disabled={disabled || saving || !valid}>배점 저장하고 다시 분류</button>
    </form>
  </section>;
}
