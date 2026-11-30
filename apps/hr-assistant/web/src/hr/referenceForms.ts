import { HR, request } from './api';
import type { FormField } from './business/types';
import type { PublicForm } from './publicForm';

const API = HR + '/work/reference-form';
const targetPattern = /^(?:employee|approval):[a-z_]{2,40}$/;
const fieldKinds = ['text', 'multiline', 'date', 'time', 'datetime-local', 'number', 'tel', 'select', 'line_items'];

export type FormGroup = 'employee' | 'report' | 'approval';
export type ReferenceField = FormField & { kind: string; value: string };
export interface ReferenceChoice { target: string; title: string; group: FormGroup; category: string }
export interface FormChoice { kind: 'choose'; options: ReferenceChoice[]; text: string }
export interface ReferenceDraft {
  kind: 'draft'; target: string; title: string; fields: ReferenceField[]; public_form: PublicForm | null;
  sections: { title: string; lines: string[] }[];
}
export type ReferenceForm = FormChoice | ReferenceDraft;

export function referenceFormInput(text: string) {
  return /양식|서식|신청|보고|회의|품의|기안|결의|협조|체크리스트|출장|휴직|휴가|연차|복직|교육|증명서|채용|정정|사직|인계|당직|근무\s*상황|자기기술서|지원\s*서류/.test(text.normalize('NFKC'));
}

export function checkedReferenceForm(value: ReferenceForm): ReferenceForm {
  if (value?.kind === 'choose' && typeof value.text === 'string' && Array.isArray(value.options)
    && value.options.length > 0 && value.options.length <= 60
    && value.options.every(option => targetPattern.test(option.target) && typeof option.title === 'string'
      && typeof option.category === 'string' && ['employee', 'report', 'approval'].includes(option.group))) return value;
  if (value?.kind === 'draft' && targetPattern.test(value.target) && typeof value.title === 'string'
    && Array.isArray(value.fields) && value.fields.length > 0 && value.fields.length <= 40
    && value.fields.every(field => /^[a-z_]{2,40}$/.test(field.key) && typeof field.label === 'string'
      && typeof field.value === 'string' && fieldKinds.includes(field.kind) && typeof field.required === 'boolean'
      && Number.isSafeInteger(field.max_length) && field.max_length > 0 && field.max_length <= 12000
      && Array.isArray(field.options) && field.options.every(option => typeof option === 'string') && typeof field.section === 'string'
      && (field.kind !== 'line_items' || (Array.isArray(field.columns) && field.columns.length > 0
        && field.columns.every(column => typeof column.key === 'string' && typeof column.label === 'string'
          && ['text', 'quantity', 'money'].includes(column.type)))))
    && Array.isArray(value.sections) && value.sections.every(section => typeof section.title === 'string'
      && Array.isArray(section.lines) && section.lines.every(line => typeof line === 'string'))
    && (value.public_form === null || (['adapted', 'reference', 'statutory'].includes(value.public_form?.kind)
      && typeof value.public_form?.title === 'string' && typeof value.public_form?.note === 'string'
      && Array.isArray(value.public_form.links) && value.public_form.links.every(link => typeof link.title === 'string' && typeof link.href === 'string')))) return value;
  throw new Error('작성 양식의 응답을 확인하지 못했어요.');
}

async function readDraft(path: string, body: object) {
  const value = checkedReferenceForm(await request<ReferenceForm>(API + path, 'POST', body));
  if (value.kind !== 'draft') throw new Error('작성한 양식을 확인하지 못했어요.');
  return value;
}

export function prepareReferenceForm(target: string, text: string) {
  return readDraft('/prepare', { target, text });
}

export function reviewReferenceForm(target: string, values: Record<string, string>) {
  return readDraft('/review', { target, values });
}

export async function downloadReferenceForm(target: string, values: Record<string, string>) {
  const response = await fetch(API + '/download', {
    method: 'POST', credentials: 'same-origin', cache: 'no-store',
    headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ target, values }),
  });
  if (!response.ok || !response.headers.get('content-type')?.includes('wordprocessingml')) {
    const error = await response.json().catch(() => null);
    throw new Error(typeof error?.detail === 'string' ? error.detail : 'Word 초안을 다운로드하지 못했어요.');
  }
  return response.blob();
}
