import { request } from './api';
import { checkedDraft, WORK, type WorkDraft, type WorkField } from './employeeWork';

export const MEMO_REPORT_LIMIT = 6000;
export const REPORT_TITLES = {
  weekly_meeting: '주간회의 보고서',
  memo_minutes: '회의록',
  memo_result: '회의 결과보고서',
} as const;

export type MemoReportId = keyof typeof REPORT_TITLES;
export type MemoReportMode = MemoReportId | 'auto';

export function memoReportTitle(mode: MemoReportMode) {
  return mode === 'auto' ? '메모로 보고서 작성' : REPORT_TITLES[mode];
}

export const MEMO_REPORT_OPTIONS = [
  { id: 'weekly_meeting', guide: '업무별 실적과 진행률, 미결 사항, 다음 주 계획을 보고할 때', names: ['주간회의보고서', '주간회의', '주간업무실적보고서'] },
  { id: 'memo_minutes', guide: '참석자와 안건별 논의, 의결 사항을 기록할 때', names: ['회의록'] },
  { id: 'memo_result', guide: '회의에서 나온 의견, 결과, 조치와 참고 자료를 보고할 때', names: ['회의결과보고서', '결과보고서'] },
] as const satisfies readonly { id: MemoReportId; guide: string; names: readonly string[] }[];

export function isMemoReportId(value: string): value is MemoReportId {
  return Object.hasOwn(REPORT_TITLES, value);
}

interface ReportCommand { command: string; profile: MemoReportId | null; memo: string; refersToMemo: boolean }
const WRITE_REPORT = /(?:작성(?:\s*해)?|정리(?:\s*해)?|만들어|써|열어)(?:\s*(?:줘|주세요|줄래(?:요)?|부탁해(?:요)?))?[.!?]*$/;
const REPORT_REQUEST = /^(?:해당\s*|이\s*)?보고서\s*(?:를\s*)?(?:(?:좀|하나|초안)\s*)*(?:작성(?:\s*해)?|정리(?:\s*해)?|써|만들어)(?:\s*(?:줘|주세요|줄래(?:요)?|부탁해(?:요)?))?[.!?]*$/;
const MEMO_REFERENCE = /^(?:이걸로|(?:이|위)\s*(?:메모|내용|이미지|자료)(?:으로|로)|첨부(?:한)?\s*(?:메모|이미지|자료)(?:으로|로))\s*/;
const REPORT_TYPES = [
  ['weekly_meeting', /주간\s*(?:회의|업무\s*실적)\s*보고서/],
  ['memo_result', /(?:회의\s*)?결과\s*보고서/],
  ['memo_minutes', /회의\s*록/],
] as const;

function reportCommandLine(line: string, hasMemo: boolean): Omit<ReportCommand, 'memo'> | null {
  const command = line.trim();
  const text = command.normalize('NFKC');
  if (/규정|절차|기준|요건|작성\s*방법|어떻게|양식.{0,6}(?:알려|보여)|조회|보내|공유|작성\s*하지|작성\s*말|취소/.test(text)) return null;
  const refersToMemo = MEMO_REFERENCE.test(text) || /^해당\s*보고서/.test(text);
  if (REPORT_REQUEST.test(text.replace(MEMO_REFERENCE, ''))) return { command, profile: null, refersToMemo };
  const name = text.replace(MEMO_REFERENCE, '').replace(/^해당\s*/, '');
  const exact = REPORT_TYPES.find(([, pattern]) => new RegExp('^' + pattern.source + '[.!?]*$').test(name));
  if (exact) return { command, profile: exact[0], refersToMemo };
  if (!WRITE_REPORT.test(text)) return null;
  if (!REPORT_TYPES.some(([, pattern]) => new RegExp('^' + pattern.source).test(name))) return null;
  const matches = REPORT_TYPES.filter(([, pattern]) => pattern.test(name));
  if (matches.length > 1 && hasMemo) return { command, profile: null, refersToMemo };
  const profile = matches[0]?.[0];
  return profile ? { command, profile, refersToMemo } : null;
}

