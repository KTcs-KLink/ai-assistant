import { useEffect, useRef, useState, type FormEvent } from 'react';
import { CalendarDays, CheckCircle2, Download, RefreshCw, Send } from 'lucide-react';
import { Link } from 'react-router-dom';
import { request } from './api';
import { WORK } from './employeeWork';
import { useHr } from './HrContext';
import { CASE_STATES, dateTime } from './operations';
import {
  ASSIGNMENT_LABELS, appointmentStatus, assignmentKeys, assignmentSummary, type AppointmentBoard,
  type AppointmentInquiry, type EmployeeAppointment, type EmployeeAppointmentTask,
} from './appointmentTypes';
import { AppointmentProfileChanges } from './AppointmentProfileChanges';
import { PUBLIC_FORMS } from './publicForm';
import './appointment-operations.css';

const APPOINTMENT_WORK = WORK + '/appointments';

function errorText(reason: unknown, fallback: string) {
  return reason instanceof Error ? reason.message : fallback;
}

function PersonalAppointment({ item }: { item: EmployeeAppointment }) {
  const [handover, setHandover] = useState('');
  const path = APPOINTMENT_WORK + '/' + item.id;
  const canDownload = item.approval === 'approved' && ['scheduled', 'applied'].includes(item.state);
  const calendar = path + '/calendar' + (handover ? '?' + new URLSearchParams({ handover_on: handover }) : '');
  return <section className="appointment-panel appointment-personal" aria-label="내 발령 카드">
    <div className="appointment-request-row">
      <span className="appointment-date"><CalendarDays size={16} /><time dateTime={item.effective_on}>{item.effective_on}</time> 적용</span>
      <span className="appointment-status" data-state={item.state}>{appointmentStatus(item)}</span>
    </div>
    <h3>{item.target.department} 발령</h3>
    <dl className="appointment-diff">
      {assignmentKeys.map(key => <div key={key}>
        <dt>{ASSIGNMENT_LABELS[key]}</dt>
        <dd>{item.previous[key] === item.target[key] ? item.target[key] : <>
          <span>{item.previous[key]}</span><span aria-label="에서"> → </span><strong>{item.target[key]}</strong>
        </>}</dd>
      </div>)}
    </dl>
    {item.state === 'applied' && <p className="appointment-ledger">
      {item.ledger_verified && <CheckCircle2 size={17} />}
      {item.ledger_verified ? '시연 인사 원장에 반영된 내용을 확인했어요.' : '발령 기록을 인사 담당자에게 확인해 주세요.'}
    </p>}
    {item.issue && item.state === 'held' && <p className="employee-work-error">{item.issue}</p>}
    {canDownload && <div className="appointment-downloads">
      <div className="employee-work-actions">
        <a className="employee-work-button" href={path + '/document'} download><Download size={16} /> 본인 통지서 PDF 다운로드</a>
        <a className="employee-work-button" href={calendar} download><CalendarDays size={16} /> 캘린더 저장</a>
      </div>
      <a href={PUBLIC_FORMS + 'appointment_notice'} download>공개 원본 통지서 PDF</a>
      <details>
        <summary>인수인계 날짜도 추가</summary>
        <label className="appointment-date-field">인수인계 예정일 (선택)
          <input type="date" value={handover} onChange={event => setHandover(event.target.value)} max="9999-12-30" />
        </label>
      </details>
      <p>저장한 캘린더 파일을 열어 일정을 추가할 수 있어요.</p>
    </div>}
  </section>;
}

