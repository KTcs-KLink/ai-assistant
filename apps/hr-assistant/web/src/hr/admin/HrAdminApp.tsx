import { useEffect, useState, type ReactNode } from "react";
import {
  Link,
  NavLink,
  Navigate,
  Outlet,
  Route,
  Routes,
  useLocation,
} from "react-router-dom";
import {
  Activity,
  Bell,
  ClipboardCheck,
  ArrowLeft,
  ArrowRight,
  BookCheck,
  Boxes,
  ChartNoAxesCombined,
  ChevronDown,
  CircleHelp,
  Database,
  FileClock,
  FileText,
  FlaskConical,
  GitBranch,
  LayoutDashboard,
  LogOut,
  Menu,
  Palette,
  MessageSquareText,
  Settings2,
  ShieldCheck,
  X,
} from "lucide-react";
import {
  ControlError,
  ROLE_NAMES,
  control,
  useControl,
  type OpsSession,
} from "../operations";
import { AdminContext, useAdmin } from "./context";
import { ADMIN_WORKSPACES, type AdminWorkspaceId } from "../chatWorkspaceCommands";
import { AdminUnifiedStatus } from "./UnifiedStatus";
import { HrDocumentReview } from "../HrDocumentReview";
import {
  AdminOverview,
  AdminSources,
  AdminJobs,
  AdminReviews,
} from "./DataPages";
import { AdminUsage, AdminSettings } from "./UsagePages";
import { AdminMonitoring } from "./AiMonitoring";
import { AdminEvaluation } from "./AiEvaluation";
import { AdminPrompts } from "./AiPrompts";
import { AdminCases, AdminAudit, AdminEmployeeWork } from "./OperationsPages";
import { AdminAttendanceClose } from "./AdminAttendanceClose";
import { AdminAppointments } from "./AdminAppointments";
import {
  AdminAlerts,
  AdminApprovals,
  AdminAutomation,
} from "./AutomationPages";
import "./admin.css";
import "./ai-operations.css";
import "../operations.css";

const NAV = [
  {
    path: "",
    label: "운영 현황",
    icon: LayoutDashboard,
    permission: "health",
    group: "운영 현황",
  },
  {
    path: "/alerts",
    label: "운영 알림",
    icon: Bell,
    permission: "health",
    group: "운영 현황",
  },
  {
    path: "/automation",
    label: "자동화 운영",
    icon: Activity,
    permission: "health",
    group: "운영 현황",
  },
  {
    path: "/ai-monitor",
    label: "요청 추적",
    icon: GitBranch,
    permission: "usage",
    group: "AI 운영",
  },
  {
    path: "/usage",
    label: "토큰·비용",
    icon: ChartNoAxesCombined,
    permission: "usage",
    group: "AI 운영",
  },
  {
    path: "/ai-evaluation",
    label: "평가·실험",
    icon: FlaskConical,
    permission: "ai_lab",
    group: "AI 운영",
  },
  {
    path: "/ai-prompts",
    label: "프롬프트 버전",
    icon: FileText,
    permission: "settings",
    group: "AI 운영",
  },
  {
    path: "/approvals",
    label: "통합 승인함",
    icon: ClipboardCheck,
    permission: "approvals",
    group: "인사 운영",
  },
  {
    path: "/work-approvals",
    label: "직원 업무 결재",
    icon: ClipboardCheck,
    permission: "cases",
    group: "인사 운영",
  },
  {
    path: "/attendance-close",
    label: "근태 마감 현황",
    icon: FileClock,
    permission: "cases",
    group: "인사 운영",
  },
  {
    path: "/appointments",
    label: "인사발령 관리",
    icon: FileText,
    permission: "cases",
    group: "인사 운영",
  },
  {
    path: "/document-reviews",
    label: "서류 사전검토",
    icon: ClipboardCheck,
    permission: "cases",
    group: "인사 운영",
  },
  {
    path: "/cases",
    label: "직원 문의",
    icon: MessageSquareText,
    permission: "cases",
    group: "인사 운영",
  },
  {
    path: "/sources",
    label: "원문·데이터",
    icon: Database,
    permission: "sources",
    group: "지식·데이터",
  },
  {
    path: "/data-quality",
    label: "데이터·골든셋 보완",
    icon: BookCheck,
    permission: "health",
    group: "지식·데이터",
  },
  {
    path: "/jobs",
    label: "수집·재적재 작업",
    icon: Boxes,
    permission: "jobs",
    group: "지식·데이터",
  },
  {
    path: "/reviews",
    label: "원문 검토",
    icon: BookCheck,
    permission: "reviews",
    group: "지식·데이터",
  },
  {
    path: "/settings",
    label: "예산·권한·연결",
    icon: Settings2,
    permission: "health",
    group: "시스템 관리",
  },
  {
    path: "/audit",
    label: "변경 이력",
    icon: FileClock,
    permission: "audit",
    group: "시스템 관리",
  },
] as const;

