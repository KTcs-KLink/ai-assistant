import { readPhoto, validatePhoto } from "./desk-ocr.js";

const base = "/api/team-demo/";
const el = (id) => document.getElementById(id);
let accountRole = "reference";
let portalCatalog;
let photo;
let reportTarget;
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
    el("message").textContent = "";
    try {
      await run();
    } catch (error) {
      el("message").textContent = error.message;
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

function onboardingChoices(area, entries, draft = "첫 출근 안내") {
  put(area, "p", "안내할 시연 입사자를 골라 주세요.");
  const choices = put(area, "div", "");
  choices.className = "action-line";
  for (const entry of entries) {
    button(choices, entry.name + " · " + entry.starts_on,
      () => ask(draft, { hire_number: entry.hire_number }));
  }
}

function draw(result, item) {
  const area = el("desk-result");
  area.replaceChildren();
  if (result.kind === "message") {
    put(area, "p", result.text);
    return;
  }
  if (result.kind === "record") {
    table(area, result.record);
    return;
  }
  if (result.kind === "onboarding_choices") {
    onboardingChoices(area, result.choices);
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
        return ask(draft(values), result.choice ? { hire_number: result.choice } : {});
      });
    } else {
      onboardingChoices(area, result.choices, draft(result.values));
    }
    return;
  }
  if (result.kind === "report_choices") {
    put(area, "p", result.text);
    const actions = put(area, "div", "");
    actions.className = "action-line";
    for (const report of portalCatalog.reports) {
      button(actions, report.title, async () => {
        reportTarget = report.key;
        area.replaceChildren();
        put(area, "p", report.title + "에 넣을 메모를 보내 주세요.");
        el("desk-text").focus();
      });
    }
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
  const actions = put(area, "div", "");
  actions.className = "action-line";
  const selector = report ? { profile: result.profile } : { template: result.template };
  button(actions, "Word 내려받기", () => saveWord({ ...selector, values: read() }, spec.title));
  if (!report && spec.reviewers.length) {
    const id = item?.id ?? crypto.randomUUID();
    button(actions, item ? "보완 제출" : "확인하고 시연 신청", async () => {
      if (!confirm(spec.title + "\n작성 내용을 시연 검토에 제출할까요?")) return;
      await json("work-items", "POST", { id, template: result.template, values: read(), revision: item?.revision, confirmed: true });
      area.replaceChildren();
      put(area, "p", "신청이 접수됐습니다. 내 문서 신청에서 상태를 확인할 수 있습니다.");
      await refresh();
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
    await ask(text, reportTarget ? { profile: reportTarget } : {}, at);
    if (at === context) {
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

async function refresh() {
  const at = context;
  const staff = accountRole === "hr_staff";
  const [own, review] = await Promise.all([json("work-items"), staff ? json("review-queue") : Promise.resolve(null)]);
  if (at !== context) return;
  documentList(el("document-items"), own.items, false);
  if (staff) documentList(el("review-items"), review.items, true);
}

export async function switchDesk(role) {
  accountRole = role;
  const at = ++context;
  const select = el("desk-templates");
  select.replaceChildren(new Option("업무 양식", ""));
  el("desk-result").replaceChildren();
  el("document-items").replaceChildren();
  el("review-items").replaceChildren();
  el("desk-text").value = "";
  el("desk-send").disabled = false;
  el("desk-ocr").hidden = true;
  el("desk-ocr-text").textContent = "";
  el("document-review").hidden = role !== "hr_staff";
  reportTarget = undefined;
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

el("desk-form").addEventListener("submit", send);
el("desk-text").addEventListener("keydown", (event) => {
  if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
    event.preventDefault();
    el("desk-form").requestSubmit();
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
for (const event of ["dragenter", "dragover"]) {
  el("image-drop").addEventListener(event, (drop) => {
    drop.preventDefault();
    el("image-drop").classList.add("dragging");
  });
}
el("image-drop").addEventListener("dragleave", () => el("image-drop").classList.remove("dragging"));
el("image-drop").addEventListener("drop", (event) => {
  event.preventDefault();
  el("image-drop").classList.remove("dragging");
  stage(event.dataTransfer.files[0]);
});
