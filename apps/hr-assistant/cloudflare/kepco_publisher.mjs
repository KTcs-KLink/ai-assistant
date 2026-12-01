const BOARD = "https://www.kepco.co.kr/home/disclosure/regulations/internalrule/boardList.do";

const DOCUMENTS = [
  "5직급관리규정", "6직급관리규정", "감사규정 시행지침", "감사인 법률지원에 관한 지침",
  "개인정보보호 업무처리지침", "계약업무처리기준", "공익신고 처리 및 신고자 보호 등에 관한 운영지침",
  "공정거래 업무 지침", "기술정보관리지침", "내부회계관리규정", "노사협의회규정", "단시간근로자 운영지침",
  "물자관리규정", "법무규정", "별정직관리규정", "복지업무 실무지침", "비정규직관리규정", "상임임원 복무규정",
  "성희롱 성폭력 예방지침", "안전경영관리규정", "안전보건관리규정", "안전보건관리규정 제1차 개정",
  "안전사고에 관한 임원 문책규정", "연봉 및 복리후생관리규정", "연봉 및 복리후생관리규정 시행세칙",
  "인사관리규정", "인사관리지침", "임원 직무청렴계약 운영규정", "임원추천위원회 운영규정", "임직원 겸직 관련 행동기준",
  "전기안전관리규정", "직원의 업무관련범죄 고소고발지침", "징계양정 요구에 관한 지침", "총무규정",
  "출자회사 운영규정", "취업관리시행세칙", "취업규칙", "한전 임직원 행동강령", "한전 임직원 행동지침",
  "한전사회봉사단 운영지침", "혁신활동 운영규정",
];

const TOPICS = [
  [/채용|입사|인사발령|전보|승진|퇴직|퇴사/u, ["인사관리규정", "인사관리지침"]],
  [/출퇴근|근태|근무|근로\s*시간|휴가|연차|휴직|복직|병가|임신|출산|난임|육아|가족\s*돌봄/u, ["취업규칙", "취업관리시행세칙"]],
  [/연봉|급여|임금|수당|복리후생|복지|경조|학자금/u, ["연봉 및 복리후생관리규정", "연봉 및 복리후생관리규정 시행세칙", "복지업무 실무지침"]],
  [/기간제|비정규직|단시간/u, ["비정규직관리규정", "단시간근로자 운영지침"]],
  [/징계|겸직|청렴/u, ["징계양정 요구에 관한 지침", "임직원 겸직 관련 행동기준", "한전 임직원 행동강령"]],
  [/성희롱|성폭력/u, ["성희롱 성폭력 예방지침"]],
  [/안전|산재|산업재해/u, ["안전보건관리규정", "안전경영관리규정"]],
  [/노사|협의회/u, ["노사협의회규정"]],
];

function compact(value) {
  return value.normalize("NFKC").toLowerCase().replace(/[^\p{L}\p{N}]/gu, "");
}

function publisherLinks(titles) {
  return titles.map((title) => ({ title, url: BOARD + "?" + new URLSearchParams({ s_word: title, s_field: "ALL" }) }));
}

export function kepcoPublisherReference(text, hasStatute = false) {
  if (!/한전|한국전력|KEPCO/iu.test(text)) return null;
  const query = compact(text);
  const exact = DOCUMENTS.filter((title) => query.includes(compact(title))).sort((a, b) => b.length - a.length);
  const catalog = /(?:한전|한국전력(?:공사)?|KEPCO)(?:의)?(?:공개|전체)?(?:인사)?(?:사규|규정|원문)(?:원문)?(?:42건)?(?:전체)?(?:목록|리스트|전부|모두|42건)/iu;
  if (!exact.length && catalog.test(query)) {
    return { kind: "kepco_publisher_links", catalog: true, links: publisherLinks(DOCUMENTS), publisher_url: BOARD };
  }
  if (!exact.length && !hasStatute && !/규정|사규|규칙|지침|세칙|원문|기준|근거|절차/u.test(text)) return null;
  const titles = exact.length ? exact : TOPICS.filter(([pattern]) => pattern.test(text)).flatMap(([, documents]) => documents);
  const links = publisherLinks([...new Set(titles)].slice(0, 4));
  return { kind: "kepco_publisher_links", links, publisher_url: BOARD };
}