export function memoReportCommand(question: string, hasAttachedMemo = false): ReportCommand | null {
  const lines = question.trim().split(/\r?\n/);
  const [header, ...notes] = lines;
  const afterHeader = notes.join('\n').trim();
  const first = reportCommandLine(header, hasAttachedMemo || !!afterHeader);
  if (first) return { ...first, memo: afterHeader };
  if (lines.length > 1) {
    const last = reportCommandLine(lines.at(-1)!, true);
    if (last) return { ...last, memo: lines.slice(0, -1).join('\n').trim() };
  }
  const inline = header.match(/^(.+?)\s+((?:이걸로|이\s*내용으로|이\s*메모로|해당\s*보고서|주간\s*(?:회의|업무\s*실적)\s*보고서|(?:회의\s*)?결과\s*보고서|회의\s*록).+)$/);
  const last = inline && reportCommandLine(inline[2], true);
  if (last) return { ...last, memo: [inline[1], ...notes].join('\n').trim() };
  return null;
}

export function memoReportHint(memo: string): MemoReportId | null {
  for (const line of memo.split(/\r?\n/).slice(0, 3)) {
    const text = line.normalize('NFKC').trim().replace(/^(?:보고서\s*종류|양식|서식)\s*[:：]\s*/, '');
    const type = REPORT_TYPES.find(([, pattern]) => new RegExp('^' + pattern.source + '(?=\\s*[:：–-]|\\s*$)').test(text));
    if (type) return type[0];
  }
  return null;
}

export function isReportMemo(text: string, pasted: boolean) {
  const value = text.trim();
  if (/^(?:회의\s*)?(?:메모|전사문|기록|회의\s*내용)\s*[:：]\s*\S/.test(value)) return true;
  const notes = /회의|미팅|논의|안건|실적|이슈|이번\s*주|다음\s*주|참석|결정|합의|미정|검토|완료|진행|담당|기한|예정|했음|남음/;
  const question = /[?？]\s*$|(?:인가요|나요|될까(?:요)?|어떻게|무엇|뭐야)[.!]?\s*$|(?:알려|조회|계산|신청|작성|발급|만들어|정리해|보내)\s*(?:해)?\s*(?:줘|주세요|줄래)[.!]*\s*$/;
  const meeting = /회의|미팅|안건|참석/.test(value)
    && /논의|합의|의결|결정|결과|후속\s*조치|미결|참석자|\d+\s*건/.test(value);
  const weekly = /이번\s*주|다음\s*주|금주|차주|주간|업무\s*실적/.test(value)
    && /실적|업무\s*계획|검증|점검|개선|진행률|\d+\s*건/.test(value);
  return (meeting || weekly || pasted && notes.test(value)) && !question.test(value);
}

export function memoReportSelection(reply: string): MemoReportId | null {
  const text = reply.normalize('NFKC').trim();
  if (/[\r\n]/.test(text)) return null;
  const name = text.replace(/[.!?]+$/, '').replace(/\s+/g, '')
    .replace(/(?:으로|로|을|를)?(?:해(?:줘|주세요)|작성(?:해(?:줘|주세요))?|할게요?|부탁해요?|선택)$|(?:으로|로|이요|요)$/, '');
  return MEMO_REPORT_OPTIONS.find(option => option.names.some(alias => name === alias))?.id ?? null;
}

export interface ReportColumn { key: string; label: string }

export interface MemoProfile {
  id: MemoReportId;
  title: string;
  role: string;
  goal: string;
  style: string;
  rules: string[];
  source_name: string;
  source_url: string;
  overview_title: string;
  sections: { key: string; columns: ReportColumn[] }[];
}

interface Catalog { access: 'preview' | 'personal'; profiles: MemoProfile[] }
interface Quote { source_id: string; quote: string }
interface Reference {
  field: string;
  label: string;
  text: string;
  sources: Quote[];
}

export interface OriginalFormCell {
  column: number;
  colspan: number;
  rowspan: number;
  text: string;
  filled: boolean;
}

export type OriginalFormBlock =
  | { kind: 'paragraph'; text: string }
  | { kind: 'table'; columns: number; rows: OriginalFormCell[][] };

export type OriginalMemoHwp =
  | { status: 'ready'; filename: string; content: string; layout: OriginalFormBlock[] }
  | { status: 'unavailable'; message: string };

export type OriginalMemoWord =
  | { status: 'ready'; filename: string; content: string }
  | { status: 'unavailable'; message: string };

