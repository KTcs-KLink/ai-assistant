import { useState } from 'react';
import type { CompanyWelfareApplication as Application } from './employeeWork';

export function CompanyWelfareApplication({ application, disabled }: { application: Application; disabled: boolean }) {
  const [reason, setReason] = useState('');
  const [details, setDetails] = useState('');
  const [message, setMessage] = useState('');

  async function copy() {
    const draft = [
      '복지 신청 초안',
      '소속 회사: KTcs',
      '복지 제도: ' + application.program,
      '신청 사유: ' + reason.trim(),
      '요청 내용: ' + details.trim(),
    ].join('\n');
    try {
      await navigator.clipboard.writeText(draft);
      setMessage('초안을 복사했어요.');
    } catch {
      setMessage('복사하지 못했어요. 작성한 내용을 직접 선택해 주세요.');
    }
  }

  return <section className="employee-work-form" aria-label="회사 복지 신청 초안">
    <div className="employee-work-form-header"><h4>{application.program}</h4></div>
    <p>작성 내용은 이 화면에만 유지됩니다. 복사해서 회사 신청서에 옮길 수 있어요.</p>
    <div className="employee-work-fields">
      <label><span>신청 사유</span><textarea value={reason} maxLength={800} rows={2}
        onChange={event => { setReason(event.target.value); setMessage(''); }} /></label>
      <label><span>요청 내용</span><textarea value={details} maxLength={1600} rows={3}
        onChange={event => { setDetails(event.target.value); setMessage(''); }} /></label>
    </div>
    <div className="employee-work-actions">
      <button type="button" className="employee-work-button" disabled={disabled || (!reason.trim() && !details.trim())}
        onClick={() => void copy()}>초안 복사</button>
      {application.official_form_path
        ? <a className="employee-work-button" href={application.official_form_path} download>회사 공식 양식 받기</a>
        : <span>회사 공식 양식 확인 필요</span>}
    </div>
    {message && <p role="status">{message}</p>}
  </section>;
}
