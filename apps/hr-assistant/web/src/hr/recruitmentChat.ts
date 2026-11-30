const NOTICE = /(?:잡코리아|jobkorea)\s*(?:채용\s*)?공고|(?:채용|모집|구인)\s*공고/i;
const DRAFT_HEADER = /^(?:(?:새(?:로운)?|신규|다른)\s+)?(?:(?:잡코리아|jobkorea)\s*(?:채용\s*)?공고|(?:채용|모집|구인)\s*공고)(?:를|을)?\s*(?:초안\s*)?(?:자동\s*)?(?:(?:작성|기안)(?:\s*(?:해\s*(?:줘|주세요|줄래(?:요)?|주라)|부탁(?:해(?:요)?|합니다)))?|(?:만들어|써)\s*(?:줘|주세요|줄래(?:요)?|주라))\s*[.!:：]*$/i;
const CUSTOM_HEADER = /^(?:(?:새(?:로운)?|신규)\s+)?채용\s*공고(?:를|을)?\s*(?:맞춤\s*)?작성(?:\s*해\s*(?:줘|주세요))?\s*[.!:：]*$/;
export const START_RECRUITMENT = '채용공고 작성해줘';
export const RECRUITMENT_ROLE_EXAMPLES = [
  'FDE engineer','AI 엔지니어','서비스 QA','데이터 분석가','고객센터 상담사','교육 운영 담당자',
] as const;
const DRAFT_FIELD = /^\s*(?:[-*]\s*)?(?:직무(?:명)?|제목|(?:채용\s*)?공고\s*제목|모집\s*분야|(?:근무\s*)?부서|고용\s*형태|근무\s*(?:지|장소|시간|요일)|(?:모집\s*|채용\s*)?인원|(?:(?:주요|담당|모집)\s*)?업무|지원\s*자격|자격\s*요건|급여|월급|연봉|보수|대중교통|서류\s*발표(?:\s*안내)?|면접\s*(?:일정|안내)|(?:교육\s*및\s*)?입사\s*일정|기타\s*사항|경력|학력|우대\s*(?:조건|사항|요건)|복리\s*후생|복지|(?:전형|채용)\s*(?:절차|단계)|(?:제출|지원|필요)\s*서류|(?:접수|지원)\s*(?:기간|시작일|마감일|마감|종료일|방법)|시작일|마감일|종료일)\s*[:=]/;
const DRAFT_ACTION = /^(?:(?:이|그|위|방금|기존|현재)\s*(?:채용\s*)?공고(?:를|을)?\s*|채용\s*공고(?:를|을)?\s*)(?=.*(?:바꿔|수정|추가|승인|확인 요청|게시|올려|보류)).+/;
const REVIEW_ACTION = /^(?:담당자(?:에게|한테)?\s*(?:승인|확인|컨펌)\s*(?:요청|받아)|(?:홈페이지|채용\s*사이트)에\s*(?:게시|올려)|공고\s*(?:게시|올려))/;
const FIELD_CHANGE = /^(?:월급|급여|근무지|근무\s*시간|접수\s*기간|모집\s*인원|고용\s*형태|복리후생).{0,65}(?:으로|로)\s*(?:바꿔|수정해|해\s*줘)/;
const QUESTION = /[?？]\s*$|(?:알려|보여|설명해|조회해)\s*(?:줘|주세요)|어떻게|언제|무엇|인가요|나요$|궁금/;
const ARTWORK = /^(?:(?:이|그|위|방금)\s*)?(?:(?:채용\s*)?공고\s*)?(?:대표\s*)?(?:이미지|그림)(?:을|를)?\s*(?:다시\s*)?(?:만들어|그려|생성해)\s*(?:줘|주세요|줄래(?:요)?)[.!\s]*$/;
const CUSTOM_INPUT = /^(?:공고\s*(?:내용\s*)?(?:추가|수정)\s*[:：]|채용\s*공고\s*수정\s*[:：]|(?:직무|모집\s*직무)\s*\d+\s*[:：]|(?:공고\s*서식|채용\s*서식|서식)\s*[:：]|(?:기업명|회사명|고용주|기업소개|회사소개|미분류\s*문구|채용\s*문의처|문의처|접수\s*마감|전형\s*방법)(?:\s*[:=]|[은는이가]\s+)|(?:연봉|월급|시급|일급)\s*(?:은|는)?\s*\d|(?:정규직|계약직|기간제)(?:이고|이며|으로|이야|입니다)|주\s*[1-7]\s*일)/;
const CUSTOM_FACT = /^(?:(?:접수\s*)?마감일?\s*(?:은|는)?\s*20\d{2}|20\d{2}(?:\s*년|[-./]).{2,36}(?:까지|마감)|(?:홈페이지|잡코리아|사람인|온라인|방문)\s*(?:로\s*)?(?:접수|지원)|(?:서류|인적성|필기)\s*[,→>-].*면접)|(?:\s*(?:업무야|업무입니다|필수|우대|\d+\s*명(?:을|를)?\s*(?:모집|채용|뽑)(?:해줘|할게요|합니다)?))[.!]?$|^담당자(?:에게|한테)?\s*검토\s*요청/;
const CUSTOM_JOB_CHANGE = /^(?:(?:[-*]\s*)?(?:직무|모집\s*직무|모집\s*분야)\s*\d+\s*[:=]|(?:(?:두|세|네)\s*번째|\d+\s*번째|다른|추가)\s*(?:채용\s*)?직무|(?:모집\s*)?직무(?:명)?(?:을|를)\s+.+(?:바꿔|수정해))/;
const HIRING_BRIEF = /\d+\s*명(?:을|를)?\s*(?:채용|모집|뽑)/;
const ROLE_REPLY = /^[A-Z가-힣][A-Z가-힣0-9 +#&·/()_.-]{1,59}$/i;
const OTHER_REQUEST = /^(?:what|how|when|where|why|who|can you|show me)\b|^(?:내|제|저의|오늘|어제|이번\s*달|지난\s*달|올해)\s|(?:알려|보여|조회|신청|설명|확인|추천|계산|작성|만들어|취소|변경)\s*(?:해)?\s*(?:줘|주세요)|(?:규정|정책|절차|기준|조건|방법|상태|금액|내역|일정|남았어|뭐야|얼마야|명세서|지급일)$/i;
const NON_ROLE_REPLY = new Set(['안녕','안녕하세요','안녕하십니까','하이','hello','hi','감사합니다','고마워','고마워요',
  '네','예','아니','아니요','취소','그만','연차','휴가','병가','급여','퇴직','퇴직금','수당','인사','채용','채용공고',
  '재직증명서','경력증명서','업무목록','업무도구','이전대화','새대화']);

export function recruitmentStartReply(text: string) {
  const reply = text.normalize('NFKC').trim();
  if (QUESTION.test(reply)) return false;
  if (DRAFT_FIELD.test(reply) || CUSTOM_INPUT.test(reply) || CUSTOM_JOB_CHANGE.test(reply) || HIRING_BRIEF.test(reply)) return true;
  const [firstLine] = reply.split(/\r?\n/,1);
  const title = firstLine.replace(/[.!]+$/,'').trim();
  return ROLE_REPLY.test(title) && title.split(/\s+/).length<=8 && !OTHER_REQUEST.test(title)
    && !NON_ROLE_REPLY.has(title.replace(/\s+/g,'').toLowerCase());
}

export function recruitmentDraftCommand(text: string, waitingForRole = false) {
  const [header, ...lines] = text.trim().split(/\r?\n/);
  const command = header.normalize('NFKC').trim();
  const template = CUSTOM_HEADER.test(command) ? 'jobkorea_custom' : DRAFT_HEADER.test(command) ? 'jobkorea' : null;
  if (template) return {template,body:lines.join('\n').trim()} as const;
  return waitingForRole && recruitmentStartReply(text) ? {template:'jobkorea_custom',body:text.trim()} as const : null;
}

export function recruitmentDraftContent(text: string): string | null {
  return recruitmentDraftCommand(text)?.body ?? null;
}

export function mentionsRecruitmentNotice(text: string) {
  return NOTICE.test(text.normalize('NFKC'));
}

export function recruitmentArtworkCommand(text: string) {
  return ARTWORK.test(text.normalize('NFKC').trim());
}

export function continuesRecruitment(text: string, customized = false) {
  const command = text.normalize('NFKC').trim();
  if (recruitmentDraftContent(command) !== null || QUESTION.test(command)) return false;
  return DRAFT_FIELD.test(command) || DRAFT_ACTION.test(command) || REVIEW_ACTION.test(command)
    || FIELD_CHANGE.test(command) || (!customized && recruitmentArtworkCommand(command))
    || (customized && (CUSTOM_INPUT.test(command) || CUSTOM_FACT.test(command) || CUSTOM_JOB_CHANGE.test(command)));
}
