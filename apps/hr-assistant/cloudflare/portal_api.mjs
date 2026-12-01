import { certificatePdf, formWord, reportWord } from "./document_formats.mjs";
import { reportChoice, reportFields, reportMissing, validDate } from "./memo_draft.mjs";
import { publicFormItems, readInput } from "./team_demo.mjs";
import { isMailQuestion, mailSuggestion } from "./mail_portal.mjs";
import { isPublicLawRequest, publicRuleAnswer } from "./public_labor_rules.mjs";
import { kepcoPublisherReference } from "./kepco_publisher.mjs";
import { publishJob } from "./recruitment.mjs";
import { isWelfareQuestion, welfareRecommendations } from "./welfare.mjs";
import { allowanceInputs, leaveInputs } from "./manual_calculations.mjs";
import {
  LedgerCheck, commitLedgerApproval, effectSummary, evidenceFor, ledgerDate, ledgerQuote, ledgerTemplate, ledgerView, planLedger,
} from "./time_ledger.mjs";

const BASE = "/api/team-demo/";
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;
const BAD_TEXT = /[\x00-\x08\x0b-\x1f\x7f\uFFFE\uFFFF]|\b(?:AKIA[0-9A-Z]{16}|sk-[A-Za-z0-9_-]{20,})\b|\d{6}[- ]?\d{7}/u;
const DOCUMENT_CONTENT = "application/vnd.openxmlformats-officedocument.wordprocessingml.document";
const LABELS = { submitted: "접수", returned: "보완 요청", approved: "검토 승인", cancelled: "취소" };
const FORM_LOOKUP = /양식|서식|신청서|증명서|공고문|보고서|회의록|체크리스트|점검표/u;
const FIRST_DAY = [
  { key: "time", label: "출근 시간", pattern: /^(?:첫[ \t]*출근[ \t]*)?(?:출근[ \t]*)?시간[ \t]*[:：][ \t]*(.+)$/mu },
  { key: "place", label: "출근 장소", pattern: /^(?:첫[ \t]*출근[ \t]*)?(?:출근[ \t]*)?장소[ \t]*[:：][ \t]*(.+)$/mu },
  { key: "preparation", label: "준비 서류", pattern: /^준비[ \t]*서류[ \t]*[:：][ \t]*(.+)$/mu },
];
const PERSONAL_PATTERN = [
  ["지원서류 시연 접수", /지원서류.{0,12}(?:접수|목록|조회)|채용.{0,10}지원자.{0,10}(?:명단|조회)/u],
  ["인사발령 이력", /발령.{0,12}(?:이력|기록|현황|조회)/u],
  ["인사정보", /인사\s*정보.{0,10}(?:조회|확인|보여)|나의\s*인사/u],
  ["모바일 근태 기록", /모바일.{0,12}(?:출퇴근|근태)|앱.{0,8}출퇴근/u],
  ["출퇴근 기록", /출퇴근.{0,10}(?:기록|조회)|근태\s*(?:기록|조회)|근무\s*기록/u],
  ["개인 업무 일정", /(?:개인|내).{0,6}업무\s*일정|업무\s*캘린더/u],
  ["근무표", /근무표|근무\s*일정/u],
  ["출장 이력", /출장.{0,12}(?:이력|일정|상태|조회)/u],
  ["연차 잔여", /연차.{0,18}(?:잔여|남|조회|며칠)|(?:잔여|남은)\s*연차/u],
  ["급여 정산 내역", /급여.{0,8}정산|실수령액/u],
  ["급여명세서", /급여\s*명세서/u],
  ["연간 소득", /연간\s*소득|귀속(?:연도|년도).{0,10}소득|연도별\s*(?:급여|소득)/u],
  ["수당 지급내역", /수당.{0,16}(?:지급|이력|조회).{0,6}(?:내역|금액|조회)?/u],
  ["연말정산 서류", /연말\s*정산.{0,15}(?:서류|누락|증빙|조회)/u],
  ["교육 이수 현황", /교육.{0,15}(?:이수|현황|마감|조회)/u],
  ["4대 보험 가입 기록", /(?:사회보험|4대\s*보험).{0,15}(?:가입|기록|조회)/u],
  ["온보딩 체크리스트", /(?:온보딩|입사).{0,12}(?:현황|할\s*일|체크리스트(?:를)?\s*(?:보여|조회))/u],
  ["퇴사 업무 체크리스트", /(?:퇴사|퇴직).{0,15}(?:할\s*일|현황|체크리스트(?:를)?\s*(?:보여|조회))/u],
];
const MONTH_RECORDS = new Set(["급여명세서", "급여 정산 내역", "수당 지급내역", "출퇴근 기록", "모바일 근태 기록", "근무표"]);
const DAILY_RECORDS = new Set(["출퇴근 기록", "모바일 근태 기록", "근무표"]);
let blueprint;

