import { HR, request } from './api';
import { recruitmentArtworkCommand } from './recruitmentChat';

export const RECRUITMENT = HR + '/work/recruitment';
export const CAREERS = HR + '/careers';
export const NOTICE_ID = /^[a-f0-9]{32}$/;
export const THEMES = { signature: 'K:LINK 레드', midnight: '네이비', paper: '미니멀' } as const;
export type NoticeTheme = keyof typeof THEMES;
export type ThemeChoice = NoticeTheme | 'auto';
export const RECRUITMENT_DETAIL_LAYOUT = 'standard-v2';
const LAYOUTS = ['standard',RECRUITMENT_DETAIL_LAYOUT,'technical','customer','people','operations','general'] as const;
const ARTWORK_STATES = ['none','queued','processing','ready','failed'] as const;
const JOBKOREA_NOTICE = 'https://www.jobkorea.co.kr/Recruit/GI_Read/';
const MAX_RECRUITMENT_IMAGE = 5 * 1024 * 1024;
const SOURCE_LAYOUTS = {
  '50292071': 'customer-blue-v1',
  '50415944': 'training-purple-v1',
  '50387087': 'development-red-v1',
} as const;
export type RecruitmentSourceLayout = typeof SOURCE_LAYOUTS[keyof typeof SOURCE_LAYOUTS];

export interface RecruitmentReference {
  id: string;
  name: string;
  title: string;
  source_url: string;
  posted_on: string;
  closes_on: string;
  checked_on: string;
  duties_label: string;
  qualifications_label: string;
  qualifications_first: boolean;
  application_first: boolean;
  source_layout?: RecruitmentSourceLayout;
  form_sections?: Record<RecruitmentSection, string[]>;
}

export const RECRUITMENT_SECTIONS = {
  recruitment: '모집 업무·지원 자격', conditions: '근무 조건', application: '전형·접수',
} as const;
export type RecruitmentSection = keyof typeof RECRUITMENT_SECTIONS;

interface NoticeDesign {
  layout: typeof LAYOUTS[number];
  title_palette: boolean;
  reference?: RecruitmentReference;
  reference_locked?: boolean;
  jobkorea_template?: true;
  custom_recruitment?: true;
  custom_template?: RecruitmentTemplate;
}

export interface RecruitmentTemplate {
  code: string;
  version: number;
  name: string;
}

interface NoticeImage {
  url: string;
  width: number;
  height: number;
}

export interface RecruitmentNotice {
  id: string;
  title: string;
  values: Record<string, string>;
  theme: NoticeTheme;
  design: NoticeDesign | null;
  image: NoticeImage | null;
  benefits_image?: NoticeImage | null;
  template_html?: string;
  synthetic: true;
  published_at: string | null;
  phase: '접수 일정 미입력' | '접수 예정' | '접수 중' | '접수 마감' | '접수 마감일 확정';
  url: string | null;
}

interface RecruitmentField {
  key: string;
  label: string;
  kind: 'text' | 'multiline' | 'date' | 'number';
  required: boolean;
}

const RECRUITMENT_STATES = ['draft','pending_review','returned','approved','published','withdrawn'] as const;
type RecruitmentStatus = typeof RECRUITMENT_STATES[number];
interface RecruitmentReview {
  state: 'pending' | 'approved' | 'returned' | 'cancelled';
  revision: number;
  requested_at: string;
  decided_at: string | null;
  reviewer: string | null;
  note: string;
}

export interface RecruitmentDraft extends RecruitmentNotice {
  status: RecruitmentStatus;
  revision: number;
  auto_review: boolean;
  can_request_review: boolean;
  missing: string[];
  issues: string[];
  warnings?: string[];
  artwork_state: typeof ARTWORK_STATES[number];
  fields: RecruitmentField[];
  role_proposals?: Record<string, string>;
  approval: RecruitmentReview | null;
  review_history?: RecruitmentReview[];
}

export interface RecruitmentArchiveItem {
  id: string;
  title: string;
  status: RecruitmentStatus;
  revision: number;
  updated_at: string;
}

export type RecruitmentReviewItem = RecruitmentDraft & { applicant: string };
export const RECRUITMENT_APPROVALS = '/api/control/admin/recruitment-approvals';
export const RECRUITMENT_TEMPLATES = '/api/control/admin/recruitment-templates';
const ROLE_FIELDS = new Set(['role','department','headcount','duties','requirements','career','education','preferred',
  'employment','pay','workdays','hours','location','transport']);

