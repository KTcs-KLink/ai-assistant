import { drawWelfare, switchDesk } from "./work-desk.js";

const TEAM = "/api/team-demo";
const SESSION = "/api/benefits/session";
const el = (id) => document.getElementById(id);
let role = "reference";
let portalRevision = 0;

function append(parent, tag, text) {
  const node = document.createElement(tag);
  node.textContent = text;
  parent.append(node);
  return node;
}

async function request(url, method = "GET", data) {
  const options = { method, credentials: "same-origin", cache: "no-store" };
  if (data !== undefined) {
    options.headers = { "Content-Type": "application/json" };
    options.body = JSON.stringify(data);
  }
  const response = await fetch(url, options);
  const result = response.status === 204 ? {} : await response.json();
  if (!response.ok) throw new Error(result.detail ?? "시연 서비스에 연결하지 못했어요.");
  return result;
}

function action(button, run) {
  return async (event) => {
    event.preventDefault();
    el("message").textContent = "";
    button.disabled = true;
    try {
      await run();
    } catch (error) {
      el("message").textContent = error.message;
    } finally {
      button.disabled = false;
    }
  };
}

async function requests() {
  const { items } = await request(TEAM + "/welfare");
  const list = el("requests");
  list.replaceChildren();
  for (const item of items) {
    const status = item.status === "approved" ? "승인" : "접수";
    const row = append(list, "li", item.program + " · " + status);
    if (role === "hr_staff" && item.status === "submitted") {
      const approve = append(row, "button", "시연 승인");
      approve.addEventListener("click", action(approve, async () => {
        if (!confirm(item.program + "\n" + item.reason + "\n시연 승인할까요?")) return;
        await request(TEAM + "/welfare/" + item.id, "POST", { confirmed: true });
        await requests();
      }));
    }
  }
}

async function welfareRecommendations(revision) {
  const result = await request(TEAM + "/welfare-recommendations");
  if (revision !== portalRevision) return;
  const area = el("welfare-result");
  area.replaceChildren();
  drawWelfare(area, result);
  if (result.recommendations.length === 1) {
    el("welfare").elements.program.value = result.recommendations[0].title;
  }
}

async function forms() {
  const { items } = await request(TEAM + "/forms");
  const list = el("forms");
  list.replaceChildren();
  for (const item of items) {
    const text = item.kind === "publisher_page" ? item.title + " · 게시처 PDF " + item.page_label + "쪽" :
      item.kind === "publisher_catalog" ? item.title + " · 게시처 다운로드 목록" : item.title;
    const row = append(list, "li", "");
    const link = append(row, "a", text);
    link.href = item.path;
    link.target = "_blank";
    link.rel = "noreferrer";
    if (item.publisher_path) {
      const original = append(row, "a", " · 게시기관 근거");
      original.href = item.publisher_path;
      original.target = "_blank";
      original.rel = "noreferrer";
    }
  }
}

async function onboarding() {
  const { items } = await request(TEAM + "/onboarding");
  const list = el("mail");
  list.replaceChildren();
  for (const item of items) {
    const row = append(list, "details", "");
    append(row, "summary", item.name + " · " + item.department + " · " + item.starts_on);
    append(row, "p", "수신자 " + item.recipient);
    append(row, "p", item.subject);
    append(row, "pre", item.body);
  }
}

async function portal() {
  const revision = ++portalRevision;
  const session = await request(SESSION);
  if (revision !== portalRevision) return;
  role = session.portal_role;
  const signedIn = role === "employee" || role === "hr_staff";
  el("sign-in").hidden = signedIn;
  el("logout").hidden = !signedIn;
  el("portal").hidden = !signedIn;
  el("onboarding").hidden = role !== "hr_staff";
  el("welfare-result").replaceChildren();
  el("welfare").reset();
  el("welfare-application").open = false;
  const desk = switchDesk(role);
  if (signedIn) {
    el("role").textContent = session.name;
    await Promise.all([desk, requests(), welfareRecommendations(revision), forms(),
      role === "hr_staff" ? onboarding() : Promise.resolve()]);
  } else {
    await desk;
  }
}

el("login").addEventListener("submit", action(el("login").querySelector("button"), async () => {
  const fields = Object.fromEntries(new FormData(el("login")));
  await request(SESSION + "/personal-login", "POST", fields);
  el("login").reset();
  await portal();
}));
el("logout").addEventListener("click", action(el("logout"), async () => {
  await request(SESSION, "DELETE");
  await portal();
}));
el("welfare").addEventListener("submit", action(el("welfare").querySelector("button"), async () => {
  const fields = Object.fromEntries(new FormData(el("welfare")));
  if (!confirm(fields.program + "\n" + fields.reason + "\n시연 검토를 요청할까요?")) return;
  await request(TEAM + "/welfare", "POST", { ...fields, confirmed: true });
  el("welfare").reset();
  await requests();
}));
el("allowance").addEventListener("submit", action(el("allowance").querySelector("button"), async () => {
  const fields = Object.fromEntries(new FormData(el("allowance")));
  const result = await request(TEAM + "/work-allowance", "POST", {
    wage: fields.wage, kind: fields.kind, actual: Number(fields.actual), overtime: Number(fields.overtime),
    night: Number(fields.night), verified: fields.verified === "on",
  });
  el("calculation").textContent = "참고액 " + new Intl.NumberFormat("ko-KR").format(result.reference_total_krw) + "원";
}));
portal().catch((error) => { el("message").textContent = error.message; });
