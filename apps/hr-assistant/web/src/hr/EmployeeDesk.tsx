import { useEffect, useRef, useState, type FormEventHandler, type ReactNode } from 'react';
import { Link } from 'react-router-dom';
import {
  Bell, BookOpen, ChevronRight, FilePenLine,
  History, LayoutGrid, LibraryBig, Menu, MessageCircle, MessagesSquare,
  PanelLeftClose, Search, ShieldCheck, SquarePen, UserRound, WalletCards,
} from 'lucide-react';
import { WorkspaceDialog } from './HrWorkspaceShell';
import { isHrStaff, isUploadedSource, type EvidenceSource, type HrSession } from './api';
import type { ChatMessage } from './assistantHistory';
import type { PersonalLoginAccount } from './ReferenceDataBoundary';
import './employee-desk.css';
import { WorkCampusLink } from './WorkCampusLink';

export function PersonalLoginChoices({accounts, selected, choose, disabled}: {
  accounts: PersonalLoginAccount[];
  selected: string;
  choose: (username: string) => void;
  disabled: boolean;
}) {
  if (accounts.length < 2) return null;
  return <div className="hr-login-roles" role="group" aria-label="시연 계정 선택">
    {accounts.map(account => <button key={account.username} type="button" disabled={disabled}
      aria-pressed={selected.trim().toLowerCase() === account.username} onClick={() => choose(account.username)}>
      <span>{account.role === 'hr_staff' ? '인사담당자' : '일반 사용자'}</span>
      <small>{account.username}</small>
    </button>)}
  </div>;
}

export function DeskLogin({account, fixed, roles, chooseAccount, password, setAccount, setPassword, submit, busy, offline, notice, retry}: {
  account: string; fixed: boolean; password: string; setAccount: (value: string) => void; setPassword: (value: string) => void;
  roles: PersonalLoginAccount[]; chooseAccount: (username: string) => void;
  submit: FormEventHandler<HTMLFormElement>; busy: boolean; offline: boolean; notice: string; retry: () => void;
}) {
  return <main className="kd-login">
    <div className="kd-login-card">
      <div className="kd-login-cover">
        <div className="kd-brand" aria-label="K:LINK"><span className="p-logomark" aria-hidden="true"><i/><i/></span><strong>K:LINK</strong></div>
        <img src="/desk-media/regulation-archive.webp" alt="" width="720" height="480"/>
        <p>한국전력 공개 규정 · 시연용 직원 계정</p>
      </div>
      <form onSubmit={submit}>
        <h1>인사 데스크 로그인</h1>
        <p>개인 계정으로 업무 채팅을 시작하세요.</p>
        <PersonalLoginChoices accounts={roles} selected={account} choose={chooseAccount} disabled={busy || offline} />
        <label>아이디<input aria-label="개인 아이디" value={account} readOnly={fixed} required minLength={3} maxLength={40}
          autoComplete="username" onChange={e => setAccount(e.target.value)} /></label>
        <label>비밀번호<input aria-label="개인 비밀번호" type="password" value={password} required maxLength={256}
          autoComplete="current-password" onChange={e => setPassword(e.target.value)} /></label>
        {notice && <p role="alert" className="kd-login-notice">{notice}</p>}
        {offline && <button type="button" onClick={retry}>서비스 연결 다시 확인</button>}
        <button type="submit" disabled={busy || offline}>{busy ? '접속 확인 중…' : '개인 계정으로 로그인'}</button>
      </form>
    </div>
  </main>;
}

interface DeskControls {
  session: HrSession;
  messages: ChatMessage[];
  activeId: string;
  busy: boolean;
  alerts: number;
  onNew: () => void;
  onLibrary: () => void;
  onCatalog: () => void;
  onAlerts: () => void;
  onJump: (id: string) => void;
  onHistory: () => void;
  children: ReactNode;
}

