import { ControlError, NEW_HIRES_API, control } from './operations';

export const TODAY_NEW_HIRES = '오늘 신규 입사자 목록화 해줘';
export const REGISTER_NEW_HIRES = '신규 입사자 등록해줘';
export const ONBOARDING_CHAT_API = `${NEW_HIRES_API}/chat`;

const ALL_NEW_HIRES = '신규 입사자 목록 보여줘';
const CONFIRM_MAIL = '네, 보내주세요';
const DECLINE_MAIL = '아니요';
type DeliveryMode = 'preview' | 'live';
type LifecycleDeliveryMode = DeliveryMode | 'test';
type MailProvider = 'graph' | 'gmail';
export type DeliveryState = 'queued' | 'sending' | 'preview' | 'accepted' | 'failed' | 'uncertain';
type LifecycleState = DeliveryState | 'awaiting_review' | 'needs_data' | 'approved' | 'rejected' | 'withdrawn';
export type LifecycleItem = {
  id: string; kind: 'hire' | 'exit'; employee_name: string; effective_date: string;
  scheduled_at: string | null; missing: string[]; state: LifecycleState;
  notice_label?: string;
};
export type LifecycleMail = {
  enabled: boolean; company_name?: string; mode: LifecycleDeliveryMode; message?: string; items: LifecycleItem[];
};
export type LifecycleDraft = LifecycleItem & {
  recipient: string; sender: string; subject: string; body: string; mode: LifecycleDeliveryMode;
  template_version: string | null; source_version: string; revision: string; review?: string;
  review_edited?: boolean;
  public_source?: { publisher: string; title: string; url: string };
};
export type ExitNoticeTopic = 'general' | 'handover' | 'assets' | 'documents' | 'settlement';
export type ExitNoticeInput = { source_event_id: string; topic: ExitNoticeTopic | ''; details: string };
export type ExitNoticeOptions = ExitNoticeInput & {
  employees: { source_event_id: string; employee_name: string; effective_date: string }[];
  topics: Record<ExitNoticeTopic, string>;
};
export type RegistrationEntry = {
  hire_number: string;
  name: string;
  department: string;
  job_title: string;
  starts_on: string;
  recipient: string;
};
export const FIRST_DAY_FIELDS = {
  first_day_time: { label: '첫 출근 시간', example: '오전 9시 또는 12월 1일 오전 9시', maxLength: 120 },
  first_day_place: { label: '첫 출근 장소', example: '본사 1층 안내데스크 또는 온라인 접속 방법', maxLength: 500 },
  preparation: { label: '준비 서류', example: '서류명과 제출 방법을 입력하세요. 준비할 서류가 없으면 ‘없음’', maxLength: 1600 },
} as const;
type FirstDayField = keyof typeof FIRST_DAY_FIELDS;
type MissingFirstDay = { hire_number: string; name: string; fields: FirstDayField[] };
export type FirstDayUpdate = { hire_number: string } & Partial<Record<FirstDayField, string>>;
export type FirstDayContext = { date: string; needed: MissingFirstDay[]; addresses?: Record<string, string> };
type MailMessage = { recipient: string; subject: string; body: string };
type MailDraft = MailMessage & { hire_number: string; name: string };
export type NewHire = Omit<RegistrationEntry, 'recipient'> & {
  id: string;
  recipient: string | null;
  welcome: (MailMessage & { mode: DeliveryMode; state: DeliveryState; provider: MailProvider }) | null;
};
type MailReview = { review: string; entries: (RegistrationEntry & Record<FirstDayField, string>)[]; drafts: MailDraft[] };
type Roster = {
  date: string | null;
  mode: DeliveryMode;
  items: NewHire[];
  mail: MailReview | null;
  mail_error: string | null;
  missing_recipients: string[];
  first_day_needed: MissingFirstDay[];
  delivery?: { provider: MailProvider; sender: string; configured: boolean };
};
type Next =
  | { kind: 'registration' }
  | { kind: 'addresses'; date: string; addresses: Record<string, string> }
  | { kind: 'first-day'; context: FirstDayContext }
  | { kind: 'confirm'; date: string; mail: MailReview; mode: DeliveryMode };
