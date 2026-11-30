import { useState, type FormEvent, type ReactNode } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { WorkspaceDialog } from '../HrWorkspaceShell';
import { control, dateTime, useControl } from '../operations';
import { APPOINTMENTS, WORK_APPROVALS, ASSIGNMENT_LABELS, assignmentKeys, appointmentStatus, assignmentSummary,
  type Appointment, type AppointmentBatch, type AppointmentPreview, type AppointmentRoster } from '../appointmentTypes';
import { PageTitle, QueryError } from './ui';
import { PUBLIC_FORMS } from '../publicForm';
import '../appointment-operations.css';

type Selection = { kind: 'item' | 'batch'; id: string };
type Board = { items: Appointment[]; batches: { id: string; submitted_at: string; count: number }[] };

function Table({ name, headings, children }: { name: string; headings: string[]; children: ReactNode }) {
  return <div className="employee-work-table" role="region" aria-label={name} tabIndex={0}><table>
    <thead><tr>{headings.map(label => <th key={label} scope="col">{label}</th>)}</tr></thead>
    <tbody>{children}</tbody>
  </table></div>;
}

function Changes({ item }: { item: Pick<Appointment, 'previous' | 'target'> }) {
  return <Table name="발령 전후 비교" headings={['항목', '변경 전', '변경 후']}>
    {assignmentKeys.map(key => <tr key={key}><th scope="row">{ASSIGNMENT_LABELS[key]}</th>
      <td>{item.previous[key]}</td><td>{item.target[key]}</td></tr>)}
  </Table>;
}

function describeError(error: unknown) {
  return error instanceof Error ? error.message : '요청 결과를 확인하지 못했어요. 다시 시도해 주세요.';
}

function AppointmentIntake({ roster, created, busy, setBusy }: {
  roster: AppointmentRoster; created: (id: string) => void; busy: boolean; setBusy: (value: boolean) => void;
}) {
  const [employee, setEmployee] = useState('');
  const [mode, setMode] = useState<'one' | 'file'>('one');
  const [preview, setPreview] = useState<AppointmentPreview | null>(null);
  const [error, setError] = useState('');
  const current = roster.employees.find(item => item.employee_id === employee)?.current;

  async function prepare(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    setBusy(true);
    setError('');
    setPreview(null);
    try {
      setPreview(await control<AppointmentPreview>(APPOINTMENTS + (mode === 'one' ? '/draft' : '/batch-preview'),
        'POST', mode === 'one' ? Object.fromEntries(form) : form));
    } catch (reason) { setError(describeError(reason)); }
    finally { setBusy(false); }
  }

  async function submit() {
    if (!preview?.id || busy) return;
    setBusy(true);
    setError('');
    try {
      const batch = await control<AppointmentBatch>(APPOINTMENTS + '/batches/' + preview.id + '/submit',
        'POST', { confirmed: true });
      setPreview(null);
      created(batch.id);
    } catch (reason) { setError(describeError(reason)); }
    finally { setBusy(false); }
  }

  return <section className="ops-panel appointment-section" aria-labelledby="appointment-intake-title">
    <h2 id="appointment-intake-title">발령 작성</h2>
    <div className="employee-work-actions">
      <button type="button" className="ops-secondary" aria-pressed={mode === 'one'} disabled={busy}
        onClick={() => { setMode('one'); setPreview(null); setError(''); }}>한 건 작성</button>
      <button type="button" className="ops-secondary" aria-pressed={mode === 'file'} disabled={busy}
        onClick={() => { setMode('file'); setPreview(null); setError(''); }}>엑셀 일괄 등록</button>
    </div>
    <form aria-label={mode === 'one' ? '한 건 작성' : '엑셀 일괄 등록'} onSubmit={prepare}
      onChange={() => { if (preview) setPreview(null); }}>
      {mode === 'one' ? <div className="appointment-fields">
        <label>대상 직원<select name="employee_id" required disabled={busy} value={employee} onChange={event => setEmployee(event.target.value)}>
          <option value="">대상 선택</option>
          {roster.employees.map(item => <option key={item.employee_id} value={item.employee_id}>{item.name} · {item.employee_id}</option>)}
        </select></label>
        <label>발령일<input name="day" type="date" min={roster.as_of} required disabled={busy} /></label>
        <label key={'department-'+employee}>새 부서<select name="department" required disabled={busy} defaultValue={current?.department ?? ''}>
          <option value="">부서 선택</option>{roster.departments.map(name => <option key={name}>{name}</option>)}
        </select></label>
        <label key={'position-'+employee}>새 직책<input name="position" maxLength={100} required disabled={busy} defaultValue={current?.position ?? ''} /></label>
        <label key={'role-'+employee}>새 직무<input name="role" maxLength={100} required disabled={busy} defaultValue={current?.role ?? ''} /></label>
        <label className="appointment-wide">발령 사유<textarea name="reason" rows={2} maxLength={800} required disabled={busy} /></label>
      </div> : <div className="appointment-fields">
        <p className="appointment-wide">양식의 열 이름과 순서를 유지하고 최대 {roster.max_rows}건을 입력하세요.</p>
        <p>발령 일괄 등록용 공개 엑셀 원본 확인이 필요합니다. 보유한 발령 명단을 올려 주세요.</p>
        <a href={PUBLIC_FORMS + 'incheon_appointment_register'} download>인천시설공단 발령대장 원본 HWP</a>
        <label className="appointment-wide">발령 명단 파일<input type="file" name="file" accept=".xlsx" required disabled={busy} /></label>
        <details className="appointment-wide"><summary>시연 사번과 부서 확인</summary>
          <p>{roster.employees.map(item => item.name + ' ' + item.employee_id).join(' · ')}</p>
          <p>{roster.departments.join(' · ')}</p>
        </details>
      </div>}
      <button type="submit" disabled={busy} className="ops-primary">{mode === 'one' ? '변경 전후 확인' : '명단 검사'}</button>
    </form>
    {error && <p role="alert" className="employee-work-error">{error}</p>}
    {preview && <div className="appointment-preview">
      <strong role="status">검사 완료 {preview.valid_count}건 · 보완 필요 {preview.invalid_count}건</strong>
      <Table name="발령 작성 검사 결과" headings={['행', '대상', '발령일', '변경 전', '변경 후', '검사 결과']}>
        {preview.rows.map(row => <tr key={row.row}><th scope="row">{row.row}</th>
          <td>{row.employee || '대상 미확인'}</td><td>{row.fields.day || '—'}</td>
          <td>{row.previous ? assignmentSummary(row.previous) : '—'}</td><td>{row.target ? assignmentSummary(row.target) : '—'}</td>
          <td>{row.issues.length ? row.issues.join(' · ') : '결재 요청 가능'}</td></tr>)}
      </Table>
      {preview.id && <button type="button" className="ops-primary" disabled={busy} onClick={() => void submit()}>
        {mode === 'one' ? '발령 결재 요청' : '명단 일괄 결재 요청'}
      </button>}
    </div>}
  </section>;
}

