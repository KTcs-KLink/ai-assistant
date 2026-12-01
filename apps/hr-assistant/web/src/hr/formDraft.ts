import { request } from './api';
import { checkedWorkReply, WORK, type WorkReply } from './employeeWork';
import { mentionsRecruitmentNotice } from './recruitmentChat';
import { isCommonPolicyQuestion } from './commonWork';

export const FORM_TEXT_LIMIT = 6000;

export interface ApprovalFormDraft {
  kind: 'approval';
  target: string;
  template_id: string;
  title: string;
  fields: Record<string, string>;
}

export type FormDraftResult = ApprovalFormDraft
  | { kind: 'employee'; target: string; fields: Record<string, string>; result: WorkReply }
  | { kind: 'clarification'; text: string };

export interface FormDraftEditor {
  target: string;
  apply: (fields: Record<string, string>) => boolean;
  acceptsField?: (text: string) => boolean;
  values?: () => Record<string, string>;
  requestApproval?: () => Promise<string>;
}

const write = /(?:작성|기안|써|만들어|채워|정리)\s*(?:해\s*)?(?:줘|주세요|줄래(?:요)?|부탁해(?:요)?)(?=[\s.,!?:;]|$)/;
const document = /신청서?|요청서|보고서|업무\s*보고|증명서|체크\s*리스트|공고|자기\s*(?:기술서|자기\s*평가서|신고서|협조전|평가서|실적\s*평가서)|인사발령|정보\s*등록|결의서|품의서|정산서|복명서|인수인계서|준비서|확인표|검토표|회의록|근무상황부|근무\s*일지|기안서|서식|양식|후속\s*업무\s*목록/;
const draftTopic = /재직\s*(?:확인|증빙)|경력\s*(?:확인|증빙)|소득\s*증빙|원천\s*징수|휴가|연가|연차|반차|휴직|병가|출장|구매|인계|사직|퇴사|출근|퇴근|근태|주소|연락처|교육|수강|성과\s*목표|자기\s*평가|입사|학자금|경조|수당/;
const draftDetails = /(?:용도|제출처|제출\s*기관|기간|대상일|입사일|출장지|교육일|과정(?:명)?|사유|목적|부서|직무|금액|품목|인계\s*대상|성과\s*목표|개선\s*계획|새\s*주소|연락처|단가|지원자\s*번호)\s*(?:[:=：]|은\s+|는\s+)|\d{1,2}\s*월\s*\d{1,2}\s*일|\d{4}[-./]\s*\d{1,2}[-./]\s*\d{1,2}|\d{1,2}\s*:\s*\d{2}|\d[\d,]*\s*(?:원|만원|개|박스)|제출\s*용|(?:에게|한테)\s*[^.!?]{1,100}(?:인계|넘기)|DEMO-\d{2}/i;
const formQuestion = /[?？]|(?:알려|조회|계산|확인해|보여|보내)\s*(?:해\s*)?(?:줘|주세요|줄래)|얼마|어떻게|어디서|뭐가|무엇이|언제까지|가능\s*(?:한지|여부)|(?:뭐야|될까|가능할까|나요|인가요|할까|할까요)[.!]?\s*$|(?:기준|절차|규정|사용법|방법|자격|요건)\s*(?:은|는|이|가)?\s*(?:알고|궁금|알려|보기|조회)|(?:작성|신청)\s*(?:하지\s*마|하지\s*않|말아|취소)/;

export function isFormDraftRequest(text: string) {
  const attendanceWorkflow = /(?:근무|근로|출퇴근|근태).{0,130}누락.{0,30}(?:있으면|있다면).{0,55}정정/.test(text);
  const precedingTask = /(?:조회|확인|계산)(?:하고|해서|한\s*(?:뒤|후))[\s,]+/.test(text);
  const action = write.exec(text);
  const educationPolicyFirst = /(?:교육|훈련|평가|평정).{0,60}(?:규정|기준|절차).{0,30}(?:알려\s*주고|설명\s*하고|안내\s*하고)/.test(text.split('\n', 1)[0]);
  return !attendanceWorkflow && !precedingTask && !isCommonPolicyQuestion(text) && !educationPolicyFirst && !!action && document.test(text)
    && !mentionsRecruitmentNotice(text.slice(0,action.index));
}