export type OnboardingReply = {
  text: string;
  historyKey?: string;
  title?: string;
  instructions?: string;
  roster?: Roster;
  lifecycle?: LifecycleMail;
  exitNotice?: ExitNoticeOptions;
  lifecycleDraft?: LifecycleDraft;
  delivery?: { date: string; hireNumbers: string[] };
  next?: Next;
  choices?: string[];
  needsAccess?: boolean;
};
type OnboardingAction =
  | { kind: 'registration' }
  | { kind: 'register'; roster: string }
  | { kind: 'lifecycle-mail' }
  | { kind: 'exit-notice'; question: string }
  | { kind: 'roster'; date: string; addresses?: Record<string, string> }
  | { kind: 'first-day'; context: FirstDayContext; update: FirstDayUpdate }
  | { kind: 'confirm'; next: Extract<Next, { kind: 'confirm' }> }
  | { kind: 'decline' }
  | { kind: 'signout' }
  | { kind: 'invalid-addresses' };

function compact(text: string) {
  return text.normalize('NFKC').toLowerCase().trim().replace(/[\s,]/g, '').replace(/[.?!。！？~]+$/, '');
}

const NEW_HIRE = /^(?:내가등록한)?(?:(?:신규)?입사자|신입(?:사원|직원))(?:들)?/;
const ROSTER_REQUEST = /^(?:(?:의)?(?:명단|목록화?|리스트)(?:을|를)?(?:(?:정리|만들어|조회|보여|확인)(?:해)?(?:줘|주세요|줄래요?)?|해(?:줘|주세요|줄래요?)?)?|(?:누가|몇명)(?:있어(?:요)?|인지알려(?:줘|주세요)|이야|인가요?)?)$/;
const MAIL_REQUEST = /^(?:에게|한테)?(?:입사안내)?(?:이메일|메일)(?:을)?(?:(?:발송(?:해)?|보내)(?:줘|주세요|줄래요?)?|발송)?$/;
const AFFIRM = /^(?:네|예|응|맞(?:아(?:요)?|다|습니다)|그래(?:요)?|좋아(?:요)?|확인(?:했어(?:요)?|했습니다)?)(?:(?:메일)?(?:보내|발송해|진행해)(?:줘|주세요)?)?$|^(?:메일)?(?:보내|발송해|진행해)(?:줘|주세요)$/;
const DECLINE = /^(?:아니(?:요)?|아냐|안보내(?:도돼(?:요)?)?|(?:메일)?보내지마(?:세요)?|(?:발송)?취소(?:해(?:줘|주세요)?)?)$/;
const ROSTER_LINE = /^(?:관리번호|[a-zA-Z0-9][a-zA-Z0-9-]{0,31})\s*[,\t]/;
const ADDRESS_LINE = /^([a-zA-Z0-9][a-zA-Z0-9-]{0,31})\s*(?:[,\t:]\s*|\s+)([^\s,]+@[^\s,]+)$/;
const FIRST_DAY_INPUT = /(?:^|[\n,;])[ \t]*(?:첫[ \t]*)?(?:출근[ \t]*)?(일시|시간|장소|접속[ \t]*(?:방법|링크)|(?:준비|제출|지참)[ \t]*서류|준비[ \t]*사항|서류)(?:은|는)?(?:[ \t]*[:：][ \t]*|[ \t]+)/g;

function firstDayUpdate(text: string, context: FirstDayContext): FirstDayUpdate | null {
  if (context.needed.length !== 1) return null;
  const [hire] = context.needed;
  const input = text.trim();
  if (hire.fields.length === 1 && hire.fields[0] === 'preparation' && /^(없음|없어요|없습니다)$/.test(compact(input))) {
    return { hire_number: hire.hire_number, preparation: '없음' };
  }
  const matches = [...input.matchAll(FIRST_DAY_INPUT)];
  if (matches[0]?.index !== 0) return null;
  const update: FirstDayUpdate = { hire_number: hire.hire_number };
  for (const [index, match] of matches.entries()) {
    const label = match[1];
    const field: FirstDayField = /^(일시|시간)$/.test(label) ? 'first_day_time'
      : /^(장소|접속)/.test(label) ? 'first_day_place' : 'preparation';
    const value = input.slice(match.index + match[0].length, matches[index + 1]?.index).trim();
    if (!value || /[?？]$/.test(value) || /^(뭐(?:야|예요|인가요)?|무엇|언제|어디|알려\s*줘)$/.test(value)) return null;
    if (hire.fields.includes(field)) update[field] = value;
  }
  return hire.fields.some(field => update[field]) ? update : null;
}