async function catalog(request, env) {
  if (!blueprint) {
    const response = await env.ASSETS.fetch(new Request(new URL("/__private/team-work-catalog.json", request.url)));
    if (!response.ok) throw new Error("Portal catalog unavailable");
    blueprint = await response.json();
  }
  return blueprint;
}

async function identity(env, username) {
  return env.DB.prepare("SELECT author, department, employee_id FROM team_work_profiles WHERE username=?")
    .bind(username).first();
}

function clean(value, max) {
  if (typeof value !== "string") return null;
  const text = value.trim();
  return text.length <= max && !BAD_TEXT.test(text.replace(/\r?\n|\t/g, "")) ? text : null;
}

function requestedRecordPeriod(record, kind, text) {
  if (kind === "연간 소득") {
    const year = text.match(/\b(20\d{2})(?!\d)/u)?.[1];
    return year ? { ...record, rows: record.rows.filter(([value]) => String(value) === year) } : record;
  }
  if (!MONTH_RECORDS.has(kind)) return record;
  const day = DAILY_RECORDS.has(kind) ? ledgerDate(text) : null;
  if (day) return { ...record, title: record.title + " · " + day, rows: record.rows.filter(([value]) => value === day) };
  const date = text.match(/\b(20\d{2})\s*(?:[-./]|년\s*)(0?[1-9]|1[0-2])(?!\d)/u);
  if (!date) return record;
  const month = date[1] + "-" + date[2].padStart(2, "0");
  return { ...record, title: record.title + " · " + month,
    rows: record.rows.filter(([value]) => typeof value === "string" && value.startsWith(month)) };
}

function workTemplate(forward, key) {
  return typeof key === "string" && Object.hasOwn(forward.forms, key) ? forward.forms[key] : null;
}

function permitted(template, account) {
  return !template.staff_only || account.role === "hr_staff";
}

function reportType(forward, key) {
  return typeof key === "string" && Object.hasOwn(forward.reports, key) ? forward.reports[key] : null;
}

function extractedFields(fields, text) {
  const lines = text.split(/\r?\n/);
  const index = new Map(fields.map((field) => [field.label.replace(/\s/g, ""), field.key]));
  const output = {};
  for (const line of lines) {
    const match = line.match(/^(.{1,50}?)\s*[:：]\s*(.+)$/u);
    if (!match) continue;
    const key = index.get(match[1].replace(/\s/g, ""));
    if (key) output[key] = match[2].trim();
  }
  return output;
}

function chooseForm(forward, text) {
  const intent = /작성|만들|신청|양식|초안|발급/u.test(text);
  if (!intent) return null;
  const compact = text.replace(/\s/g, "");
  const titleMatch = Object.entries(forward.forms).find(([, spec]) => compact.includes(spec.title.replace(/\s/g, "")));
  if (titleMatch) return titleMatch[0];
  if (/복지.{0,9}(?:신청|요청)/u.test(text)) return "benefit_request";
  if (/인수인계.{0,8}(?:서|작성)/u.test(text)) return "handover";
  for (const task of forward.tasks) {
    try {
      if (new RegExp(task.pattern, "iu").test(text)) return task.key;
    } catch {
      // Python-only patterns still have their exact form titles in the catalog.
    }
  }
  return null;
}

