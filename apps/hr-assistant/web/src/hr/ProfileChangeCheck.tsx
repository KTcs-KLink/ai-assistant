import type { ProfileChangeCheck as Check, ProfileReturn } from './employeeWork';
import { dateTime } from './operations';

const statusText: Record<Check['state'], string> = {
  pending: '결재 전 변경값',
  stale: '신청서를 확인한 뒤 등록 정보가 바뀌었습니다',
  verified: '승인 후 반영 확인 완료',
  changed_since: '반영 이후 등록 정보가 다시 변경됐습니다',
};

export function ProfileChangeCheck({ check, masked = false }: { check: Check; masked?: boolean }) {
  if (check.changes.length === 0) return null;
  return <div className="employee-work-preview">
    <strong>{statusText[check.state]}</strong>
    {check.applied_at && <p>{check.source} · {dateTime(check.applied_at)}</p>}
    {masked ? <ul>{check.changes.map(change => <li key={change.label}>
      {change.label} · {change.changed ? '변경 요청' : '같은 값'}
      {change.matches_now !== null && (change.matches_now ? ' · 원장 일치' : ' · 현재 원장 값 변경')}
    </li>)}</ul> : <div className="employee-work-table" tabIndex={0} role="region" aria-label="인사정보 변경 전후 비교">
      <table>
        <thead><tr><th scope="col">항목</th><th scope="col">변경 전</th><th scope="col">신청값</th>
          {check.applied_at && <th scope="col">현재 원장</th>}</tr></thead>
        <tbody>{check.changes.map(change => <tr key={change.label}>
          <th scope="row">{change.label}</th><td>{change.before || '등록 없음'}</td><td>{change.requested}</td>
          {check.applied_at && <td>{change.current || '등록 없음'}<br />{change.matches_now ? '일치' : '변경됨'}</td>}
        </tr>)}</tbody>
      </table>
    </div>}
  </div>;
}

export function ProfileReturnFeedback({ feedback }: { feedback: ProfileReturn }) {
  return <div className="profile-return-feedback">
    <strong>보완 요청</strong>
    <time dateTime={feedback.returned_at}>{dateTime(feedback.returned_at)}</time>
    <p>{feedback.note ?? '기존 신청 내용을 다시 확인하고 필요한 항목을 수정해 주세요.'}</p>
    {!!feedback.fields.length && <p>수정할 항목 · {feedback.fields.map(field => field.label).join(' · ')}</p>}
  </div>;
}
