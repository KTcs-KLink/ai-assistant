import { deliverApproved, gmailProbe } from "./gmail_transport.mjs";
import { readInput } from "./team_demo.mjs";

const BASE = "/api/team-demo/mail";
const APPROVER = "hr.mail";
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;
const HASH = /^[0-9a-f]{64}$/;
const ADDRESS = /^[a-z0-9][a-z0-9._%+\-]{0,63}@[a-z0-9][a-z0-9.\-]{0,172}\.[a-z]{2,20}$/i;
const PRIVATE_DATA = /[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]|\b\d{6}[- ]?[1-8]\d{6}\b|\b(?:AKIA[0-9A-Z]{16}|sk-[A-Za-z0-9_-]{20,}|sb_secret_[A-Za-z0-9_-]+)\b/u;
const LABELS = {
  awaiting_approval: "최종 승인 대기", sending: "Gmail 접수 확인 중", sent: "Gmail 접수 완료",
  failed: "Gmail 발송 실패", uncertain: "발송 결과 확인 필요", cancelled: "발송 취소",
};

function mailbox(address) {
  return typeof address === "string" && ADDRESS.test(address) && !/\.(?:test|invalid)$/i.test(address);
}

function textField(value, limit, header = false) {
  if (typeof value !== "string" || value.length > limit) return null;
  const text = value.normalize("NFKC").replace(/\r\n/g, "\n").trim();
  if (!text || PRIVATE_DATA.test(text) || /\r|[\u202a-\u202e\u2066-\u2069]/u.test(text) || (header && /[\n\t]/u.test(text))) return null;
  return text;
}

function configuration(env) {
  try {
    const { sender, password, revision, departments } = JSON.parse(env.TEAM_GMAIL_OUTREACH);
    const valid = mailbox(sender) && /^[A-Za-z0-9]{16}$/.test(password) && HASH.test(revision) &&
      Array.isArray(departments) && departments.length >= 1 && departments.length <= 30 &&
      new Set(departments.map((row) => row.id)).size === departments.length &&
      departments.every((row) => typeof row.id === "string" && /^[a-z][a-z0-9_-]{1,39}$/.test(row.id) &&
        textField(row.name, 80, true) && mailbox(row.email));
    return valid ? { sender, password, revision, departments } : null;
  } catch {
    return null;
  }
}

function approver(current) {
  return current.role === "hr_staff" && current.username === APPROVER;
}

const classifier = [
  ["forms", /증명서|(?:서식|양식).{0,12}(?:작성|첨부|다운로드)|문서\s*발급/u],
  ["ai_quality", /AI\s*(?:검색|답변)|챗봇.{0,12}(?:근거|답변|인용)|인용\s*오류/iu],
  ["service", /로그인|비밀번호|계정\s*(?:잠금|오류)|(?:접속|업로드)\s*(?:실패|오류)|서비스\s*오류/u],
  ["hr_operations", /급여|수당|연차|휴직|퇴사|입사|채용|근태|발령|복지|연말정산|교육\s*이수|인사\s*규정/u],
];
const MAIL_REQUEST = /(?:이메일|메일).{0,14}(?:보내|발송|작성|초안|문의)|(?:보내|발송).{0,8}(?:이메일|메일)/u;
const COMMAND_ONLY = /^(?:부서\s*(?:담당자(?:에게|한테)?)?\s*)?(?:이메일|메일)\s*(?:보내\s*(?:줘|주세요)|작성해\s*(?:줘|주세요)|발송해\s*(?:줘|주세요))[.!?\s]*$/u;

export function isMailQuestion(text) {
  return MAIL_REQUEST.test(text);
}

