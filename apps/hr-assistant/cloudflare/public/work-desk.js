import { readPhoto, validatePhoto } from "./desk-ocr.js";

const base = "/api/team-demo/";
const el = (id) => document.getElementById(id);
let accountRole = "reference";
let portalCatalog;
let photo;
let reportTarget;
let latestInquiry;
let context = 0;

function put(parent, tag, value) {
  const node = document.createElement(tag);
  node.textContent = value;
  parent.append(node);
  return node;
}

function button(parent, label, run) {
  const node = put(parent, "button", label);
  node.type = "button";
  node.addEventListener("click", async () => {
    node.disabled = true;
    const status = parent.closest("[data-team-output]")?.querySelector("[data-team-status]") ?? el("message");
    if (status) status.textContent = "";
    try {
      await run();
    } catch (error) {
      if (status) status.textContent = error.message;
    } finally {
      node.disabled = false;
    }
  });
  return node;
}

async function call(path, method = "GET", data) {
  const options = { method, credentials: "same-origin", cache: "no-store" };
  if (data !== undefined) {
    options.headers = { "Content-Type": "application/json" };
    options.body = JSON.stringify(data);
  }
  const response = await fetch(base + path, options);
  if (!response.ok) {
    const result = await response.json().catch(() => ({}));
    throw new Error(result.detail ?? "문서 기능에 연결하지 못했어요.");
  }
  return response;
}

async function json(path, method, data) {
  return (await call(path, method, data)).json();
}

