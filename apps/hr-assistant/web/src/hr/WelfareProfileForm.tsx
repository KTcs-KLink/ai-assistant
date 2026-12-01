import { useId, useState, type FormEvent } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { request } from './api';
import { useHr } from './HrContext';
import { WORK } from './employeeWork';

const fields = [
  ['company', '소속 회사', [['KEPCO', '한국전력공사'], ['KTCS', 'KTcs'], ['OTHER', '그 외 회사']]],
  ['employee_kind', '직원 구분', [['employee', '일반 직원'], ['contract', '계약 직원'], ['reserve_commander', '예비군지휘관'], ['security_police', '청원경찰'], ['fulltime_adviser', '상근촉탁'], ['executive', '임원'], ['other', '그 외 구분']]],
  ['active', '현재 재직 여부', [['true', '재직 중'], ['false', '재직하지 않음']]],
  ['child_school', '자녀 학교 구분', [['primary', '초등학교'], ['middle', '중학교'], ['high', '고등학교'], ['university', '대학교'], ['other', '그 외 학교']]],
  ['child_enrolled', '자녀 입학·재학 여부', [['true', '입학·재학 중'], ['false', '입학·재학 중 아님']]],
  ['overseas_assignee', '해외지사 주재 여부', [['true', '해당'], ['false', '해당하지 않음']]],
  ['after_hours_work', '근무 종료 후·휴일 업무 여부', [['true', '해당'], ['false', '해당하지 않음']]],
  ['work_pattern', '근무형태·담당 업무', [['standard_8h_40h_5d', '1일 8시간·주40시간·주5일'], ['distribution', '배전운영실 해당 현장 업무'], ['substation_shift', '변전소 교대 해당 업무'], ['other', '그 외 근무형태']]],
  ['club_participation', '동호회 활동 여부', [['true', '활동 중'], ['false', '활동하지 않음']]],
  ['owns_home', '주택 소유 여부', [['true', '소유'], ['false', '미소유']]],
  ['work_clothing_required', '업무상 피복 필요 여부', [['true', '필요'], ['false', '필요하지 않음']]],
] as const;
type Key = typeof fields[number][0];
export type WelfareFacts = Partial<Record<Key, string | boolean | null>>;
interface Profile { facts: WelfareFacts; consent: boolean; source: 'NOT_CONNECTED' | 'USER_PROVIDED' | 'LOCAL_EMPLOYEE_DB'; database_fields?: Key[]; demo_fields?: Key[]; authoritative: false }

export function describeWelfareFacts(values: WelfareFacts) {
  return fields.flatMap(([name, label, options]) => {
    const input = values[name];
    const choice = options.find(([value]) => value === String(input));
    return choice ? [{ label, value: choice[1] }] : [];
  });
}

export function WelfareConditionFields({ values, onChange, databaseFields = [], demoFields = [] }: {
  values: WelfareFacts;
  onChange: (values: WelfareFacts) => void;
  databaseFields?: Key[];
  demoFields?: Key[];
}) {
  const id = useId();
  return <div className="employee-work-fields">{fields.map(([name, label, options]) => <label key={name} htmlFor={id + name}>
    <span>{label}{databaseFields.includes(name) ? ' · 직원 DB' : demoFields.includes(name) ? ' · 시연 자료' : ''}</span>
    <select id={id + name} disabled={databaseFields.includes(name)} value={values[name] === null || values[name] === undefined ? '' : String(values[name])}
      onChange={event => {
        const value = event.target.value;
        onChange({ ...values, [name]: value === '' ? null : value === 'true' ? true : value === 'false' ? false : value });
      }}>
      <option value="">미입력·모름</option>{options.map(([value, text]) => <option key={value} value={value}>{text}</option>)}
    </select>
  </label>)}</div>;
}

export function WelfareProfileForm({ disabled, onSaved }: { disabled: boolean; onSaved: () => void }) {
  const { session } = useHr();
  return session?.account_id ? <WelfareInputs key={session.account_id} account={session.account_id} disabled={disabled} onSaved={onSaved} />
    : <p>개인 계정으로 로그인하면 본인이 제공할 조건을 저장할 수 있습니다. 실제 인사 원장은 연결되지 않았습니다.</p>;
}

function WelfareInputs({ account, disabled, onSaved }: { account: string; disabled: boolean; onSaved: () => void }) {
  const cache = useQueryClient();
  const key = ['welfare-profile', account];
  const query = useQuery({ queryKey: key, queryFn: ({ signal }) => request<Profile>(WORK + '/welfare-profile', 'GET', undefined, signal) });
  const [editing, setEditing] = useState<WelfareFacts | null>(null);
  const [consent, setConsent] = useState<boolean | null>(null);
  const values = editing ?? query.data?.facts ?? {};
  const agreed = consent ?? query.data?.consent ?? false;
  const mutation = useMutation({
    mutationFn: () => request<Profile>(WORK + '/welfare-profile', 'PUT', { consent: agreed, facts: values }),
    onSuccess: value => { cache.setQueryData(key, value); setEditing(null); setConsent(null); onSaved(); },
  });
  function save(event: FormEvent) { event.preventDefault(); mutation.mutate(); }
  return <details className="chat-rule-basis">
    <summary>내 조건 확인·추가 입력</summary>
    <form className="employee-work-form" aria-label="복지 추천 조건" onSubmit={save}>
      <p>{query.data?.source === 'LOCAL_EMPLOYEE_DB' ? '직원 시연 DB에서 불러온 항목을 표시했습니다. 추가 조건을 입력하면 추천에 반영됩니다.' : '추천에 필요한 조건을 입력해 주세요.'}</p>
      {query.isError && <p role="alert">{query.error.message}</p>}
      <fieldset disabled={disabled || query.isPending || query.isError || mutation.isPending}>
        <WelfareConditionFields values={values} onChange={setEditing}
          databaseFields={query.data?.database_fields} demoFields={query.data?.demo_fields} />
        <label><input type="checkbox" checked={agreed} onChange={event => setConsent(event.target.checked)} /> 입력한 조건을 로컬 본인 영역에 저장하고 추천에 사용하는 데 동의합니다.</label>
        <p>동의를 해제해 저장하면 기존 복지 조건을 비웁니다. 이름·주민번호·계좌·진단 내용은 수집하지 않습니다.</p>
        <button type="submit" className="employee-work-button">{mutation.isPending ? '저장 중…' : '조건 저장·추천 갱신'}</button>
      </fieldset>
      {mutation.isError && <p role="alert">{mutation.error.message}</p>}
    </form>
  </details>;
}