export function EmployeeDeskLayout(props: DeskControls) {
  const { session, messages, activeId, busy, alerts, onNew, onCatalog, onLibrary, onAlerts, onJump, onHistory, children } = props;
  const [menuOpen, setMenuOpen] = useState(false);
  const [resetOpen, setResetOpen] = useState(false);
  const opener = useRef<HTMLButtonElement>(null);
  const account = session.account_id || session.name;
  const staff = isHrStaff(session);
  const roleLabel = staff ? '인사담당자' : '일반 사용자';
  useEffect(() => {
    const oldTitle = document.title;
    document.title = '인사 데스크 · K:LINK';
    return () => { if (document.title === '인사 데스크 · K:LINK') document.title = oldTitle; };
  }, []);
  function closeMenu() {
    setMenuOpen(false);
    opener.current?.focus();
  }
  function select(action: () => void) {
    if (menuOpen) closeMenu();
    action();
  }
  const tools = <>
    <button type="button" className="kd-new" disabled={busy} onClick={() => select(() => {
      if (messages.length) setResetOpen(true);
      else document.getElementById('hr-question')?.focus();
    })}><SquarePen size={18} />새 대화</button>
    <nav className="kd-nav" aria-label="데스크 메뉴">
      <button type="button" className="kd-current" aria-current="page" onClick={() => select(() => {
        if (messages.length) onJump(messages[messages.length - 1].id);
        document.getElementById('hr-question')?.focus();
      })}><MessagesSquare />업무 채팅</button>
      <button type="button" onClick={() => select(onLibrary)}><LibraryBig />규정 원문 찾기</button>
      <button type="button" disabled={busy} onClick={() => select(onCatalog)}><LayoutGrid />업무·서식 모음</button>
      <WorkCampusLink onClick={menuOpen ? closeMenu : undefined} />
      {staff && <Link to="/hr/staff" onClick={closeMenu}><ShieldCheck />인사담당 업무</Link>}
    </nav>
    <section className="kd-recent" aria-label="최근 질문">
      <header><h2>최근 질문</h2>{messages.length > 0 && <button type="button" onClick={() => select(onHistory)} aria-label="현재 대화의 모든 질문 보기"><History size={16} /></button>}</header>
      {messages.length ? <ol>{messages.slice(-5).reverse().map(message =>
        <li key={message.id}><button type="button" className={message.id === activeId ? 'kd-selected' : ''} title={message.question}
          onClick={() => select(() => onJump(message.id))}><MessageCircle size={15} /><span>{message.question}</span></button></li>
      )}</ol> : <p>질문을 보내면 여기에 표시돼요.</p>}
    </section>
    <div className="kd-side-bottom">
      <Link to="/hr/assistant"><PanelLeftClose size={16} />기존 화면 열기</Link>
      <Link className="kd-account" to="/hr/profile" aria-label={account + ' 내 계정'}>
        <span className="kd-avatar"><UserRound size={19} /></span>
        <span><strong>{account}</strong><small>{session.account_id ? roleLabel : '내 계정'}</small></span>
        <ChevronRight size={16} />
      </Link>
    </div>
  </>;
  return <div className="kd-layout">
    <a className="kd-skip" href="#kd-main">대화로 바로가기</a>
    <aside className="kd-sidebar" aria-label="인사 데스크 탐색">
      <div className="kd-brand" aria-label="K:LINK"><span className="p-logomark" aria-hidden="true"><i/><i/></span><strong>K:LINK</strong></div>
      {tools}
    </aside>
    <main className="kd-main" id="kd-main" tabIndex={-1}>
      <header className="kd-topbar">
        <button ref={opener} type="button" className="kd-menu" aria-label="업무 메뉴 열기" aria-expanded={menuOpen} onClick={() => setMenuOpen(true)}><Menu size={21}/></button>
        <div className="kd-crumb"><span>업무 공간</span><ChevronRight size={13}/><strong>인사 데스크</strong></div>
        <div className="kd-top-actions"><button type="button" disabled={busy} onClick={onAlerts} aria-label={'내 업무 알림' + (alerts ? ' ' + alerts + '건' : '')}><Bell size={17}/><span>내 알림</span>{alerts > 0 && <b>{alerts}</b>}</button></div>
      </header>
      <div className="kd-chat-shell sa-assistant">{children}</div>
    </main>
    {menuOpen && <WorkspaceDialog title="업무 메뉴" className="kd-mobile-menu" close={closeMenu}>{tools}</WorkspaceDialog>}
    {resetOpen && <WorkspaceDialog title="새 대화를 시작할까요?" close={() => setResetOpen(false)}>
      <div className="kd-reset"><p>현재 대화의 질문과 작성 중인 입력이 지워집니다.</p><div>
        <button type="button" onClick={() => setResetOpen(false)}>대화 계속하기</button>
        <button type="button" onClick={() => { setResetOpen(false); onNew(); }}>새 대화 시작</button>
      </div></div>
    </WorkspaceDialog>}
  </div>;
}

