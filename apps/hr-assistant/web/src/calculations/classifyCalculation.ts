export type CalculationKind = 'leave' | 'work'

const normalize = (text:string) => text.normalize('NFKC').replace(/[\u200b-\u200d\u2060\ufeff]/g, '').trim()
const LEAVE = /연차|연가|휴가\s*보상금/
const WORK = /연장|야간|야근|근무\s*수당|휴일|초과\s*근무|시간외|특근/
const WORK_DATE = /(?:\d{4}[./년-]\s*\d{1,2}[./월-]\s*\d{1,2}일?|\d{1,2}월\s*\d{1,2}일|오늘|어제|그제)/g
const DURATION = String.raw`(?:(?:\d+(?:\.\d+)?|열두|열한|다섯|여섯|일곱|여덟|아홉|한|두|세|네|열)\s*시간(?:\s*(?:\d+\s*분|반))?|\d+\s*분)`
const OVERTIME_TERMS = String.raw`잔업|초근|오버\s*타임`
const OVERTIME_WITH_DURATION = new RegExp(
  String.raw`(?:연장|시간\s*외|(?:초과|추가)\s*근(?:무|로)|${OVERTIME_TERMS})(?:\s*(?:은|는|이|가|을|를|으로|로|시간|근무|근로|수당|인정|합계|총|[:=]))*(?:\s*다시)?\s*${DURATION}`
  + String.raw`|(?<![\d.])${DURATION}\s*(?:(?:초과|연장|추가)\s*근(?:무|로)|시간\s*외\s*근(?:무|로)|연장\s*(?:했|하|한)|${OVERTIME_TERMS}|더\s*(?:근무|일했|일하|일한))`,
)

function requestsOvertimeEstimate(text:string):boolean {
  const hasWorkDate = Array.from(text.matchAll(WORK_DATE)).some(match =>
    !/기준일\s*(?:은|는|[:=])?\s*$/.test(text.slice(Math.max(0,match.index-12),match.index)))
  const amountQuestion = /얼마(?:나)?\s*(?:정도\s*|쯤\s*)?(?:더\s*)?(?:받|나(?:와|오)|붙|되|될|예요|에요|인가|인데|이나|야|예상|(?=[?？.!]|$))|몇\s*원|수당\s*(?:은|는|이|가)?\s*어떻게\s*(?:돼|되|나오|나와|받)|(?:수당(?:\s*금액)?|추가\s*(?:금액|급여))\s*(?:을|를|이|가|은|는)?\s*(?:알려|보여|말해)/.test(text)
  return hasWorkDate && OVERTIME_WITH_DURATION.test(text) && (amountQuestion || requestsCalculator(text))
    && !/규정|절차|(?:계산|산정|지급)\s*(?:해\s*주는\s*|하는\s*)?(?:방법|법|기준|조건|요건|방식|원리|공식|산식)|조회|내역|명세서|기록|입금|받았|지급\s*(?:됐|된|되었)/.test(text)
}

export function isLeaveBalanceLookup(text:string):boolean {
  text=normalize(text)
  if (/(?:결재|승인|상신).{0,36}(?:알림|알람|독촉|리마인드)/.test(text)) return false
  const balance=/잔여|잔량|남은|남았|남아|보유|며칠\s*(?:남|있)/.test(text)
  if (!/연차|연가/.test(text)
    && (!balance || !/휴가|쉴\s*수\s*있는\s*(?:날|일수)/.test(text)
      || /병가|경조|공가|대체휴가|출산|육아|휴직|공휴일|주말|휴무/.test(text))) return false
  if (/계산|환산|산출|산정|합산|구해|수당|보상금|발생|부여|입사|출근율|가정|만약|쓰면|사용하면|수정|바꿔|변경|입력|규정|조건|기준|방법|절차|이월|소멸|기한/.test(text)) return false
  if (/\d+\s*(?:개|시간)|(?:연차|연가|사용|쓴|받은).{0,10}\d+\s*일|\d+\s*일\s*(?:사용|썼|받)/.test(text)) return false
  return balance || /몇\s*(?:개|일|시간)|조회/.test(text)
}