function validateForm(spec, provided) {
  const fields = {};
  const issues = [];
  if (!provided || typeof provided !== "object" || Array.isArray(provided)) return { fields, issues: ["양식 입력값"] };
  for (const field of spec.fields) {
    const raw = provided[field.key];
    if ((raw === undefined || raw === "") && !field.required) continue;
    const item = clean(raw, field.kind === "multiline" ? 1800 : 240);
    if (!item ||
        (field.kind === "date" && !validDate(item)) ||
        (field.kind === "time" && !/^([0-1]\d|2[0-3]):[0-5]\d$/.test(item)) ||
        (field.kind === "number" && !/^\d{1,10}$/.test(item)) ||
        (field.kind === "tel" && !/^010-0000-\d{4}$/.test(item))) {
      issues.push(field.label);
      continue;
    }
    fields[field.key] = item;
  }
  if (fields.start && fields.end && fields.start > fields.end) issues.push("시작일과 종료일 순서");
  return { fields, issues };
}

function reportValues(spec, raw, profile) {
  const values = {};
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) return null;
  for (const field of [...spec.details, ...spec.sections, { key: "review" }]) {
    if (field.key === "author" || field.key === "department") {
      values[field.key] = profile[field.key];
      continue;
    }
    const text = clean(raw[field.key] ?? "", 6000);
    if (text === null) return null;
    values[field.key] = text;
  }
  return Object.values(values).reduce((length, value) => length + value.length, 0) <= 10000 ? values : null;
}

function byTemplate(forward, key, profile, text) {
  const spec = forward.forms[key];
  const values = extractedFields(spec.fields, text);
  if (ledgerTemplate(key) && !values.day) {
    const day = ledgerDate(text);
    if (day) values.day = day;
  }
  if (key === "allowance_request" && validDate(values.day) && !values.evidence) values.evidence = evidenceFor(values.day);
  if (spec.fields.some((field) => field.key === "department") && !values.department && key !== "transfer") {
    values.department = profile.department;
  }
  return { kind: "form", template: key, specification: spec, values, author: profile.author, department: profile.department };
}

function attachment(content, filename, media) {
  return new Response(content, { headers: {
    "Content-Type": media, "Content-Disposition": 'attachment; filename="' + filename + '"',
    "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
  } });
}

async function publisherForms(env, text) {
  const all = await publicFormItems(env);
  const terms = text.normalize("NFKC").toLowerCase()
    .replace(/주간\s*회의/gu, "주간")
    .replace(/원본|공식|게시기관|게시처|목록|리스트|전부|전체|보여|다운로드|내려받기?|확인해|조회해|찾아|링크|주세요|줘|양식|서식/gu, " ")
    .split(/[^\p{L}\p{N}]+/u)
    .map((word) => word.replace(/(?:을|를|의)$/u, ""))
    .filter((word) => word.length > 1);
  const matches = terms.length ? all.filter((item) => {
    const title = item.title.normalize("NFKC").toLowerCase().replace(/[^\p{L}\p{N}]/gu, "");
    return terms.every((word) => title.includes(word));
  }) : all;
  return { kind: "form_sources", items: matches.length ? matches : all };
}