function AppointmentTable({ items, select, reconcile = false }: {
  items: Appointment[]; select: (id: string) => void; reconcile?: boolean;
}) {
  const headings = ['대상 직원', '발령일', '변경 부서·직책·직무', '처리 상태', '상세'];
  if (reconcile) {
    headings.splice(2, 0, '변경 전');
    headings.splice(4, 0, '발령 사유');
    headings.splice(6, 0, '원장 대조');
  }
  return <Table name={reconcile ? '엑셀 명단 처리 결과' : '발령 처리 목록'} headings={headings}>
    {items.length ? items.map(item => <tr key={item.id}>
      <th scope="row">{item.employee}{reconcile && item.row ? ' · ' + item.row + '행' : ''}</th><td>{item.effective_on}</td>
      {reconcile && <td>{assignmentSummary(item.previous)}</td>}
      <td>{assignmentSummary(item.target)}</td>{reconcile && <td>{item.reason}</td>}<td>{appointmentStatus(item)}</td>
      {reconcile && <td>{item.ledger_verified ? '일치' : item.state === 'applied' ? '확인 필요' : '반영 대기'}</td>}
      <td><button type="button" className="ops-secondary" onClick={() => select(item.id)}>발령 상세</button></td>
    </tr>) : <tr><td colSpan={headings.length}>아직 결재를 요청한 발령이 없어요.</td></tr>}
  </Table>;
}

