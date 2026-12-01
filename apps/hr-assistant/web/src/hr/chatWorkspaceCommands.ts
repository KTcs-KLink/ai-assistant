export const ADMIN_WORKSPACES = [
  ['overview', '운영 현황', ['운영 현황', '운영 대시보드']],
  ['work-approvals', '직원 업무 결재', ['직원 업무 결재', '직원 업무 결재함', '직원 신청 승인']],
  ['attendance-close', '근태 마감 현황', ['근태 마감 현황', '근태 마감 도우미', '근태 마감', '이번 달 근태 마감']],
  ['appointments', '인사발령 관리', ['인사발령 관리', '발령 관리', '발령 현황']],
  ['document-reviews', '서류 사전검토', ['서류 사전검토', '서류 검토 보완', '계약서 검토']],
  ['approvals', '통합 승인함', ['통합 승인함', '운영 승인함']],
  ['alerts', '운영 알림', ['운영 알림']],
  ['automation', '자동화 운영', ['자동화 운영', '규정 변경 감지', '문의 자동 배정', '알림 기준']],
  ['sources', '원문·데이터', ['원문 데이터', '원문 관리', '데이터 관리']],
  ['data-quality', '데이터·골든셋 보완', ['데이터 골든셋 보완', '골든셋 보완', '데이터 품질']],
  ['jobs', '수집·재적재 작업', ['수집 재적재 작업', '재적재 작업', '수집 작업']],
  ['reviews', '원문 검토', ['원문 검토', '원문 검수']],
  ['usage', '토큰·비용', ['토큰 비용', '토큰 사용량', '사용량', '비용 현황']],
  ['ai-monitor', '요청 추적', ['요청 추적', 'AI 요청 추적', '세션 추적']],
  ['ai-evaluation', '평가·실험', ['평가 실험', 'AI 평가', '평가셋']],
  ['ai-prompts', '프롬프트 버전', ['프롬프트 버전', '프롬프트 관리']],
  ['cases', '직원 문의', ['직원 문의', '직원 문의 관리']],
  ['settings', '예산·권한·연결', ['예산 권한 연결', '예산 설정', '권한 설정', '운영 설정']],
  ['audit', '변경 이력', ['변경 이력', '감사 로그']],
] as const;

export type AdminWorkspaceId = typeof ADMIN_WORKSPACES[number][0];
export type BusinessStart = 'draft' | 'plan' | 'todo';
export const DASHBOARD_TITLE = '내 Dashboard';
export type ChatWorkspaceRequest =
  | { kind: 'catalog' | 'account' | 'connection' | 'home' | 'leave_reconciliation' | 'appointment_board' | 'welfare_board'; title: string }
  | { kind: 'library'; title: string; search?: string }
  | { kind: 'business'; title: string; search?: string; start?: BusinessStart; template?: string; prepared?: ApprovalFormDraft }
  | { kind: 'admin'; title: string; page?: AdminWorkspaceId; search?: string };

export function isStaffWorkspace(workspace: ChatWorkspaceRequest): boolean {
  return workspace.kind === 'admin' || workspace.kind === 'leave_reconciliation';
}

const key = (value: string) => value.normalize('NFKC').toLocaleLowerCase().replace(/[\s·ㆍ•/&]/g, '');
const requestEnding = /(?:을|를)?\s*(?:(?:조회|확인|검색|실행)\s*해|보여|열어|찾아|알려)\s*(?:줘|주세요|줄래(?:요)?)$/;

function adminRequest(page: AdminWorkspaceId, search?: string): ChatWorkspaceRequest {
  const label = ADMIN_WORKSPACES.find(row => row[0] === page)?.[1];
  return { kind: 'admin', title: label ?? '관리자 업무', page, search };
}

