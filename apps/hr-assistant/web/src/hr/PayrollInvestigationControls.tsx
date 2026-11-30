import { useId, useState } from 'react';
import { request } from './api';
import { checkedWorkReply, WORK, type PayrollInvestigation, type WorkReply } from './employeeWork';

export type InvestigationAction = { flow: PayrollInvestigation; answer?: string; wantDraft?: boolean };

export function isPayrollInvestigationQuestion(question: string) {
  return /수당|시간\s*외\s*근무\s*급여/.test(question) && !/연차|연가|휴가\s*보상|출장\s*수당|퇴직\s*수당|가족\s*수당/.test(question)
    && /조사|차이|차액|다르면|적게\s*(?:들어|받|지급)|덜\s*(?:들어|받|지급)|누락|과소|과다|달라|다르|이상해|안\s*맞/.test(question);
}

export function isInvestigationTime(question: string) {
  return /^(?:(?:야간|연장|실근무|실제\s*근무)(?:\s*근무)?\s*시간(?:은|이|는)?\s*[:：]?\s*)?(?:\d{1,2}\s*시간(?:\s*\d{1,2}\s*분)?|\d{1,4}\s*분?)\s*(?:이야|이에요|예요|입니다|으로|로|정도)?[.!\s]*$/.test(question.trim());
}

export async function continueInvestigation({ flow, answer, wantDraft }: InvestigationAction, signal: AbortSignal) {
  const result = await request<WorkReply>(`${WORK}/payroll-investigations/${flow.id}/continue`, 'POST',
    { revision: flow.revision, answer, want_draft: wantDraft ?? false }, signal);
  return checkedWorkReply(result);
}

export function PayrollInvestigationControls({ flow, disabled, onAction }: {
  flow: PayrollInvestigation;
  disabled: boolean;
  onAction: (text: string, action: InvestigationAction) => void;
}) {
  const inputId = useId();
  const [answer, setAnswer] = useState('');
  const pending = flow.pending;
  const needsRecord = flow.status === 'waiting_record';
  return <section className="employee-work-preview" aria-label="수당 조사 진행 상태">
    <p><strong>{flow.period}</strong> · {flow.kinds.join('·')}수당</p>
    {pending && <form className="employee-work-fields" onSubmit={event => {
      event.preventDefault();
      if (answer.trim()) onAction(answer.trim(), { flow, answer: answer.trim() });
    }}>
      <label htmlFor={inputId}><span>{pending.label}</span>
        <input id={inputId} value={answer} onChange={event => setAnswer(event.target.value)} disabled={disabled}
          maxLength={50} placeholder="예: 120분 또는 2시간" aria-describedby={`${inputId}-cue`} />
      </label>
      <div className="employee-work-actions">
        <button className="employee-work-button" type="submit" disabled={disabled || !answer.trim()}>이 시간으로 이어서 계산</button>
      </div>
      <small id={`${inputId}-cue`}>확인할 범위 {pending.min}~{pending.max}분 · 본인 입력 참고값</small>
    </form>}
    <div className="employee-work-actions">
      {(needsRecord || pending) && <button type="button" className="employee-work-button" disabled={disabled}
        onClick={() => onAction('수당 조사 자료 다시 확인해줘', { flow })}>자료 다시 확인</button>}
      {flow.status === 'difference' && <button type="button" className="employee-work-button" disabled={disabled}
        onClick={() => onAction('급여 확인 요청 초안 만들어줘', { flow, wantDraft: true })}>문의 초안 작성</button>}
    </div>
  </section>;
}