// Start requests are distinct from policy methods, stored amounts and replies
// to an already open calculator. This routing never calls a model.
function declinesCalculation(text:string):boolean {
  return /(?:계산|환산|산출|산정|합산|계산기).{0,6}(?:하지\s*마|하지\s*말|말고|필요\s*없|안\s*해)|계산\s*(?:은|을)?\s*원하지|계산\s*없이/.test(text)
}

function requestsCalculator(text:string):boolean {
  if (declinesCalculation(text)) return false
  if (/(?:계산|산정|환산|산출|합산)\s*(?:은|는|을|를)?\s*(?:좀\s*|한\s*번(?:만)?\s*|한번(?:만)?\s*|다시\s*)*(?:해\s*(?:줘|주|줄|봐|보|볼|라)|부탁|요청|원해|원합니다|하자|할래|하겠|가능(?:해|할까|한가요)|해[.!?~\s]*$)/.test(text)) return true
  if (/(?:계산|산정|환산|산출|합산)(?:해서|하여|한\s*(?:뒤|후))\s*(?:금액\s*|결과\s*)?(?:알려|보여|말해)\s*(?:줘|주|줄)/.test(text)) return true
  if (/계산기\s*(?:를\s*)?(?:열어|보여|시작|실행|켜|사용)|(?:연차|연가|수당|보상금)\s*(?:계산|환산|산출|산정|합산)[.!~\s]*$/.test(text)) return true
  if (/(?:구해|뽑아|따져)\s*(?:줘|주|줄|봐|보|주세요)/.test(text)
    && /수당|금액|총액|합계|잔여|남은|일수|연차|연가/.test(text)) return true
  // Supplied operands + hypothetical arithmetic + a derived quantity request
  // have the same intent as an explicit calculation request.
  return /\d+\s*(?:일|시간|분|원|만원)/.test(text)
    && /이면|라면|하면|쓰면|사용하면|중.{0,25}(?:사용|썼)/.test(text)
    && /얼마|몇\s*(?:원|일|시간)|며칠/.test(text)
    && !/규정|기준|방법|조건|가능|받을\s*수|조회|지급\s*내역/.test(text)
}

function asksPolicy(text:string):boolean {
  return /규정|산식|공식|계산\s*(?:기간|구간|기준|방법|방식|원칙)|산정\s*(?:기간|구간|기준|방법)|어떻게\s*(?:계산|산정)|(?:부여|발생|지급|가산)\s*(?:기준|조건|요건)|받을\s*수|받아도|받나요|가능|한도|제한|허용|넘으면|초과해도/.test(text)
}

function asksCalculationMethod(text:string):boolean {
  return /(?:계산|산정|환산|산출|합산).{0,12}(?:방법|방식|기준|원리).{0,12}(?:알려|설명)|(?:계산|산정)\s*방법/.test(text)
    || /가산\s*(?:율|률|비율)\s*(?:은|는|이|가|을|를)?\s*(?:얼마|몇|알려|설명|어떻게|[?？]|$)/.test(text)
}

export function isLeaveCalculationQuestion(text:string):boolean {
  return calculationKind(text)==='leave'
}

export function calculationKind(text:string):CalculationKind|null {
  text=normalize(text)
  if (!declinesCalculation(text) && !asksCalculationMethod(text) && requestsOvertimeEstimate(text)) return 'work'
  if (!requestsCalculator(text)) return null
  // "계산해 주는 방법" asks about a rule rather than a personal result.
  if (asksCalculationMethod(text)) return null
  if (WORK.test(text)) return 'work'
  return LEAVE.test(text)?'leave':null
}

