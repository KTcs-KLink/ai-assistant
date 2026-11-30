import { HR, request } from './api';
import type { WorkField } from './employeeWork';
import type { PublicForm } from './publicForm';

export const LEAVE_TEMPLATES = {
  leave_request: '휴가 신청서',
  leave_of_absence: '휴직 신청서',
  return_to_work: '복직 신청서',
} as const;

export type LeaveTemplate = keyof typeof LEAVE_TEMPLATES;
type LeaveIntent = 'check' | 'draft';
export type LeaveFileFormat = 'docx' | 'pdf';

export interface ReferenceLeaveDraft {
  template: LeaveTemplate;
  intent: LeaveIntent;
  title: string;
  fields: WorkField[];
  missing: string[];
  issues: string[];
  checked: string[];
  unverified: string[];
  sources: { title: string; path: string | null }[];
  public_form: PublicForm | null;
  employee_records_used: false;
  eligibility_verified: false;
  submitted: false;
}

type DraftInput = Pick<ReferenceLeaveDraft, 'template' | 'intent'> & { values: Record<string, string> };
const root = HR + '/reference-leave';

export function checkReferenceDraft(value: ReferenceLeaveDraft): ReferenceLeaveDraft {
  if (!value || !Object.hasOwn(LEAVE_TEMPLATES, value.template) || !['check', 'draft'].includes(value.intent)
    || value.employee_records_used !== false || value.eligibility_verified !== false || value.submitted !== false
    || typeof value.title !== 'string' || !Array.isArray(value.fields) || value.fields.length > 8
    || !value.fields.every(field => /^[a-z_]+$/.test(field.key) && typeof field.label === 'string'
      && typeof field.value === 'string' && typeof field.required === 'boolean'
      && ['date', 'text', 'number', 'multiline'].includes(field.kind))
    || ![value.missing, value.issues, value.checked, value.unverified].every(items =>
      Array.isArray(items) && items.every(item => typeof item === 'string'))
    || !Array.isArray(value.sources) || !value.sources.every(source =>
      typeof source.title === 'string' && (source.path === null || typeof source.path === 'string'))
    || (value.public_form && !Array.isArray(value.public_form.links))) {
    throw new Error('휴가·휴직 작성표를 확인하지 못했어요.');
  }
  return value;
}

export async function checkLeaveInputs(input: DraftInput, signal: AbortSignal) {
  return checkReferenceDraft(await request<ReferenceLeaveDraft>(root + '/check', 'POST', input, signal));
}

export async function downloadLeaveDraft(input: DraftInput, format: LeaveFileFormat, signal: AbortSignal) {
  const response = await fetch(root + '/download/' + format, {
    method: 'POST',
    credentials: 'same-origin',
    cache: 'no-store',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(input),
    signal,
  });
  if (!response.ok) {
    const result = await response.json().catch(() => null);
    throw new Error(typeof result?.detail === 'string' ? result.detail : '초안 파일을 만들지 못했어요.');
  }
  const extension = format === 'pdf' ? 'application/pdf' : 'application/vnd.openxmlformats-officedocument.wordprocessingml.document';
  if (!response.headers.get('Content-Type')?.startsWith(extension)) throw new Error('초안 파일 형식을 확인하지 못했어요.');
  return response.blob();
}
