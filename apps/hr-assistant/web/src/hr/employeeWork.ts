import { HR, request } from './api';
import type { PublicForm } from './publicForm';
import type { FormDraftEditor } from './formDraft';
import {checkedLeavePlan,type LeavePlan} from './leaveAutomation';
import type { OriginalMemoHwp, OriginalMemoWord } from './memoReport';
import { validOffboarding, type OffboardingPreparation } from './offboarding';
import { checkedReferenceForm, type ReferenceForm } from './referenceForms';

export const WORK = HR + '/work';
export type WorkPurpose = 'rag_document' | 'form_draft' | 'ocr' | 'contract' | 'allowance' | 'tax' | 'benefit' | 'expense' | 'leave' | 'minutes' | 'meeting_report' | 'work_report';
export type InquiryAction = 'inquiry_create' | 'inquiry_list' | 'inquiry_cancel';
type WorkspaceAction = InquiryAction | 'document_review' | 'inbox';
export type FieldKind = 'text' | 'multiline' | 'number' | 'date' | 'time' | 'tel';

export interface WorkField { key: string; label: string; kind: FieldKind; required: boolean; value: string; section?: string | null }
export interface WorkDraft {
  id: string; template: string; title: string; revision: number; binding: string;
  fields: WorkField[]; approval_line: string[]; public_form?: PublicForm | null;
  review_on_open?: false;
  return_feedback?: ProfileReturn;
}
export interface WorkItem {
  id: string; template: string; title: string; domain: string; status: string;
  status_label: string; revision: number; updated_at: string; approval_line: string[];
  cancellable: boolean; synthetic: boolean; public_form_pdf?: boolean; source_pdf_available?: boolean; download_kind?: 'filled_pdf' | 'filled_hwp' | 'filled_xlsx' | 'original' | null; memo_original_hwp?: boolean; memo_original_word?: boolean;
  events?: { status: string; label: string; at: string }[];
  leave_execution_available?: boolean;
  leave_journey_available?: boolean;
  profile_change?: ProfileChangeCheck;
  return_feedback?: ProfileReturn;
}
export const PROFILE_RETURN_FIELDS = { address: '주소', phone: '연락처', reason: '신청 사유' } as const;
export type ProfileReturnField = keyof typeof PROFILE_RETURN_FIELDS;
export interface ProfileReturn {
  note: string | null;
  fields: { key: ProfileReturnField; label: string }[];
  returned_at: string;
}
export interface ProfileChangeCheck {
  state: 'pending' | 'stale' | 'verified' | 'changed_since';
  applied_at: string | null;
  source: string;
  reviewer: string | null;
  changes: { label: string; changed: boolean; before?: string; requested?: string; current?: string; matches_now: boolean | null }[];
}
export interface WorkPreview {
  item: WorkItem & { values: Record<string, string> };
  issues: string[];
  submittable: boolean;
  original_hwp?: OriginalMemoHwp;
  original_word?: OriginalMemoWord;
}
export interface WorkDraftConversation extends FormDraftEditor {
  title: string;
  annualLeave: boolean;
  input?: (question: string, signal: AbortSignal) => Promise<string>;
  review: (signal: AbortSignal) => Promise<string>;
  submit: (signal: AbortSignal) => Promise<string>;
}
export interface WorkTable { title: string; columns: string[]; rows: string[][] }
export interface WelfareGroup {
  id: string; title: string;
  programs: { id: string; title: string; request_mode: 'inquiry' | 'application_draft'; action_label: string; prompt: string }[];
}
export interface CompanyWelfareApplication {
  program: string;
  official_form_path: string | null;
}
export interface PayrollInvestigation {
  id: string;
  revision: number;
  period: string;
  kinds: ('연장' | '야간' | '휴일')[];
  status: 'waiting_input' | 'waiting_record' | 'matched' | 'difference' | 'draft_ready' | 'filed';
  pending: { label: string; min: number; max: number } | null;
}
export interface WorkReply {
  kind: 'employee_work'; title: string; text: string; synthetic: boolean; access_scope: 'SELF' | 'REFERENCE';
  data_source?: 'KEPCO_ORIGINAL' | 'COMPANY_POLICY_REGISTRY' | 'USER_INPUT' | 'RECRUITMENT_NOTICES' | 'PUBLIC_FORM_REFERENCE';
  company?: 'KEPCO' | 'KTCS'; welfare_profile?: boolean;
  attendance_correction?: Partial<Record<'day' | 'end_day' | 'check_in' | 'check_out' | 'reason' | 'break_minutes', string | number>>;
  offboarding?: OffboardingPreparation;
  reference_form?: ReferenceForm;
  welfare_groups?: WelfareGroup[];
  welfare_application?: CompanyWelfareApplication;
  tables: WorkTable[]; sources: { title: string; path: string | null }[];
  chart?: { label: string; minutes: number; value: string }[];
  draft?: WorkDraft | null; attachment?: WorkPurpose; catalog?: 'examples' | 'forms';
  workspace_action?: WorkspaceAction;
  excerpt?: string; items?: WorkItem[]; followups?: string[]; payroll_investigation?: PayrollInvestigation;
  planner?: LeavePlan;
}
export interface WorkCatalog {
  workspace_actions?: Record<string, {title:string; question:string}[]>;
  domains: { id: string; title: string; examples: string[] }[];
  templates: { id: string; title: string; domain: string }[];
  calculation_examples?: { title: string; question: string }[];
}
export interface WorkAlert { key: string; title: string; due: string; status: string }