export function onboardingAction(text: string, next?: Next): OnboardingAction | null {
  const command = compact(text);
  if (/^입사안내(?:접속종료|로그아웃)(?:해(?:줘|주세요)?)?$/.test(command)) return { kind: 'signout' };
  if (/^(?:입[·ㆍ]?퇴사|입사|퇴사)(?:안내)?(?:이메일|메일)(?:(?:승인|검토)?대기)?(?:목록|건)?(?:이|을|를)?(?:보여줘|보여주세요|확인해줘|확인해주세요|조회해줘|조회해주세요|열어줘|검토해줘)?$/.test(command))
    return { kind: 'lifecycle-mail' };
  if (next?.kind === 'confirm' && AFFIRM.test(command)) return { kind: 'confirm', next };
  if (next && DECLINE.test(command)) return { kind: 'decline' };

  const [first, ...more] = text.trim().split(/\r?\n/);
  const firstCommand = compact(first);
  const registration = /^(?:신규)?입사자(?:들)?(?:명단)?(?:을|를)?등록(?:해(?:줘|주세요|줄래요?)?)?$|^신입사원(?:명단)?등록(?:해(?:줘|주세요)?)?$/.test(firstCommand);
  if (registration) return more.some(line => line.trim()) ? { kind: 'register', roster: more.join('\n') } : { kind: 'registration' };
  if (next?.kind === 'registration' && ROSTER_LINE.test(first.trim())) return { kind: 'register', roster: text };
  if (next?.kind === 'addresses' && text.includes('@')) {
    const addresses = { ...next.addresses };
    for (const line of text.trim().split(/\r?\n/).filter(value => value.trim())) {
      const matched = line.trim().match(ADDRESS_LINE);
      if (!matched) return { kind: 'invalid-addresses' };
      addresses[matched[1].toUpperCase()] = matched[2];
    }
    return { kind: 'roster', date: next.date, addresses };
  }
  if (next?.kind === 'first-day') {
    const update = firstDayUpdate(text, next.context);
    if (update) return { kind: 'first-day', context: next.context, update };
  }
  if (more.length) return null;

  const period = command.match(/^(오늘|금일|[0-9]{4}-[0-9]{2}-[0-9]{2})(?:자|의)?/);
  const date = period && (/^(오늘|금일)$/.test(period[1]) ? 'today' : period[1]);
  const subject = command.slice(period?.[0].length ?? 0).replace(/^(입사한|들어온)(?=신입|신규입사자|입사자)/, '');
  const named = subject.match(NEW_HIRE) ?? (period ? subject.match(/^(?:입사한|들어온)(?:직원|사람)/) : null);
  if (!named) return null;
  const request = subject.slice(named[0].length).replace(/^(?:은|는|이|가)(?=누가|몇명)/, '');
  if (ROSTER_REQUEST.test(request)) return { kind: 'roster', date: date ?? 'all' };
  if (MAIL_REQUEST.test(request)) return { kind: 'roster', date: date ?? 'today' };
  return null;
}

function rosterCommand(date: string) {
  return `${date} 신규 입사자 목록 보여줘`;
}

async function saveRoster(payload: { entries: RegistrationEntry[] } | { roster: string }, signal?: AbortSignal): Promise<OnboardingReply> {
  const result = await control<{ registered: number; updated: number; existing: number }>(`${ONBOARDING_CHAT_API}/register`, 'POST', payload, signal);
  const counts = [`신규 등록 ${result.registered}명`, ...(result.updated ? [`이메일 추가 ${result.updated}명`] : []),
    ...(result.existing ? [`기존 등록 ${result.existing}명`] : [])];
  const dates = 'entries' in payload ? [...new Set(payload.entries.map(entry => entry.starts_on))].sort() : [];
  return {
    text: counts.join(' · '),
    instructions: dates.length ? '입사일별 명단과 안내 메일을 확인할 수 있어요.' : undefined,
    choices: dates.length ? dates.map(rosterCommand) : [TODAY_NEW_HIRES, ALL_NEW_HIRES],
  };
}