function isCalculationInput(text:string):boolean {
  if (/^(?:계산\s*)?(?:취소|종료|그만|중지)(?:할게요|해\s*줘|할래|해\s*주세요)?[.!\s]*$/.test(text)) return true
  if (/^(?:네|예|응|맞아|맞아요|확인했어요|확인했습니다|통상(?:임금|시급)\s*맞아요|확인하고\s*계산|계산해\s*(?:줘|주세요)|계산)[.!\s]*$/.test(text)) return true
  if (/직접\s*입력|수동\s*(?:입력|계산)|(?:DB|데이터베이스)\s*(?:값|불러|조회|기반|로)|자료\s*불러/i.test(text)
    && !/[?？]|언제|어떻게|무엇|뭐/.test(text)) return true
  // New questions never become slot values merely because a calculator exists.
  if (asksPolicy(text) || /[?？]|얼마|몇|며칠|언제|어떻게|뭐|무엇|알려|설명|왜|되나요|인가요|나요|할까|일까|조회|내역|기록|현황|보여|추천|차이|어때|지급일/.test(text)) return false
  if (/^(?:그날\s*)?(?:평일|휴일|통상근무일|휴일근무|월요일|화요일|수요일|목요일|금요일|토요일|일요일|오늘|어제|그제|이번\s*달|지난\s*달)(?:이요|입니다|이에요)?[.!\s]*$/.test(text)) return true
  if (/^(?:주\s*시작|기산\s*요일)(?:은|는|:)?\s*[월화수목금토일]요일[.!\s]*$/.test(text)) return true
  if (/^(?:(?:사용한\s*)?연차|야간|연장)?\s*(?:없음|없어요|없습니다|모름|몰라요)[.!\s]*$/.test(text)) return true
  if (/^(?:출근율\s*)?80\s*%\s*(?:이상|미만)[.!\s]*$/.test(text)) return true
  if (/^(?:입사일|기준일|근무일|날짜)?\s*(?:은|는|:)?\s*(?:\d{4}[-./년]\s*\d{1,2}[-./월]\s*\d{1,2}일?|\d{1,2}월\s*\d{1,2}일|\d{4}[-./년]\s*\d{1,2}월?|\d{1,2}:\d{2})(?:이요|입니다)?[.!\s]*$/.test(text)) return true
  if (/(?:수정|변경|바꿔|입력|설정)/.test(text)
    && /\d|시간|임금|기준급|근무|평일|휴일|연차|입사|출근율/.test(text)) return true
  return /(?:\d[\d,.]*|한|두|세|네|다섯|여섯|일곱|여덟|아홉|열(?:한|두)?)\s*(?:억|만|천|백|원|시간|분|일|개월|%)/.test(text)
    && (/^[-+\d]|^(?:한|두|세|네|다섯|여섯|일곱|여덟|아홉|열)\s*(?:시간|분|일|개월)/.test(text)
      || /기준급|통상임금|시급|월급|연장|야간|휴일|근무|연차|부여|입사|개근|출근율|사용|총\s*\d/.test(text))
}

export function chatCalculationKind(text:string,context:{kind:CalculationKind}|null,hasRegulationContext=false):CalculationKind|null {
  text=normalize(text)
  if (isLeaveBalanceLookup(text) || declinesCalculation(text) || asksCalculationMethod(text)) return null
  const direct=calculationKind(text)
  if (direct) return direct
  if (!context) return null
  if (requestsCalculator(text) && !asksPolicy(text)) return context.kind
  if (hasRegulationContext && !/\d|계산|환산|수정|변경|바꿔|입력/.test(text)
    && /^(?:그럼\s*)?(?:(?:그|이)\s*(?:날짜|일자|날|때)|(?:같은|동일한)\s*(?:사유|조건))/.test(text)) return null
  if (/병가|진단서|증빙|필요\s*서류|채용|인사발령|사직|퇴직|육아휴직|신청|출산휴가|학자금|복리후생|복지|교육|평정|경조|프로그래밍|파이썬|코딩/.test(text)) return null
  return isCalculationInput(text)?context.kind:null
}