async function onboardingPreview(env, current, text, hireNumber, json, problem) {
  if (current.role !== "hr_staff") return problem(403, "입사 안내에는 인사담당자 권한이 필요합니다.");
  const provided = Object.fromEntries(FIRST_DAY.map(({ key, pattern }) => [key, clean(text.match(pattern)?.[1] ?? "", 240)]));
  if (Object.values(provided).some((value) => value === null)) return problem(422, "첫 출근 안내 내용을 확인해 주세요.");
  const { results } = await env.DB.prepare(
    "SELECT hire_number, name, department, starts_on FROM team_onboarding_previews ORDER BY starts_on,hire_number LIMIT 20",
  ).all();
  const selected = results.find((row) => hireNumber === row.hire_number ||
    (hireNumber === undefined && (text.includes(row.hire_number) || text.includes(row.name))));
  if (hireNumber !== undefined && !selected) return problem(404, "등록된 시연 입사자를 다시 골라 주세요.");
  if (!selected && !Object.values(provided).some(Boolean)) {
    return json({ kind: "onboarding_choices", choices: results });
  }
  let mail = null;
  if (selected) {
    mail = await env.DB.prepare("SELECT subject, body, recipient FROM team_onboarding_previews WHERE hire_number=?")
      .bind(selected.hire_number).first();
    if (!mail) return problem(404, "등록된 시연 입사자를 다시 골라 주세요.");
  }
  const persisted = mail?.body.match(/^시간\s+(.+)\n장소\s+(.+)\n준비 서류\s+(.+)$/mu) ?? [];
  const values = Object.fromEntries(FIRST_DAY.map(({ key }, index) => [key, provided[key] || persisted[index + 1] || ""]));
  const missing = FIRST_DAY.filter(({ key }) => !values[key] || /^(?:미정|미입력|미기재|확인 필요)$/u.test(values[key]));
  const body = mail?.body.replace(/^시간\s+.+\n장소\s+.+\n준비 서류\s+.+$/mu,
    () => `시간 ${values.time}\n장소 ${values.place}\n준비 서류 ${values.preparation}`) ?? "";
  return json({
    kind: "onboarding_preview", choice: selected?.hire_number, name: selected?.name,
    fields: FIRST_DAY.map(({ key, label }) => ({ key, label })),
    missing: missing.map(({ label }) => label), values,
    choices: !selected && !missing.length ? results : [],
    recipient: mail?.recipient, subject: mail?.subject, body: missing.length ? "" : body, sent: 0,
  });
}

