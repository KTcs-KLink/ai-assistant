import { readInput } from "./team_demo.mjs";

const STAFF_PATH = "/api/team-demo/recruitment";
const PUBLIC_PATH = "/api/open-recruitment/";
export const JOB_ID_PART = "[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}";
const DOC_LIMIT = 512 * 1024;

export function localDay(now) {
  return new Date((now + 9 * 3600) * 1000).toISOString().slice(0, 10);
}

function posting(row) {
  return { id: row.id, title: row.title, department: row.department, opens_on: row.opens_on,
    closes_on: row.closes_on, open: row.active === 1, path: "/apply/" + row.id };
}

export async function publishJob(env, owner, fields, now, json, problem) {
  if (fields.end < localDay(now)) return problem(422, "접수 종료일을 오늘 이후 또는 오늘 날짜로 입력해 주세요.");
  const row = await env.DB.prepare(
    "INSERT INTO team_open_jobs(id,owner,title,department,duties,requirements,employment,documents,opens_on,closes_on,created) " +
    "VALUES (?,?,?,?,?,?,?,?,?,?,?) RETURNING *",
  ).bind(crypto.randomUUID(), owner, fields.role, fields.department, fields.duties, fields.requirements,
    fields.employment, fields.documents || "시연 지원서 PDF", fields.start, fields.end, now).first();
  return json(posting(row), 201);
}

async function formInput(request) {
  const type = request.headers.get("Content-Type") ?? "";
  if (!type.startsWith("multipart/form-data;") || !request.body) return null;
  const reader = request.body.getReader();
  const parts = [];
  let size = 0;
  try {
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      size += value.length;
      if (size > 4 * DOC_LIMIT + 16_384) {
        await reader.cancel();
        return null;
      }
      parts.push(value);
    }
    const data = new Uint8Array(size);
    let at = 0;
    for (const part of parts) {
      data.set(part, at);
      at += part.length;
    }
    return await new Response(data, { headers: { "Content-Type": type } }).formData();
  } catch {
    return null;
  } finally {
    reader.releaseLock();
  }
}

