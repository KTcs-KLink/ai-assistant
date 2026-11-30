import { useQuery } from '@tanstack/react-query';
import { ArrowRight, Bell, BookOpen, CalendarDays, Calculator, Clock3, FileCheck2, Files, MessageSquareText, Wallet } from 'lucide-react';
import type { ReactNode } from 'react';
import { Link } from 'react-router-dom';
import { request } from './api';
import { DASHBOARD_TITLE } from './chatWorkspaceCommands';
import { WORK, type WorkAlert, type WorkItem } from './employeeWork';
import { useHr } from './HrContext';
import './dashboard.css';

type Ask = (question: string) => void;
type DashboardData = {
  account_id: string;
  leave: { as_of: string; days: string } | null;
  pending: number;
  returned: number;
  alerts: WorkAlert[];
  recent: Pick<WorkItem, 'id' | 'title' | 'status_label' | 'updated_at'>[];
};

const actions = [
  ['연차 신청', '연차 신청서 작성해줘', CalendarDays],
  ['출퇴근 기록', '내 출퇴근 기록 조회해줘', Clock3],
  ['급여명세서', '이번 달 내 급여명세서와 항목별 설명 보여줘', Wallet],
  ['근무수당 계산', '연장·야간·휴일 근무수당 계산해줘', Calculator],
  ['재직증명서 신청', '재직증명서 발급 신청해줘', FileCheck2],
  ['인사 작성 양식', '업무 작성 양식 목록 보여줘', Files],
] as const;
const resources = [
  ['규정 원문', '/hr/library?tab=rules', BookOpen],
  ['서식 보관함', '/hr/business?view=templates', Files],
  ['내 문의', '/hr/requests', MessageSquareText],
] as const;
const statuses = '내 업무 신청 상태 조회해줘';
const dayFormat = new Intl.DateTimeFormat('ko-KR', { month: 'numeric', day: 'numeric', timeZone: 'Asia/Seoul' });
const headingDateFormat = new Intl.DateTimeFormat('ko-KR', { month: 'long', day: 'numeric', weekday: 'long', timeZone: 'Asia/Seoul' });

function readableDay(date: string) {
  const parsed = new Date(date);
  return Number.isNaN(+parsed) ? '기준일 미확인' : dayFormat.format(parsed);
}

function QuestionLink({ question, ask, className, children }: { question: string; ask?: Ask; className?: string; children: ReactNode }) {
  return ask
    ? <button type="button" className={className} onClick={() => ask(question)}>{children}</button>
    : <Link className={className} to="/hr/assistant" state={{ draftQuestion: question }}>{children}</Link>;
}

function alertQuestion(alert: WorkAlert) {
  if (alert.key.startsWith('training:')) return '내 교육 이수 현황과 필수 교육 마감일 알려줘';
  if (alert.key.startsWith('attendance:')) return `${alert.due} 근태 이상 내역 보여줘`;
  return statuses;
}