export function recruitmentJobNumber(key: string): number | null {
  if (ROLE_FIELDS.has(key)) return 1;
  const match = /^job_([1-9]\d?)_([a-z_]+)$/.exec(key);
  const number = Number(match?.[1]);
  return match && number >= 2 && number <= 50 && ROLE_FIELDS.has(match[2]) ? number : null;
}

export function recruitmentJobs(values: Record<string,string>) {
  const jobs: Record<string,string>[] = [{}];
  for (const [key,value] of Object.entries(values)) {
    const number = recruitmentJobNumber(key);
    if (number === null) continue;
    while (jobs.length < number) jobs.push({});
    jobs[number-1][number === 1 ? key : key.slice(key.indexOf('_',4)+1)] = value;
  }
  return jobs;
}

export function recruitmentStatusQuestion(text: string) {
  return /^(?:(?:내|최근|방금)\s+)?채용\s*공고(?:의)?\s*(?:(?:담당자\s*)?확인\s*|게시\s*|승인\s*)?상태(?:를)?\s*(?:보여\s*줘|알려\s*줘|확인해\s*줘|조회해\s*줘|보여\s*주세요)[.!?]*$/.test(text.trim());
}

export function recruitmentArchiveQuestion(text: string) {
  return /^(?:(?:내|작성한)\s*)?채용\s*공고\s*(?:보관함|목록)(?:을|를)?\s*(?:보여\s*(?:줘|주세요)|열어\s*(?:줘|주세요)|조회해\s*줘)?[.!?]*$/.test(text.trim());
}

export function recruitmentTemplatesQuestion(text: string) {
  return /^(?:채용\s*공고|공고)\s*서식\s*목록(?:을)?\s*(?:보여\s*(?:줘|주세요)|조회해\s*줘)?[.!?]*$/.test(text.trim());
}

export function checkedNotice(notice: RecruitmentNotice): RecruitmentNotice {
  if (!notice || !NOTICE_ID.test(notice.id) || notice.synthetic !== true
    || !Object.hasOwn(THEMES, notice.theme) || typeof notice.title !== 'string'
    || (notice.design !== null && (!notice.design || !LAYOUTS.includes(notice.design.layout)
      || typeof notice.design.title_palette !== 'boolean'
      || (notice.design.jobkorea_template !== undefined && (notice.design.jobkorea_template !== true
        || notice.design.reference?.id !== '50387087' || notice.design.reference_locked !== true))
      || (notice.design.custom_recruitment !== undefined && (notice.design.custom_recruitment !== true || !notice.design.jobkorea_template))
      || (notice.design.custom_template !== undefined && (!notice.design.custom_recruitment || !validTemplate(notice.design.custom_template)))
      || notice.design.reference !== undefined && !validReference(notice.design.reference)))
    || (notice.template_html !== undefined && (!notice.design?.custom_template || typeof notice.template_html !== 'string'))
    || (notice.image !== null && !validImage(notice.image,notice.id))
    || (notice.benefits_image != null && !validImage(notice.benefits_image,notice.id))
    || !notice.values || Object.values(notice.values).some(value => typeof value !== 'string')
    || !['접수 일정 미입력','접수 예정','접수 중','접수 마감','접수 마감일 확정'].includes(notice.phase)
    || (notice.url !== null && notice.url !== '/careers/' + notice.id)
    || (notice.published_at !== null && (typeof notice.published_at !== 'string' || !Number.isFinite(Date.parse(notice.published_at))))) {
    throw new Error('채용공고를 확인하지 못했어요.');
  }
  return notice;
}

function validTemplate(template: RecruitmentTemplate) {
  return template && /^[a-z0-9][a-z0-9_-]{1,31}$/.test(template.code) && Number.isSafeInteger(template.version)
    && template.version >= 1 && typeof template.name === 'string' && template.name.length > 0;
}

