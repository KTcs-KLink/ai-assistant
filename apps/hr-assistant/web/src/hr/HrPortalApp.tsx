import { lazy, Suspense, useCallback, useEffect, useState, type FormEvent } from "react";
import { isWorkCampusView, WorkCampusLink, WorkCampusPanel } from "./WorkCampusLink";
import {
  Link,
  NavLink,
  Navigate,
  Outlet,
  Route,
  Routes,
  useLocation,
  useNavigate,
} from "react-router-dom";
import {
  ArrowRight,
  BookOpen,
  CircleHelp,
  MessageSquareText,
  Home,
  LogOut,
  RefreshCw,
  Settings2,
  ShieldCheck,
  Sparkles,
  X,
} from "lucide-react";
import { Logo, Note } from "../portal/ui";
import { HrProvider, useHr } from "./HrContext";
import { HrDashboard, HrReadiness } from "./HrPages";
import { HrLibrary, HrAssistant } from "./HrKnowledge";
import { HrHome } from "./HrHome";
import { HrWorkspaceShell } from "./HrWorkspaceShell";
import { HrWorkspace } from "./HrWorkspace";
import { HrSaasAssistant } from "./HrSaasAssistant";
import { DeskLogin, PersonalLoginChoices } from "./EmployeeDesk";
import { HrEmployeeInbox } from "./HrWorkflows";
import { HrAppearance } from "./appearance";
import { HrDocumentReview } from "./HrDocumentReview";
import { HrWelfare } from "./HrWelfare";
import { useEmployeeDatabase, usePersonalLoginAccount, usePersonalLoginAccounts, useTeamCloudDemo } from "./ReferenceDataBoundary";
import { AppointmentNotices } from "./AppointmentNotices";
import { CompanyAttendanceConsole } from "./CompanyAttendance";
import {
  HrEmployeeHome,
  HrEmployeeRequests,
  HrEmployeeAccount,
} from "./HrEmployee";
import { attempt } from "./ui";
import { HR, isHrStaff, request, type WelfareConnection } from "./api";
import { HrStaffWorkspace } from "./HrStaffWorkspace";
import "../portal/portal.css";
import "./hr.css";

const HrAdminApp = lazy(() => import("./admin/HrAdminApp"));
const HrWireframes = lazy(() => import("./HrWireframes"));
const HrDesignStudio = lazy(() => import("./HrDesignStudio"));
const BusinessModule = lazy(() => import("./business/BusinessModule"));
const LeaveReconciliation = lazy(() => import("./LeaveReconciliation"));

const NAV = [
  { path: "", label: "홈", short: "홈", icon: Home },
  {
    path: "/assistant",
    label: "AI 업무 도우미",
    short: "AI 도우미",
    icon: Sparkles,
  },
  { path: "/library", label: "규정·양식", short: "규정·양식", icon: BookOpen },
  {
    path: "/requests",
    label: "내 문의",
    short: "내 문의",
    icon: MessageSquareText,
  },
];
export function HrPortalApp() {
  const [chatHost, setChatHost] = useState<HTMLDivElement | null>(null);
  const [visitedChat, setVisitedChat] = useState(false);
  const mountChat = useCallback((node: HTMLDivElement | null) => {
    setChatHost(node);
    if (node) setVisitedChat(true);
  }, []);
  return (
    <HrAppearance>
      <HrProvider>
        <Routes>
          <Route path="login" element={<HrLogin />} />
          <Route
            path="design"
            element={
              <Suspense
                fallback={
                  <div className="hr-loading" role="status">
                    디자인 화면을 준비하고 있습니다.
                  </div>
                }
              >
                <HrDesignStudio />
              </Suspense>
            }
          />
          <Route
            path="wireframes"
            element={
              <Suspense
                fallback={
                  <div className="hr-loading" role="status">
                    화면 설계를 준비하고 있습니다.
                  </div>
                }
              >
                <HrWireframes />
              </Suspense>
            }
          />
          <Route element={<HrGate />}>
            <Route path="desk" element={<div className="p-app hr-app hr-saas kd-host" ref={mountChat} />} />
            <Route element={<HrStaffGate />}>
              <Route path="admin/*" element={<Suspense fallback={<div className="hr-loading" role="status">인사담당자 화면을 준비하고 있어요.</div>}><HrAdminApp /></Suspense>} />
            </Route>
            <Route element={<HrWorkspaceShell />}>
              <Route index element={<HrEmployeeHome />} />
              <Route path="requests" element={<HrEmployeeRequests />} />
              <Route path="inbox" element={<HrEmployeeInbox />} />
              <Route path="appointment-notices" element={<AppointmentNotices />} />
              <Route path="workspace-previous" element={<HrWorkspace />} />
              <Route path="benefits" element={<HrWelfare />} />
              <Route path="assistant" element={<div ref={mountChat} />} />
              <Route path="company-attendance" element={<CompanyAttendanceConsole />} />
              <Route path="recruitment" element={<Navigate to="/hr/assistant" replace />} />
              <Route element={<HrStaffGate />}>
                <Route path="staff" element={<HrStaffWorkspace />} />
                <Route path="leave-reconciliation" element={<Suspense fallback={<div className="hr-loading" role="status">대조 화면을 준비하고 있습니다.</div>}><LeaveReconciliation /></Suspense>} />
              </Route>
              <Route path="calculators" element={<Navigate to="/hr/assistant" replace />} />
              <Route path="document-review" element={<HrDocumentReview />} />
              <Route path="business" element={<Suspense fallback={<div className="hr-loading" role="status">업무 공간을 준비하고 있습니다.</div>}><BusinessModule /></Suspense>} />
              <Route path="library" element={<HrLibrary />} />
              <Route
                path="preparations"
                element={<Navigate replace to="/hr/requests" />}
              />
              <Route path="profile" element={<HrEmployeeAccount />} />
              <Route path="status" element={<HrReadiness />} />
              <Route path="*" element={<Navigate replace to="/hr" />} />
            </Route>
            <Route element={<HrShell />}>
              <Route path="assistant-previous" element={<HrAssistant />} />
              <Route path="home-benchmark" element={<HrHome />} />
              <Route path="home-previous" element={<HrDashboard />} />
            </Route>
          </Route>
        </Routes>
        {visitedChat && <HrSaasAssistant host={chatHost} />}
      </HrProvider>
    </HrAppearance>
  );
}