function BatchDetail({ id, select, updated }: { id: string; select: (value: string) => void; updated: () => void }) {
  const path = APPOINTMENTS + '/batches/' + id;
  const batch = useControl<AppointmentBatch>(path, true, 10000);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const pending = batch.data?.items.filter(item => item.approval === 'submitted') ?? [];
  async function review(decision: 'approved' | 'returned') {
    if (busy) return;
    setBusy(true);
    setError('');
    try {
      await control(path + '/review', 'POST', { confirmed: true, decision,
        revisions: Object.fromEntries(pending.map(item => [item.id, item.revision])) });
      batch.refresh();
      updated();
    } catch (reason) { setError(describeError(reason)); }
    finally { setBusy(false); }
  }
  return <>
    <QueryError error={batch.error} retry={batch.refresh} />
    {!batch.data && batch.loading && <p role="status">결재 명단을 불러오는 중…</p>}
    {batch.data && <>
      <p>{batch.data.items.length}건 · 원장 대조 일치 {batch.data.items.filter(item => item.ledger_verified).length}건</p>
      <AppointmentTable items={batch.data.items} select={select} reconcile />
      {!!pending.length && <div className="employee-work-actions">
        <button type="button" className="ops-secondary" disabled={busy} onClick={() => void review('returned')}>명단 보완 요청</button>
        <button type="button" className="ops-primary" disabled={busy} onClick={() => void review('approved')}>명단 시연 승인 ({pending.length}건)</button>
      </div>}
    </>}
    {error && <p role="alert" className="employee-work-error">{error}</p>}
  </>;
}

function AppointmentDetail({ id, updated }: { id: string; updated: () => void }) {
  const path = APPOINTMENTS + '/items/' + id;
  const query = useControl<Appointment>(path, true, data => data?.state === 'scheduled' ? 5000 : 0);
  const [scope, setScope] = useState<'self' | 'staff'>('self');
  const [cancelCheck, setCancelCheck] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  async function act(target: string, body: object) {
    if (busy) return;
    setBusy(true);
    setError('');
    try {
      await control(target, 'POST', { ...body, confirmed: true });
      query.refresh();
      updated();
    } catch (reason) { setError(describeError(reason)); }
    finally { setBusy(false); }
  }

  const item = query.data;
  return <>
    <QueryError error={query.error} retry={query.refresh} />
    {!item && query.loading && <p role="status">발령을 불러오는 중…</p>}
    {item && <div className="appointment-section">
      <p><strong>{item.employee} · {item.effective_on}</strong> · {appointmentStatus(item)}</p>
      <Changes item={item} />
      <p>발령 사유 · {item.reason}</p>
      {item.issue && <p className="employee-work-error">{item.issue}</p>}
      {item.state === 'applied' && <p role="status">{item.ledger_verified ? '시연 원장 재조회 일치' : '시연 원장 확인 필요'} · {item.applied_at && dateTime(item.applied_at)}</p>}
      {item.approval === 'submitted' && <div className="employee-work-actions">
        <button type="button" className="ops-secondary" disabled={busy}
          onClick={() => void act(WORK_APPROVALS + '/' + id, { revision: item.revision, decision: 'returned' })}>보완 요청</button>
        <button type="button" className="ops-primary" disabled={busy}
          onClick={() => void act(WORK_APPROVALS + '/' + id, { revision: item.revision, decision: 'approved' })}>시연 승인</button>
      </div>}
      {['scheduled', 'applied'].includes(item.state) && <a className="ops-secondary" href={path + '/document'} download>발령통지서 기입본 PDF</a>}
      <a className="ops-secondary" href={PUBLIC_FORMS + 'incheon_appointment_notice'} download>인천시설공단 발령통지서 원본 HWP</a>
      {(item.state === 'scheduled' || item.state === 'held') && <div className="employee-work-actions">
        <button type="button" className="ops-secondary" disabled={busy} onClick={() => setCancelCheck(value => !value)}>예약 취소</button>
        {cancelCheck && <button type="button" className="ops-primary" disabled={busy} onClick={() => void act(path + '/cancel', {})}>예약 취소 확인</button>}
      </div>}
      {item.state === 'applied' && <>
        <div className="appointment-preview">
          <h3>발령 공지 미리보기</h3>
          <p>{item.employee} 인사발령 안내</p>
          <p>{item.effective_on} 적용 · {assignmentSummary(item.previous)} → {assignmentSummary(item.target)}</p>
          <div className="employee-work-actions">
            {item.notice_at ? <>
              <strong>게시 완료 · {item.notice_scope === 'self' ? '대상 직원' : '시연 사내 전체'}</strong>
              <button type="button" className="ops-secondary" disabled={busy}
                onClick={() => void act(path + '/notice', { scope: 'withdraw' })}>공지 내리기</button>
            </> : <>
              <label>공개 범위 <select value={scope} disabled={busy} onChange={event => setScope(event.target.value === 'staff' ? 'staff' : 'self')}>
                <option value="self">대상 직원</option><option value="staff">시연 사내 전체</option>
              </select></label>
              <button type="button" className="ops-primary" disabled={busy || !item.ledger_verified}
                onClick={() => void act(path + '/notice', { scope })}>시연 공지 게시</button>
            </>}
          </div>
        </div>
        {!!item.tasks?.length && <div><h3>발령 후속 업무</h3><ul className="appointment-tasks">{item.tasks.map(task =>
          <li key={task.task}><span>{task.task} · {task.team}<br />{task.state}</span>
            {task.state !== '시연 처리 완료' && <button type="button" className="ops-secondary" disabled={busy}
              onClick={() => void act(WORK_APPROVALS + '/' + id + '/offboarding', { task: task.task })}>처리 완료</button>}</li>)}</ul></div>}
      </>}
      {!!item.events?.length && <details><summary>변경 이력</summary><ol>{item.events.map((entry, index) =>
        <li key={index}>{entry.event} · {entry.actor} · {dateTime(entry.at)}</li>)}</ol></details>}
    </div>}
    {error && <p role="alert" className="employee-work-error">{error}</p>}
  </>;
}