export function mailSuggestion(env, text, prior) {
  const settings = configuration(env);
  if (!settings) return { kind: "message", text: "Gmail 발신 계정과 부서 담당자 주소록을 연결한 뒤 문의를 보낼 수 있습니다." };
  const raw = COMMAND_ONLY.test(text) ? prior : text.replace(
    /[ ,.\n]*(?:담당자(?:에게|한테)?\s*)?(?:이메일|메일)\s*(?:보내\s*(?:줘|주세요)|작성해\s*(?:줘|주세요)|발송해\s*(?:줘|주세요))[.!?\s]*$/u, "",
  );
  const inquiry = textField(raw, 4000);
  if (!inquiry) return { kind: "message", text: "메일에 담을 문의를 한두 문장으로 적어 주세요." };
  const explicit = settings.departments.filter((row) => inquiry.includes(row.name));
  const matches = explicit.length ? explicit : settings.departments.filter((row) =>
    classifier.some(([id, pattern]) => row.id === id && pattern.test(inquiry)));
  const subject = inquiry.split("\n").map((line) => line.trim()).find(Boolean) ?? "";
  const selected = matches.length === 1 ? matches[0].id : "";
  return {
    kind: "mail_draft", departments: settings.departments.map(({ id, name, email }) => ({ id, name, email })),
    department: selected, subject: [...subject].slice(0, 55).join(""),
    body: "안녕하세요.\n\n" + inquiry + "\n\n확인 부탁드립니다. 감사합니다.",
  };
}

function immutable(row) {
  return [row.id, row.owner, row.department, row.sender, row.recipient, row.subject, row.body, row.directory_revision];
}

async function digest(row) {
  const value = new TextEncoder().encode(JSON.stringify(immutable(row)));
  return [...new Uint8Array(await crypto.subtle.digest("SHA-256", value))]
    .map((byte) => byte.toString(16).padStart(2, "0")).join("");
}

function show(row, settings, now) {
  const contact = settings?.departments.find((entry) => entry.id === row.department);
  const status = row.status === "sending" && now - row.updated > 120 ? "uncertain" : row.status;
  return {
    id: row.id, department: contact?.name ?? row.department, sender: row.sender, recipient: row.recipient,
    subject: row.subject, body: row.body, status, status_label: LABELS[status], revision: row.revision, digest: row.digest,
  };
}

async function askApproval(request, env, current, now, settings, json, problem) {
  const input = await readInput(request, 24_000);
  const contact = settings.departments.find((row) => row.id === input?.department);
  const subject = textField(input?.subject, 150, true);
  const body = textField(input?.body, 6000);
  if (!subject || !body || !contact || input.confirmed !== true || !UUID.test(input.id)) {
    return problem(422, "담당 부서와 제목, 본문을 확인하고 발송 검토를 요청해 주세요.");
  }
  const record = { id: input.id, owner: current.username, department: contact.id, sender: settings.sender,
    recipient: contact.email, subject, body, directory_revision: settings.revision };
  const hashed = await digest(record);
  const made = await env.DB.prepare(
    "INSERT OR IGNORE INTO team_mail_items(id,owner,department,sender,recipient,subject,body,directory_revision,digest,status,created,updated) " +
    "VALUES (?,?,?,?,?,?,?,?,?,'awaiting_approval',?,?) RETURNING *",
  ).bind(...immutable(record), hashed, now, now).first();
  if (made) return json(show(made, settings, now), 201);
  const old = await env.DB.prepare("SELECT * FROM team_mail_items WHERE id=? AND owner=?").bind(input.id, current.username).first();
  return old?.digest === hashed ? json(show(old, settings, now)) : problem(409, "같은 문의의 최신 상태를 다시 확인해 주세요.");
}