const itemId = /^[0-9a-f]{32}$/;
const validTemplate = /^[a-z_]{2,30}$/;
const validField = /^[a-z_]{2,30}$/;
const sourcePath = /^\/api\/(?:benefits\/hr\/sources|calculators\/rule-sources)\/[a-zA-Z0-9_-]+(?:\/original)?(?:#page=\d+)?$/;
const companySourcePath = /^\/api\/benefits\/hr\/welfare\/company-sources\/[a-z0-9_-]{1,80}\/[a-f0-9]{64}$/;
const archivedNoticePath = /^https:\/\/www\.jobkorea\.co\.kr\/Recruit\/GI_Read\/\d{8}$/;
const welfareFormPath = /^\/api\/benefits\/hr\/forms\/welfare(?:-[a-z0-9_-]{1,72})?\/download$/;

export function isAnnualLeaveDraft(draft?: WorkDraft | null) {
  return draft?.template === 'leave_request' && draft.fields.some(field => field.key === 'leave_kind' && field.value === '연차');
}

export function workDraftCommand(question: string): 'input' | 'submit' | 'leave_submit' | 'review' | null {
  const text = question.normalize('NFKC').trim();
  const send = /^(?:(?:네|응|좋아요)[,\s]+)?(?:(?:이대로|그대로|이\s*(?:내용|양식)대로)\s*)?(?:(?:연차\s*)?신청서(?:를)?\s*)?(?:(?:제출|결재\s*(?:요청|상신))\s*해|결재(?:에|로)?\s*올려)\s*(?:줘|주세요|줄래)[.!?]*$/;
  if (send.test(text)) return /연차/.test(text) ? 'leave_submit' : 'submit';
  if (/^(?:작성\s*(?:한\s*)?내용|이\s*양식)(?:을|를)?\s*(?:확인|미리\s*보기)\s*해\s*(?:줘|주세요)[.!?]*$/.test(text)) return 'review';
  if (/^(?:신청\s*)?(?:사유|이유)(?:\s*[:=]|\s*[은는이가를]?\s+)/.test(text)) return 'input';
  if (/^(?:(?:정정\s*)?(?:출근|퇴근)(?:\s*(?:시각|시간|일))?|(?:정정\s*)?휴게(?:시간)?|대상일)\s*(?:[:=：]|은|는|을|를|\s)/.test(text)
    && /\d|오늘|어제/.test(text) && !/규정|기준|절차|방법|조회|계산|합계|합산|집계|신청서|그리고|그\s*다음|[?？]/.test(text)) return 'input';
  if (/^(?:다음\s*날|익일)\s*퇴근\s*(?:[:=：]|은|는|\s)/.test(text) && !/[?？]/.test(text)) return 'input';
  if (/^(?:오전|오후)\s*반차(?:로|으로)?\s*(?:바꿔|변경|수정|해\s*줘)/.test(text)
    || /^\d+\s*시간\s*(?:시간\s*)?연차(?:로|으로)?\s*(?:바꿔|변경|수정|해\s*줘)/.test(text)) return 'input';
  const labelledDate = /^(?:(?:연차|휴가|사용)\s*)?(?:기간|날짜|시작일|종료일)(?:\s*[:=]|\s*[은는이가을를]?\s+)/;
  const date = /^(?:(?:이번|다음)\s*주\s*[월화수목금토일]요일|오늘|내일|모레|어제|(?:20\d{2}\s*[-./년]\s*)?\d{1,2}\s*[-./월]\s*\d{1,2})/;
  const otherQuestion = /조회|규정|계산|절차|급여|근태|수당|남았|신청\s*(?:해|서|내역)|그리고|그\s*다음/;
  if (otherQuestion.test(text)) return null;
  return labelledDate.test(text) || (date.test(text) && !/연차|연가|휴가/.test(text)) ? 'input' : null;
}

export function workDownload(id: string) {
  return itemId.test(id) ? WORK + `/items/${id}/download` : undefined;
}

export function workTemplatePath(id: string) {
  return validTemplate.test(id) ? WORK + '/templates/' + id : undefined;
}

export function workSource(path: string | null) {
  return path && (sourcePath.test(path) || companySourcePath.test(path)
    || archivedNoticePath.test(path)
    || /^\/careers\/[a-f0-9]{32}$/.test(path)) ? path : undefined;
}

export function checkedDraft(value: WorkDraft): WorkDraft {
  if (!value || !itemId.test(value.id) || !validTemplate.test(value.template)
    || !/^[0-9a-f]{64}$/.test(value.binding) || typeof value.title !== 'string'
    || !Number.isSafeInteger(value.revision) || value.revision < 0
    || !Array.isArray(value.approval_line) || !Array.isArray(value.fields)
    || value.fields.length > (value.template === 'memo_result' ? 18 : 16)
    || !value.fields.every(field => validField.test(field.key) && typeof field.label === 'string'
      && typeof field.value === 'string' && typeof field.required === 'boolean'
      && ['text', 'multiline', 'number', 'date', 'time', 'tel'].includes(field.kind))) {
    throw new Error('업무 작성표의 형식을 확인하지 못했어요.');
  }
  return value;
}

export function checkedWorkReply(value: WorkReply): WorkReply {
  const approvedCompany = value?.synthetic === false && value.data_source === 'COMPANY_POLICY_REGISTRY' && value.company === 'KTCS';
  const originalWelfare = value?.synthetic === false && value.data_source === 'KEPCO_ORIGINAL' && value.company === 'KEPCO';
  const supplied = value?.synthetic === false && value.data_source === 'USER_INPUT'
    && value.company === undefined && value.access_scope === 'REFERENCE';
  const archivedRecruitment = value?.synthetic === false && value.data_source === 'RECRUITMENT_NOTICES'
    && value.access_scope === 'REFERENCE' && Array.isArray(value.sources)
    && value.sources.every(source => typeof source?.path === 'string' && archivedNoticePath.test(source.path));
  const offboarding = value?.synthetic === false && value.data_source === 'PUBLIC_FORM_REFERENCE'
    && value.company === undefined && value.access_scope === 'REFERENCE';
  const reference = (originalWelfare && value.access_scope === 'REFERENCE') || supplied || archivedRecruitment || offboarding;
  if (value?.kind !== 'employee_work' || !(value.access_scope === 'SELF' || reference)
    || !(value.synthetic === true || approvedCompany || originalWelfare || supplied || archivedRecruitment || offboarding)
    || (offboarding ? !validOffboarding(value.offboarding) : value.offboarding !== undefined)
    || (reference && (value.draft || value.attachment || value.items || value.workspace_action
      || value.welfare_groups || value.welfare_profile || value.welfare_application || value.catalog || value.excerpt))
    || (supplied && value.followups?.length)
    || typeof value.title !== 'string' || typeof value.text !== 'string'
    || (value.welfare_application !== undefined && (!approvedCompany || !value.welfare_application
      || typeof value.welfare_application.program !== 'string' || !value.welfare_application.program.trim()
      || (value.welfare_application.official_form_path !== null && !welfareFormPath.test(value.welfare_application.official_form_path))))
    || (value.workspace_action !== undefined && !['inquiry_create', 'inquiry_list', 'inquiry_cancel', 'document_review', 'inbox'].includes(value.workspace_action))
    || (value.catalog !== undefined && !['examples', 'forms'].includes(value.catalog))
    || (value.welfare_groups !== undefined && (!Array.isArray(value.welfare_groups) || value.welfare_groups.length > 12
      || !value.welfare_groups.every(group => typeof group.id === 'string' && typeof group.title === 'string'
        && Array.isArray(group.programs) && group.programs.length > 0 && group.programs.length <= 10
        && group.programs.every(program => typeof program.id === 'string' && typeof program.title === 'string'
          && ['inquiry', 'application_draft'].includes(program.request_mode) && typeof program.action_label === 'string' && typeof program.prompt === 'string'))))
    || !Array.isArray(value.tables) || !Array.isArray(value.sources)
    || value.tables.length > 8 || !value.tables.every(table => typeof table.title === 'string'
      && Array.isArray(table.columns) && Array.isArray(table.rows) && table.rows.length < 250
      && table.rows.every(row => Array.isArray(row) && row.length === table.columns.length && row.every(cell => typeof cell === 'string')))) {
    throw new Error('업무 도구의 응답을 확인하지 못했어요.');
  }
  const investigation = value.payroll_investigation;
  if (investigation && (!itemId.test(investigation.id) || !Number.isInteger(investigation.revision) || investigation.revision < 1
    || !/^20\d{2}-(?:0[1-9]|1[0-2])$/.test(investigation.period) || !Array.isArray(investigation.kinds)
    || !investigation.kinds.length || !investigation.kinds.every(kind => ['연장', '야간', '휴일'].includes(kind))
    || !['waiting_input', 'waiting_record', 'matched', 'difference', 'draft_ready', 'filed'].includes(investigation.status)
    || (investigation.status === 'waiting_input') !== !!investigation.pending
    || (investigation.pending && (typeof investigation.pending.label !== 'string' || investigation.pending.label.length > 100
      || ![investigation.pending.min, investigation.pending.max].every(n => Number.isInteger(n) && n >= 0 && n <= 1440)
      || investigation.pending.min > investigation.pending.max)))) {
    throw new Error('수당 조사 진행 상태를 확인하지 못했어요.');
  }
  if (value.draft) checkedDraft(value.draft);
  if (value.planner) checkedLeavePlan(value.planner);
  if (value.reference_form !== undefined) {
    if (!supplied) throw new Error('업무 도구의 응답을 확인하지 못했어요.');
    checkedReferenceForm(value.reference_form);
  }
  return value;
}

export function workStatusLabel(status:string) {
  const labels:Record<string,string>={draft:'작성 중',submitted:'시연 접수·검토 대기',approved:'시연 승인',returned:'보완 요청',issued:'시연 발급 완료',cancelled:'취소'};
  return labels[status] ?? status;
}

export async function getDraft(path: string, signal?: AbortSignal) {
  return checkedDraft(await request<WorkDraft>(path, 'GET', undefined, signal));
}

export function draftReply(draft: WorkDraft): WorkReply {
  const attachments: Record<string, WorkPurpose> = {
    allowance_request: 'allowance', benefit_request: 'benefit', trip_expense: 'expense',
    minutes: 'minutes', meeting_report: 'meeting_report', work_report: 'work_report',
  };
  return {
    kind: 'employee_work', synthetic: draft.template !== 'benefit_request', access_scope: 'SELF', title: draft.title,
    ...(draft.template === 'benefit_request' ? { company: 'KEPCO' as const, data_source: 'KEPCO_ORIGINAL' as const } : {}),
    text: '필요한 항목을 입력하고 작성 내용을 확인해 주세요.', tables: [], draft,
    sources: draft.public_form ? [] : [{ title: 'K:Link 작성 양식', path: null }], attachment: attachments[draft.template],
  };
}