async function assistant(request, env, current, forward, profile, json, problem, findCorporateSources) {
  const input = await readInput(request, 26000);
  const text = clean(input?.text, 6000);
  if (text === null || (!text && !input.profile && !input.template)) return problem(422, "양식 이름이나 회의 메모를 입력해 주세요.");
  if (input.template !== undefined) {
    const spec = workTemplate(forward, input.template);
    if (!spec) return problem(404, "시연 양식을 찾지 못했어요.");
    if (!permitted(spec, current)) return problem(403, "인사담당자 권한이 필요합니다.");
    return json(byTemplate(forward, input.template, profile, text));
  }
  if (isMailQuestion(text) && !/첫\s*출근|입사\s*안내|온보딩/u.test(text)) {
    return json(mailSuggestion(env, text, input.mail_context));
  }
  if (input.hire_number !== undefined || /첫\s*출근\s*안내|입사\s*안내\s*(?:메일|이메일)|온보딩\s*(?:메일|이메일)/u.test(text)) {
    return onboardingPreview(env, current, text, input.hire_number, json, problem);
  }
  if (FORM_LOOKUP.test(text) && /원본|게시기관|게시처|공식\s*(?:양식|서식)/u.test(text) &&
      !/(?:작성|만들|채워|기입|채우)/u.test(text) &&
      /목록|보여|조회|다운로드|내려받|확인|찾아|링크|(?:원본|양식|서식)\s*(?:을?\s*줘|주세요)?[.!?]*$/u.test(text)) {
    const result = await publisherForms(env, text);
    const report = reportChoice(text);
    const reportSpec = reportType(forward, report);
    if (reportSpec) {
      result.word_template = { profile: report, title: reportSpec.title };
    } else {
      const template = chooseForm(forward, text);
      const spec = workTemplate(forward, template);
      if (spec && permitted(spec, current)) result.word_template = { template, title: spec.title };
    }
    return json(result);
  }
  if (/승인\s*수당\s*원장|수당\s*(?:조정|반영)\s*내역/u.test(text)) {
    return json({ kind: "record", record: await ledgerView(env, current.username, "승인 수당 원장") });
  }
  const calcRequest = /(?:수당.{0,14}(?:계산|검증|산정|얼마)|(?:계산|검증|산정).{0,14}수당)/u.test(text);
  const date = calcRequest ? ledgerDate(text) : null;
  const calcRule = /계산\s*(?:법|기준|방법|공식|근거)|(?:법령|법적|법정)\s*(?:근거|기준)/u.test(text);
  const isReport = input.profile || /(?:보고서|회의록).{0,12}(?:작성|만들)/u.test(text);
  if (!isReport && !calcRule) {
    const leave = leaveInputs(text);
    if (leave) return json(leave);
    if (calcRequest && (!date || /시급|직접\s*입력/u.test(text))) return json(allowanceInputs(text));
  }
  if (!isReport && date) {
    try {
      return json(await ledgerQuote(env, current.username, date));
    } catch (error) {
      if (error instanceof LedgerCheck) return json({ kind: "message", text: error.message });
      throw error;
    }
  }
  if (/보고서.{0,16}(?:작성|만들)/u.test(text) && text.length < 35 && !input.profile && !reportChoice(text)) {
    return json({ kind: "report_choices", text: "작성할 보고서 종류를 골라 주세요. 메모를 함께 보내면 내용을 채웁니다." });
  }
  const type = input.profile ?? reportChoice(text);
  if (type) {
    const spec = reportType(forward, type);
    if (!spec) return problem(404, "지원하는 회의 양식을 선택해 주세요.");
    const values = reportFields(spec, text, profile);
    return json({ kind: "report", profile: type, specification: spec, values, missing: reportMissing(spec, values) });
  }
  const publicLaw = publicRuleAnswer(text);
  if (publicLaw && isPublicLawRequest(text)) return json(publicLaw);
  const companyLaw = /한전|한국전력|KEPCO/iu.test(text) ? publicRuleAnswer(text, { companyBaseline: true }) : null;
  const kepco = kepcoPublisherReference(text, Boolean(companyLaw));
  if (kepco) {
    if (kepco.catalog) return json(kepco);
    const sources = await findCorporateSources(text);
    if (!sources.length) return json({ ...kepco, statute_rules: companyLaw?.rules ?? [] });
    return json({ kind: "kepco_sources", sources: sources.slice(0, 3).map((source) => ({
      title: source.title, section: source.section, excerpt: source.text.slice(0, 380),
      original_url: source.original_url,
    })) });
  }
  if (isWelfareQuestion(text)) return json(await welfareRecommendations(env, current.username, text));
  const key = chooseForm(forward, text);
  if (key) {
    const spec = workTemplate(forward, key);
    if (!permitted(spec, current)) return problem(403, "인사담당자 권한이 필요합니다.");
    return json(byTemplate(forward, key, profile, text));
  }
  const found = PERSONAL_PATTERN.find(([, pattern]) => pattern.test(text));
  if (found) {
    if (found[0] === "지원서류 시연 접수" && current.role !== "hr_staff") return problem(403, "인사담당자 권한이 필요합니다.");
    const row = await env.DB.prepare("SELECT content FROM team_personal_views WHERE owner=? AND kind=?")
      .bind(current.username, found[0]).first();
    if (row) {
      const record = await ledgerView(env, current.username, found[0], JSON.parse(row.content));
      return json({ kind: "record", record: requestedRecordPeriod(record, found[0], text) });
    }
  }
  if (publicLaw) return json(publicLaw);
  if (/제\s*\d{1,3}\s*조/u.test(text)) {
    return json({ kind: "message", text: "찾으시는 법률 이름과 조문 번호를 함께 알려 주세요. 예시 근로기준법 제60조" });
  }
  if (/규정|지급\s*기준|근거|조문|법정|대상\s*조건/u.test(text)) {
    return json({ kind: "message", text: "이 질문은 회사 규정 근거 확인이 필요합니다. 팀판에서 한전 근거 데이터 연결을 확인해 주세요." });
  }
  return json({ kind: "message", text: "회의 메모, 작성할 양식 이름 또는 조회할 업무를 알려 주세요." });
}