export function registerNewHires(entries: RegistrationEntry[]) {
  return saveRoster({ entries });
}

async function loadRoster(action: Extract<OnboardingAction, {kind: 'roster'}>, signal?: AbortSignal) {
  const result = await control<Roster>(`${ONBOARDING_CHAT_API}/roster`, 'POST', {
    starts_on: action.date, recipients: action.addresses,
  }, signal);
  return rosterReply(result, action);
}

export async function saveWelcomeDetails(context: FirstDayContext, updates: FirstDayUpdate[], signal?: AbortSignal) {
  await control<void>(`${ONBOARDING_CHAT_API}/welcome-details`, 'POST', { starts_on: context.date, updates }, signal);
  return loadRoster({ kind: 'roster', date: context.date, addresses: context.addresses }, signal);
}

function rosterReply(result: Roster, action: Extract<OnboardingAction, { kind: 'roster' }>): OnboardingReply {
  const { date, items, mail, mail_error: mailError } = result;
  const title = action.date === 'today' ? '오늘 신규 입사자' : '신규 입사자 명단';
  if (!items.length) return {
    title, roster: result, text: date ? `${date} 입사일로 등록된 신규 입사자가 없어요.` : '등록된 신규 입사자가 없어요.', choices: [REGISTER_NEW_HIRES],
  };
  const base = { title, roster: result, text: `${date ? `${date} 입사자` : '내 등록 명단'} ${items.length}명입니다.` };
  if (!date) return { ...base, instructions: '안내 메일을 보낼 입사일을 알려 주세요.', choices: [TODAY_NEW_HIRES] };
  if (mailError) return { ...base, instructions: mailError };
  if (result.missing_recipients.length) return {
    ...base,
    instructions: '표에서 이메일이 비어 있는 입사자의 관리번호와 이메일을 쉼표로 구분해 입력해 주세요. 한 줄에 한 명씩 입력할 수 있어요.',
    next: { kind: 'addresses', date, addresses: action.addresses ?? {} },
  };
  if (result.first_day_needed.length) return {
    ...base,
    instructions: '첫 출근 안내에 필요한 항목을 알려 주세요. 입력한 내용은 저장되고, 빠진 항목만 다시 표시됩니다.',
    next: { kind: 'first-day', context: { date, needed: result.first_day_needed, addresses: action.addresses } },
  };
  if (mail) return {
    ...base, instructions: `신규 입사자 ${mail.entries.length}명에게 입사 안내 메일을 보낼까요?`,
    next: { kind: 'confirm', date, mail, mode: result.mode }, choices: [CONFIRM_MAIL, DECLINE_MAIL],
  };
  return { ...base, instructions: '이 명단의 입사 안내 요청은 모두 등록되어 있어요.' };
}

export async function runOnboardingAction(action: OnboardingAction, next: Next | undefined, signal: AbortSignal): Promise<OnboardingReply> {
  if (action.kind === 'signout') {
    await control<void>(`${ONBOARDING_CHAT_API}/access`, 'DELETE', undefined, signal);
    return { text: '입사 안내 접속을 종료했어요.' };
  }
  const access = await onboardingAccess(signal);
  if (!access.available) return { text: '입·퇴사 안내를 사용하려면 담당자 접속을 연결해야 해요.' };
  if (!access.authorized) return { text: '입·퇴사 안내 접속 키를 입력해 주세요.', needsAccess: true };
  const reply = await authorizedReply(action, next, signal);
  return {...reply, historyKey:access.history_key ?? undefined};
}

export function onboardingAccess(signal?: AbortSignal) {
  return control<{available:boolean; authorized:boolean; history_key:string|null}>(`${ONBOARDING_CHAT_API}/access`, 'GET', undefined, signal);
}