function AppointmentTasks({ item, onSaved }: { item: EmployeeAppointment; onSaved: (tasks: EmployeeAppointmentTask[]) => void }) {
  const [working, setWorking] = useState(false);
  const [error, setError] = useState('');

  async function update(task: EmployeeAppointmentTask, completed: boolean) {
    setWorking(true);
    setError('');
    try {
      const result = await request<{ tasks: EmployeeAppointmentTask[] }>(
        APPOINTMENT_WORK + '/' + item.id + '/tasks/' + task.id, 'PUT', { completed });
      onSaved(result.tasks);
    } catch (reason) {
      setError(errorText(reason, '할 일을 저장하지 못했어요.'));
    } finally {
      setWorking(false);
    }
  }

  const tasks = item.employee_tasks;
  const done = tasks.filter(task => task.completed_at).length;
  return <section className="appointment-panel appointment-checklist" aria-labelledby="appointment-tasks-title">
    <header className="appointment-request-row">
      <h3 id="appointment-tasks-title">할 일</h3>
      {tasks.length > 0 && <span role="status" className="appointment-task-count">{done}/{tasks.length} 완료</span>}
    </header>
    {tasks.length > 0 ? <ul className="appointment-own-tasks">{tasks.map(task => <li key={task.id}>
      <label>
        <input type="checkbox" checked={!!task.completed_at} disabled={working}
          onChange={event => void update(task, event.target.checked)} />
        <span>{task.title}</span>
      </label>
    </li>)}</ul> : <p>확인할 할 일이 없어요.</p>}
    {item.tasks && item.tasks.length > 0 && <details>
      <summary>담당 부서 처리 현황</summary>
      <ul className="appointment-team-tasks">{item.tasks.map(task => <li key={task.task}>
        <strong>{task.task}</strong><span>{task.team} · {task.state}</span>
      </li>)}</ul>
    </details>}
    {error && <p className="employee-work-error" role="alert">{error}</p>}
  </section>;
}

function AppointmentInquiries({ item, cases, loadError, onCreated }: {
  item: EmployeeAppointment; cases: AppointmentInquiry[]; loadError: string; onCreated: (value: AppointmentInquiry) => void;
}) {
  const [body, setBody] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [received, setReceived] = useState('');
  const attempt = useRef<{ id: string; body: string } | null>(null);

  async function submit(event: FormEvent) {
    event.preventDefault();
    const message = body.trim();
    if (busy || message.length < 5) return;
    if (attempt.current?.body !== message) attempt.current = { id: crypto.randomUUID().replaceAll('-', ''), body: message };
    setBusy(true);
    setError('');
    setReceived('');
    try {
      const saved = await request<AppointmentInquiry>(APPOINTMENT_WORK + '/' + item.id + '/inquiries', 'POST',
        { body: message, submission: attempt.current.id });
      attempt.current = null;
      setBody('');
      setReceived(saved.id);
      onCreated(saved);
    } catch (reason) {
      setError(errorText(reason, '발령 문의를 저장하지 못했어요.'));
    } finally {
      setBusy(false);
    }
  }

  return <section className="appointment-panel appointment-inquiries" aria-labelledby="appointment-inquiries-title">
    <h3 id="appointment-inquiries-title">바로 문의</h3>
    <form onSubmit={submit} className="appointment-inquiry-form">
      <label>발령 문의 내용
        <textarea required minLength={5} maxLength={1500} rows={3} value={body} disabled={busy}
          onChange={event => setBody(event.target.value)} placeholder="발령과 관련해 확인할 내용을 적어 주세요." />
      </label>
      <button type="submit" className="employee-work-button employee-work-primary" disabled={busy || body.trim().length < 5}>
        <Send size={16} /> {busy ? '접수 중…' : '시연 문의 접수'}
      </button>
    </form>
    {received && <p role="status" className="appointment-ledger">접수됐어요. {received}</p>}
    {error && <p className="employee-work-error" role="alert">{error}</p>}
    {loadError && <p className="employee-work-error" role="alert">{loadError}</p>}
    {cases.length > 0 && <ul className="appointment-case-list" aria-label="이 발령의 문의 내역">{cases.map(inquiry =>
      <li key={inquiry.id}>
        <div className="appointment-request-row"><strong>{CASE_STATES[inquiry.state]}</strong><small>{inquiry.id}</small></div>
        <p>{inquiry.body}</p>
        <small>{[inquiry.team, dateTime(inquiry.updated_at)].filter(Boolean).join(' · ')}</small>
        {inquiry.reply && <div className="appointment-case-reply"><strong>담당자 답변</strong><p>{inquiry.reply}</p></div>}
      </li>)}</ul>}
  </section>;
}