function candidateName(input) {
  if (typeof input !== "string") return null;
  const name = input.normalize("NFKC").trim();
  return /^[\p{L}\p{M} .'-]{2,60}$/u.test(name) ? name : null;
}

function demoAddress(input) {
  if (typeof input !== "string") return null;
  const email = input.trim().toLowerCase();
  return /^[a-z0-9][a-z0-9._+\-]{0,64}@(?:[a-z0-9\-]+\.){1,4}test$/.test(email) ? email : null;
}

function accepts(row, day) {
  return row.active === 1 && row.opens_on <= day && row.closes_on >= day;
}

async function submitApplication(request, env, job, now, json, problem) {
  const day = localDay(now);
  if (!accepts(job, day)) return problem(409, "시연 공고의 접수 기간을 확인해 주세요.");
  const input = await formInput(request);
  if (input?.get("confirmed") !== "yes") return problem(422, "시연 자료의 제출을 확인해 주세요.");
  const result = await recordApplication(env, job.id, now, {
    name: input.get("name"), email: input.get("email"), files: input.getAll("documents"),
  });
  if (result.detail) return problem(result.status, result.detail);
  return json({ id: result.id, status: "received", documents: result.documents, synthetic: true }, 201);
}

export async function recordApplication(env, jobId, now, input, delivery = null) {
  const day = localDay(now);
  const name = candidateName(input.name);
  const email = demoAddress(input.email);
  const files = input.files;
  if (!name || !email || !files.length || files.length > 4) {
    return { status: 422, detail: "시연 이름, .test 주소와 PDF 지원서를 입력해 주세요." };
  }
  const submission = crypto.randomUUID();
  const statements = [env.DB.prepare(
    "INSERT OR IGNORE INTO team_job_submissions SELECT ?,id,?,?,? FROM team_open_jobs " +
    "WHERE id=? AND active=1 AND opens_on<=? AND closes_on>=? " +
    "AND NOT EXISTS (SELECT 1 FROM team_recruitment_email_receipts WHERE folder=? AND uid_validity=? AND uid=?)",
  ).bind(submission, name, email, now, jobId, day, day, delivery?.folder ?? null, delivery?.validity ?? null, delivery?.uid ?? null)];
  const hashes = [];
  for (const file of files) {
    if (!(file instanceof File) || file.size < 5 || file.size > DOC_LIMIT ||
        !/^[\p{L}\p{N} _().-]{1,88}\.pdf$/iu.test(file.name)) {
      return { status: 422, detail: "자료는 파일당 512KB 이내의 PDF로 첨부해 주세요." };
    }
    const content = await file.arrayBuffer();
    if (new TextDecoder().decode(content.slice(0, 5)) !== "%PDF-") return { status: 422, detail: "PDF 자료의 파일 형식을 확인해 주세요." };
    const hash = [...new Uint8Array(await crypto.subtle.digest("SHA-256", content))]
      .map((byte) => byte.toString(16).padStart(2, "0")).join("");
    if (hashes.includes(hash)) return { status: 422, detail: "같은 파일은 한 번만 첨부해 주세요." };
    hashes.push(hash);
    statements.push(env.DB.prepare(
      "INSERT INTO team_job_documents SELECT ?,id,?,?,? FROM team_job_submissions WHERE id=?",
    ).bind(crypto.randomUUID(), file.name, content, hash, submission));
  }
  if (delivery) {
    statements.push(env.DB.prepare(
      "INSERT INTO team_recruitment_email_receipts SELECT id,?,?,? FROM team_job_submissions WHERE id=?",
    ).bind(delivery.folder, delivery.validity, delivery.uid, submission));
  }
  const result = await env.DB.batch(statements);
  if (!result[0].meta.changes) return { status: 409, detail: "같은 주소의 접수 이력이 있거나 접수가 마감됐습니다." };
  return { id: submission, status: 201, documents: hashes.length };
}

export async function publicRecruitment(request, env, now, path, json, problem) {
  const page = path.match(new RegExp("^/apply/(" + JOB_ID_PART + ")$"));
  const endpoint = path.match(new RegExp("^" + PUBLIC_PATH + "(" + JOB_ID_PART + ")$"));
  if (!page && !endpoint) return null;
  if (page && request.method !== "GET") return problem(405, "지원 페이지를 열어 주세요.");
  const id = (page || endpoint)[1];
  const row = await env.DB.prepare("SELECT * FROM team_open_jobs WHERE id=?").bind(id).first();
  if (!row || row.active !== 1) return problem(404, "이 시연 공고의 접수가 종료됐습니다.");
  if (page) return env.ASSETS.fetch(new Request(new URL("/job-application", request.url)));
  if (request.method === "GET") {
    return json({ ...posting(row), duties: row.duties, requirements: row.requirements,
      employment: row.employment, documents: row.documents, accepting: accepts(row, localDay(now)) });
  }
  if (request.method === "POST") return submitApplication(request, env, row, now, json, problem);
  return problem(405, "시연 지원서의 요청 방식을 확인해 주세요.");
}

export async function recruitmentStaff(request, env, current, path, json, problem) {
  if (path !== STAFF_PATH && !path.startsWith(STAFF_PATH + "/")) return null;
  if (path === STAFF_PATH + "/publish") return null;
  if (current.role !== "hr_staff") return problem(403, "인사담당자 권한이 필요합니다.");
  const method = request.method;
  if (path === STAFF_PATH && method === "GET") {
    const { results } = await env.DB.prepare("SELECT * FROM team_open_jobs WHERE owner=? ORDER BY created DESC LIMIT 30")
      .bind(current.username).all();
    return json({ items: results.map(posting) });
  }
  const match = path.match(new RegExp("^" + STAFF_PATH + "/(" + JOB_ID_PART + ")/(receipts|close)$"));
  if (match && match[2] === "close" && method === "POST") {
    if ((await readInput(request))?.confirmed !== true) return problem(422, "시연 접수 마감을 확인해 주세요.");
    const change = await env.DB.prepare("UPDATE team_open_jobs SET active=0 WHERE id=? AND owner=? AND active=1")
      .bind(match[1], current.username).run();
    return change.meta.changes ? json({ closed: true }) : problem(404, "마감할 시연 공고를 확인해 주세요.");
  }
  if (match && match[2] === "receipts" && method === "GET") {
    const job = await env.DB.prepare("SELECT id FROM team_open_jobs WHERE id=? AND owner=?")
      .bind(match[1], current.username).first();
    if (!job) return problem(404, "접수 내역을 확인할 공고가 없습니다.");
    const { results } = await env.DB.prepare(
      "SELECT a.id,a.display_name,a.email,d.id AS document_id,d.filename,d.hash, " +
      "CASE WHEN m.submission_id IS NULL THEN 'website' ELSE 'gmail' END AS channel " +
      "FROM team_job_submissions a JOIN team_job_documents d ON d.submission_id=a.id " +
      "LEFT JOIN team_recruitment_email_receipts m ON m.submission_id=a.id " +
      "WHERE a.job_id=? ORDER BY a.submitted DESC,a.id,d.filename LIMIT 160",
    ).bind(match[1]).all();
    return json({ items: results.map((row) => ({ ...row, path: STAFF_PATH + "/document/" + row.document_id })) });
  }
  const file = path.match(new RegExp("^" + STAFF_PATH + "/document/(" + JOB_ID_PART + ")$"));
  if (file && method === "GET") {
    const row = await env.DB.prepare(
      "SELECT d.content,d.hash FROM team_job_documents d JOIN team_job_submissions a ON a.id=d.submission_id " +
      "JOIN team_open_jobs j ON j.id=a.job_id WHERE d.id=? AND j.owner=?",
    ).bind(file[1], current.username).first();
    if (!row) return problem(404, "접수 서류를 찾지 못했어요.");
    return new Response(new Uint8Array(row.content), { headers: {
      "Content-Type": "application/pdf", "Content-Disposition": 'attachment; filename="' + row.hash + '.pdf"',
      "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
    } });
  }
  return problem(405, "실행할 채용 업무를 확인해 주세요.");
}
