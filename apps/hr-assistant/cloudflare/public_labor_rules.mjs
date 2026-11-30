// Article summaries used only for ordinary public-law reference questions.
const LAW = "https://www.law.go.kr/법령/";
const RULES = [
  {
    act: "근로기준법", article: 17, title: "근로조건 명시",
    topic: /근로\s*계약(?:서|.{0,12}조건)|채용.{0,12}근로조건/u,
    summary: "근로계약을 체결하거나 조건을 변경할 때 임금, 소정근로시간, 휴일, 연차 유급휴가 등의 조건을 명시합니다. 법에서 정한 항목은 서면이나 전자문서로 교부합니다.",
  },
  {
    act: "근로기준법", article: 36, title: "퇴직 후 금품 청산",
    topic: /(?:퇴사|퇴직).{0,26}(?:임금|급여|청산|14일)|금품\s*청산/u,
    summary: "퇴직으로 지급 사유가 발생하면 임금 등 금품은 원칙적으로 발생일부터 14일 이내에 지급합니다. 특별한 사정이 있을 때에는 당사자 합의로 지급기일을 연장할 수 있습니다.",
  },
  {
    act: "근로기준법", article: 43, title: "임금 지급",
    topic: /임금\s*(?:지급|일)|급여\s*지급\s*(?:일|원칙)|매월.{0,12}(?:임금|급여)/u,
    summary: "임금은 원칙적으로 통화로 직접 근로자에게 전액 지급하고, 매월 한 번 이상 정해진 날짜에 지급합니다. 법령이나 단체협약 및 조문에서 정한 예외가 있습니다.",
  },
  {
    act: "근로기준법", article: 50, title: "근로시간",
    topic: /법정\s*근로\s*시간|주\s*40\s*시간|대기\s*시간|일\s*8\s*시간/u,
    summary: "해당 조항의 기준은 휴게시간을 제외해 하루 8시간, 한 주 40시간입니다. 근로시간을 산정할 때 사용자의 지휘·감독 아래 있는 대기시간 등은 근로시간에 포함됩니다.",
  },
  {
    act: "근로기준법", article: 54, title: "휴게시간",
    topic: /(?:법정\s*)?휴게\s*시간|4\s*시간.{0,10}쉬|일\s*8\s*시간.{0,10}쉬/u,
    summary: "근로시간이 4시간이면 30분 이상, 8시간이면 한 시간 이상의 휴게를 근로 도중에 부여합니다. 휴게시간은 근로자가 자유롭게 이용할 수 있습니다.",
  },
  {
    act: "근로기준법", article: 56, title: "연장·야간·휴일 근로 가산",
    topic: /(?:연장|야간|휴일).{0,10}(?:근로|수당|가산)|수당\s*지급\s*기준/u,
    summary: "연장근로와 밤 10시부터 다음 날 오전 6시까지의 야간근로는 통상임금에 각각 50% 이상을 가산합니다. 휴일근로는 8시간 이내 50%, 8시간 초과분 100% 이상을 가산합니다.",
  },
  {
    act: "근로기준법", article: 60, title: "연차 유급휴가",
    topic: /연차.{0,25}(?:유급|발생|부여|기준|개근|1년|미만)|유급\s*휴가|1\s*년.{0,28}연차/u,
    summary: "1년간 80% 이상 출근한 근로자에게 15일의 유급휴가를 부여합니다. 계속근로기간이 1년 미만이거나 1년간 출근율이 80% 미만인 경우에는 한 달을 개근할 때마다 하루를 부여합니다. 조문의 적용 요건과 예외도 함께 확인할 수 있습니다.",
  },
  {
    act: "채용절차의 공정화에 관한 법률", article: 11, title: "채용서류 반환",
    topic: /채용\s*서류.{0,20}(?:반환|돌려|폐기)|지원\s*서류.{0,14}(?:반환|돌려)/u,
    summary: "채용이 확정된 뒤 최종 채용자를 제외한 지원자가 반환을 청구하면, 구인자는 본인을 확인한 뒤 정해진 절차에 따라 반환합니다. 홈페이지·이메일 제출이나 구인자가 요구하지 않은 자발적 제출에는 반환 의무의 예외가 있습니다.",
  },
];

export function publicRuleAnswer(text) {
  if (/한전|한국전력|KEPCO|사규|사내\s*규정|(?:우리\s*)?회사\s*(?:내부\s*)?(?:규정|정책)/iu.test(text)) return null;
  const legal = /법령|근로기준법|채용절차법|채용절차의\s*공정화|법정|조문|제\s*\d{1,3}\s*조/u.test(text);
  if (!legal && !/기준|어떻게|얼마|언제|발생|부여|휴게|반환|청산/u.test(text)) return null;
  const article = text.match(/제\s*(\d{1,3})\s*조/u);
  const named = /채용절차법|채용절차의\s*공정화/u.test(text) ? "채용절차의 공정화에 관한 법률" :
    /근로기준법/u.test(text) ? "근로기준법" : "";
  const matches = RULES.filter((row) => (!named || row.act === named) &&
    (article ? row.article === Number(article[1]) : row.topic.test(text)));
  if (!matches.length) return null;
  return {
    kind: "public_rules",
    rules: matches.slice(0, 4).map(({ act, article, title, summary }) => ({
      title: act + " 제" + article + "조 · " + title,
      summary,
      url: LAW + encodeURIComponent(act.replace(/\s/g, "")) + "/제" + article + "조",
    })),
  };
}