function EmployeeAppointmentBoard() {
  const [data, setData] = useState<AppointmentBoard | null>(null);
  const [cases, setCases] = useState<AppointmentInquiry[]>([]);
  const [selected, setSelected] = useState<string | null>(null);
  const [error, setError] = useState('');
  const [caseError, setCaseError] = useState('');
  const [refresh, setRefresh] = useState(0);
  const [refreshCases, setRefreshCases] = useState(0);
  const refreshBoard = () => setRefresh(value => value + 1);

  useEffect(() => {
    const controller = new AbortController();
    void request<AppointmentBoard>(APPOINTMENT_WORK, 'GET', undefined, controller.signal)
      .then(result => { if (!controller.signal.aborted) { setData(result); setError(''); } })
      .catch(reason => { if (!controller.signal.aborted) setError(errorText(reason, '발령 정보를 불러오지 못했어요.')); });
    return () => controller.abort();
  }, [refresh]);

  useEffect(() => {
    const controller = new AbortController();
    void request<{ items: AppointmentInquiry[] }>(APPOINTMENT_WORK + '/inquiries', 'GET', undefined, controller.signal)
      .then(result => { if (!controller.signal.aborted) { setCases(result.items); setCaseError(''); } })
      .catch(reason => { if (!controller.signal.aborted) setCaseError(errorText(reason, '발령 문의를 불러오지 못했어요.')); });
    return () => controller.abort();
  }, [refreshCases]);

  const plan = data?.mine.find(item => item.id === selected) ?? data?.mine[0];
  return <>
    <header className="appointment-section-header">
      <div><h1>인사발령</h1><p>직원 시연</p></div>
      <button type="button" className="employee-work-button" onClick={() => { refreshBoard(); setRefreshCases(value => value + 1); }}>
        <RefreshCw size={16} /> 새로고침
      </button>
    </header>
    {error && <p role="alert" className="employee-work-error">{error}</p>}
    {!data && !error && <p role="status">인사발령을 불러오는 중…</p>}
    {data && <>
      <section className="appointment-board" aria-labelledby="my-appointment-title">
        <h2 id="my-appointment-title">내 발령</h2>
        {data.mine.length > 1 && <div className="employee-work-actions" aria-label="내 발령 선택" role="group">
          {data.mine.map(item => <button key={item.id} type="button" className="employee-work-button"
            aria-pressed={plan?.id === item.id} onClick={() => setSelected(item.id)}>
            {item.effective_on} · {item.target.department}
          </button>)}
        </div>}
        {plan ? <div className="appointment-workspace" key={plan.id}>
          <PersonalAppointment item={plan} />
          <AppointmentTasks item={plan} onSaved={tasks => setData(current => current && {
            ...current, mine: current.mine.map(item => item.id === plan.id ? { ...item, employee_tasks: tasks } : item),
          })} />
          <AppointmentInquiries item={plan} cases={cases.filter(inquiry => inquiry.item === plan.id)} loadError={caseError}
            onCreated={value => {
              setCases(current => [value, ...current.filter(inquiry => inquiry.id !== value.id)]);
              setRefreshCases(version => version + 1);
            }} />
        </div> : <p>결재로 등록된 내 발령이 없어요.</p>}
        {!!data.history.length && <details><summary>기존 발령 기록</summary>
          <ul>{data.history.map(row => <li key={row.day}>{row.day} · {assignmentSummary(row.assignment)}</li>)}</ul>
        </details>}
      </section>
      <AppointmentProfileChanges items={data.profile_changes} onChanged={refreshBoard} />
      <details className="appointment-panel">
        <summary>발령 공지 {data.notices.length}건</summary>
        {data.notices.length ? <ul className="appointment-cards">{data.notices.map(item =>
          <li key={item.id}>
            <header><strong>{item.employee} 인사발령 안내</strong><span>{item.notice_scope === 'self' ? '본인 안내' : '사내 공지'}</span></header>
            <p>{item.effective_on} 적용 · {assignmentSummary(item.previous)} → {assignmentSummary(item.target)}</p>
          </li>)}</ul> : <p>게시된 발령 공지가 없어요.</p>}
      </details>
    </>}
  </>;
}

export function AppointmentNotices() {
  const account = useHr().session?.account_id;
  return <div className="appointment-employee">
    {account ? <EmployeeAppointmentBoard key={account} /> : <>
      <h1>인사발령</h1>
      <p>발령 내역을 보려면 <Link to="/hr/login">개인 계정으로 로그인</Link>해 주세요.</p>
    </>}
  </div>;
}