export function AdminAppointments() {
  const roster = useControl<AppointmentRoster>(APPOINTMENTS + '/roster', true, 10000);
  const board = useControl<Board>(APPOINTMENTS, true, 10000);
  const [params, setParams] = useSearchParams();
  const linkedItem = params.get('item');
  const [selected, setSelected] = useState<Selection | null>(() =>
    linkedItem && /^[0-9a-f]{32}$/.test(linkedItem) ? { kind: 'item', id: linkedItem } : null);
  const [busy, setBusy] = useState(false);
  const selectItem = (id: string) => setSelected({ kind: 'item', id });
  const selectBatch = (id: string) => setSelected({ kind: 'batch', id });
  function refresh() { board.refresh(); roster.refresh(); }
  return <>
    <PageTitle title="인사발령 관리" description="시연 발령을 작성하고 결재, 반영, 공지와 후속 업무를 확인합니다." eyebrow="인사 운영">
      <Link to="/hr/admin/work-approvals" className="ops-secondary">인사정보 변경 결재</Link>
      <Link to="/hr/appointment-notices" className="ops-secondary">발령 공지</Link>
      <button type="button" className="ops-secondary" onClick={refresh}>새로고침</button>
    </PageTitle>
    <QueryError error={roster.error} retry={roster.refresh} />
    <QueryError error={board.error} retry={board.refresh} />
    {roster.data && <AppointmentIntake roster={roster.data} busy={busy} setBusy={setBusy}
      created={id => { board.refresh(); selectBatch(id); }} />}
    <section className="ops-panel appointment-section">
      <h2>발령 처리 내역</h2>
      {(board.data?.batches.length ?? 0) > 0 && <details><summary>결재 명단별 결과</summary>
        <ul className="appointment-tasks">{board.data?.batches.map(row => <li key={row.id}>
          <span>{dateTime(row.submitted_at)} · {row.count}건</span>
          <button type="button" className="ops-secondary" onClick={() => selectBatch(row.id)}>명단 결과 확인</button>
        </li>)}</ul>
      </details>}
      {board.loading && !board.data ? <p role="status">발령 내역을 불러오는 중…</p>
        : <AppointmentTable items={board.data?.items ?? []} select={selectItem} />}
    </section>
    {roster.data && <section className="ops-panel appointment-section">
      <h2>시연 조직 현황</h2>
      <Table name="시연 조직 현황" headings={['부서', '직원', '직책', '직무']}>
        {roster.data.employees.map(row => <tr key={row.employee_id}><th scope="row">{row.current.department}</th>
          <td>{row.name}</td><td>{row.current.position}</td><td>{row.current.role}</td></tr>)}
      </Table>
    </section>}
    {selected && <WorkspaceDialog key={selected.id} title={selected.kind === 'batch' ? '결재 명단 상세' : '발령 상세'}
      close={() => {
        setSelected(null);
        if (linkedItem) setParams(next => { next.delete('item'); return next; }, { replace: true });
        refresh();
      }}>
      {selected.kind === 'batch' ? <BatchDetail id={selected.id} select={selectItem} updated={refresh} />
        : <AppointmentDetail id={selected.id} updated={refresh} />}
    </WorkspaceDialog>}
  </>;
}