function PersonalDashboard({ account, ask }: { account: string; ask?: Ask }) {
  const query = useQuery({
    queryKey: ['personal-hr-dashboard', account],
    queryFn: ({ signal }) => request<DashboardData>(WORK + '/dashboard', 'GET', undefined, signal),
    gcTime: 0,
    retry: false,
  });
  const data = query.data?.account_id === account && !query.isError ? query.data : undefined;
  const metrics = [
    ['남은 연차', data?.leave ? `${data.leave.days}일` : data ? '미확인' : '—', '내 연차 잔여일 조회해줘', CalendarDays,
      data?.leave ? `${readableDay(data.leave.as_of)} 기준` : undefined],
    ['승인 대기', data ? `${data.pending}건` : '—', statuses, Clock3],
    ['보완 요청', data ? `${data.returned}건` : '—', statuses, FileCheck2],
  ] as const;

  return <>
    <section aria-label="내 업무 요약" className="emp-dashboard-block">
      <div className="emp-dashboard-metrics">
        {metrics.map(([label, value, question, Icon, note]) => <QuestionLink className="emp-dashboard-metric" key={label} question={question} ask={ask}>
          <span className="emp-dashboard-metric-icon"><Icon size={18} aria-hidden="true" /></span>
          <span className="emp-dashboard-metric-label">{label}</span>
          <strong>{value}</strong>
          {note && <small>{note}</small>}
        </QuestionLink>)}
      </div>
      {query.isPending && <p className="emp-dashboard-status" role="status">본인 업무를 불러오는 중이에요.</p>}
      {(query.isError || (query.data && !data)) && <div className="emp-dashboard-status" role="status">
        본인 업무 정보를 확인하지 못했어요. <button type="button" onClick={() => void query.refetch()}>다시 조회</button>
      </div>}
    </section>
    <section className="emp-dashboard-block" aria-labelledby="emp-dashboard-quick">
      <h2 id="emp-dashboard-quick">빠른 업무</h2>
      <div className="emp-dashboard-actions">
        {actions.map(([label, question, Icon]) => <QuestionLink key={label} question={question} ask={ask} className="emp-dashboard-action">
          <Icon size={18} aria-hidden="true" /><span>{label}</span><ArrowRight size={15} aria-hidden="true" />
        </QuestionLink>)}
      </div>
    </section>
    {data && <div className="emp-dashboard-lists">
      <section className="emp-panel emp-dashboard-panel" aria-labelledby="emp-dashboard-alerts">
        <header><h2 id="emp-dashboard-alerts">확인할 업무</h2><Bell size={17} aria-hidden="true" /></header>
        {data.alerts.length ? <ul>{data.alerts.map(alert => <li key={alert.key}>
          <QuestionLink question={alertQuestion(alert)} ask={ask} className="emp-dashboard-list-action">
            <span><strong>{alert.title}</strong><small>{alert.status}</small></span>
            <time dateTime={alert.due}>{readableDay(alert.due)}</time>
          </QuestionLink>
        </li>)}</ul> : <p>지금 확인할 업무가 없어요.</p>}
      </section>
      <section className="emp-panel emp-dashboard-panel" aria-labelledby="emp-dashboard-recent">
        <header><h2 id="emp-dashboard-recent">최근 신청·작성</h2><QuestionLink question={statuses} ask={ask}>전체 내역 <ArrowRight size={14} aria-hidden="true" /></QuestionLink></header>
        {data.recent.length ? <ul>{data.recent.map(item => <li key={item.id}>
          <div className="emp-dashboard-list-action">
            <span><strong>{item.title}</strong><small>{item.status_label}</small></span>
            <time dateTime={item.updated_at}>{readableDay(item.updated_at)}</time>
          </div>
        </li>)}</ul> : <p>최근 작성하거나 신청한 업무가 없어요.</p>}
      </section>
    </div>}
  </>;
}

export function EmployeeDashboard({ ask }: { ask?: Ask }) {
  const { session } = useHr();
  const account = session?.data_scope === 'SELF' ? session.account_id : undefined;

  return <div className="emp-home emp-dashboard">
    <div className="emp-intro">
      <div>
        <p className="emp-eyebrow">{headingDateFormat.format(new Date())}</p>
        <h1>{DASHBOARD_TITLE}</h1>
      </div>
      {session?.mode === 'demo' && <span className="emp-account">{account ? '개인 시연 계정' : '규정 체험'}</span>}
    </div>
    {account ? <PersonalDashboard key={account} account={account} ask={ask} /> : <section className="emp-panel emp-dashboard-signin">
      <div><h2>내 인사 업무</h2><p>개인 계정으로 로그인하면 남은 연차, 신청 상태와 업무 알림을 볼 수 있어요.</p></div>
      <Link className="emp-dashboard-action" to="/hr/login?view=personal">개인 계정으로 로그인 <ArrowRight size={16} aria-hidden="true" /></Link>
    </section>}
    <section className="emp-dashboard-block" aria-labelledby="emp-dashboard-resources">
      <h2 id="emp-dashboard-resources">규정·서식·문의</h2>
      <nav className="emp-dashboard-actions" aria-label="규정·서식·문의 바로가기">
        {resources.map(([label, path, Icon]) => <Link key={path} className="emp-dashboard-action" to={path}>
          <Icon size={18} aria-hidden="true" /><span>{label}</span><ArrowRight size={15} aria-hidden="true" />
        </Link>)}
      </nav>
    </section>
  </div>;
}
