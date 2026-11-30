import { ProfileChangeCheck, ProfileReturnFeedback } from '../ProfileChangeCheck';
import { useState } from 'react';
import { PROFILE_RETURN_FIELDS, type ProfileChangeCheck as Check, type ProfileReturnField, type WorkItem } from '../employeeWork';
import { WorkspaceDialog } from '../HrWorkspaceShell';
import { control, useControl } from '../operations';
import { Loading, QueryError } from './ui';

export const WORK_APPROVALS = '/api/control/admin/work-approvals';
export type WorkApprovalSelection = Pick<WorkItem, 'id' | 'title' | 'status' | 'revision' | 'status_label'> & {
  applicant: string; template?: string; return_feedback?: WorkItem['return_feedback'];
};

type OffboardingTask = { task: string; team: string; state: string };
type ApprovalDetail = { fields: { label: string; value: string }[]; tasks?: OffboardingTask[]; profile_change?: Check | null };

export function WorkApprovalDialog({ item, close, decided }: {
  item: WorkApprovalSelection;
  close: () => void;
  decided: (item: WorkItem) => void;
}) {
  const path = `${WORK_APPROVALS}/${item.id}`;
  const details = useControl<ApprovalDetail>(path);
  const [updatedTasks, setUpdatedTasks] = useState<OffboardingTask[]>();
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [returnNote, setReturnNote] = useState('');
  const [returnFields, setReturnFields] = useState<ProfileReturnField[]>([]);
  const returningProfile = item.template === 'profile_change' && item.status === 'submitted';
  const tasks = updatedTasks ?? details.data?.tasks ?? [];

  async function completeTask(task: string) {
    if (busy) return;
    setBusy(true);
    setError('');
    try {
      const result = await control<{ tasks: OffboardingTask[] }>(`${path}/offboarding`, 'POST', { task, confirmed: true });
      setUpdatedTasks(result.tasks);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : '시연 업무 상태를 저장하지 못했어요.');
    } finally {
      setBusy(false);
    }
  }

  async function decide(decision: 'approved' | 'returned') {
    if (busy || !details.data || details.error) return;
    setBusy(true);
    setError('');
    try {
      const result = await control<WorkItem>(path, 'POST', { revision: item.revision, confirmed: true, decision,
        ...(returningProfile && decision === 'returned' ? { return_note: returnNote.trim(), return_fields: returnFields } : {}) });
      decided(result);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : '결재 상태를 저장하지 못했어요.');
    } finally {
      setBusy(false);
    }
  }

  return <WorkspaceDialog title={item.title} close={() => { if (!busy) close(); }}>
    <p>{item.applicant} · {item.status_label}</p>
    <QueryError error={details.error} retry={details.refresh} />
    {details.loading && !details.data && <Loading />}
    {details.data && !details.error && <>
      <dl>{details.data.fields.map(field => <div key={field.label}><dt>{field.label}</dt><dd>{field.value || '미입력'}</dd></div>)}</dl>
      {details.data.profile_change && <ProfileChangeCheck check={details.data.profile_change} masked />}
      {item.return_feedback && <ProfileReturnFeedback feedback={item.return_feedback} />}
      {returningProfile && <fieldset><legend>보완 요청</legend>
        <label>보완 사유<textarea value={returnNote} maxLength={800} onChange={e=>setReturnNote(e.target.value)} /></label>
        {Object.entries(PROFILE_RETURN_FIELDS).map(([key,label]) => <label key={key}>
          <input type="checkbox" checked={returnFields.includes(key as ProfileReturnField)} onChange={e=>setReturnFields(old=>
            e.target.checked ? [...old,key as ProfileReturnField] : old.filter(field=>field!==key))}/>{label}</label>)}
      </fieldset>}
      {tasks.length > 0 && <ul>{tasks.map(task => <li key={task.task}>
        {task.task} · {task.team} · {task.state}{' '}
        {task.state !== '시연 처리 완료' && <button type="button" className="ops-secondary" disabled={busy}
          onClick={() => void completeTask(task.task)}>시연 처리 완료</button>}
      </li>)}</ul>}
      {item.status === 'submitted' && <div className="employee-work-actions">
        <button type="button" className="ops-secondary" disabled={busy || (returningProfile && returnNote.trim().length < 5)} onClick={() => void decide('returned')}>보완 요청</button>
        <button type="button" className="employee-work-button employee-work-primary" disabled={busy}
          onClick={() => void decide('approved')}>시연 승인</button>
      </div>}
    </>}
    {error && <p className="employee-work-error" role="alert">{error}</p>}
  </WorkspaceDialog>;
}