const SUGGESTIONS = [
  { title: '규정 질문', icon: BookOpen, tone: 'rules', rules: true,
    questions: ['월급날이 토요일이면 언제 지급되나요?', '병가 때 진단서는 언제 제출해야 하나요?'] },
  { title: '내 기록 조회', icon: WalletCards, tone: 'personal', rules: false,
    questions: ['내 연차가 얼마나 남았어?', '내 급여명세서 보여줘'] },
  { title: '서식 작성', icon: FilePenLine, tone: 'forms', rules: false,
    questions: ['재직증명서 신청서 작성해줘', '업무 인수인계서 작성해줘'] },
];

export function DeskWelcome({composer, ask, library, sourceCount, disabled, documentName}: {
  composer: ReactNode; ask: (text: string, rules: boolean) => void; library: () => void;
  sourceCount?: number; disabled: boolean; documentName?: string;
}) {
  return <div className="kd-welcome">
    <div className="kd-intro">
      <div className="kd-heading">
        <div className="kd-section-label"><span/>직원 업무 공간</div>
        <h1>{documentName ? <>올린 문서에<br/>질문해 보세요<span>.</span></> : <>어떤 인사 업무를<br/>도와드릴까요<span>?</span></>}</h1>
        <p>{documentName ? documentName : '규정 확인부터 내 기록 조회, 신청서 작성까지.'}</p>
      </div>
      {!documentName && <button type="button" className="kd-library-card" onClick={library} aria-label="한국전력 규정 원문 찾기">
        <img src="/desk-media/regulation-archive.webp" alt="" width="480" height="265"/>
        <span className="kd-library-caption"><span><small>한국전력 참고자료</small><strong>규정 원문 찾기</strong></span><span className="kd-library-count">{sourceCount != null && <span>{sourceCount.toLocaleString('ko-KR')}개 조문</span>}<Search size={16}/></span></span>
      </button>}
    </div>
    {composer}
    {!documentName && <section className="kd-suggestions" aria-labelledby="kd-suggest-title">
      <h2 id="kd-suggest-title">이렇게 물어보세요</h2>
      <div className="kd-cards">{SUGGESTIONS.map(({title,icon:Icon,tone,rules,questions}) =>
        <section className={'kd-task-card kd-' + tone} aria-label={title} key={title}>
          <header><span><Icon size={19}/></span><h3>{title}</h3></header>
          {questions.map(question => <button type="button" key={question} onClick={() => ask(question, rules)} disabled={disabled}>{question}<ChevronRight size={14}/></button>)}
        </section>
      )}</div>
    </section>}
  </div>;
}

export function DeskSourceReader({source}: {source: EvidenceSource}) {
  const uploaded = isUploadedSource(source);
  const path = source.section.split(' > ');
  const article = path.at(-1) || source.section;
  return <article className="kd-source-reader">
    <p className="kd-source-type"><BookOpen size={16}/>{uploaded ? '내가 올린 PDF' : '한국전력 공개 규정'}</p>
    <h3>{article}</h3>
    <p className="kd-source-document">{source.title}</p>
    {path.length > 2 && <p className="kd-source-path">{path.slice(1,-1).join(' › ')}</p>}
    {source.source_role === 'contract_template' && <p>{source.source_context || '규정에 첨부된 근로계약서 양식의 문구입니다.'}</p>}
    <blockquote className="kd-source-text">{source.text}</blockquote>
    {uploaded && <a className="kd-source-pdf" href={source.original_url} target="_blank" rel="noreferrer">
      원본 PDF {source.page_start}{source.page_end !== source.page_start && '–' + source.page_end}쪽 열기
    </a>}
    <details className="kd-source-meta"><summary>자료 정보</summary><dl>
      <dt>출처 ID</dt><dd>{source.id}</dd>
      <dt>버전</dt><dd>{source.version}</dd>
      <dt>본문 SHA-256</dt><dd>{source.sha256}</dd>
      {source.source_file_sha256 && <><dt>원본 파일 SHA-256</dt><dd>{source.source_file_sha256}</dd></>}
    </dl></details>
  </article>;
}