async function authorizedReply(action: Exclude<OnboardingAction, {kind:'signout'}>, next: Next | undefined, signal: AbortSignal): Promise<OnboardingReply> {
  switch (action.kind) {
    case 'lifecycle-mail': {
      const lifecycle = await loadLifecycleMail(signal);
      return { title: '입·퇴사 안내 메일', text: lifecycle.enabled ? lifecycle.company_name ?? '' : lifecycle.message ?? '',
        lifecycle: lifecycle.enabled ? lifecycle : undefined };
    }
    case 'exit-notice': {
      const exitNotice = await control<ExitNoticeOptions>(`${ONBOARDING_CHAT_API}/lifecycle-mail/notice-options`,
        'POST', { question: action.question }, signal);
      const { source_event_id, topic, details } = exitNotice;
      let lifecycleDraft: LifecycleDraft | undefined;
      let instructions: string | undefined;
      if (source_event_id && topic && details.trim() && details.length <= 2400) {
        try {
          lifecycleDraft = await prepareExitNotice({ source_event_id, topic, details }, signal);
        } catch (reason) {
          if (!(reason instanceof ControlError) || ![409, 422].includes(reason.status)) throw reason;
          instructions = reason.message;
        }
      }
      const lifecycle = await loadLifecycleMail(signal);
      return { title: '퇴사자 안내 메일 작성', text: lifecycleDraft ? '받는 사람과 내용을 확인해 주세요.'
        : '메일 미리보기에 필요한 항목을 입력해 주세요.', exitNotice, lifecycle, lifecycleDraft, instructions };
    }
    case 'registration':
      return { title: '신규 입사자 등록', text: '등록할 입사 정보를 입력해 주세요.', next: { kind: 'registration' } };
    case 'register':
      return saveRoster({ roster: action.roster }, signal);
    case 'decline':
      return { text: next?.kind === 'confirm' || next?.kind === 'addresses' || next?.kind === 'first-day'
        ? '입사 안내 준비를 종료했어요.' : '명단 입력을 취소했어요.' };
    case 'invalid-addresses':
      return { text: '관리번호, 이메일 순서로 한 줄에 한 명씩 입력해 주세요.', next };
    case 'roster':
      return loadRoster(action, signal);
    case 'first-day': {
      try {
        return await saveWelcomeDetails(action.context, [action.update], signal);
      } catch (reason) {
        if (!(reason instanceof ControlError) || ![409, 422].includes(reason.status)) throw reason;
        return { text: reason.message, next: { kind: 'first-day', context: action.context } };
      }
    }
    case 'confirm': {
      const { date, mode, mail } = action.next;
      const result = await control<{ queued: number; existing: number }>(`${ONBOARDING_CHAT_API}/confirm`, 'POST', {
        entries: mail.entries, review: mail.review, confirmed: true,
      }, signal);
      const text = result.queued ? `${result.queued}명에게 입사 안내 메일 ${mode === 'preview' ? '시연 처리를' : '발송을'} 요청했어요.` : '이미 처리 요청이 등록된 명단입니다.';
      return { text, delivery: { date, hireNumbers: mail.entries.map(entry => entry.hire_number) }, choices: [rosterCommand(date)] };
    }
  }
}

export function connectOnboarding(code: string) {
  return control<{ authorized: boolean }>(`${ONBOARDING_CHAT_API}/access`, 'POST', { code });
}

export function loadLifecycleMail(signal?: AbortSignal) {
  return control<LifecycleMail>(`${ONBOARDING_CHAT_API}/lifecycle-mail`, 'GET', undefined, signal);
}

export function reviewLifecycleMail(id: string) {
  return control<LifecycleDraft>(`${ONBOARDING_CHAT_API}/lifecycle-mail/review`, 'POST', { job_id: id });
}

export function prepareExitNotice(values: ExitNoticeInput, signal?: AbortSignal) {
  return control<LifecycleDraft>(`${ONBOARDING_CHAT_API}/lifecycle-mail/notice`, 'POST', values, signal);
}

export function editLifecycleMail(draft: LifecycleDraft, subject: string, body: string, rephrase: boolean) {
  return control<LifecycleDraft>(`${ONBOARDING_CHAT_API}/lifecycle-mail/edit`, 'POST', {
    job_id: draft.id, revision: draft.revision, review: draft.review, subject, body, rephrase,
  });
}

export function decideLifecycleMail(draft: LifecycleDraft, decision: 'approve' | 'reject') {
  return control<{ state: LifecycleState }>(`${ONBOARDING_CHAT_API}/lifecycle-mail/decision`, 'POST', {
    job_id: draft.id, revision: draft.revision, review: draft.review, decision,
  });
}
