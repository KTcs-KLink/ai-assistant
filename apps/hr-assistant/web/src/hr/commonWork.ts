const commonTargets = new Set(['employment_cert', 'career_cert', 'income_cert', 'minutes', 'meeting_report', 'work_report']);
const fieldInput = /^(?:회의\s*제목|보고\s*제목|제목|회의명|대상일|날짜|일자|회의일|회의\s*날짜|참석자|참석\s*인원|전사문|회의\s*전사문|회의\s*내용|보고\s*내용|내용|용도|목적|제출처|제출\s*기관|시작일|종료일|귀속\s*연도|연도)\s*(?:[:=：]|은\s*|는\s*)/;

export function isCommonDraftTarget(target?: string) {
  return !!target?.startsWith('employee:') && commonTargets.has(target.slice('employee:'.length));
}

export function isCommonPolicyQuestion(text: string) {
  const header = text.split('\n', 1)[0];
  return !fieldInput.test(header.trim()) && /증명서|원천\s*징수|회의\s*록|(?:회의|업무)?\s*결과\s*보고서/.test(header)
    && /규정|절차|기준|요건|조건|필요\s*서류|필수\s*항목|보관\s*기간|수수료|(?:신청|발급|작성)\s*(?:방법|대상|가능|하려면)|어떻게\s*(?:신청|발급|작성)/.test(header);
}

export function isCommonFieldInput(text: string, target?: string) {
  if (!isCommonDraftTarget(target) || isCommonPolicyQuestion(text) || /[?？]\s*$/.test(text)) return false;
  return fieldInput.test(text.trim());
}
