// Summaries of public statutes, checked against the National Law Information Center on 2026-12-01.
const LABOR = { name: "근로기준법", match: /근로\s*기준법/u };
const HIRING = { name: "채용절차의 공정화에 관한 법률", match: /채용\s*절차(?:법|의\s*공정화(?:에\s*관한\s*법률)?)/u };
const RETIREMENT = { name: "근로자퇴직급여 보장법", match: /(?:근로자\s*)?퇴직\s*급여\s*(?:보장)?법/u };
const FAMILY = { name: "남녀고용평등과 일ㆍ가정 양립 지원에 관한 법률", match: /남녀\s*고용\s*평등(?:법|과\s*일\s*[ㆍ·]?\s*가정\s*양립\s*지원에\s*관한\s*법률)/u };
const ACTS = [LABOR, HIRING, RETIREMENT, FAMILY];

const RULES = [
  {
    act: LABOR, article: "11", title: "적용 범위",
    topic: /근로기준법\s*적용|(?:5인|5명|4인|4명|소규모).{0,12}(?:사업장|근로기준법)|사업장\s*규모/u,
    summary: "근로기준법은 원칙적으로 상시 5명 이상을 사용하는 사업 또는 사업장에 적용합니다. 4명 이하 사업장에는 시행령이 정한 일부 조항이 적용됩니다. 동거 친족만 고용하는 사업장과 가사 사용인은 적용 범위에서 제외됩니다.",
  },
  {
    act: LABOR, article: "17", title: "근로조건의 명시",
    topic: /근로\s*계약(?:서|.{0,12}조건)|채용.{0,12}근로조건/u,
    summary: "근로계약을 체결하거나 조건을 변경할 때 임금, 소정근로시간, 휴일, 연차 유급휴가 등을 명시해야 합니다. 임금의 구성 항목·계산방법·지급방법과 법에서 정한 주요 근로조건은 서면이나 전자문서로 교부합니다.",
  },
  {
    act: LABOR, article: "18", title: "단시간근로자의 근로조건",
    topic: /(?:단시간|초단시간)\s*근로|주\s*\d{1,2}\s*시간.{0,18}(?:주휴|연차|유급휴일)|(?:주휴|연차).{0,18}주\s*\d{1,2}\s*시간/u,
    summary: "4주 평균 주 소정근로시간이 15시간 미만이면 법정 유급휴일과 연차유급휴가 규정이 적용되지 않습니다. 근로기간이 4주보다 짧으면 실제 근로기간으로 평균을 냅니다. 단시간근로자의 근로조건은 같은 종류의 업무를 하는 통상 근로자의 근로시간을 기준으로 비례 산정합니다.",
  },
  {
    act: LABOR, article: "26", title: "해고의 예고",
    topic: /해고.{0,16}(?:예고|통보\s*기한|30일)|해고\s*예고수당/u,
    summary: "사용자는 원칙적으로 30일 전에 해고를 예고해야 합니다. 30일 전에 예고하지 않았다면 30일분 이상의 통상임금을 지급합니다. 계속근로 3개월 미만, 재해로 사업 지속이 불가능한 경우 등은 조문의 예외를 확인해야 합니다.",
  },
  {
    act: LABOR, article: "27", title: "해고사유 등의 서면통지",
    topic: /해고.{0,16}(?:서면|구두|사유\s*통지|통보\s*방법)|(?:서면|구두).{0,10}해고/u,
    summary: "이 조문이 적용되는 해고는 사유와 시기를 서면으로 통지해야 효력이 있습니다. 해고예고를 할 때 사유와 시기를 명시해 서면으로 통지한 경우에는 같은 통지로 봅니다.",
  },
  {
    act: LABOR, article: "36", title: "퇴직 후 금품 청산",
    topic: /(?:퇴사|퇴직(?!금|급여)).{0,26}(?:임금|급여|청산|14일)|금품\s*청산/u,
    summary: "퇴직으로 지급 사유가 발생하면 임금 등 금품은 원칙적으로 발생일부터 14일 이내에 지급합니다. 특별한 사정이 있을 때에는 당사자 합의로 지급기일을 연장할 수 있습니다.",
  },
  {
    act: LABOR, article: "39", title: "사용증명서",
    topic: /사용\s*증명서|(?:재직|경력|퇴직)\s*증명서.{0,20}(?:발급|요건|기한|의무|거절|받을)|퇴사.{0,20}(?:경력|재직)\s*증명서/u,
    summary: "사용기간이나 담당 업무 등에 관한 증명서를 청구하면 사용자는 사실에 맞게 작성해 즉시 교부해야 합니다. 퇴직 후에도 청구할 수 있고, 증명서에는 근로자가 요청한 항목만 적습니다. 청구 가능한 근속기간과 기간 제한은 시행령 제19조를 함께 확인합니다.",
  },
  {
    act: LABOR, article: "43", title: "임금 지급",
    topic: /임금\s*(?:지급|일)|급여\s*지급\s*(?:일|원칙)|매월.{0,12}(?:임금|급여)/u,
    summary: "임금은 원칙적으로 통화로 직접 근로자에게 전액 지급하고, 매월 한 번 이상 정해진 날짜에 지급합니다. 법령이나 단체협약 및 조문에서 정한 예외가 있습니다.",
  },
  {
    act: LABOR, article: "48", title: "임금대장 및 임금명세서",
    topic: /(?:임금|급여)\s*(?:명세서|대장).{0,20}(?:항목|교부|의무|기재|필수|어떻게|기준)|임금명세서/u,
    summary: "사용자는 임금을 줄 때 임금의 구성 항목과 계산방법, 공제가 있다면 공제 내역 등을 적은 명세서를 서면 또는 전자문서로 교부해야 합니다. 임금대장은 사업장별로 작성합니다.",
  },
  {
    act: LABOR, article: "50", title: "근로시간",
    topic: /법정\s*(?:근로|근무)\s*시간|주\s*40\s*시간|대기\s*시간|일\s*8\s*시간/u,
    summary: "해당 조항의 기준은 휴게시간을 제외해 하루 8시간, 한 주 40시간입니다. 근로시간을 산정할 때 사용자의 지휘·감독 아래 있는 대기시간 등은 근로시간에 포함됩니다.",
  },
  {
    act: LABOR, article: "53", title: "연장 근로의 제한",
    topic: /(?:연장|초과|시간외)\s*(?:근로|근무).{0,16}(?:한도|제한|최대|12시간|가능)|주\s*52\s*시간/u,
    summary: "일반 근로시간제에서는 당사자가 합의한 경우에 한 주 12시간을 한도로 근로시간을 연장할 수 있습니다. 유연근로제와 특별연장근로 등은 해당 제도의 조건도 확인해야 합니다.",
  },
  {
    act: LABOR, article: "54", title: "휴게시간",
    topic: /(?:법정\s*)?휴게\s*시간|4\s*시간.{0,10}쉬|일\s*8\s*시간.{0,10}쉬/u,
    summary: "근로시간이 4시간이면 30분 이상, 8시간이면 한 시간 이상의 휴게를 근로 도중에 부여합니다. 휴게시간은 근로자가 자유롭게 이용할 수 있습니다.",
  },
  {
    act: LABOR, article: "55", title: "휴일",
    topic: /주휴\s*일|유급\s*휴일|공휴일.{0,15}(?:유급|대체|기준)|(?:휴일|공휴일)\s*대체/u,
    summary: "근로자에게 한 주 평균 한 번 이상의 유급휴일을 보장해야 합니다. 대통령령으로 정한 공휴일도 해당 사업장에서는 유급으로 보장하며, 근로자대표와 서면으로 합의하면 특정 근로일로 대체할 수 있습니다.",
  },
  {
    act: LABOR, article: "56", title: "연장·야간·휴일 근로 가산",
    topic: /(?:야간|연장|휴일|시간외).{0,12}(?:수당|가산|지급|임금)|(?:야간|휴일)\s*(?:근로|근무)|^수당\s*지급\s*기준(?:\s*알려줘)?[?？]?$/u,
    summary: "연장근로와 밤 10시부터 다음 날 오전 6시까지의 야간근로는 통상임금에 각각 50% 이상을 가산합니다. 휴일근로는 8시간 이내에 50% 이상, 8시간을 넘긴 시간에 100% 이상을 가산합니다.",
  },
  {
    act: LABOR, article: "60", title: "연차 유급휴가",
    topic: /연차.{0,25}(?:유급|발생|부여|기준|규정|개근|1년|미만|몇\s*일|며칠|일수|언제)|1\s*년.{0,28}연차/u,
    summary: "1년 동안 80% 이상 출근하면 15일의 유급휴가가 기준입니다. 계속근로 1년 미만이거나 1년 출근율이 80% 미만이면 한 달 개근에 하루를 부여합니다. 3년 이상 계속 근무한 경우 최초 1년을 뺀 계속근로기간 2년마다 하루를 더해 총 25일을 한도로 합니다.",
  },
  {
    act: LABOR, article: "61", title: "연차 유급휴가 사용 촉진",
    topic: /연차.{0,20}(?:사용\s*촉진|미사용|안\s*쓰|소멸|보상|수당)|미사용.{0,12}연차/u,
    summary: "사용자가 법에서 정한 시한에 서면으로 사용을 촉구하고 필요한 경우 사용일을 지정했는데도 휴가가 소멸하면 미사용 휴가를 보상할 의무가 면제될 수 있습니다. 계속근로 1년 미만에 발생한 연차에는 별도 촉진 일정이 적용됩니다.",
  },
  {
    act: LABOR, article: "74", title: "임산부의 보호",
    topic: /(?<!(?:배우자|남편)\s*(?:의\s*)?)출산\s*(?:전후\s*)?휴가|(?<!출)산전\s*후?\s*휴가|미숙아.{0,14}(?:출산|휴가)|임산부.{0,20}(?:휴가|보호)/u,
    summary: "출산 전후를 합쳐 기본 90일, 미숙아를 출산한 경우 100일, 한 번에 둘 이상을 임신한 경우 120일의 휴가를 부여합니다. 출산 후 기간은 최소 45일이며, 한 번에 둘 이상을 임신한 경우 최소 60일입니다.",
    focus: {
      topic: /(?:임신|임산부|임신기).{0,28}(?:시간\s*(?:단축|줄)|하루\s*(?:두|2)\s*시간)|(?:근로|근무)\s*시간\s*단축.{0,14}임신/u,
      summary: "임신 12주 이내 또는 32주 이후에 하루 2시간의 근로시간 단축을 신청할 수 있습니다. 고용노동부령이 정한 유산·조산 위험이 있는 근로자는 임신 전 기간에 신청할 수 있습니다. 하루 근로시간이 8시간 미만이면 6시간이 되도록 단축할 수 있고, 단축을 이유로 임금을 깎을 수 없습니다.",
    },
  },
  {
    act: LABOR, article: "76-3", title: "직장 내 괴롭힘 발생 시 조치",
    topic: /직장.{0,6}괴롭힘|괴롭힘.{0,12}(?:신고|조사|조치)/u,
    summary: "사용자는 직장 내 괴롭힘 신고를 받거나 사실을 알게 되면 지체 없이 객관적으로 조사해야 합니다. 괴롭힘이 확인되면 행위자에게 필요한 조치를 하고, 피해근로자가 요청하면 적절한 보호조치를 해야 합니다. 신고자나 피해근로자 등에 대한 불리한 처우는 금지됩니다.",
  },
  {
    act: HIRING, article: "3", title: "적용범위",
    topic: /채용.{0,20}(?:절차법\s*적용|적용\s*범위|30명\s*기준)/u,
    summary: "채용절차법은 상시 30명 이상의 근로자를 사용하는 사업 또는 사업장에 적용합니다. 국가·지방자치단체가 공무원을 채용하는 경우는 조문에서 제외합니다.",
  },
  {
    act: HIRING, article: "4-3", title: "출신지역 등 개인정보 요구 금지",
    topic: /블라인드\s*채용|(?:채용|지원서|면접).{0,25}(?:출신지역|혼인|키|체중|재산|가족\s*직업|개인정보\s*요구)/u,
    summary: "구인자는 직무 수행에 필요하지 않은 신체 조건, 출신지역·혼인 여부·재산, 직계 존비속과 형제자매의 학력·직업·재산을 기초심사자료에 적도록 요구하거나 증빙으로 수집할 수 없습니다.",
  },
  {
    act: HIRING, article: "10", title: "채용 여부의 고지",
    topic: /(?:채용|합격|불합격).{0,15}(?:결과\s*(?:통보|고지|알림)|여부\s*(?:고지|통보)|발표\s*(?:시기|기한))/u,
    summary: "채용 대상자를 확정하면 지체 없이 구직자에게 채용 여부를 알려야 합니다. 홈페이지 게시, 문자, 이메일, 팩스, 전화 등 법에서 정한 방법을 사용할 수 있습니다.",
  },
  {
    act: HIRING, article: "11", title: "채용서류 반환",
    topic: /채용\s*서류.{0,20}(?:반환|돌려|폐기)|지원\s*서류.{0,14}(?:반환|돌려)/u,
    summary: "채용 확정 뒤 최종 채용자를 제외한 지원자가 반환을 청구하면, 본인을 확인한 뒤 반환해야 합니다. 홈페이지·이메일 제출이나 구인자가 요구하지 않은 자발적 제출은 반환 의무의 예외입니다. 반환 기간이 지나거나 반환하지 않은 자료의 파기 규정도 함께 확인합니다.",
  },
  {
    act: RETIREMENT, article: "4", title: "퇴직급여제도의 설정",
    topic: /퇴직(?:금|급여).{0,25}(?:대상|자격|요건|조건|1년|15시간|미만|받을 수)|(?:1년|15시간).{0,18}퇴직(?:금|급여)/u,
    summary: "퇴직급여제도는 원칙적으로 설정해야 합니다. 계속근로기간이 1년 미만이거나 4주 평균 주 소정근로시간이 15시간 미만인 근로자는 제4조의 예외에 해당합니다.",
  },
  {
    act: RETIREMENT, article: "8", title: "퇴직금제도의 설정 등",
    topic: /퇴직금.{0,20}(?:계산|산정|얼마|평균임금|30일분|중간정산|기준)/u,
    summary: "퇴직금제도에서 계속근로기간 1년마다 30일분 이상의 평균임금을 기준으로 지급합니다. 중간정산은 주택구입 등 시행령이 정한 사유로 근로자가 요청하는 경우를 따릅니다.",
  },
  {
    act: RETIREMENT, article: "9", title: "퇴직금의 지급 등",
    topic: /퇴직금.{0,20}(?:언제|기한|14일|받는\s*날|지급\s*일|IRP|계좌)/iu,
    summary: "퇴직금은 지급 사유 발생일부터 14일 이내에 지급하는 것이 원칙이며, 특별한 사정에 당사자가 합의하면 기일을 연장할 수 있습니다. 원칙적으로 근로자가 지정한 개인형퇴직연금 계정 등으로 이전하며 시행령상 예외가 있습니다.",
  },
  {
    act: FAMILY, article: "18-2", title: "배우자 출산전후휴가",
    topic: /배우자.{0,10}출산.{0,6}휴가|남편.{0,10}출산.{0,6}휴가/u,
    summary: "배우자의 임신과 출산을 이유로 휴가 사용을 알리면 20일의 유급휴가가 주어집니다. 출산예정일 50일 전부터 사용할 수 있고, 출산한 날부터 120일이 지난 뒤에는 사용할 수 없습니다. 세 번까지 나누어 사용할 수 있습니다.",
  },
  {
    act: FAMILY, article: "18-3", title: "난임치료휴가",
    topic: /난임\s*(?:치료\s*)?(?:휴가|일수|유급)|(?:인공수정|체외수정|시험관).{0,15}휴가/u,
    summary: "난임치료를 위해 청구하면 연간 최대 6일을 사용할 수 있고, 처음 4일은 유급입니다. 사업 운영에 중대한 지장이 있는 경우에는 근로자와 협의해 시기를 바꿀 수 있습니다. 사용을 이유로 한 불리한 처우나 근로자의 의사에 반한 정보 공개는 금지됩니다.",
  },
  {
    act: FAMILY, article: "19", title: "육아휴직",
    topic: /육아\s*휴직/u,
    summary: "만 8세 이하이거나 초등학교 2학년 이하인 자녀를 돌보기 위한 육아휴직은 기본 1년 이내입니다. 같은 자녀에 대해 부모가 각 3개월 이상 사용한 경우, 한부모, 고용노동부령상 장애아동의 부모는 6개월 이내에서 추가로 사용할 수 있습니다. 임신 중 근로자와 임신 중 배우자 돌봄에 관한 조건도 조문에서 확인할 수 있습니다.",
  },
  {
    act: FAMILY, article: "19-2", title: "육아기 근로시간 단축",
    topic: /육아.{0,10}(?:근로|근무)?\s*시간\s*단축|육아기.{0,12}단축/u,
    summary: "만 12세 이하이거나 초등학교 6학년 이하인 자녀를 양육할 때 신청할 수 있습니다. 단축 후에는 한 주 15~35시간이고, 기본 기간은 1년 이내입니다. 기본 육아휴직 미사용분의 두 배를 가산할 수 있으며 거절 사유는 시행령을 확인합니다.",
  },
  {
    act: FAMILY, article: "19-4", title: "육아휴직과 육아기 근로시간 단축의 분할 사용",
    topic: /육아\s*휴직.{0,20}(?:나눠|나누|분할|몇\s*번|몇\s*회)|육아기.{0,24}단축.{0,23}(?:나눠|나누|분할|1\s*개월)/u,
    summary: "육아휴직은 최대 세 번 나눌 수 있으며, 법에서 정한 임신 중 사용 등은 분할 횟수에서 제외합니다. 육아기 근로시간 단축을 나눠 쓸 때는 한 번에 1개월 이상이 기준입니다. 근로계약이 먼저 끝나는 기간제근로자는 남은 계약기간을 적용합니다.",
  },
  {
    act: FAMILY, article: "22-2", title: "가족 돌봄 지원",
    topic: /가족.{0,6}돌봄.{0,8}(?:휴가|휴직)|부모.{0,14}(?:돌봄휴가|간병휴직)/u,
    summary: "법에서 정한 가족의 질병·사고·노령 등을 돌보는 가족돌봄휴직은 연간 90일, 긴급한 돌봄을 위한 가족돌봄휴가는 원칙적으로 연간 10일 한도입니다. 휴가 사용일은 휴직 한도에 포함되며, 감염병 등 특별한 경우 휴가 한도가 늘어날 수 있습니다.",
  },
];