export interface MemoDraft {
  profile: MemoReportId;
  title: string;
  fields: WorkField[];
  evidence: Reference[];
  checks: Reference[];
  remaining: Quote[];
  masked: boolean;
  draft: WorkDraft | null;
  original_hwp: OriginalMemoHwp;
  original_word?: OriginalMemoWord;
}

export interface MemoReportFollowup {
  profile: MemoReportId;
  memo: string;
  field: 'subject' | 'day' | 'content';
  question: string;
}

const MISSING_REPORT_VALUES = new Set(['', '-', '미정', '미입력', '미확인', '미기재', '확인 필요']);
const KOREAN_MEETING_DATE = /^(?:(\d{4})\s*년\s*)?(\d{1,2})\s*월\s*(\d{1,2})\s*일$/;
const NUMERIC_MEETING_DATE = /^(\d{4})[-./](\d{1,2})[-./](\d{1,2})$/;

export function memoReportFollowup(report: MemoDraft, memo: string, profile: MemoProfile): MemoReportFollowup | null {
  const missing = report.fields.find(field => (field.key === 'subject' || field.key === 'day')
    && MISSING_REPORT_VALUES.has(field.value.trim()));
  if (missing?.key === 'day') {
    return { profile: report.profile, memo, field: 'day', question: '회의일이 언제였나요? 채팅에 날짜를 알려 주세요. 예를 들어 11월 25일처럼 적으면 돼요.' };
  }
  if (missing?.key === 'subject') {
    return { profile: report.profile, memo, field: 'subject', question: `‘${missing.label}’에 넣을 이름을 채팅에 알려 주세요.` };
  }
  const hasContent = profile.sections.some(section => section.key !== 'participants' && report.fields
    .find(field => field.key === section.key)?.value.split('\n')
    .some(line => !MISSING_REPORT_VALUES.has(line.trim().replace(/^-\s+/, ''))));
  return hasContent ? null : { profile: report.profile, memo, field: 'content',
    question: '회의에서 논의하거나 결정한 내용을 채팅에 알려 주세요. ‘회의 내용’으로 시작하면 돼요.' };
}

export function supplementReportMemo(followup: MemoReportFollowup, reply: string): string | null {
  const text = reply.trim();
  if (!text || /[?？]\s*$/.test(text)) return null;
  if (followup.field === 'content') {
    const stated = text.match(/^(?:회의\s*내용|보고\s*내용)(?:\s*(?:은|는|[:：=])\s*|\s+)([\s\S]+)$/)?.[1].trim();
    const content = stated ?? (isReportMemo(text, true) ? text : '');
    return content && !MISSING_REPORT_VALUES.has(content) ? `${followup.memo}\n\n회의 내용: ${content}` : null;
  }
  if (/[\r\n]/.test(text)) return null;
  if (followup.field === 'day') {
    const day = text.replace(/^회의\s*(?:일(?:자)?|날짜)(?:\s*(?:은|는|이|가|[:：=])\s*|\s+)/, '')
      .replace(/[.!]+$/, '').replace(/\s*(?:이에요|예요|이요|입니다|요)$/, '').replace(/[.!]+$/, '').trim();
    const date = day.match(KOREAN_MEETING_DATE) ?? day.match(NUMERIC_MEETING_DATE);
    if (!date) return null;
    const year = Number(date[1] ?? 2000), month = Number(date[2]), dateOfMonth = Number(date[3]);
    const parsed = new Date(Date.UTC(year, month - 1, dateOfMonth));
    if (parsed.getUTCFullYear() !== year || parsed.getUTCMonth() !== month - 1 || parsed.getUTCDate() !== dateOfMonth) return null;
    return `${followup.memo}\n\n회의일: ${day}`;
  }
  const subject = text.replace(/^회의\s*(?:명|제목|주제)(?:\s*(?:은|는|이|가|[:：=])\s*|\s+)/, '')
    .replace(/[.!]+$/, '').replace(/\s*(?:이에요|예요|이요|입니다)$/, '').trim();
  if (!/[\p{L}]/u.test(subject) || subject.length > 120 || MISSING_REPORT_VALUES.has(subject)
    || KOREAN_MEETING_DATE.test(subject) || /^(?:몰라(?:요)?|모름|아직\s*미정|나중에|없어(?:요)?|고마워(?:요)?|안녕하세요)$/.test(subject)
    || /(?:알려\s*(?:줘|주세요)|해\s*(?:줘|주세요)|얼마(?:야|예요)?|몇\s*개\s*남았어|있나요|나요|인가요|뭐야|어떻게|모르겠어(?:요)?)[.!]?\s*$/.test(subject)) return null;
  return `${followup.memo}\n\n회의명: ${subject}`;
}