const PAGES: Record<AdminWorkspaceId, () => ReactNode> = {
  overview: AdminOverview,
  "document-reviews": () => <HrDocumentReview admin />,
  "data-quality": AdminUnifiedStatus,
  approvals: AdminApprovals,
  alerts: AdminAlerts,
  automation: AdminAutomation,
  sources: AdminSources,
  jobs: AdminJobs,
  reviews: AdminReviews,
  usage: AdminUsage,
  "ai-monitor": AdminMonitoring,
  "ai-evaluation": AdminEvaluation,
  "ai-prompts": AdminPrompts,
  cases: AdminCases,
  settings: AdminSettings,
  "work-approvals": AdminEmployeeWork,
  "attendance-close": AdminAttendanceClose,
  appointments: AdminAppointments,
  audit: AdminAudit,
};

function adminPageId(path: typeof NAV[number]["path"]): AdminWorkspaceId {
  return path ? path.slice(1) as AdminWorkspaceId : "overview";
}

function AdminWorkspacePage({ id }: { id: AdminWorkspaceId }) {
  const nav = NAV.find(item => adminPageId(item.path) === id);
  const Page = PAGES[id];
  return nav && <AdminGate permission={nav.permission}><Page /></AdminGate>;
}

export function AdminChatWorkspace({ page, ask, disabled }: {
  page?: AdminWorkspaceId; ask: (text: string) => void; disabled: boolean;
}) {
  const session = useControl<OpsSession>("/api/control/session?admin=true");
  if (session.loading) return <p role="status">관리자 접속을 확인하고 있습니다.</p>;
  if (session.error || !session.data) return <div>
    <p>관리자 업무는 관리자 접속이 필요합니다.</p>
    <a href="/hr/admin" target="_blank" rel="noreferrer">관리자 접속 열기</a>
    <div className="chat-workspace-buttons">
      <button type="button" onClick={session.refresh}>접속 다시 확인</button>
    </div>
  </div>;
  const admin = session.data;
  const permitted = new Set(NAV.filter(item => admin.permissions.includes(item.permission))
    .map(item => adminPageId(item.path)));
  return <div className="ops-app">
    <AdminContext.Provider value={admin}>
      {page ? <AdminWorkspacePage id={page} /> : <section>
        <h3>관리자 업무 목록</h3>
        <p>현재 역할은 {ROLE_NAMES[admin.role] ?? admin.role}입니다.</p>
        <div className="chat-workspace-buttons">
          {ADMIN_WORKSPACES.filter(([id]) => permitted.has(id)).map(([id, title]) => (
            <button type="button" key={id} disabled={disabled} onClick={() => ask("관리자 " + title + " 보여줘")}>{title}</button>
          ))}
        </div>
      </section>}
    </AdminContext.Provider>
  </div>;
}
export function AdminGate({
  permission,
  children,
}: {
  permission: string;
  children: ReactNode;
}) {
  const session = useAdmin();
  return session.permissions.includes(permission) ? (
    children
  ) : (
    <div className="ops-locked">
      <ShieldCheck size={32} />
      <h1>이 역할에서 사용할 수 없는 기능입니다.</h1>
      <p>로그인한 계정에 이 업무를 열 권한이 없습니다.</p>
      <Link to="/hr/admin">
        운영 현황으로 돌아가기
        <ArrowRight size={15} />
      </Link>
    </div>
  );
}
export default function HrAdminApp() {
  const session = useControl<OpsSession>("/api/control/session?admin=true");
  const [busy, setBusy] = useState(false),
    [error, setError] = useState("");
  async function enter() {
    setBusy(true);
    setError("");
    try {
      await control("/api/control/session/demo", "POST", { role: "hr_admin" });
      session.refresh();
    } catch (reason) {
      setError(
        reason instanceof Error
          ? reason.message
          : "담당 업무를 열지 못했어요.",
      );
    } finally {
      setBusy(false);
    }
  }
  if (session.loading && !session.data)
    return (
      <div className="ops-boot" role="status">
        <Activity size={26} />
        관리자 접속을 확인하고 있습니다.
      </div>
    );
  if (!session.data || session.error)
    return (
      <div className="ops-entry">
        <Link className="ops-entry-back" to="/hr/staff">
          <ArrowLeft size={16} />
          인사담당 업무로
        </Link>
        <div className="ops-entry-panel">
          <div className="ops-brand">
            <i />
            K:LINK<span>ADMIN</span>
          </div>
          <h1>인사 운영 콘솔</h1>
          <p>직원 업무 결재, 서류 검토, 근태 마감, 인사발령을 확인할 수 있어요.</p>
          <button
            className="ops-primary"
            disabled={busy}
            onClick={() => void enter()}
          >
            {busy ? "접속 준비 중…" : "담당 업무 열기"}
            <ArrowRight size={16} />
          </button>
          {(error ||
            (session.error &&
              !(
                session.error instanceof ControlError &&
                session.error.status === 401
              ))) && (
            <p className="ops-error" role="alert">
              {error || session.error?.message}
            </p>
          )}
          <small>
            <ShieldCheck size={14} />
            로그인한 시연 계정에 지정된 인사담당자 권한을 사용합니다.
          </small>
        </div>
        <div className="ops-entry-note">
          한전 참고자료 · 운영 데이터 로컬 보관 · Supabase 적재 HOLD
        </div>
      </div>
    );
  return (
    <AdminContext.Provider value={session.data}>
      <Routes>
        <Route element={<AdminShell refreshSession={session.refresh} />}>
          <Route index element={<AdminWorkspacePage id="overview" />} />
          {NAV.filter(item => item.path).map(item => (
            <Route key={item.path} path={item.path.slice(1)} element={<AdminWorkspacePage id={adminPageId(item.path)} />} />
          ))}
          <Route path="*" element={<Navigate replace to="/hr/admin" />} />
        </Route>
      </Routes>
    </AdminContext.Provider>
  );
}
function AdminShell({ refreshSession }: { refreshSession: () => void }) {
  const session = useAdmin(),
    location = useLocation();
  const counts = useControl<{ alerts: number; pending_approvals: number }>(
    "/api/control/workflow-counts?admin=true",
    true,
    30000,
  );
  const [menu, setMenu] = useState(false),
    [busy, setBusy] = useState(false);
  const nav = NAV.filter((item) =>
      session.permissions.includes(item.permission),
    ),
    current =
      NAV.find(
        (item) =>
          location.pathname.replace(/\/$/, "") === "/hr/admin" + item.path,
      )?.label ?? "운영 현황";
  useEffect(() => {
    document.title = `K:LINK 관리자 · ${current}`;
    window.scrollTo(0, 0);
    setMenu(false);
  }, [location.pathname, current]);
  async function logout() {
    setBusy(true);
    try {
      await control("/api/control/session?admin=true", "DELETE");
      refreshSession();
    } finally {
      setBusy(false);
    }
  }
  let group = "";
  const links = nav.map((item) => {
    const heading = group !== item.group;
    group = item.group;
    return (
      <div key={item.path}>
        {heading && <p className="ops-nav-group">{item.group}</p>}
        <NavLink to={"/hr/admin" + item.path} end={!item.path}>
          <item.icon size={17} />
          <span>{item.label}</span>
          {item.path === "/alerts" && !!counts.data?.alerts && (
            <b className="wf-nav-count">{counts.data.alerts}</b>
          )}
          {item.path === "/approvals" && !!counts.data?.pending_approvals && (
            <b className="wf-nav-count">{counts.data.pending_approvals}</b>
          )}
        </NavLink>
      </div>
    );
  });
  return (
    <div className={"ops-app" + (menu ? " menu-open" : "")}>
      <a className="p-skip-link" href="#ops-main">
        관리자 본문으로
      </a>
      {menu && (
        <button
          className="ops-nav-backdrop"
          aria-label="관리자 메뉴 닫기"
          onClick={() => setMenu(false)}
        />
      )}
      <aside className="ops-sidebar">
        <Link to="/hr/admin" className="ops-brand">
          <i />
          K:LINK<span>ADMIN</span>
        </Link>
        <button
          className="ops-mobile-close"
          aria-label="관리자 메뉴 닫기"
          onClick={() => setMenu(false)}
        >
          <X size={20} />
        </button>
        <div className="ops-tenant">
          <span>K</span>
          <div>
            <strong>인사 · AI 운영</strong>
            <small>한전 참고자료 워크스페이스</small>
          </div>
          <ChevronDown size={14} />
        </div>
        <nav aria-label="관리자 메뉴">{links}</nav>
        <div className="ops-sidebar-bottom">
          <Link to="/hr/design">
            <Palette size={15} />
            디자인 스튜디오
          </Link>
          <Link to="/hr">
            <ArrowLeft size={15} />
            직원 화면으로
          </Link>
          <div>
            <span className="ops-status-dot" />
            로컬 운영 체험<small>회사 SSO·운영 승인 연결 전</small>
          </div>
        </div>
      </aside>
      <div className="ops-body">
        <header className="ops-topbar">
          <button
            className="ops-menu-toggle"
            aria-label="관리자 메뉴 열기"
            onClick={() => setMenu(true)}
          >
            <Menu size={20} />
          </button>
          <div className="ops-breadcrumb">
            워크스페이스<span>/</span>
            <strong>{current}</strong>
          </div>
          <div>
            <span className="ops-top-environment">
              <i />
              LOCAL
            </span>
            <Link to="/hr/status" aria-label="회사 연결 상태">
              <CircleHelp size={18} />
            </Link>
            <span className="ops-role-control">인사담당자</span>
            <button
              aria-label="관리자 접속 종료"
              disabled={busy}
              onClick={() => void logout()}
            >
              <LogOut size={17} />
            </button>
          </div>
        </header>
        <main id="ops-main">
          <Outlet />
        </main>
        <footer className="ops-footer">
          <span>K:LINK OPERATIONS</span>
          <span>로컬 운영 기록 · 조직 승인·실제 직원 인증은 별도 연결</span>
        </footer>
      </div>
    </div>
  );
}
