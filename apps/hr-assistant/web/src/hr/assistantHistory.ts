import type { RecruitmentReviewCatalog } from './recruitmentReview';
import type { ReferenceLeaveDraft } from './referenceLeave';
import type { AttendanceResponse } from './CompanyAttendance';
import type { OffboardingChoice } from './employeeTools';
import type { OutreachDraft } from './outreach';
import type { MemoReportMode } from './memoReport';
import type { HrAnswer, HrSession } from './api';
import type { CalculationContext, CalculationReply } from '../calculations/chatCalculation';
import type { CalculationFormValues } from '../calculations/calculationForm';
import type { CalculationKind } from '../calculations/classifyCalculation';
import type { EmployeeRecord } from './employeeTools';
import type { WorkReply } from './employeeWork';
import type { LeaveBalanceReply } from '../calculations/leaveBalance';
import type { RecruitmentDraft, RecruitmentTemplate, RecruitmentArchiveItem } from './recruitment';
import type { OnboardingReply } from './onboardingChat';
import type { ChatWorkspaceRequest } from './chatWorkspaceCommands';
import type { CalculationDataQuery } from '../calculations/calculationData';
import type { UploadedPdf } from './PdfRag';
import type { TeamChatResult } from './TeamCloudChat';

export interface ChatMessage {
  id: string;
  question: string;
  answer?: HrAnswer;
  calculation?: CalculationReply;
  leaveBalance?: LeaveBalanceReply;
  leaveBalanceLookup?: boolean;
  employeeRecord?:EmployeeRecord;
  employeeWork?:WorkReply;
  recruitment?:RecruitmentDraft;
  recruitmentReview?: RecruitmentReviewCatalog;
  referenceLeave?: ReferenceLeaveDraft;
  attendance?: AttendanceResponse;
  outreach?: OutreachDraft;
  memoReport?: {profile: MemoReportMode; memo: string};
  reportChoice?: {memo: string};
  exitMailRequest?: {question: string; choice?: OffboardingChoice};
  onboarding?:OnboardingReply;
  staffTurn?:boolean;
  waitingForRecruitmentRole?:boolean;
  recruitmentArchive?:RecruitmentArchiveItem[];
  recruitmentTemplates?:RecruitmentTemplate[];
  workspace?:ChatWorkspaceRequest;
  clarification?:{text:string;choices:string[];offboardingChoices?:OffboardingChoice[]};
  calculationKind?: CalculationKind;
  calculationQuery?: CalculationDataQuery|null;
  calculationValues?: CalculationFormValues;
  error?: string;
  interrupted?: boolean;
  started: number;
  requestId?: string;
  steps?: ChatMessage[];
  label?: string;
  teamResult?: TeamChatResult;
}

export interface AssistantHistory {
  deskRulesOnly?: boolean;
  messages: ChatMessage[];
  input: string;
  activeId: string;
  conversationId: string | null;
  rememberedQuestions: string[];
  calculationContext: CalculationContext | null;
  lastDataQuery: CalculationDataQuery | null;
  draftTurn: string;
  workspaceTurn: string;
  ragDocument: UploadedPdf | null;
  memoryResetRequired: boolean;
  memoryNotice: string;
}

const STORAGE_KEY = 'klink.hr.assistant.tab.v1';
const MAX_TURNS = 30;
const MAX_BYTES = 2_000_000;
type LockedData = { iv: string; data: string };
type StoredHistory = AssistantHistory & { staff?: LockedData };
type StaffHistory = { turns: { index: number; message: ChatMessage }[]; input: string };
type Session = Pick<HrSession,'chat_history_key' | 'chat_history_expires_at'>;
let revision = 0;
let writing: Promise<void> = Promise.resolve();

function isCurrent(session: Session) {
  return !!session.chat_history_key && (session.chat_history_expires_at ?? 0) > Date.now()/1000;
}

function base64(bytes: Uint8Array) {
  const chunks = [];
  for (let i = 0; i < bytes.length; i += 16384)
    chunks.push(String.fromCharCode(...bytes.subarray(i, i + 16384)));
  return btoa(chunks.join(''));
}

function bytes(text: string) {
  return Uint8Array.from(atob(text), char => char.charCodeAt(0));
}

async function keyFor(hex: string) {
  if (!/^[0-9a-f]{64}$/.test(hex)) throw new Error('Invalid chat key');
  return crypto.subtle.importKey('raw', Uint8Array.from(hex.match(/../g)!, b => parseInt(b,16)),
    'AES-GCM', false, ['encrypt','decrypt']);
}

async function lock(key: string, value: unknown): Promise<LockedData> {
  const iv = crypto.getRandomValues(new Uint8Array(12));
  const data = await crypto.subtle.encrypt({name:'AES-GCM',iv}, await keyFor(key), new TextEncoder().encode(JSON.stringify(value)));
  return {iv:base64(iv), data:base64(new Uint8Array(data))};
}