function HrStaffGate() {
  const { session } = useHr();
  if (isHrStaff(session)) return <Outlet />;
  return (
    <section className="p-app hr-loading">
      <ShieldCheck size={30} />
      <h1>인사담당자 전용 업무</h1>
      <p>이 화면을 열려면 인사담당자 계정으로 로그인해 주세요.</p>
      <Link className="p-text-link" to="/hr/assistant">내 AI 업무 도우미로 돌아가기 <ArrowRight size={15} /></Link>
    </section>
  );
}

function HrGate() {
  const { state, errors, refresh, session } = useHr();
  const employeeDatabase = useEmployeeDatabase();
  const { pathname } = useLocation();
  const desk = pathname.replace(/\/$/, '') === '/hr/desk';
  if (state === "loading")
    return (
      <div className="p-app hr-loading" role="status">
        <ShieldCheck size={30} />
        인사 서비스와 접속 상태를 확인하고 있어요.
      </div>
    );
  if (state === "offline")
    return (
      <div className="p-app hr-loading">
        <ShieldCheck size={30} />
        <h1>인사 서비스 연결을 확인해 주세요</h1>
        <p>{errors[0]}</p>
        <button className="p-button" onClick={() => void refresh()}>
          연결 다시 확인
        </button>
        <a href="/hr/assistant" className="p-text-link">
          채팅으로 계산하기
          <ArrowRight size={15} />
        </a>
      </div>
    );
  if (desk && (state === 'signedOut' || session?.data_scope !== 'SELF' || session.mode !== 'demo'))
    return <Navigate replace to="/hr/login?view=desk" />;
  if (state === "signedOut")
    return <Navigate replace to={pathname.replace(/\/$/, "") === "/hr/benefits" ? (employeeDatabase ? "/hr/login?view=welfare-personal" : "/hr/login?view=welfare") : "/hr/login"} />;
  if (employeeDatabase && session?.mode === 'reference' && !['/hr/assistant','/hr/benefits','/hr/library','/hr/status'].includes(pathname.replace(/\/$/,''))) {
    return <Navigate replace to="/hr/login?view=personal" />;
  }
  return <Outlet />;
}
function HrShell() {
  const {
    session,
    plans,
    readiness,
    busy,
    logout,
    notice,
    announce,
    errors,
    refresh,
  } = useHr();
  const location = useLocation(),
    navigate = useNavigate();
  useEffect(() => {
    document.title = "K:LINK · 인사 기능 연결";
    window.scrollTo(0, 0);
  }, [location.pathname]);
  useEffect(() => {
    if (notice) {
      const timer = setTimeout(() => announce(""), 6500);
      return () => clearTimeout(timer);
    }
  }, [notice, announce]);
  return (
    <div className="p-app hr-app" aria-busy={busy}>
      <a href="#hr-main" className="p-skip">
        본문으로 건너뛰기
      </a>
      <header className="p-masthead">
        <div className="p-masthead-inner">
          <Link to="/hr" aria-label="K:LINK 인사 홈">
            <Logo />
          </Link>
          <span className="hr-connected">
            <span />
            인사 기능 연결
          </span>
          <div className="p-header-tools">
            <Link
              to="/hr/status"
              className="hr-header-status"
              aria-label="연결 상태"
            >
              <ShieldCheck size={17} />
              <span>연결 상태</span>
            </Link>
            <Link
              to="/hr/profile"
              className="p-account"
              aria-label="내 조건·동의 관리"
            >
              <span className="p-avatar">K</span>
              <span>
                {session?.name ?? '자료 조회 계정'}
              </span>
            </Link>
            <button
              className="p-header-icon"
              aria-label="접속 종료"
              disabled={busy}
              onClick={() =>
                void attempt(logout()).then((done) => {
                  if (done) navigate("/hr/login");
                })
              }
            >
              <LogOut size={18} />
            </button>
          </div>
        </div>
      </header>
      <nav className="p-navigation" aria-label="인사 포털 메뉴">
        <div>
          {NAV.map(({ path, label, icon: Icon }) => (
            <NavLink key={path} to={"/hr" + path} end={!path}>
              <Icon size={17} />
              <span>{label}</span>
              {path === "/preparations" && !!plans?.length && (
                <b>{plans.length}</b>
              )}
            </NavLink>
          ))}
          <NavLink className="p-profile-link" to="/hr/profile">
            <Settings2 size={16} />내 계정
          </NavLink>
        </div>
      </nav>
      <div className="hr-boundary">
        <div>
          <span className="hr-live-dot" />
          <strong>
            {session?.mode === "demo"
              ? "서버 연결 · 예시 직원 체험"
              : "직원 세션 연결"}
          </strong>
        </div>
        <p>원문은 한국전력 참고자료 · 회사 SSO·실제 신청은 연결 전</p>
        <Link to="/hr/status">
          상태 확인
          <CircleHelp size={14} />
        </Link>
      </div>
      <main className="p-main" id="hr-main">
        {errors.length > 0 && (
          <div role="alert" className="hr-errors">
            <strong>일부 정보를 조회하지 못했어요</strong>
            {errors.map((text) => (
              <p key={text}>{text}</p>
            ))}
            <button onClick={() => void refresh()}>
              <RefreshCw size={14} />
              다시 조회
            </button>
          </div>
        )}
        <Outlet />
      </main>
      <footer className="p-footer">
        <span>
          <b>K:LINK</b> 인사 기능 연결 화면
        </span>
        <span>
          승인된 회사 규정 {readiness?.approved_policy_count ?? "미확인"}건 ·
          공식 양식 {readiness?.official_form_count ?? "미확인"}건 · 실제 제출
          미연결
        </span>
        <Link to="/hr/assistant">
          채팅으로 계산하기
          <ArrowRight size={13} />
        </Link>
      </footer>
      <nav className="p-mobile-nav" aria-label="인사 모바일 메뉴">
        {NAV.map(({ path, short, icon: Icon }) => (
          <NavLink key={path} to={"/hr" + path} end={!path}>
            <Icon size={20} />
            <span>{short}</span>
          </NavLink>
        ))}
      </nav>
      {notice && (
        <div className="p-toast" role="status">
          <ShieldCheck size={17} />
          <span>{notice}</span>
          <button aria-label="안내 닫기" onClick={() => announce("")}>
            <X size={16} />
          </button>
        </div>
      )}
    </div>
  );
}
function HrLogin() {
  const { state, session, busy, startDemo, loginPersonal, loginCompanyWelfare, refresh, notice, errors } = useHr(),
    navigate = useNavigate();
  const teamCloud = useTeamCloudDemo();
  const { search } = useLocation();
  const view = new URLSearchParams(search).get('view');
  const welfareView = view === 'welfare';
  const welfarePersonalView = view === 'welfare-personal';
  const deskView = view === 'desk';
  const personalView = view === 'personal' || welfarePersonalView || deskView;
  const companyView = view === 'company-welfare';
  const fixedAccount = usePersonalLoginAccount();
  const loginAccounts = usePersonalLoginAccounts();
  const destination = deskView ? '/hr/desk' : welfareView || welfarePersonalView ? '/hr/benefits'
    : personalView && !fixedAccount && loginAccounts.length === 0 ? '/hr' : '/hr/assistant';
  const [username,setUsername]=useState(''),[password,setPassword]=useState('');
  const [companyEmail, setCompanyEmail] = useState('');
  const [companyPassword, setCompanyPassword] = useState('');
  const [companyConnection, setCompanyConnection] = useState<WelfareConnection | 'unavailable' | null>(null);
  function chooseAccount(account: string) {
    setUsername(account);
    setPassword('');
  }
  function signIn(event:FormEvent){
    event.preventDefault();
    void attempt(loginPersonal(fixedAccount || username,password)).then(done=>{
      setPassword('');if(done)navigate(destination);
    });
  }
  useEffect(() => {
    document.title = "K:LINK · 인사 기능 시작";
  }, []);
  useEffect(() => {
    if (!companyView) return;
    const controller = new AbortController();
    setCompanyConnection(null);
    void request<WelfareConnection>(HR + '/welfare/connection', 'GET', undefined, controller.signal)
      .then(setCompanyConnection)
      .catch(() => { if (!controller.signal.aborted) setCompanyConnection('unavailable'); });
    return () => controller.abort();
  }, [companyView]);
  if (isWorkCampusView(search)) return <main className="work-campus-login-page"><WorkCampusPanel returnLabel="로그인으로 돌아가기" /></main>;
  if (state === 'connected' && (deskView ? session?.mode === 'demo' && session.data_scope === 'SELF' : companyView ? session?.mode === 'supabase' : !personalView || session?.data_scope === 'SELF')) {
    return <Navigate replace to={destination} />;
  }
  if (deskView) return <DeskLogin account={fixedAccount || username} fixed={Boolean(fixedAccount)}
    roles={loginAccounts} chooseAccount={chooseAccount}
    password={password} setAccount={setUsername} setPassword={setPassword} submit={signIn}
    busy={busy || state === 'loading'} offline={state === 'offline'}
    notice={state === 'offline' ? errors[0] || '인사 서비스 연결을 확인해 주세요.' : notice} retry={() => void refresh()} />;
  if (welfareView) {
    return <div className="p-login hr-login">
      <section className="p-login-panel">
        <Logo />
        <h1>한전 원문으로 복지 보기</h1>
        <p>K:LINK에 수록된 한국전력공사 복리후생 조문을 기준으로 제도와 필요한 조건을 확인하세요.</p>
        <button type="button" className="p-button" disabled={busy || state === 'loading' || state === 'offline'}
          onClick={() => void attempt(startDemo()).then(done => { if (done) navigate(destination, { replace: true }); })}>
          {busy ? '원문 조회 준비 중…' : '복지 혜택 보기'}<ArrowRight size={17} />
        </button>
        {notice && <p role="alert">{notice}</p>}
        {state === 'offline' && <button type="button" className="p-text-link" onClick={() => void refresh()}>연결 다시 확인</button>}
        <Link className="p-text-link" to="/hr/login?view=welfare-personal">내 조건 입력·신청 초안 로그인을 열기</Link>
      </section>
    </div>;
  }
  if (companyView) {
    if (companyConnection !== null && (companyConnection === 'unavailable' || !companyConnection.employee_login_enabled))
      return <Navigate replace to="/hr/login?view=welfare" />;
    const canSignIn = companyConnection?.employee_login_enabled === true;
    return <div className="p-login hr-login">
      <section className="p-login-panel">
        <h1>회사 계정으로 내 복지 확인</h1>
        <p>로그인한 본인의 인사정보를 회사 승인 규정과 대조합니다.</p>
        {companyConnection === null && <p role="status">복지 연결 상태를 확인 중이에요.</p>}
        {companyConnection && !companyConnection.policy_files_configured
          && <p>KTcs 승인 복지 규정도 연결이 필요합니다.</p>}
        {canSignIn && <form className="hr-personal-login" aria-label="회사 계정 로그인" onSubmit={event => {
          event.preventDefault();
          void attempt(loginCompanyWelfare(companyEmail, companyPassword)).then(done => {
            setCompanyPassword('');
            if (done) navigate('/hr/assistant');
          });
        }}>
          <label>회사 이메일<input type="email" required autoComplete="username" maxLength={254}
            value={companyEmail} onChange={event => setCompanyEmail(event.target.value)} /></label>
          <label>비밀번호<input type="password" required autoComplete="current-password" maxLength={256}
            value={companyPassword} onChange={event => setCompanyPassword(event.target.value)} /></label>
          <button type="submit" className="p-button" disabled={busy}>{busy ? '로그인 중…' : '회사 계정 로그인'}</button>
        </form>}
        {notice && <p role="alert">{notice}</p>}
        <Link className="p-text-link" to="/hr/login">기존 접속 화면으로 돌아가기</Link>
      </section>
    </div>;
  }
  return (
    <div className="p-login hr-login">
      <section className="p-login-story">
        <Logo />
        <div>
          <span className="p-kicker">YOUR WORK, CONNECTED</span>
          <h1>
            필요한 답부터,
            <br />
            <em>다음 업무까지.</em>
          </h1>
          <p>
            규정 검색과 업무 요청을
            <br />
            연결해주는 인사 업무 공간입니다.
          </p>
          <div className="p-login-path">
            <span>질문</span>
            <ArrowRight size={18} />
            <span>근거</span>
            <ArrowRight size={18} />
            <span>문의</span>
          </div>
        </div>
        <Link to="/hr/assistant">채팅으로 연차·수당 계산하기 →</Link>
      </section>
      <section className="p-login-panel">
        <span className="p-label">인사 서비스 연결</span>
        <h2>
          오늘의 업무를
          <br />
          시작하세요.
        </h2>
        <p>
          {fixedAccount ? `${fixedAccount}로 로그인하면 직원 업무와 인사담당자 업무를 한 곳에서 이용할 수 있습니다.` : '개인 아이디로 로그인하면 본인 자료와 규정 답변을 한 대화에서 확인할 수 있습니다.'}
        </p>
        <WorkCampusLink className="work-campus-entry" />
        <form className="hr-personal-login" aria-label="개인 아이디 로그인" onSubmit={signIn}>
          {!welfarePersonalView && <PersonalLoginChoices accounts={loginAccounts} selected={username} choose={chooseAccount}
            disabled={busy || state === 'loading' || state === 'offline'} />}
          <label>아이디<input aria-label="개인 아이디" autoComplete="username" required minLength={3} maxLength={40} value={fixedAccount || username} readOnly={Boolean(fixedAccount)} onChange={event=>setUsername(event.target.value)}/></label>
          <label>비밀번호<input aria-label="개인 비밀번호" type="password" autoComplete="current-password" required maxLength={256} value={password} onChange={event=>setPassword(event.target.value)}/></label>
          <button className="p-button" disabled={busy || state==='loading' || state==='offline'}>{busy?'로그인 중…':'개인 계정으로 로그인'}<ArrowRight size={17}/></button>
          <small>{welfarePersonalView ? '복지 추천은 본인이 입력한 조건과 한전 복지 조문을 대조합니다.' : '로컬 접근 계정으로 접속하면 본인 작업을 열 수 있습니다.'}</small>
        </form>
        {!teamCloud && !personalView && <button
          className="p-button"
          disabled={busy || state === "loading" || state === "offline"}
          onClick={() =>
            void attempt(startDemo()).then((done) => {
              if (done) navigate("/hr/assistant");
            })
          }
        >
          {busy
            ? "예시 접속을 준비하고 있어요…"
            : "규정 챗봇만 체험하기"}
          <ArrowRight size={17} />
        </button>}
        {personalView && !welfarePersonalView && state === 'connected' && <Link className="p-text-link" to="/hr">대시보드로 돌아가기</Link>}
        {teamCloud ? <a className="p-text-link" href="/hr">전체 인사 업무 화면</a> :
          <Link className="p-text-link" to="/hr/benefits"><BookOpen size={18} /> 한전 원문으로 복지 보기</Link>}
        <Note>
          한전 공개 참고자료의 원문 검색·AI 답변과 로컬 문의·승인 기록을
          제공합니다.
        </Note>
        {state === "offline" && (
          <div className="hr-login-error" role="alert">
            <p>{errors[0] || "인사 서비스가 실행 중인지 확인해 주세요."}</p>
            <button className="p-text-link" onClick={() => void refresh()}>
              <RefreshCw size={15} />
              연결 다시 확인
            </button>
          </div>
        )}
        {state !== "offline" && notice && (
          <p className="hr-login-error" role="alert">
            {notice}
          </p>
        )}
        <div className="hr-login-status">
          <span>
            인사 서비스{" "}
            <b>
              {state === "loading"
                ? "확인 중"
                : state === "offline"
                  ? "연결 확인 필요"
                  : "연결됨"}
            </b>
          </span>
          <span>
            로컬 접근 계정 <b>본인 영역만 접근</b>
          </span>
          <span>
            실제 회사 자격 <b>확정 전</b>
          </span>
        </div>
      </section>
    </div>
  );
}
