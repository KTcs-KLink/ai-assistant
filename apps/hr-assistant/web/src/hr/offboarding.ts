import { HR } from './api';
import type { WorkField } from './employeeWork';
import type { PublicForm } from './publicForm';

type OffboardingStep = { key: string; title: string; detail: string; prompt?: string };

export type OffboardingPlan = {
  kind: 'plan';
  exit_day: string;
  last_day: string;
  steps: OffboardingStep[];
  drafts: OffboardingDraft[];
  forms: PublicForm[];
};

export type OffboardingDraft = {
  template: 'handover' | 'resignation';
  fields: WorkField[];
};

export type OffboardingDocument = OffboardingDraft & {
  kind: 'document';
  forms: PublicForm[];
};

export type OffboardingPreparation = OffboardingPlan | OffboardingDocument;
export const OFFBOARDING_PROMPT = '퇴사 준비 할 일 정리해줘';

export function offboardingDraftInput(text: string) {
  return /퇴사|퇴직|사직|인수\s*인[계개]|인계|후임|그만두|그만둘|반납/.test(text.normalize('NFKC'));
}

function validDraft(value?: OffboardingDraft) {
  return !!value && ['handover', 'resignation'].includes(value.template)
    && Array.isArray(value.fields) && value.fields.length > 0 && value.fields.length <= 6
    && value.fields.every(field => field && typeof field.key === 'string' && typeof field.label === 'string'
      && typeof field.required === 'boolean' && typeof field.value === 'string'
      && ['date', 'text', 'multiline'].includes(field.kind));
}

export function validOffboarding(value?: OffboardingPreparation) {
  if (!value || !Array.isArray(value.forms) || !value.forms.length
    || !value.forms.every(form => form && typeof form.title === 'string' && typeof form.note === 'string'
      && Array.isArray(form.links) && form.links.every(link => link && typeof link.title === 'string' && typeof link.href === 'string'))) {
    return false;
  }
  if (value.kind === 'plan') {
    return typeof value.exit_day === 'string' && typeof value.last_day === 'string'
      && Array.isArray(value.drafts) && value.drafts.length === 2
      && value.drafts.every(validDraft) && new Set(value.drafts.map(draft => draft.template)).size === 2
      && Array.isArray(value.steps) && value.steps.every(step => step && typeof step.key === 'string'
        && typeof step.title === 'string' && typeof step.detail === 'string'
        && (step.prompt === undefined || typeof step.prompt === 'string'));
  }
  return value.kind === 'document' && validDraft(value);
}

async function submitOffboarding(template: OffboardingDraft['template'], values: Record<string, string>, action: 'review' | 'document') {
  const response = await fetch(HR + '/work/offboarding/' + action, {
    method: 'POST',
    credentials: 'same-origin',
    cache: 'no-store',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ template, values }),
  });
  if (!response.ok) {
    const issue = await response.json().catch(() => null);
    throw new Error(typeof issue?.detail === 'string' ? issue.detail : '작성 내용을 확인해 주세요.');
  }
  return response;
}

export async function reviewOffboardingDraft(template: OffboardingDraft['template'], fields: Record<string, string>) {
  const response = await submitOffboarding(template, fields, 'review');
  const { values } = await response.json();
  if (!values || typeof values !== 'object' || Object.entries(values).some(([key, value]) =>
    !Object.hasOwn(fields, key) || typeof value !== 'string')) {
    throw new Error('검토할 서류를 확인하지 못했어요.');
  }
  return values as Record<string, string>;
}

export async function prepareOffboardingPdf(template: OffboardingDraft['template'], values: Record<string, string>) {
  const response = await submitOffboarding(template, values, 'document');
  if (!response.headers.get('content-type')?.startsWith('application/pdf')) {
    throw new Error('작성한 PDF를 확인하지 못했어요.');
  }
  return response.blob();
}