function validReference(reference: RecruitmentReference) {
  return reference && /^\d{8}$/.test(reference.id) && reference.source_url === JOBKOREA_NOTICE + reference.id
    && [reference.name,reference.title,reference.duties_label,reference.qualifications_label].every(value => typeof value === 'string' && value.length > 0)
    && [reference.posted_on,reference.closes_on,reference.checked_on].every(value => typeof value === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(value))
    && typeof reference.qualifications_first === 'boolean' && typeof reference.application_first === 'boolean'
    && (reference.source_layout === undefined
      || reference.source_layout === SOURCE_LAYOUTS[reference.id as keyof typeof SOURCE_LAYOUTS])
    && (reference.form_sections === undefined || reference.form_sections &&
      (Object.keys(RECRUITMENT_SECTIONS) as RecruitmentSection[]).every(section => {
        const fields = reference.form_sections?.[section];
        return Array.isArray(fields) && fields.every(key => typeof key === 'string' && /^[a-z_]+$/.test(key));
      }));
}

function validImage(image: NoticeImage, id: string) {
  return image && validImageUrl(image.url,id) && Number.isInteger(image.width) && image.width > 0 && image.width <= 2048
    && Number.isInteger(image.height) && image.height > 0 && image.height <= 1536;
}

function validImageUrl(url: string, id: string) {
  if (typeof url !== 'string') return false;
  return [RECRUITMENT,CAREERS,RECRUITMENT_APPROVALS].some(prefix => {
    const path = prefix + '/' + id + '/image/';
    return url.startsWith(path) && NOTICE_ID.test(url.slice(path.length));
  });
}

export function noticeStyle(notice: RecruitmentNotice) {
  const layout = notice.design?.layout;
  const palette = notice.design?.title_palette ? notice.design.layout : notice.theme;
  return 'recruitment-tone-' + palette + (layout ? ' recruitment-layout-' + layout : '');
}

export function applicationUrl(value: string | undefined) {
  if (!value || !/^https:\/\/\S+$/i.test(value)) return null;
  try {
    const url = new URL(value);
    return url.protocol === 'https:' && !url.username && !url.password ? url.href : null;
  } catch {
    return null;
  }
}

export function usesStandardRecruitmentLayout(notice: RecruitmentNotice) {
  return notice.design?.layout === 'standard' || notice.design?.layout === RECRUITMENT_DETAIL_LAYOUT;
}

export function checkedRecruitment(draft: RecruitmentDraft): RecruitmentDraft {
  checkedNotice(draft);
  const review = draft.approval;
  if (!RECRUITMENT_STATES.includes(draft.status) || !Number.isSafeInteger(draft.revision)
    || draft.revision < 1 || typeof draft.auto_review !== 'boolean' || typeof draft.can_request_review !== 'boolean'
    || (draft.status === 'published') !== Boolean(draft.url)
    || (draft.status === 'pending_review') !== (review?.state === 'pending')
    || (draft.status === 'returned') !== (review?.state === 'returned')
    || (draft.status === 'approved' && review?.state !== 'approved')
    || (review?.state === 'approved' && draft.status !== 'approved' && draft.status !== 'published')
    || !ARTWORK_STATES.includes(draft.artwork_state)
    || (draft.artwork_state === 'ready') !== Boolean(draft.image)
    || (review !== null && (!review || review.revision !== draft.revision
      || !['pending','approved','returned','cancelled'].includes(review.state)
      || typeof review.note !== 'string' || typeof review.requested_at !== 'string'))
    || !Array.isArray(draft.fields) || draft.fields.some(field => (!/^[a-z_]+$/.test(field.key)
        && !(draft.design?.custom_recruitment && recruitmentJobNumber(field.key)))
      || typeof field.label !== 'string' || typeof field.required !== 'boolean'
      || !['text','multiline','date','number'].includes(field.kind))
    || (draft.role_proposals !== undefined && (!draft.role_proposals || Object.entries(draft.role_proposals).some(([key,value]) =>
      !['introduction','duties','requirements','preferred','steps','documents'].includes(key) || typeof value !== 'string')))
    || !Array.isArray(draft.missing) || !Array.isArray(draft.issues)
    || [...draft.missing,...draft.issues].some(value => typeof value !== 'string')
    || (draft.review_history !== undefined && (!Array.isArray(draft.review_history) || draft.review_history.some(entry =>
      !entry || !Number.isSafeInteger(entry.revision) || typeof entry.note !== 'string' || typeof entry.requested_at !== 'string'
      || !['pending','approved','returned','cancelled'].includes(entry.state))))
    || (draft.warnings !== undefined && (!Array.isArray(draft.warnings) || draft.warnings.some(value => typeof value !== 'string')))) {
    throw new Error('채용공고 작성 결과를 확인하지 못했어요.');
  }
  return draft;
}