const PATH = WORK + '/memo-report';
export const REPORT_IMAGE_ACCEPT = '.png,.jpg,.jpeg,.bmp';

export interface ReportImage { name: string; memo: string }

export function validateReportImage(file: File) {
  const suffix = file.name.toLowerCase().match(/\.[^.]+$/)?.[0];
  if (!file.size || !suffix || !REPORT_IMAGE_ACCEPT.split(',').includes(suffix)) {
    throw new Error('PNG, JPG 또는 BMP 이미지 한 장을 선택해 주세요.');
  }
  if (file.size > 5 * 1024 * 1024) throw new Error('메모 이미지는 5MB 이하로 올려 주세요.');
}

export async function readReportImage(file: File, signal: AbortSignal) {
  validateReportImage(file);
  const body = new FormData();
  body.set('file', file);
  const image = await request<ReportImage>(PATH + '/image', 'POST', body, signal);
  if (typeof image?.name !== 'string' || typeof image.memo !== 'string'
    || !image.memo.trim() || image.memo.length > MEMO_REPORT_LIMIT) {
    throw new Error('이미지에서 읽은 메모를 확인하지 못했어요.');
  }
  return image;
}

export async function getMemoProfiles(signal: AbortSignal) {
  const catalog = await request<Catalog>(PATH + '/profiles', 'GET', undefined, signal);
  if (!catalog || !['preview', 'personal'].includes(catalog.access) || !Array.isArray(catalog.profiles)
    || !catalog.profiles.length || !catalog.profiles.every(option => isMemoReportId(option.id)
      && Array.isArray(option.sections) && option.source_url?.startsWith('https://www.bizinfo.go.kr/'))) {
    throw new Error('보고서 양식을 불러오지 못했어요.');
  }
  return catalog;
}

export async function buildMemoReport(profile: MemoReportMode, memo: string, signal: AbortSignal) {
  const result = await request<MemoDraft>(PATH + '/draft', 'POST', { profile, memo, use_ai: true }, signal);
  const original = result?.original_hwp;
  const word = result?.original_word;
  if (!result || !isMemoReportId(result.profile) || (profile !== 'auto' && result.profile !== profile)
    || result.title !== REPORT_TITLES[result.profile] || !Array.isArray(result.fields)
    || !Array.isArray(result.evidence) || !Array.isArray(result.checks) || !Array.isArray(result.remaining)
    || !original || (original.status === 'ready'
      ? (original.filename !== 'klink-' + result.profile + '-original.hwp' || !original.content || !Array.isArray(original.layout))
      : original.status !== 'unavailable' || typeof original.message !== 'string')
    || (word !== undefined && (word.status === 'ready'
      ? (word.filename !== 'klink-' + result.profile + '-original.docx' || typeof word.content !== 'string' || !word.content)
      : word.status !== 'unavailable' || typeof word.message !== 'string'))
    || (result.draft !== null && checkedDraft(result.draft).template !== result.profile)) {
    throw new Error('보고서 초안의 형식을 확인하지 못했어요.');
  }
  return result;
}

export function downloadOriginalMemo(form: Extract<OriginalMemoHwp | OriginalMemoWord, { status: 'ready' }>) {
  const bytes = Uint8Array.from(atob(form.content), char => char.charCodeAt(0));
  const type = form.filename.endsWith('.docx')
    ? 'application/vnd.openxmlformats-officedocument.wordprocessingml.document'
    : 'application/x-hwp';
  const url = URL.createObjectURL(new Blob([bytes], { type }));
  const link = document.createElement('a');
  link.href = url;
  link.download = form.filename;
  link.click();
  window.setTimeout(() => URL.revokeObjectURL(url), 1_000);
}
