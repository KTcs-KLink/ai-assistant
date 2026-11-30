import { lazy, Suspense, type MouseEvent, type Ref } from 'react';
import { HrEmployeeAccount, HrEmployeeHome } from './HrEmployee';
import { HrLibrary } from './HrKnowledge';
import { HrReadiness } from './HrPages';
import { isHrStaff } from './api';
import { useHr } from './HrContext';
import { DASHBOARD_TITLE, isStaffWorkspace, workspaceFromLink, type ChatWorkspaceRequest } from './chatWorkspaceCommands';
import { WorkspaceNavigation } from './workspaceNavigation';
import type { FormDraftEditor } from './formDraft';
import './chat-workspace.css';

const LeaveReconciliation = lazy(() => import('./LeaveReconciliation'));
import { AppointmentNotices } from './AppointmentNotices';
import { HrWelfare as WelfareBoard } from './HrWelfare';

const BusinessModule = lazy(() => import('./business/BusinessModule'));
const AdminChatWorkspace = lazy(() => import('./admin/HrAdminApp').then(module => ({ default: module.AdminChatWorkspace })));

const EXAMPLES = [
  ['인사 업무', '인사 업무 목록 보여줘', '내 업무 신청 상태 조회해줘', '근로계약서 제출할래', '내 문의 조회해줘', '내 할 일 보여줘'],
  ['규정·양식', '병가 규정 원문 찾아줘', '공식 양식 보여줘', '검토 전용 자료 보여줘'],
  ['보고·결재', '업무보고 보여줘', '보고 계획 만들어줘', '새 문서 기안해줘', '내 결재 차례 보여줘', '업무 서식 보관함 보여줘'],
  ['계정·연결', `${DASHBOARD_TITLE} 보여줘`, '내 계정 보여줘', '연결 상태 보여줘'],
];

export function WorkspaceButtons({ questions, ask, disabled = false }: {
  questions: readonly string[]; ask: (text: string) => void; disabled?: boolean;
}) {
  return <div className="chat-workspace-buttons">
    {questions.map(question => <button type="button" key={question} disabled={disabled} onClick={() => ask(question)}>{question}</button>)}
  </div>;
}

export default function ChatWorkspace({ workspace, active, disabled, activate, ask, open, onFocus, formDraftRef }: {
  workspace: ChatWorkspaceRequest;
  active: boolean;
  disabled: boolean;
  activate: () => void;
  ask: (text: string) => void;
  open: (workspace: ChatWorkspaceRequest) => void;
  onFocus: () => void;
  formDraftRef?: Ref<FormDraftEditor>;
}) {
  const { session } = useHr();
  const staff = isHrStaff(session);
  function openPath(path: string) {
    const url = new URL(path, window.location.href);
    if (url.origin !== window.location.origin) return false;
    const next = workspaceFromLink(url.pathname, url.search);
    if (!next) return false;
    if (disabled) return true;
    if (typeof next === 'string') ask(next);
    else open(next);
    return true;
  }

  function follow(event: MouseEvent<HTMLElement>) {
    if (event.defaultPrevented || event.button !== 0 || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
    const link = event.target instanceof Element ? event.target.closest('a[href]') : null;
    if (!(link instanceof HTMLAnchorElement) || link.target || link.hasAttribute('download')) return;
    if (openPath(link.href)) event.preventDefault();
  }

  if (workspace.kind === 'catalog') {
    const sections = staff ? [...EXAMPLES, ['인사담당 업무', '인사담당자 업무 목록 보여줘']] : EXAMPLES;
    return <section className="chat-workspace-result" aria-label={workspace.title}>
      <h3>{workspace.title}</h3>
      {sections.map(([title, ...questions]) => <section key={title}>
        <h4>{title}</h4>
        <WorkspaceButtons questions={questions} ask={ask} disabled={disabled} />
      </section>)}
    </section>;
  }

  if (isStaffWorkspace(workspace) && !staff) return <p role="status">인사담당자 계정에서 열 수 있는 업무예요.</p>;

  if (!active) return <section className="chat-workspace-result">
    <h3>{workspace.title}</h3>
    <div className="chat-workspace-buttons"><button type="button" disabled={disabled} onClick={activate}>채팅에서 열기</button></div>
  </section>;

  return <section className="chat-workspace-result chat-workspace-content" aria-label={workspace.title}
    onFocusCapture={onFocus} onClickCapture={follow}>
    <WorkspaceNavigation search={'search' in workspace ? workspace.search : undefined} open={openPath}>
      <Suspense fallback={<p role="status">업무 도구를 여는 중입니다…</p>}>
        {workspace.kind === 'admin' && <AdminChatWorkspace page={workspace.page} ask={ask} disabled={disabled} />}
        {workspace.kind === 'business' && <BusinessModule inChat start={workspace.start} templateName={workspace.template}
          prepared={workspace.prepared} formDraftRef={formDraftRef} />}
        {workspace.kind === 'library' && <HrLibrary inChat />}
        {workspace.kind === 'leave_reconciliation' && <LeaveReconciliation />}
        {workspace.kind === 'appointment_board' && <AppointmentNotices />}
        {workspace.kind === 'welfare_board' && <WelfareBoard />}
        {workspace.kind === 'home' && <HrEmployeeHome ask={ask} />}
        {workspace.kind === 'account' && <HrEmployeeAccount />}
        {workspace.kind === 'connection' && <HrReadiness />}
      </Suspense>
    </WorkspaceNavigation>
  </section>;
}