async function saveWord(payload, title) {
  const response = await call("documents", "POST", payload);
  const url = URL.createObjectURL(await response.blob());
  const anchor = document.createElement("a");
  anchor.download = title + ".docx";
  anchor.href = url;
  anchor.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function fieldControl(parent, field, value, readOnly) {
  const label = put(parent, "label", "");
  put(label, "span", field.label + (field.required ? " *" : ""));
  const control = document.createElement(field.kind === "multiline" ? "textarea" : "input");
  if (control.tagName === "INPUT") {
    control.type = ["date", "number", "time", "tel"].includes(field.kind) ? field.kind : "text";
  } else {
    control.rows = 3;
  }
  control.value = value ?? "";
  control.readOnly = readOnly;
  control.name = field.key;
  label.append(control);
  return control;
}

function table(parent, data) {
  put(parent, "h3", data.title);
  if (!data.rows.length) {
    put(parent, "p", "조회된 시연 기록이 없습니다.");
    return;
  }
  const slot = put(parent, "div", "");
  slot.className = "desk-table";
  const domTable = put(slot, "table", "");
  const headings = put(put(domTable, "thead", ""), "tr", "");
  for (const label of data.columns) {
    put(headings, "th", label).scope = "col";
  }
  const body = put(domTable, "tbody", "");
  for (const values of data.rows) {
    const row = put(body, "tr", "");
    for (const value of values) {
      put(row, "td", value === null ? "미기재" : typeof value === "boolean" ? (value ? "예" : "아니요") : String(value));
    }
  }
}

function onboardingChoices(area, entries, followup, draft = "첫 출근 안내") {
  put(area, "p", "안내할 시연 입사자를 골라 주세요.");
  const choices = put(area, "div", "");
  choices.className = "action-line";
  for (const entry of entries) {
    button(choices, entry.name + " · " + entry.starts_on,
      () => followup(draft, { hire_number: entry.hire_number }));
  }
}

function drawAllowance(area, quote, followup) {
  put(area, "p", "시연 통상시급 " + quote.hourly_krw.toLocaleString("ko-KR") + "원");
  table(area, {
    title: quote.day + " 수당 참고액",
    columns: ["구분", "확인 시간(분)", "참고액(원)"],
    rows: quote.amounts.map((row) => [row.kind, row.minutes ?? "확인 필요", row.amount_krw ?? "산정 대기"]),
  });
  const link = put(area, "a", "근로기준법 제56조");
  link.href = quote.source_url;
  link.target = "_blank";
  link.rel = "noreferrer";
  const actions = put(area, "div", "");
  actions.className = "action-line";
  for (const row of quote.amounts.filter((item) => item.minutes > 0)) {
    button(actions, row.kind + " 수당 신청서", () => followup(
      [quote.day, "근무 구분: " + row.kind, "신청 시간(분): " + row.minutes, "증빙 문서 번호: " + quote.evidence].join("\n"),
      { template: "allowance_request" },
    ));
  }
}

function drawManualAllowance(area, values) {
  put(area, "h3", "통상시급 직접 입력");
  put(area, "p", "시급과 근무시간을 확인해 주세요. 등록된 근태로 계산하려면 날짜와 함께 ‘수당 계산’을 입력하세요.");
  const fields = put(area, "div", "");
  fields.className = "desk-fields";
  const wage = fieldControl(fields, { key: "wage", label: "통상시급(원)", required: true }, values.wage, false);
  wage.inputMode = "decimal";
  const kindLabel = put(fields, "label", "");
  put(kindLabel, "span", "근무 구분 *");
  const kind = document.createElement("select");
  kind.append(new Option("구분을 선택해 주세요", ""), new Option("평일", "workday"), new Option("휴일", "holiday"));
  kind.value = values.kind;
  kindLabel.append(kind);
  const times = [["actual", "실근무(분)"], ["overtime", "인정 연장(분)"], ["night", "야간(분)"]];
  const controls = times.map(([key, label]) => {
    const control = fieldControl(fields, { key, label, kind: "number", required: true }, values[key], false);
    control.min = "0";
    control.max = "1440";
    return control;
  });
  const updateOvertime = () => { controls[1].disabled = kind.value === "holiday"; };
  kind.addEventListener("change", updateOvertime);
  updateOvertime();
  put(fields, "p", "인정 연장이나 야간 근무가 없으면 0을 입력하세요. 휴일은 실근무 시간으로 구간을 계산합니다.");
  const resultArea = put(area, "div", "");
  resultArea.setAttribute("aria-live", "polite");
  fields.addEventListener("input", () => resultArea.replaceChildren());
  button(area, "통상시급·근무시간 확인 후 계산", async () => {
    resultArea.replaceChildren();
    const [actual, overtime, night] = controls.map((control) => control.valueAsNumber);
    const result = await json("work-allowance", "POST", {
      wage: wage.value.trim().replaceAll(",", ""), kind: kind.value, actual,
      overtime: kind.value === "holiday" ? 0 : overtime, night, verified: true,
    });
    put(resultArea, "strong", "수당 참고액 " + result.reference_total_krw.toLocaleString("ko-KR") + "원");
    const link = put(put(resultArea, "p", ""), "a", "근로기준법 제56조");
    link.href = result.source_url;
    link.target = "_blank";
    link.rel = "noreferrer";
  });
}

function drawManualLeave(area, values) {
  put(area, "h3", "연차 잔여시간 직접 계산");
  put(area, "p", "부여분 한 건의 부여일수와 사용시간을 입력하세요. 30분 단위로 계산합니다.");
  const fields = put(area, "div", "");
  fields.className = "desk-fields";
  const granted = fieldControl(fields, { key: "granted_days", label: "부여일수(일)", required: true }, values.granted_days, false);
  const used = fieldControl(fields, { key: "used_hours", label: "사용시간(시간)", required: true }, values.used_hours, false);
  granted.inputMode = used.inputMode = "decimal";
  const resultArea = put(area, "p", "");
  resultArea.setAttribute("aria-live", "polite");
  fields.addEventListener("input", () => resultArea.replaceChildren());
  button(area, "1일 8시간 기준으로 계산", async () => {
    resultArea.replaceChildren();
    const result = await json("leave-balance", "POST", {
      granted_days: granted.value.trim(), used_hours: used.value.trim(), standard_work: true,
    });
    const hours = result.remaining_hours.toLocaleString("ko-KR");
    const days = result.remaining_days.toLocaleString("ko-KR", { maximumFractionDigits: 4 });
    put(resultArea, "strong", `입력값 기준 잔여 ${hours}시간 (${days}일)`);
  });
}

function drawMail(area, draft, onChanged) {
  put(area, "h3", "담당 부서 문의 메일");
  const fields = put(area, "div", "");
  fields.className = "desk-fields";
  const label = put(fields, "label", "");
  put(label, "span", "담당 부서");
  const choose = document.createElement("select");
  choose.append(new Option("부서를 선택해 주세요", ""));
  for (const row of draft.departments) choose.append(new Option(row.name, row.id));
  choose.value = draft.department;
  label.append(choose);
  const address = put(fields, "p", "");
  function displayRecipient() {
    const contact = draft.departments.find((row) => row.id === choose.value);
    address.textContent = contact ? "수신 " + contact.email : "부서를 선택하면 등록된 주소가 표시됩니다.";
  }
  choose.addEventListener("change", displayRecipient);
  displayRecipient();
  const subject = fieldControl(fields, { key: "subject", label: "메일 제목", required: true }, draft.subject, false);
  const body = fieldControl(fields, { key: "body", label: "메일 본문", kind: "multiline", required: true }, draft.body, false);
  const id = crypto.randomUUID();
  button(area, "발송 검토 요청", async () => {
    if (!choose.value || !subject.value.trim() || !body.value.trim()) throw new Error("담당 부서와 제목, 본문을 확인해 주세요.");
    if (!confirm("전용 승인자에게 이 문의 메일 검토를 요청할까요?")) return;
    await json("mail", "POST", { id, department: choose.value, subject: subject.value, body: body.value, confirmed: true });
    area.replaceChildren();
    put(area, "p", "메일이 최종 승인 대기 중입니다.");
    await onChanged?.();
  });
}

function drawPublicRules(area, rules, heading = "공개 법령 근거") {
  put(area, "h3", heading);
  const sources = document.createElement("details");
  sources.open = true;
  put(sources, "summary", "근거 및 출처");
  const list = put(sources, "ul", "");
  for (const rule of rules) {
    put(area, "p", rule.summary);
    const reference = put(put(list, "li", ""), "a", rule.title);
    reference.href = rule.url;
    reference.target = "_blank";
    reference.rel = "noreferrer";
  }
  area.append(sources);
}

export function drawWelfare(area, result) {
  put(area, "p", result.text);
  if (result.recommendations.length) {
    const list = put(area, "ul", "");
    for (const { title, reason } of result.recommendations) put(list, "li", title + " · " + reason);
  }
  if (result.missing.length) put(area, "p", "추가로 확인할 항목 " + result.missing.join(", "));
  const details = put(area, "details", "");
  put(details, "summary", "근거 및 출처");
  put(details, "p", "직원 시연 기록과 예시 제도를 사용했습니다. 실제 회사 제도와 신청 일정은 담당 부서에서 확인해 주세요.");
  const links = put(details, "ul", "");
  for (const source of result.links) {
    const link = put(put(links, "li", ""), "a", source.title);
    link.href = source.url;
    link.target = "_blank";
    link.rel = "noreferrer";
  }
}

export function drawFormLinks(list, items) {
  list.replaceChildren();
  for (const item of items) {
    const text = item.kind === "publisher_page" ? item.title + " · 게시처 PDF " + item.page_label + "쪽" :
      item.kind === "publisher_catalog" ? item.title + " · 게시처 다운로드 목록" : item.title;
    const row = put(list, "li", "");
    const link = put(row, "a", text);
    link.href = item.path;
    link.target = "_blank";
    link.rel = "noreferrer";
    if (item.publisher_path) {
      const source = put(row, "a", " · 게시기관 근거");
      source.href = item.publisher_path;
      source.target = "_blank";
      source.rel = "noreferrer";
    }
  }
}

const deskActions = {
  followup: ask,
  reports: () => portalCatalog?.reports ?? [],
  chooseReport: (key) => {
    reportTarget = key;
    el("desk-text").focus();
  },
  onChanged: refresh,
};

export function renderTeamChatResult(area, result, actions) {
  draw(result, undefined, area, actions);
}

function draw(result, item, area = el("desk-result"), actions = deskActions) {
  area.replaceChildren();
  if (result.kind === "message") {
    put(area, "p", result.text);
    return;
  }
  if (result.kind === "record") {
    table(area, result.record);
    return;
  }
  if (result.kind === "form_sources") {
    put(area, "h3", "게시기관 양식");
    drawFormLinks(put(area, "ul", ""), result.items);
    if (result.word_template) {
      const { title, ...selector } = result.word_template;
      button(area, "K:LINK 작성용 Word 양식 내려받기", () => saveWord({ ...selector, blank: true }, title + " 양식"));
    }
    return;
  }
  if (result.kind === "welfare_recommendations") {
    drawWelfare(area, result);
    const at = context;
    const actions = put(area, "div", "");
    actions.className = "action-line";
    const draft = put(area, "div", "");
    for (const { title } of result.recommendations) {
      button(actions, title + " 신청서 작성", async () => {
        const form = await json("assistant", "POST", { template: "benefit_request", text: "복리후생 제도: " + title });
        if (at === context && draft.isConnected) draw(form, undefined, draft, actions);
      });
    }
    return;
  }
  if (result.kind === "allowance_quote") {
    drawAllowance(area, result, actions.followup);
    return;
  }
  if (result.kind === "manual_allowance") {
    drawManualAllowance(area, result.values);
    return;
  }
  if (result.kind === "manual_leave") {
    drawManualLeave(area, result.values);
    return;
  }
  if (result.kind === "mail_draft") {
    drawMail(area, result, actions.onChanged);
    return;
  }
  if (result.kind === "public_rules") {
    drawPublicRules(area, result.rules);
    return;
  }
  if (result.kind === "kepco_publisher_links") {
    if (result.statute_rules?.length) drawPublicRules(area, result.statute_rules, "공개 법령 기준");
    put(area, "h3", result.catalog ? "한전 규정 원문 찾아보기" : "한전 공식 규정 게시처");
    put(area, "p", result.catalog ? "제목을 누르면 한전 공식 게시처에서 공개본을 검색합니다." :
      "한전의 적용 기준과 개정일은 공식 원문에서 확인할 수 있습니다.");
    const list = put(area, "ul", "");
    for (const link of [...result.links, { title: "전체 규정 목록", url: result.publisher_url }]) {
      const reference = put(put(list, "li", ""), "a", link.title);
      reference.href = link.url;
      reference.target = "_blank";
      reference.rel = "noreferrer";
    }
    return;
  }
  if (result.kind === "kepco_sources") {
    put(area, "h3", "한전 규정 원문 근거");
    for (const source of result.sources) {
      put(area, "p", source.title + " · " + source.section);
      put(area, "blockquote", source.excerpt);
      const original = put(area, "a", "원문 내려받기");
      original.href = source.original_url;
    }
    return;
  }
  if (result.kind === "onboarding_choices") {
    onboardingChoices(area, result.choices, actions.followup);
    return;
  }
  if (result.kind === "onboarding_preview") {
    put(area, "h3", "첫 출근 안내 미리보기");
    if (result.body) {
      put(area, "p", "수신자 " + result.recipient);
      put(area, "p", result.subject);
      put(area, "pre", result.body);
      return;
    }
    const draft = (values) => ["첫 출근 안내", ...result.fields.map(({ key, label }) => label + ": " + values[key])].join("\n");
    if (result.missing.length) {
      const entry = put(area, "div", "");
      entry.className = "desk-fields";
      const controls = new Map(result.fields.filter(({ label }) => result.missing.includes(label))
        .map((field) => [field.key, fieldControl(entry, { ...field, required: true }, "", false)]));
      button(area, "입력 내용 확인", () => {
        const values = { ...result.values, ...Object.fromEntries([...controls].map(([key, input]) => [key, input.value.trim()])) };
        return actions.followup(draft(values), result.choice ? { hire_number: result.choice } : {});
      });
    } else {
      onboardingChoices(area, result.choices, actions.followup, draft(result.values));
    }
    return;
  }
  if (result.kind === "report_choices") {
    put(area, "p", result.text);
    const choices = put(area, "div", "");
    choices.className = "action-line";
    for (const report of actions.reports()) {
      button(choices, report.title, async () => {
        actions.chooseReport(report.key);
        area.replaceChildren();
        put(area, "p", report.title + "에 넣을 메모를 보내 주세요.");
      });
    }
    return;
  }
  if (result.kind !== "report" && result.kind !== "form") {
    put(area, "p", "업무 결과를 표시하지 못했습니다. 전체 인사 업무 화면에서 다시 확인해 주세요.");
    return;
  }
  const spec = result.specification;
  put(area, "h3", spec.title);
  const report = result.kind === "report";
  if (!report) put(area, "p", result.department + " · " + result.author);
  if (item?.note) put(area, "p", item.note).className = "desk-note";
  if (report && result.missing.length) put(area, "p", "확인할 항목 · " + result.missing.join(", ")).className = "desk-note";
  const fields = put(area, "div", "");
  fields.className = "desk-fields";
  const controls = new Map();
  const columns = report ? [...spec.details.map((field) => ({ ...field, kind: field.key === "day" ? "date" : "text" })),
    ...spec.sections.map((field) => ({ ...field, kind: "multiline" }))] : spec.fields;
  for (const field of columns) {
    controls.set(field.key, fieldControl(fields, field, result.values[field.key], report && ["department", "author"].includes(field.key)));
  }
  const read = () => Object.fromEntries([...controls].map(([key, element]) => [key, element.value.trim()]));
  const controlsArea = put(area, "div", "");
  controlsArea.className = "action-line";
  const selector = report ? { profile: result.profile } : { template: result.template };
  button(controlsArea, "Word 내려받기", () => saveWord({ ...selector, values: read() }, spec.title));
  button(controlsArea, "작성용 Word 양식 내려받기", () => saveWord({ ...selector, blank: true }, spec.title + " 양식"));
  if (result.template === "job_post") {
    button(controlsArea, "시연 접수 링크 열기", async () => {
      if (!confirm("이 공고의 시연 지원 페이지를 만들까요? 링크를 받는 사람은 시연 PDF를 접수할 수 있습니다.")) return;
      const posted = await json("recruitment/publish", "POST", { values: read(), confirmed: true });
      const link = put(controlsArea, "a", "시연 지원 페이지");
      link.href = posted.path;
      link.target = "_blank";
      link.rel = "noreferrer";
      await actions.onChanged?.();
    });
  }
  if (!report && spec.reviewers.length) {
    const id = item?.id ?? crypto.randomUUID();
    button(controlsArea, item ? "보완 제출" : "확인하고 시연 신청", async () => {
      if (!confirm(spec.title + "\n작성 내용을 시연 검토에 제출할까요?")) return;
      await json("work-items", "POST", { id, template: result.template, values: read(), revision: item?.revision, confirmed: true });
      area.replaceChildren();
      put(area, "p", "신청이 접수됐습니다. 내 문서 신청에서 상태를 확인할 수 있습니다.");
      await actions.onChanged?.();
    });
  }
}

async function ask(text, selection = {}, at = context) {
  const result = await json("assistant", "POST", { text, ...selection });
  if (at === context) draw(result);
}

function stage(file) {
  if (!file) return;
  try {
    validatePhoto(file);
    photo = file;
    el("desk-file").textContent = file.name + " · 전송 대기";
    el("desk-remove-file").hidden = false;
  } catch (error) {
    el("message").textContent = error.message;
  }
}

function unstage() {
  photo = undefined;
  el("desk-picture").value = "";
  el("desk-file").textContent = "여기에 사진을 끌어다 놓을 수도 있습니다.";
  el("desk-remove-file").hidden = true;
}

async function send(event) {
  event.preventDefault();
  const sendButton = el("desk-send");
  if (sendButton.disabled) return;
  const at = context;
  let text = el("desk-text").value.trim();
  if (!text && !photo) return;
  sendButton.disabled = true;
  el("message").textContent = "";
  try {
    if (photo) {
      el("message").textContent = "사진을 읽고 있습니다.";
      const read = await readPhoto(photo, (value) => {
        if (at === context) el("message").textContent = "사진 판독 " + value + "%";
      });
      if (at !== context) return;
      el("desk-ocr").hidden = false;
      el("desk-ocr-text").textContent = read.text;
      text = [text, read.text].filter(Boolean).join("\n");
      unstage();
      if (read.needsReview || text.length > 6000) {
        el("desk-result").replaceChildren();
        el("desk-text").value = text.slice(0, 6000);
        el("message").textContent = text.length > 6000 ? "메모 길이를 조정한 뒤 보내 주세요." : "판독한 내용을 확인하고 다시 보내 주세요.";
        return;
      }
    }
    const email = /(?:이메일|메일).{0,14}(?:보내|발송|작성|초안|문의)|(?:보내|발송).{0,8}(?:이메일|메일)/u.test(text);
    const options = email ? { mail_context: latestInquiry } : reportTarget ? { profile: reportTarget } : {};
    await ask(text, options, at);
    if (at === context) {
      if (!email) latestInquiry = text;
      reportTarget = undefined;
      el("desk-text").value = "";
      el("message").textContent = "";
    }
  } catch (error) {
    if (at === context) {
      if (text && !photo) el("desk-text").value = text;
      el("message").textContent = error.message || String(error);
    }
  } finally {
    if (at === context) sendButton.disabled = false;
  }
}

function documentList(parent, rows, review) {
  parent.replaceChildren();
  parent.className = "desk-items";
  if (!rows.length) {
    put(parent, "p", review ? "검토 대기 문서가 없습니다." : "시연 신청 문서가 없습니다.");
    return;
  }
  for (const item of rows) {
    const details = put(parent, "details", "");
    put(details, "summary", item.title + " · " + item.status_label);
    const list = put(details, "dl", "");
    for (const [label, value] of item.display_fields) {
      put(list, "dt", label);
      put(list, "dd", value);
    }
    if (item.note) put(details, "p", item.note);
    if (item.ledger_summary?.length) put(details, "p", item.ledger_summary.join(" · "));
    const actions = put(details, "div", "");
    actions.className = "action-line";
    if (review) {
      button(actions, item.next_reviewer ? item.next_reviewer + " 검토 승인" : "검토 승인", async () => {
        if (!confirm(item.title + "\n이 단계의 검토를 승인할까요?")) return;
        await json("work-items/" + item.id + "/review", "POST", { action: "approve", revision: item.revision, confirmed: true });
        await refresh();
      });
      button(actions, "보완 요청", async () => {
        const note = prompt("보완할 사항을 입력해 주세요.");
        if (!note?.trim()) return;
        await json("work-items/" + item.id + "/review", "POST",
          { action: "return", revision: item.revision, note, confirmed: true });
        await refresh();
      });
      continue;
    }
    const file = put(actions, "a", item.certificate_ready ? "시연 증명서 PDF" : "신청 문서 Word");
    file.href = base + "work-items/" + item.id + "/download" + (item.certificate_ready ? "?format=pdf" : "");
    if (item.status === "returned") {
      button(actions, "보완하기", async () => {
        const result = await json("assistant", "POST", { text: "", template: item.template });
        draw({ ...result, values: item.values }, item);
        el("work-desk").scrollIntoView();
      });
    }
  }
}

function mailList(result) {
  el("mail-work").hidden = !result.ready;
  el("mail-work-title").textContent = result.can_review ? "문의 메일 최종 검토" : "내 문의 메일";
  const parent = el("mail-work-items");
  parent.replaceChildren();
  if (result.ready && !result.items.length) {
    put(parent, "p", "검토 요청된 메일이 없습니다.");
  }
  for (const item of result.items) {
    const block = put(parent, "details", "");
    put(block, "summary", item.subject + " · " + item.status_label);
    put(block, "p", "발신 " + item.sender);
    put(block, "p", "수신 " + item.department + " · " + item.recipient);
    put(block, "pre", item.body);
    if (result.can_review && item.status === "awaiting_approval") {
      button(block, "최종 승인 및 Gmail 발송", async () => {
        if (!confirm("수신 " + item.recipient + "\n제목 " + item.subject + "\n이 메일을 실제로 발송할까요?")) return;
        const sent = await json("mail/" + item.id + "/approve", "POST", {
          confirmed: true, revision: item.revision, digest: item.digest,
        });
        await refresh();
        el("message").textContent = sent.status_label;
      });
    }
    if (item.status === "awaiting_approval") {
      button(block, "발송 요청 취소", async () => {
        if (!confirm("이 메일의 발송 요청을 취소할까요?")) return;
        await json("mail/" + item.id + "/cancel", "POST", { revision: item.revision, confirmed: true });
        await refresh();
      });
    }
  }
}

function jobsList(items, inbox) {
  const area = el("job-reception-items");
  area.replaceChildren();
  if (inbox.configured) {
    put(area, "p", "시연 이메일 접수 주소 " + inbox.address);
    if (inbox.run?.last_scheduled_finished) {
      const date = new Date(inbox.run.last_scheduled_finished * 1000);
      put(area, "p", "마지막 자동 확인 " + date.toLocaleString("ko-KR", { timeZone: "Asia/Seoul" }));
    }
    if (inbox.can_poll) {
      button(area, "지금 채용 이메일 확인", async () => {
        const result = await json("recruitment/inbox/poll", "POST", { confirmed: true });
        await refresh();
        if (result.busy) {
          el("message").textContent = "자동 확인이 진행 중입니다.";
        } else if (!["checked", "no_open_jobs"].includes(result.outcome)) {
          throw new Error("수신함 확인을 마치지 못했습니다. 잠시 후 다시 확인해 주세요.");
        } else {
          el("message").textContent = "새 이메일 접수 " + result.received + "건";
        }
      });
    }
  }
  if (!items.length) put(area, "p", "열거나 마감한 시연 공고가 없습니다.");
  for (const item of items) {
    const details = put(area, "details", "");
    put(details, "summary", item.title + " · " + (item.open ? "접수 링크 열림" : "접수 마감"));
    if (item.open) {
      const link = put(details, "a", "시연 지원 페이지");
      link.href = item.path;
      link.target = "_blank";
      link.rel = "noreferrer";
      if (inbox.configured) {
        const email = put(details, "details", "");
        put(email, "summary", "이 공고의 시연 이메일 제출 방법");
        put(email, "p", "보낼 주소 " + inbox.address);
        put(email, "p", "메일 제목 KLINK-APPLY " + item.id);
        put(email, "pre", "시연 이름: 가상 지원자\n시연 이메일: candidate@example.test");
        put(email, "p", "시연 지원서 PDF를 첨부해 주세요.");
      }
      button(details, "시연 접수 마감", async () => {
        if (!confirm(item.title + " 시연 접수를 마감할까요?")) return;
        await json("recruitment/" + item.id + "/close", "POST", { confirmed: true });
        await refresh();
      });
    }
    const files = put(details, "ul", "");
    button(details, "접수 서류 불러오기", async () => {
      const result = await json("recruitment/" + item.id + "/receipts");
      files.replaceChildren();
      if (!result.items.length) put(files, "li", "접수된 시연 지원서가 없습니다.");
      for (const record of result.items) {
        const li = put(files, "li", record.display_name + " · " + record.email + " · " +
          (record.channel === "gmail" ? "이메일 접수" : "홈페이지 접수") + " · ");
        const download = put(li, "a", record.filename);
        download.href = record.path;
      }
    });
  }
}

async function refresh() {
  const at = context;
  const staff = accountRole === "hr_staff";
  const [own, review, mail, jobs, inbox] = await Promise.all([
    json("work-items"), staff ? json("review-queue") : null, json("mail"), staff ? json("recruitment") : null,
    staff ? json("recruitment/inbox") : null,
  ]);
  if (at !== context) return;
  documentList(el("document-items"), own.items, false);
  if (staff) {
    documentList(el("review-items"), review.items, true);
    jobsList(jobs.items, inbox);
  }
  mailList(mail);
}

export async function switchDesk(role) {
  accountRole = role;
  const at = ++context;
  const select = el("desk-templates");
  select.replaceChildren(new Option("업무 양식", ""));
  el("desk-result").replaceChildren();
  el("document-items").replaceChildren();
  el("review-items").replaceChildren();
  el("mail-work-items").replaceChildren();
  el("mail-work").hidden = true;
  el("job-reception-items").replaceChildren();
  el("job-reception").hidden = role !== "hr_staff";
  el("desk-text").value = "";
  el("desk-send").disabled = false;
  el("desk-ocr").hidden = true;
  el("desk-ocr-text").textContent = "";
  el("document-review").hidden = role !== "hr_staff";
  reportTarget = undefined;
  latestInquiry = undefined;
  unstage();
  if (!["employee", "hr_staff"].includes(role)) return;
  const response = await json("catalog");
  if (at !== context) return;
  portalCatalog = response;
  for (const [key, label] of Object.entries(portalCatalog.domains)) {
    const group = document.createElement("optgroup");
    group.label = label;
    for (const form of portalCatalog.forms.filter((value) => value.domain === key)) {
      group.append(new Option(form.title, form.key));
    }
    select.append(group);
  }
  await refresh();
}

function bindDeskForm(form) {
  form.addEventListener("submit", send);
  el("desk-text").addEventListener("keydown", (event) => {
    if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
      event.preventDefault();
      form.requestSubmit();
    }
  });
  el("desk-templates").addEventListener("change", async (event) => {
    const template = event.target.value;
    if (!template) return;
    event.target.value = "";
    try {
      await ask("", { template });
    } catch (error) {
      el("message").textContent = error.message;
    }
  });
  el("desk-picture").addEventListener("change", (event) => stage(event.target.files[0]));
  el("desk-remove-file").addEventListener("click", unstage);
  const dropZone = el("image-drop");
  for (const event of ["dragenter", "dragover"]) {
    dropZone.addEventListener(event, (drop) => {
      drop.preventDefault();
      dropZone.classList.add("dragging");
    });
  }
  dropZone.addEventListener("dragleave", () => dropZone.classList.remove("dragging"));
  dropZone.addEventListener("drop", (event) => {
    event.preventDefault();
    dropZone.classList.remove("dragging");
    stage(event.dataTransfer.files[0]);
  });
}

const deskForm = el("desk-form");
if (deskForm) bindDeskForm(deskForm);