export function isFormDraftNote(text: string) {
  const note = text.normalize('NFKC').trim();
  const pricedItems = /\d+\s*(?:개|장|부|권|대|박스)\s*(?:개당|대당|단가)\s*[:=：]?\s*\d/.test(note);
  return (pricedItems || (draftTopic.test(note) || document.test(note)) && draftDetails.test(note))
    && !formQuestion.test(note) && !isCommonPolicyQuestion(note);
}

export function startsWithFormField(text: string, fields: readonly { label: string }[]) {
  if (/[?？]\s*$/.test(text)) return false;
  const label = text.trim().match(/^([^\n:=：]+?)\s*(?:[:=：]|(?:은|는)\s+)/)?.[1].replace(/\s/g, '');
  return !!label && fields.some(field => label === field.label.replace(/\s/g, ''));
}

export function isFormFieldInput(text: string, target?: string) {
  if (/[?？]\s*$/.test(text)) return false;
  if (/(?:^|\n)\s*(?:[-*]\s*)?[가-힣][가-힣\s·()]{0,22}\s*[:=：]/.test(text)) return true;
  if (!target) return false;
  if (/(?:^|[\s,.])(?:부서|직무|기간|사유|목적|과정|목표|개선 계획|제출 서류|경조일|대상일|작성일|품목|출장지|근무 구분|요청 내용|금액|지원자 번호|확인 항목)(?:은|는)\s+\S/.test(text)) return true;
  if (['employee:candidate_files', 'employee:candidate_review'].includes(target))
    return /DEMO-\d{2}.*(?:제출|누락|자격|요건)/i.test(text);
  return ['approval:purchase','approval:expense','approval:travel_expense'].includes(target)
    && /\d+\s*(?:개|장|부|권|건|박스)(?:를|을)?\s*(?:개당|단가|[×x*])\s*\d/.test(text);
}

export async function prepareFormDraft(text: string, target: string, signal: AbortSignal, file?: File, previous?: Record<string, string>) {
  const body = new FormData();
  body.set('text', text);
  if (target) body.set('target', target);
  if (file) body.set('file', file);
  if (previous && target.startsWith('employee:')) body.set('previous', JSON.stringify(previous));
  return checkedFormDraft(await request<FormDraftResult>(WORK + '/form-draft', 'POST', body, signal));
}

export async function prepareFormDraftFromChat(text: string, signal: AbortSignal) {
  const body = new FormData();
  body.set('text', text);
  body.set('automatic', 'true');
  const result = await request<FormDraftResult | { kind: 'unmatched' }>(WORK + '/form-draft', 'POST', body, signal);
  return result?.kind === 'unmatched' ? null : checkedFormDraft(result);
}

function checkedFormDraft(result: FormDraftResult) {
  if (result?.kind === 'clarification' && typeof result.text === 'string') return result;
  if (result?.kind === 'employee' && /^employee:[a-z_]{2,30}$/.test(result.target)) {
    checkedWorkReply(result.result);
    if (result.result.draft?.template === result.target.split(':')[1]
      || (result.target === 'employee:benefit_request' && result.result.data_source === 'COMPANY_POLICY_REGISTRY')) return result;
  }
  if (result?.kind === 'approval' && /^[a-z_]{2,30}$/.test(result.template_id)
    && result.target === 'approval:' + result.template_id && typeof result.title === 'string'
    && result.fields && Object.entries(result.fields).every(([key, value]) => /^[a-z_]{2,40}$/.test(key) && typeof value === 'string')) return result;
  throw new Error('작성 양식의 응답을 확인하지 못했어요.');
}