const ARTICLE = /제\s*(\d{1,3})\s*조(?:\s*의\s*(\d{1,2}))?/gu;
const OTHER_LEGAL_INSTRUMENT = /(?:법(?:률)?|시행령|시행규칙|조례|규칙|훈령)\s*(?:의|상|에서)?\s*$/u;
const COMPANY = /한전|한국전력|KEPCO|사규|사내\s*규정|(?:우리\s*)?회사\s*(?:내부\s*)?(?:규정|정책)/iu;
const EXPLICIT = /법령|법률|법정|법적|조문|(?:교부|발급)\s*의무|필수\s*(?:항목|기재)|제\s*\d{1,3}\s*조/u;
const QUESTION = /기준|어떻게|얼마|언제|발생|부여|휴게|반환|청산|한도|요건|조건|대상|몇|며칠|의무|기한|가능|근거|규정|걸려|알려|설명|지급|차이|절차|있나요|수\s*있|돼|되나|될까|[?？]\s*$/u;
const SELF_RECORD = /잔여|잔액|남은|남았|명세서\s*(?:조회|보여)|수당\s*지급\s*내역/u;

export function isPublicLawRequest(text) {
  return EXPLICIT.test(text) || ACTS.some(({ match }) => match.test(text));
}

function matchesTopic(rule, text) {
  return rule.topic.test(text) || Boolean(rule.focus?.topic.test(text));
}

