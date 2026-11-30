import { kepcoPublisherReference } from "./kepco_publisher.mjs";

const SCHOOL_BENEFITS = [
  { title: "고등학교 학자금 지원", school: "high", topic: /고등\s*학교|고교/u, label: "고등학교 재학" },
  { title: "대학교 학자금 대부", school: "university", topic: /대학교?|대학\s*학자금/u, label: "대학교 재학" },
];
const HEALTH = /건강\s*(?:검진|진단)/u;
const TUITION = /학자금/u;
const OTHER_PROGRAM = /경조|주택|주거|급식|피복|동호회|복지\s*포인트|후생\s*시설/u;
const POLICY = /한전|한국전력|KEPCO|법령|조문|규정|근거|기준|신청\s*(?:방법|서류)/iu;
const FORM = /신청서|문의서|초안|양식|(?:신청|요청)\s*(?:해\s*줘|하고\s*싶)/u;

export function isWelfareQuestion(text) {
  const subject = /복리\s*후생|복지/u.test(text) || TUITION.test(text) || HEALTH.test(text);
  return subject && !POLICY.test(text) && !FORM.test(text) &&
    /추천|내가|나에게|나한테|내\s*(?:복지|조건)|받을\s*수|뭐(?:가|\s*있)|알려|확인|보여/u.test(text);
}

export async function welfareRecommendations(env, account, text = "") {
  const row = await env.DB.prepare("SELECT content FROM team_personal_views WHERE owner=? AND kind='welfare_facts'")
    .bind(account).first();
  const facts = row ? JSON.parse(row.content) : {};
  const schoolQuestion = TUITION.test(text) || SCHOOL_BENEFITS.some((benefit) => benefit.topic.test(text));
  const requestedSchool = SCHOOL_BENEFITS.find((benefit) => benefit.topic.test(text));
  const healthQuestion = HEALTH.test(text);
  const specified = schoolQuestion || healthQuestion || OTHER_PROGRAM.test(text);
  const recommendations = [];
  const missing = [];
  if (facts.active === true) {
    if (schoolQuestion || !specified) {
      const school = SCHOOL_BENEFITS.find((benefit) => benefit.school === facts.child_school);
      if (facts.child_school == null || facts.child_enrolled == null) missing.push("자녀 학교 구분·재학 여부");
      if (facts.child_enrolled === true && school && (!requestedSchool || school === requestedSchool)) {
        recommendations.push({ title: school.title, reason: school.label });
      }
    }
    if (healthQuestion || !specified) recommendations.push({ title: "정기건강진단", reason: "재직 중" });
  } else if (facts.active == null) missing.push("재직 여부");

  const reply = recommendations.length
    ? recommendations.map(({ title }) => title).join(", ") + "부터 확인해 보세요."
    : missing.length
      ? "추천에 필요한 조건을 확인해 주세요."
      : "등록된 조건에서 확인할 수 있는 항목이 없습니다. 신청 대상과 접수 일정은 담당 부서에 문의해 주세요.";
  return {
    kind: "welfare_recommendations", text: reply, recommendations, missing,
    source: "D1_SYNTHETIC_WELFARE", links: kepcoPublisherReference("한전 복지 규정").links,
  };
}