async function unlock<T>(key: string, value: LockedData): Promise<T> {
  const data = await crypto.subtle.decrypt({name:'AES-GCM',iv:bytes(value.iv)}, await keyFor(key), bytes(value.data));
  return JSON.parse(new TextDecoder().decode(data));
}

export function forgetAssistantHistory() {
  revision++;
  try { sessionStorage.removeItem(STORAGE_KEY); } catch { /* Storage may be unavailable in private browsing. */ }
}

function isStaffTurn(message: ChatMessage) {
  return Boolean(message.staffTurn || message.onboarding?.historyKey);
}

async function storeSnapshot(key: string, snapshot: AssistantHistory, version: number) {
  const messages = snapshot.messages.slice(-MAX_TURNS);
  const encoder = new TextEncoder();
  let size = messages.reduce((total, message) => total + encoder.encode(JSON.stringify(message)).byteLength, 0);
  while (messages.length > 1 && size > MAX_BYTES)
    size -= encoder.encode(JSON.stringify(messages.shift())).byteLength;
  const staffKey = messages.filter(message => message.onboarding?.historyKey).at(-1)?.onboarding?.historyKey;
  const last = messages.at(-1);
  const staffInput = !!last && isStaffTurn(last);
  const retained = messages.filter(message => !isStaffTurn(message) || !!staffKey && message.onboarding?.historyKey === staffKey);
  const saved: StoredHistory = {...snapshot, messages:retained.filter(message => !isStaffTurn(message)),
    input:staffInput ? '' : snapshot.input};
  if (staffKey) {
    const turns = retained.flatMap((message,index) => message.onboarding?.historyKey === staffKey
      ? [{index, message:{...message, onboarding:{...message.onboarding, historyKey:undefined}}}] : []);
    saved.staff = await lock(staffKey, {turns, input:staffInput ? snapshot.input : ''});
  }
  const sealed = await lock(key, saved);
  if (revision === version) sessionStorage.setItem(STORAGE_KEY, JSON.stringify(sealed));
}

export function saveAssistantHistory(session: Session, snapshot: AssistantHistory) {
  const version = ++revision;
  if (!isCurrent(session) || (!snapshot.messages.length && !snapshot.input && !snapshot.ragDocument && !snapshot.conversationId)) {
    forgetAssistantHistory();
    return Promise.resolve();
  }
  writing = (async () => {
    let current = snapshot;
    while (version === revision) {
      try {
        await storeSnapshot(session.chat_history_key!, current, version);
        return;
      } catch (error) {
        if (error instanceof DOMException && error.name === 'QuotaExceededError' && current.messages.length > 1) {
          current = {...current,messages:current.messages.slice(-Math.ceil(Math.min(MAX_TURNS,current.messages.length)/2))};
        } else {
          if (version === revision) forgetAssistantHistory();
          return;
        }
      }
    }
  })();
  return writing;
}

export function interruptUnfinished(message: ChatMessage): ChatMessage {
  if (message.steps) return {...message, steps:message.steps.map(interruptUnfinished)};
  if (message.answer || message.calculation || message.employeeRecord || message.employeeWork || message.leaveBalance
      || message.recruitmentReview || message.referenceLeave || message.outreach || message.memoReport
      || message.reportChoice || message.attendance || message.exitMailRequest
      || message.recruitment || message.onboarding || message.recruitmentArchive || message.recruitmentTemplates
      || message.workspace || message.clarification || message.teamResult || message.error) return message;
  return {...message, interrupted:true};
}

export async function restoreAssistantHistory(session: Session, getStaffKey: () => Promise<string | null>): Promise<AssistantHistory | null> {
  const version = revision;
  try {
    await writing;
    if (!isCurrent(session)) return null;
    const raw = sessionStorage.getItem(STORAGE_KEY);
    if (!raw) return null;
    const {staff, ...saved} = await unlock<StoredHistory>(session.chat_history_key!,JSON.parse(raw));
    if (!Array.isArray(saved.messages) || !Array.isArray(saved.rememberedQuestions) || typeof saved.input !== 'string')
      throw new Error('Invalid chat history');
    if (staff) {
      try {
        const staffKey = await getStaffKey();
        if (staffKey) {
          const privatePart = await unlock<StaffHistory>(staffKey,staff);
          for (const {index,message} of privatePart.turns) {
            if (message.onboarding) message.onboarding.historyKey = staffKey;
            saved.messages.splice(index,0,message);
          }
          if (privatePart.input) saved.input = privatePart.input;
        }
      } catch { /* The regular employee conversation remains available after operator access ends. */ }
    }
    saved.messages = saved.messages.map(interruptUnfinished);
    return version === revision && isCurrent(session) ? saved : null;
  } catch {
    if (version === revision) forgetAssistantHistory();
    return null;
  }
}