export async function latestRecruitmentStatus(signal: AbortSignal) {
  const result = await request<{ notice: RecruitmentDraft | null }>(RECRUITMENT,'GET',undefined,signal);
  return result.notice ? checkedRecruitment(result.notice) : null;
}

export async function recruitmentArchive(signal: AbortSignal) {
  const result = await request<{ items: RecruitmentArchiveItem[] }>(RECRUITMENT+'/archive','GET',undefined,signal);
  if (!Array.isArray(result.items) || result.items.some(item => !item || !NOTICE_ID.test(item.id)
    || typeof item.title !== 'string' || !RECRUITMENT_STATES.includes(item.status)
    || !Number.isSafeInteger(item.revision) || !Number.isFinite(Date.parse(item.updated_at)))) {
    throw new Error('채용공고 보관함을 불러오지 못했어요.');
  }
  return result.items;
}

export async function availableRecruitmentTemplates(signal: AbortSignal) {
  const result = await request<{items:RecruitmentTemplate[]}>(RECRUITMENT+'/templates','GET',undefined,signal);
  if (!Array.isArray(result.items) || result.items.some(item => !validTemplate(item))) {
    throw new Error('채용공고 서식을 불러오지 못했어요.');
  }
  return result.items;
}

export async function loadRecruitmentDraft(id: string, signal: AbortSignal) {
  if (!NOTICE_ID.test(id)) throw new Error('채용공고를 선택해 주세요.');
  return checkedRecruitment(await request<RecruitmentDraft>(RECRUITMENT+'/'+id,'GET',undefined,signal));
}

export async function recruitmentReferences() {
  const result = await request<{ items: RecruitmentReference[] }>(RECRUITMENT+'/references');
  if (!Array.isArray(result.items) || result.items.some(item => !validReference(item))) {
    throw new Error('참고 공고 목록을 불러오지 못했어요.');
  }
  return result.items;
}

export async function updateRecruitmentDraft(draft: RecruitmentDraft, edit: {
  values: Record<string,string>; request_review: boolean; theme?: ThemeChoice; reference_id?: string;
}, images: {cover?: File; benefits?: File; removeBenefits?: boolean}) {
  const metadata = { ...edit, revision:draft.revision };
  if (!images.cover && !images.benefits && !images.removeBenefits) {
    return checkedRecruitment(await request<RecruitmentDraft>(RECRUITMENT+'/'+draft.id,'PUT',metadata));
  }
  const size = (images.cover?.size ?? 0) + (images.benefits?.size ?? 0);
  if ((images.cover?.size ?? 0) > MAX_RECRUITMENT_IMAGE || (images.benefits?.size ?? 0) > MAX_RECRUITMENT_IMAGE) {
    throw new Error('이미지 한 장은 5MB 이하로 올려 주세요.');
  }
  if (size > 8 * 1024 * 1024) throw new Error('한 번에 올리는 이미지의 합계는 8MB 이하로 선택해 주세요.');
  const data = new FormData();
  data.set('edit',JSON.stringify({ ...metadata,notice_id:draft.id,remove_benefits_image:!!images.removeBenefits }));
  if (images.cover) data.set('cover',images.cover);
  if (images.benefits) data.set('benefits',images.benefits);
  return checkedRecruitment(await request<RecruitmentDraft>(RECRUITMENT+'/edit-media','POST',data));
}

export async function prepareRecruitment(prompt: string, previous: RecruitmentDraft | null, signal: AbortSignal, turnId: string,
  template: 'jobkorea' | 'jobkorea_custom' = 'jobkorea') {
  if (previous && recruitmentArtworkCommand(prompt)) {
    return regenerateRecruitment(previous,signal);
  }
  return checkedRecruitment(await request<RecruitmentDraft>(RECRUITMENT, 'POST', {
    prompt,
    ...(previous ? { notice_id: previous.id, revision: previous.revision } : { request_id:turnId,template }),
  }, signal));
}

export async function regenerateRecruitment(draft: RecruitmentDraft, signal?: AbortSignal) {
  return checkedRecruitment(await request<RecruitmentDraft>(RECRUITMENT+'/'+draft.id+'/image','POST',
    { revision:draft.revision },signal));
}