export function workspaceCommand(question: string): ChatWorkspaceRequest | null {
  const text = question.normalize('NFKC').trim().replace(/[.?!。！？~]+$/, '').trim();
  const name = key(text.replace(requestEnding, '').trim());
  if (['채팅업무목록', '채팅에서할수있는업무', '전체업무도구', '전체업무목록','인사업무목록','인사업무모음','전체인사업무','전체업무','업무모음'].includes(name)) {
    return { kind: 'catalog', title: '인사 업무 모음' };
  }
  if (['휴가승인과근태파일대조','휴가근태대조','휴가근태파일대조','휴가승인근태대조'].includes(name))
    return {kind:'leave_reconciliation', title:'휴가 승인·근태 파일 대조'};
  if (['내발령통지함','내발령통지','내발령후속업무'].includes(name))
    return {kind:'appointment_board', title:'내 발령 통지함'};
  if (['내복지대시보드','복지대시보드'].includes(name))
    return {kind:'welfare_board', title:'내 복지 혜택'};
  if (['내dashboard', '내대시보드', '대시보드', '업무현황', '내업무현황', '직원홈'].includes(name)) {
    return { kind: 'home', title: DASHBOARD_TITLE };
  }
  if (['내계정', '내계정정보', '로그인계정', '내접속정보'].includes(name)) return { kind: 'account', title: '내 계정' };
  if (['연결상태', '회사연결상태', '연결적용상태', '서비스연결상태'].includes(name)) {
    return { kind: 'connection', title: '연결·적용 상태' };
  }
  if (['규정양식', '규정양식보관함', '규정보관함', '원문검색'].includes(name)) return { kind: 'library', title: '규정·양식' };
  if (['공식양식', '회사양식', '공식양식목록'].includes(name)) return { kind: 'library', title: '공식 양식', search: 'tab=forms' };
  if (['검토전용자료', '검토전용발췌'].includes(name)) return { kind: 'library', title: '검토 전용 자료', search: 'tab=review' };
  const sourceSearch = text.match(/^(.{2,100}?)\s*(?:규정\s*)?원문(?:을)?\s*(?:검색해|찾아|보여)\s*(?:줘|주세요|줄래(?:요)?)$/);
  if (sourceSearch) {
    return { kind: 'library', title: '규정 원문 검색', search: new URLSearchParams({ q: sourceSearch[1].trim() }).toString() };
  }
  if (['업무보고', '보고계획', '보고서함', '업무보고현황'].includes(name)) {
    return { kind: 'business', title: '업무보고', search: 'view=reports' };
  }
  if (['보고계획만들기', '보고계획만들어줘', '보고계획만들어주세요', '업무보고계획만들어줘'].includes(name)) {
    return { kind: 'business', title: '보고 계획 만들기', search: 'view=reports', start: 'plan' };
  }
  if (['서식보관함', '업무서식보관함', '결재서식목록'].includes(name)) {
    return { kind: 'business', title: '업무 서식 보관함', search: 'view=templates' };
  }
  if (['전자결재', '결재문서함', '업무보고전자결재', '내결재차례', '내가결재할문서', '내결재함'].includes(name)) {
    const todo = ['내결재차례', '내가결재할문서', '내결재함'].includes(name);
    return { kind: 'business', title: todo ? '내 결재 차례' : '전자결재', search: 'view=approvals', start: todo ? 'todo' : undefined };
  }
  const draft = text.match(/^(?:(.{2,80}?)\s*(?:을|를)?\s*)?기안(?:서)?\s*(?:해\s*(?:줘|주세요|줄래(?:요)?)|하기)?$/);
  const distinctiveForm = text.match(/^(지출\s*결의서|구매\s*품의서|당직근무\s*일지|업무\s*협조\s*요청서|출장신청서)(?:를|을)?\s*(?:작성|만들어)\s*(?:해\s*)?(?:줘|주세요)$/);
  if (draft || distinctiveForm) {
    const template = (draft?.[1] ?? distinctiveForm?.[1])?.trim();
    return { kind: 'business', title: '새 문서 기안', start: 'draft', template };
  }
  const adminPrefix = /^(?:관리자|운영자|인사담당자)/.test(name);
  const adminName = name.replace(/^(?:관리자|운영자|인사담당자)(?:용|화면|메뉴)?(?:의|에서)?/, '');
  if (adminPrefix && ['', '업무목록', '업무', '업무도구'].includes(adminName)) {
    return { kind: 'admin', title: '관리자 업무 목록' };
  }
  for (const [page, , aliases] of ADMIN_WORKSPACES) {
    if ((!adminPrefix && ['overview', 'document-reviews', 'settings', 'cases', 'reviews', 'attendance-close', 'appointments'].includes(page))
      || !(aliases as readonly string[]).some(alias => key(alias) === adminName)) continue;
    const search = adminName === '문의자동배정' ? 'tab=routing' : adminName === '알림기준' ? 'tab=policy' : undefined;
    return adminRequest(page, search);
  }
  return null;
}

export function workspaceFromLink(path: string, search: string): ChatWorkspaceRequest | string | null {
  if (path === '/hr/leave-reconciliation') return {kind:'leave_reconciliation', title:'휴가 승인·근태 파일 대조'};
  if (path === '/hr/appointment-notices') return {kind:'appointment_board', title:'내 발령 통지함'};
  if (path === '/hr/benefits') return {kind:'welfare_board', title:'내 복지 혜택'};
  if (path === '/hr/library') return { kind: 'library', title: '규정·양식', search };
  if (path === '/hr/business') return { kind: 'business', title: '업무보고·전자결재', search };
  if (path === '/hr/admin') return adminRequest('overview', search);
  const adminPage = ADMIN_WORKSPACES.find(([id]) => path === '/hr/admin/' + id);
  if (adminPage) return adminRequest(adminPage[0], search);
  const employeePages: Record<string, string> = {
    '/hr': `${DASHBOARD_TITLE} 보여줘`,
    '/hr/status': '연결 상태 보여줘',
    '/hr/profile': '내 계정 보여줘',
    '/hr/inbox': '내 할 일 보여줘',
    '/hr/requests': new URLSearchParams(search).get('new') ? '문의 등록해줘' : '내 문의 조회해줘',
    '/hr/preparations': '내 업무 신청 상태 조회해줘',
    '/hr/document-review': '근로계약서 제출할래',
  };
  return employeePages[path] ?? null;
}
import type { ApprovalFormDraft } from './formDraft';