function itemView(row, forward) {
  const template = forward.forms[row.template];
  const { __ledger, ...values } = JSON.parse(row.values_json);
  return {
    id: row.id, template: row.template, title: template.title, status: row.status, status_label: LABELS[row.status],
    review_step: row.review_step, next_reviewer: template.reviewers[row.review_step] ?? null,
    revision: row.revision, note: row.note, values,
    display_fields: template.fields.filter((field) => values[field.key]).map((field) => [field.label, values[field.key]]),
    certificate_ready: template.is_certificate && row.status === "approved",
    ledger_summary: effectSummary(__ledger),
  };
}

async function listItems(env, current, forward, reviewing, json) {
  const sql = reviewing ?
    "SELECT * FROM team_work_items WHERE owner<>? AND status='submitted' ORDER BY updated DESC LIMIT 50" :
    "SELECT * FROM team_work_items WHERE owner=? ORDER BY updated DESC LIMIT 50";
  const result = await env.DB.prepare(sql).bind(current.username).all();
  return json({ items: result.results.filter((row) => workTemplate(forward, row.template)).map((row) => itemView(row, forward)) });
}

async function writeItem(request, env, current, forward, now, json, problem) {
  const input = await readInput(request, 26000);
  const id = input?.id;
  const spec = workTemplate(forward, input?.template);
  if (!spec || !spec.reviewers.length || typeof id !== "string" || !UUID.test(id) || input.confirmed !== true) {
    return problem(422, "작성 내용을 확인하고 접수 가능한 양식을 선택해 주세요.");
  }
  if (!permitted(spec, current)) return problem(403, "인사담당자 권한이 필요합니다.");
  const { fields, issues } = validateForm(spec, input.values);
  if (issues.length) return problem(422, "확인할 항목 · " + issues.join(", "));
  const previous = await env.DB.prepare("SELECT * FROM team_work_items WHERE id=? AND owner=?").bind(id, current.username).first();
  if (previous) {
    if (previous.template !== input.template) return problem(409, "같은 문서 번호의 양식을 확인해 주세요.");
    if (previous.status === "submitted" && JSON.stringify(itemView(previous, forward).values) === JSON.stringify(fields)) {
      return json(itemView(previous, forward), 200);
    }
    if (previous.status !== "returned" || previous.revision !== input.revision) {
      return problem(409, "최근 신청 상태를 다시 확인해 주세요.");
    }
  }
  let ledger;
  if (ledgerTemplate(input.template)) {
    try {
      ledger = await planLedger(env, current.username, input.template, fields);
    } catch (error) {
      if (error instanceof LedgerCheck) return problem(422, error.message);
      throw error;
    }
  }
  const values = JSON.stringify({ ...fields, ...(ledger ? { __ledger: ledger } : {}) });
  if (previous) {
    const saved = await env.DB.prepare(
      "UPDATE team_work_items SET values_json=?,status='submitted',review_step=0,revision=revision+1,note='',updated=? " +
      "WHERE owner=? AND id=? AND revision=? AND status='returned' RETURNING *",
    ).bind(values, now, current.username, id, previous.revision).first();
    return saved ? json(itemView(saved, forward)) : problem(409, "신청 상태가 변경됐어요. 다시 확인해 주세요.");
  }
  const saved = await env.DB.prepare(
    "INSERT OR IGNORE INTO team_work_items(id,owner,template,values_json,status,created,updated) " +
    "VALUES (?,?,?,?,'submitted',?,?) RETURNING *",
  ).bind(id, current.username, input.template, values, now, now).first();
  return saved ? json(itemView(saved, forward), 201) : problem(409, "같은 문서가 먼저 처리됐어요. 목록을 다시 확인해 주세요.");
}

