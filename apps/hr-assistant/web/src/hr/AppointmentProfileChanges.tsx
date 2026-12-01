import { useState } from 'react';
import { FilePenLine } from 'lucide-react';
import { request } from './api';
import { DownloadLink, DraftEditor } from './EmployeeWorkCard';
import { getDraft, WORK, type WorkDraft, type WorkItem } from './employeeWork';
import { ProfileChangeCheck, ProfileReturnFeedback } from './ProfileChangeCheck';
import { dateTime } from './operations';
import { PublicFormEvidence, PUBLIC_FORMS } from './publicForm';

export function AppointmentProfileChanges({ items, onChanged }: { items: WorkItem[]; onChanged: () => void }) {
  const [opened, setOpened] = useState<{ draft: WorkDraft } | { item: WorkItem } | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  async function open(id?: string, edit = true) {
    setBusy(true);
    setError('');
    try {
      if (id && !edit) setOpened({ item: await request<WorkItem>(WORK + '/items/' + id) });
      else {
        const path = id ? WORK + '/items/' + id + '/draft' : WORK + '/templates/profile_change';
        setOpened({ draft: await getDraft(path) });
      }
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : '신청 내용을 열지 못했어요.');
    } finally {
      setBusy(false);
    }
  }

  function row(item: WorkItem) {
    const editable = ['returned', 'draft'].includes(item.status);
    const active = opened && ('draft' in opened ? opened.draft.id : opened.item.id) === item.id;
    return <li key={item.id}>
      <div className="appointment-request-row">
        <div><strong>{item.title}</strong><p>{item.status_label} · {dateTime(item.updated_at)}</p></div>
        <button type="button" className="employee-work-button" disabled={busy || !!active}
          onClick={() => void open(item.id, editable)}>
          {item.return_feedback ? '보완하기' : editable ? '이어서 작성' : '결재·반영 상태 확인'}
        </button>
      </div>
      {item.return_feedback && !active && <ProfileReturnFeedback feedback={item.return_feedback} />}
    </li>;
  }

  const pending = items.filter(item => item.status !== 'approved');
  const approved = items.filter(item => item.status === 'approved');
  return <section className="appointment-profile appointment-panel" aria-labelledby="appointment-profile-title">
    <header className="appointment-request-row">
      <h2 id="appointment-profile-title">인사정보 변경 신청</h2>
      <button type="button" className="employee-work-button" disabled={busy}
        onClick={() => void open()}><FilePenLine size={16} /> 신청서 작성</button>
    </header>
    <a href={PUBLIC_FORMS + 'personnel_record_change'} download>공개 원본 신청서 PDF</a>
    {pending.length > 0 && <ul className="appointment-request-list">{pending.map(row)}</ul>}
    {approved.length > 0 && <details>
      <summary>승인된 신청 {approved.length}건</summary>
      <ul className="appointment-request-list">{approved.map(row)}</ul>
    </details>}
    {error && <p className="employee-work-error" role="alert">{error}</p>}
    {opened && <div className="appointment-profile-editor">
      <button type="button" className="employee-work-button" disabled={busy} onClick={() => setOpened(null)}>신청서 닫기</button>
      {'draft' in opened ? <>
        <DraftEditor key={opened.draft.id} draft={opened.draft} onChanged={onChanged} />
        {opened.draft.public_form && <PublicFormEvidence form={opened.draft.public_form} />}
      </>
        : <div className="employee-work-form">
          <strong>{opened.item.status_label}</strong>
          {opened.item.profile_change && <ProfileChangeCheck check={opened.item.profile_change} />}
          <DownloadLink item={opened.item} />
        </div>}
    </div>}
  </section>;
}