export function publicRuleAnswer(text, { companyBaseline = false } = {}) {
  const explicit = isPublicLawRequest(text);
  const company = COMPANY.test(text);
  const actMentions = ACTS.flatMap((act) => Array.from(
    text.matchAll(new RegExp(act.match.source, "gu")), (match) => ({ act, index: match.index, end: match.index + match[0].length }),
  )).sort((a, b) => b.index - a.index);
  if (company && !companyBaseline && !actMentions.length) return null;
  if (!explicit && (!QUESTION.test(text) || SELF_RECORD.test(text))) return null;
  const articles = [...text.matchAll(ARTICLE)];
  const rules = articles.length && (!company || actMentions.length)
    ? articles.flatMap((item) => {
      const number = String(Number(item[1])) + (item[2] ? "-" + Number(item[2]) : "");
      const preceding = actMentions.find(({ end }) => end <= item.index);
      if (OTHER_LEGAL_INSTRUMENT.test(text.slice(preceding?.end ?? 0, item.index))) return [];
      const named = preceding?.act ??
        (actMentions.length === 1 ? actMentions[0].act : null);
      const matching = RULES.filter(({ act, article }) => article === number && (!named || act === named));
      if (matching.length <= 1) return matching;
      const topical = matching.filter((rule) => matchesTopic(rule, text));
      return topical.length === 1 ? topical : [];
    })
    : RULES.filter((rule) => matchesTopic(rule, text) &&
      (!actMentions.length || actMentions.some((named) => named.act === rule.act)));
  if (!rules.length) return null;
  return {
    kind: "public_rules",
    rules: [...new Set(rules)].slice(0, 5).map(({ act, article, title, summary, focus }) => {
      const [main, sub] = article.split("-");
      const section = "제" + main + "조" + (sub ? "의" + sub : "");
      const query = new URLSearchParams({ lsNm: act.name, joLnkStr: section, mode: "11", print: "print" });
      return {
        title: act.name + " " + section + " · " + title,
        summary: focus?.topic.test(text) ? focus.summary : summary,
        url: "https://www.law.go.kr/LSW/lsLinkProc.do?" + query,
      };
    }),
  };
}