async function reviewItem(request, env, current, forward, now, id, json, problem) {
  if (current.role !== "hr_staff") return problem(403, "인사담당자 권한이 필요합니다.");
  const input = await readInput(request);
  const note = clean(input?.note ?? "", 400);
  if (!input || input.confirmed !== true || !Number.isSafeInteger(input.revision) ||
      !["approve", "return"].includes(input.action) || note === null || (input.action === "return" && !note)) {
    return problem(422, "검토 결정과 보완 사유를 확인해 주세요.");
  }
  const previous = await env.DB.prepare("SELECT * FROM team_work_items WHERE id=? AND owner<>?")
    .bind(id, current.username).first();
  if (!previous) return problem(404, "검토할 문서를 찾지 못했어요.");
  if (previous.revision !== input.revision || previous.status !== "submitted") {
    return problem(409, "신청 상태가 변경됐어요. 목록을 다시 확인해 주세요.");
  }
  const spec = workTemplate(forward, previous.template);
  const step = input.action === "return" ? previous.review_step : previous.review_step + 1;
  const status = input.action === "return" ? "returned" : step >= spec.reviewers.length ? "approved" : "submitted";
  if (status === "approved" && ledgerTemplate(previous.template)) {
    const effect = JSON.parse(previous.values_json).__ledger;
    if (!effect) return problem(409, "반영 근거가 없는 신청입니다. 보완 요청 후 다시 제출해 주세요.");
    const posted = await commitLedgerApproval(env, previous, effect, current.username, step, note, now);
    return posted ? json(itemView(posted, forward)) :
      problem(409, "원장 기록이 달라졌거나 이미 반영된 날짜입니다. 보완 요청 후 다시 확인해 주세요.");
  }
  const updated = await env.DB.prepare(
    "UPDATE team_work_items SET status=?,review_step=?,revision=revision+1,reviewer=?,note=?,updated=? " +
    "WHERE id=? AND owner<>? AND revision=? AND status='submitted' RETURNING *",
  ).bind(status, step, current.username, note, now, id, current.username, previous.revision).first();
  return updated ? json(itemView(updated, forward)) : problem(409, "다른 검토가 먼저 처리됐어요.");
}

async function itemDownload(request, env, current, forward, id, problem) {
  const row = await env.DB.prepare("SELECT * FROM team_work_items WHERE id=? AND owner=?")
    .bind(id, current.username).first();
  const spec = workTemplate(forward, row?.template);
  if (!row || !spec || !permitted(spec, current)) return problem(404, "본인 문서를 찾지 못했어요.");
  const profile = await identity(env, row.owner);
  const view = itemView(row, forward);
  if (new URL(request.url).searchParams.get("format") === "pdf") {
    if (!view.certificate_ready || !profile) return problem(409, "승인된 시연 증명서를 확인해 주세요.");
    const pairs = ["성명 " + profile.author, "소속 " + profile.department, "시연 사번 " + profile.employee_id,
      ...spec.fields.filter((field) => view.values[field.key]).map((field) => field.label + " " + view.values[field.key].slice(0, 65))];
    return attachment(certificatePdf(spec.title.replace(" 신청서", ""), pairs), row.template + ".pdf", "application/pdf");
  }
  return attachment(formWord(spec, view.values, profile, view.status_label), row.template + ".docx", DOCUMENT_CONTENT);
}

