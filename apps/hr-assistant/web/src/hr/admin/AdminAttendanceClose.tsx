import { useState } from 'react';
import { Check, RefreshCw } from 'lucide-react';
import { useControl } from '../operations';
import { useWorkspaceParams } from '../workspaceNavigation';
import { Badge, Empty, Loading, PageTitle, QueryError } from './ui';
import { WorkApprovalDialog, type WorkApprovalSelection } from './WorkApprovalDialog';

const STATUS = [
  ['pending_review', '결재 대기', 'in_review', 'blue'],
  ['verify', '기록 확인 필요', 'awaiting_info', 'amber'],
  ['not_submitted', '정정 미접수', 'awaiting_info', 'amber'],
  ['awaiting_employee', '직원 보완 대기', 'awaiting_info', 'blue'],
] as const;
type CloseStatus = typeof STATUS[number][0];
type CloseItem = {
  applicant: string;
  department: string;
  day: string | null;
  status: CloseStatus;
  reasons: string[];
  basis: string;
  approval?: Omit<WorkApprovalSelection, 'applicant'>;
};
type CloseReport = {
  period: string;
  through: string;
  employees_in_scope: number;
  employees_checked: number;
  departments: string[];
  counts: Record<CloseStatus, number>;
  items: CloseItem[];
};

export function AdminAttendanceClose() {
  const [params, setParams] = useWorkspaceParams();
  const period = params.get('period') ?? '';
  const [department, setDepartment] = useState('');
  const [status, setStatus] = useState('');
  const [selected, setSelected] = useState<(CloseItem & { approval: NonNullable<CloseItem['approval']> }) | null>(null);
  const [notice, setNotice] = useState('');
  const query = useControl<CloseReport>('/api/control/admin/attendance-close' + (period ? '?period=' + encodeURIComponent(period) : ''));
  const report = !query.error && (!period || query.data?.period === period) ? query.data : null;
  const departmentItems = report?.items.filter(row => !department || row.department === department) ?? [];
  const items = departmentItems.filter(row => !status || row.status === status);

  return <>
    <PageTitle eyebrow="인사 운영" title="근태 마감 현황"
      description="승인된 근태 예외를 대조하고, 결재하거나 후속 확인이 필요한 항목을 확인하세요.">
      <button type="button" className="ops-secondary" disabled={query.loading} onClick={query.refresh}>
        <RefreshCw size={14} /> 새로고침
      </button>
    </PageTitle>
    <QueryError error={query.error} retry={query.refresh} />
    {notice && <p className="ops-success" role="status"><Check size={15} /> {notice}</p>}
    <section className="ops-panel" aria-label="근태 마감 처리 목록" aria-busy={query.loading}>
      <div className="ops-table-toolbar">
        <label className="ops-search">기준월<input type="month" aria-label="근태 마감 기준월"
          value={period || query.data?.period || ''} onChange={event => {
            setNotice('');
            setDepartment('');
            setParams(event.currentTarget.value ? { period: event.currentTarget.value } : {});
          }} /></label>
        <select aria-label="부서" value={department} onChange={event => setDepartment(event.target.value)}>
          <option value="">전체 부서</option>
          {report?.departments.map(name => <option key={name}>{name}</option>)}
        </select>
        <select aria-label="처리 상태" value={status} onChange={event => setStatus(event.target.value)}>
          <option value="">전체 상태</option>
          {STATUS.map(([key, label]) => <option key={key} value={key}>{label}</option>)}
        </select>
        {report && <span>{report.through} 기준 · 근태 대조 {report.employees_checked}/{report.employees_in_scope}명 · 로컬 시연</span>}
      </div>
      {query.loading && !report && <Loading />}
      {report && <>
        <div className="ops-case-summary" aria-label="상태별 건수">
          {STATUS.map(([key, label, , tone]) => <div key={key}>
            <span className={'ops-dot ' + tone} /> {label}{' '}
            <strong>{department ? departmentItems.filter(item => item.status === key).length : report.counts[key]}건</strong>
          </div>)}
        </div>
        {items.length ? <div className="ops-table-scroll" role="region" aria-label="근태 마감 목록" tabIndex={0}>
          <table className="ops-table">
            <thead><tr><th scope="col">직원·부서</th><th scope="col">대상일</th><th scope="col">상태</th>
              <th scope="col">확인 내용·근거</th><th scope="col">처리</th></tr></thead>
            <tbody>{items.map(row => {
              const [, label, tone] = STATUS.find(([key]) => key === row.status)!;
              const approval = row.approval;
              return <tr key={approval?.id ?? `${row.applicant}:${row.day ?? ''}:${row.status}`}>
                <td><strong>{row.applicant}</strong><br />{row.department}</td>
                <td>{row.day ?? '기준월 전체'}</td>
                <td><Badge state={tone}>{label}</Badge></td>
                <td><strong>{row.reasons.join(' · ')}</strong><br />{row.basis}</td>
                <td>{approval && <button type="button" className="ops-secondary"
                  aria-label={`${row.applicant} ${row.day} 신청 검토`} disabled={query.loading}
                  onClick={() => setSelected({ ...row, approval })}>신청 검토</button>}</td>
              </tr>;
            })}</tbody>
          </table>
        </div> : <Empty title="표시할 항목이 없어요."
          description={status || department ? '부서나 처리 상태를 바꾸어 조회해 보세요.' : '조회 범위에서 마감 전에 확인할 항목이 없어요.'} />}
      </>}
    </section>
    {selected && <WorkApprovalDialog item={{ ...selected.approval, applicant: selected.applicant }}
      close={() => setSelected(null)} decided={item => {
        setNotice(`${selected.applicant} ${selected.day} · ${item.status_label}${item.status === 'approved' ? ' 및 근태 원장 반영 완료' : ''}`);
        setSelected(null);
        query.refresh();
      }} />}
  </>;
}