async function approve(request, env, current, now, id, settings, json, problem) {
  const input = await readInput(request);
  if (input?.confirmed !== true || !Number.isSafeInteger(input.revision) || typeof input.digest !== "string" || !HASH.test(input.digest)) {
    return problem(422, "발신·수신 주소와 승인할 메일 내용을 다시 확인해 주세요.");
  }
  const row = await env.DB.prepare("SELECT * FROM team_mail_items WHERE id=?").bind(id).first();
  if (!row) return problem(404, "승인할 메일을 찾지 못했어요.");
  if (row.revision !== input.revision || row.digest !== input.digest || row.digest !== await digest(row) || row.status !== "awaiting_approval") {
    return problem(409, "승인하거나 발송한 이력이 있습니다. 최신 상태를 확인해 주세요.");
  }
  const contact = settings.departments.find((entry) => entry.id === row.department);
  if (contact?.email !== row.recipient || settings.sender !== row.sender || settings.revision !== row.directory_revision) {
    return problem(409, "담당자 주소록 또는 발신 계정이 변경됐습니다. 새로 검토를 요청해 주세요.");
  }
  const claimed = await env.DB.prepare(
    "UPDATE team_mail_items SET status='sending',revision=revision+1,approved_by=?,updated=? " +
    "WHERE id=? AND status='awaiting_approval' AND revision=? AND digest=? RETURNING *",
  ).bind(current.username, now, id, row.revision, row.digest).first();
  if (!claimed) return problem(409, "다른 승인이 먼저 처리됐어요.");
  const outcome = await deliverApproved(settings, claimed);
  const updated = await env.DB.prepare(
    "UPDATE team_mail_items SET status=?,revision=revision+1,message_id=?,updated=? WHERE id=? AND revision=? AND status='sending' RETURNING *",
  ).bind(outcome.status, outcome.messageId ?? null, Math.floor(Date.now() / 1000), id, claimed.revision).first();
  return updated ? json(show(updated, settings, now)) : problem(503, "Gmail 접수 결과를 확인해 주세요.");
}

async function cancel(request, env, current, now, id, canReview, settings, json, problem) {
  const input = await readInput(request);
  if (input?.confirmed !== true || !Number.isSafeInteger(input.revision)) return problem(422, "취소할 문의를 확인해 주세요.");
  const row = await env.DB.prepare(
    "UPDATE team_mail_items SET status='cancelled',revision=revision+1,updated=? " +
    "WHERE id=? AND (owner=? OR ?=1) AND revision=? AND status='awaiting_approval' RETURNING *",
  ).bind(now, id, current.username, Number(canReview), input.revision).first();
  return row ? json(show(row, settings, now)) : problem(409, "취소할 수 있는 문의를 확인해 주세요.");
}

export async function mailPortal(request, env, current, now, path, json, problem) {
  if (path !== BASE && !path.startsWith(BASE + "/")) return null;
  const settings = configuration(env);
  const canReview = approver(current);
  if (path === BASE && request.method === "GET") {
    if (!settings) return json({ ready: false, can_review: false, items: [] });
    const statement = canReview
      ? env.DB.prepare("SELECT * FROM team_mail_items ORDER BY created DESC LIMIT 30")
      : env.DB.prepare("SELECT * FROM team_mail_items WHERE owner=? ORDER BY created DESC LIMIT 30").bind(current.username);
    const { results } = await statement.all();
    return json({ ready: true, can_review: canReview, items: results.map((row) => show(row, settings, now)) });
  }
  const item = path.slice(BASE.length).match(/^\/([0-9a-f-]{36})\/(approve|cancel)$/);
  if (item && UUID.test(item[1]) && item[2] === "cancel" && request.method === "POST") {
    return cancel(request, env, current, now, item[1], canReview, settings, json, problem);
  }
  if (path !== BASE && !canReview) return problem(403, "전용 메일 승인 계정이 필요합니다.");
  if (!settings) return problem(503, "Gmail 발신 계정과 담당자 주소록을 확인해 주세요.");
  if (path === BASE && request.method === "POST") return askApproval(request, env, current, now, settings, json, problem);
  if (path === BASE + "/connection" && request.method === "POST") {
    return json({ configured: true, authenticated: await gmailProbe(settings), delivery_attempted: false, departments: settings.departments.length });
  }
  if (item && UUID.test(item[1]) && item[2] === "approve" && request.method === "POST") {
    return approve(request, env, current, now, item[1], settings, json, problem);
  }
  return problem(405, "실행할 메일 업무를 확인해 주세요.");
}