export async function portalApi(request, env, current, now, path, json, problem, findCorporateSources) {
  const route = path.startsWith(BASE) ? path.slice(BASE.length) : "";
  if (route === "welfare-recommendations" && request.method === "GET") {
    return json(await welfareRecommendations(env, current.username));
  }
  if (!["catalog", "assistant", "documents", "work-items", "review-queue", "recruitment/publish"].includes(route) && !route.startsWith("work-items/")) return null;
  const method = request.method;
  const forward = await catalog(request, env);
  if (method === "GET" && route === "catalog") {
    return json({
      domains: forward.domains, reports: Object.entries(forward.reports).map(([key, spec]) => ({ key, title: spec.title })),
      forms: Object.entries(forward.forms).filter(([, spec]) => permitted(spec, current))
        .map(([key, spec]) => ({ key, title: spec.title, domain: spec.domain })),
    });
  }
  if (method === "GET" && route === "work-items") return listItems(env, current, forward, false, json);
  if (method === "GET" && route === "review-queue") {
    return current.role === "hr_staff" ? listItems(env, current, forward, true, json) : problem(403, "인사담당자 권한이 필요합니다.");
  }
  if (method === "POST" && route === "work-items") return writeItem(request, env, current, forward, now, json, problem);
  if (method === "POST" && route === "recruitment/publish") {
    if (current.role !== "hr_staff") return problem(403, "인사담당자 권한이 필요합니다.");
    const input = await readInput(request, 26000);
    if (input?.confirmed !== true) return problem(422, "시연 공고 내용과 접수 시작을 확인해 주세요.");
    const { fields, issues } = validateForm(forward.forms.job_post, input.values);
    if (issues.length) return problem(422, "확인할 항목 · " + issues.join(", "));
    return publishJob(env, current.username, fields, now, json, problem);
  }
  const item = route.match(/^work-items\/([0-9a-f-]{36})\/(review|download)$/u);
  if (item && UUID.test(item[1])) {
    if (method === "POST" && item[2] === "review") return reviewItem(request, env, current, forward, now, item[1], json, problem);
    if (method === "GET" && item[2] === "download") return itemDownload(request, env, current, forward, item[1], problem);
  }
  const profile = await identity(env, current.username);
  if (!profile) return problem(503, "시연 계정의 작성자와 소속을 확인해 주세요.");
  if (method === "POST" && route === "assistant") return assistant(request, env, current, forward, profile, json, problem, findCorporateSources);
  if (method === "POST" && route === "documents") {
    const input = await readInput(request, 35000);
    const spec = reportType(forward, input?.profile);
    if (spec) {
      if (input.blank === true) {
        const values = reportValues(spec, {}, profile);
        return attachment(reportWord(spec, values, { blank: true }), input.profile + "-template.docx", DOCUMENT_CONTENT);
      }
      const values = reportValues(spec, input.values, profile);
      if (!values) return problem(422, "보고서 입력을 확인해 주세요.");
      const missing = reportMissing(spec, values);
      if (missing.length) return problem(422, "확인할 항목 · " + missing.join(", "));
      return attachment(reportWord(spec, values), input.profile + ".docx", DOCUMENT_CONTENT);
    }
    const form = workTemplate(forward, input?.template);
    if (!form) return problem(404, "양식을 찾지 못했어요.");
    if (!permitted(form, current)) return problem(403, "인사담당자 권한이 필요합니다.");
    if (input.blank === true) {
      return attachment(formWord(form, {}, profile, "작성용 양식"), input.template + "-template.docx", DOCUMENT_CONTENT);
    }
    const { fields, issues } = validateForm(form, input.values);
    if (issues.length) return problem(422, "확인할 항목 · " + issues.join(", "));
    return attachment(formWord(form, fields, profile, "작성"), input.template + ".docx", DOCUMENT_CONTENT);
  }
  return problem(405, "실행할 업무와 요청 방식을 확인해 주세요.");
}
