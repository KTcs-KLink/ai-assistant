import { leaveBalance } from "./manual_calculations.mjs";

const TEAM = "/api/team-demo";
const FORM = "/api/benefits/hr/work/public-forms/";
const LAW = "https://www.law.go.kr/LSW/lsLinkCommonInfo.do?chrClsCd=010202&lsJoLnkSeq=1025590459";

export async function readInput(request, limit = 4096) {
  if (request.headers.get("Content-Type")?.split(";")[0] !== "application/json" || !request.body) return null;
  const reader = request.body.getReader();
  let size = 0;
  const decoder = new TextDecoder();
  let text = "";
  try {
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      size += value.length;
      if (size > limit) {
        await reader.cancel();
        return null;
      }
      text += decoder.decode(value, { stream: true });
    }
    const value = JSON.parse(text + decoder.decode());
    return value && !Array.isArray(value) && typeof value === "object" ? value : null;
  } catch {
    return null;
  } finally {
    reader.releaseLock();
  }
}

function boundedText(value, length) {
  if (typeof value !== "string") return null;
  const text = value.trim();
  const privatePattern = /[\x00-\x1f\x7f]|[a-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{2,}|\d{6}[- ]?\d{7}|\b01[016789][- ]?\d{3,4}[- ]?\d{4}\b/i;
  return text && text.length <= length && !privatePattern.test(text) ? text : null;
}

function allowance(input) {
  if (typeof input?.wage !== "string" || !/^\d{1,9}(?:\.\d{1,2})?$/.test(input.wage)) return null;
  const { kind, actual, overtime, night, verified } = input;
  const [base, cents = ""] = input.wage.split(".");
  const wage = BigInt(base) * 100n + BigInt(cents.padEnd(2, "0"));
  if (verified !== true || wage <= 0n || wage > 10000000000n ||
      !["workday", "holiday"].includes(kind) ||
      [actual, overtime, night].some((value) => !Number.isInteger(value) || value < 0 || value > 1440) ||
      actual < 1 || night > Math.min(actual, 480) || overtime > actual ||
      (kind === "workday" && overtime < Math.max(0, actual - 480)) ||
      (kind === "holiday" && overtime !== 0)) return null;
  const within = kind === "holiday" ? Math.min(actual, 480) : 0;
  const over = kind === "holiday" ? Math.max(0, actual - 480) : 0;
  if (overtime + within + over > 720) return null;
  const weightedMinutes = BigInt(3 * (overtime + within) + 4 * over + night);
  const won = Number((wage * weightedMinutes + 6000n) / 12000n);
  return { reference_total_krw: won, status: "STATUTORY_DEMO_ESTIMATE", source_url: LAW, payment_confirmed: false };
}

export async function publicFormItems(env) {
  const { results } = await env.DB.prepare(
      "SELECT f.form_key,f.title,'publisher_original' AS kind,NULL AS page_label,NULL AS publisher_url FROM team_form_links f " +
      "WHERE NOT EXISTS (SELECT 1 FROM team_authorized_forms a WHERE a.form_key=f.form_key) UNION ALL " +
      "SELECT p.form_key,p.title,CASE WHEN f.form_key IS NULL THEN 'publisher_page' ELSE 'verified_rule_file' END AS kind," +
      "p.page_label,NULL AS publisher_url FROM team_form_pages p LEFT JOIN hr_original_forms f ON p.form_key=f.form_key " +
      "AND f.form_key IN ('domestic_travel_expense','purchase_requisition') " +
      "WHERE NOT EXISTS (SELECT 1 FROM team_authorized_forms a WHERE a.form_key=p.form_key) UNION ALL " +
      "SELECT a.form_key,a.title,'authorized_file' AS kind,NULL AS page_label,a.publisher_url FROM team_authorized_forms a " +
      "JOIN hr_original_forms f ON f.form_key=a.form_key AND f.sha256=a.sha256 UNION ALL " +
      "SELECT c.form_key,c.title,'publisher_catalog',NULL,c.publisher_url FROM team_form_catalog_refs c " +
      "WHERE NOT EXISTS (SELECT 1 FROM team_authorized_forms a WHERE a.form_key=c.form_key) ORDER BY kind,form_key",
  ).all();
  return results.map((row) => ({
    title: row.title, kind: row.kind, page_label: row.page_label,
    path: row.kind === "publisher_catalog" ? row.publisher_url :
      (row.kind !== "publisher_page" ? FORM : TEAM + "/form-source/") + row.form_key,
    publisher_path: row.kind === "verified_rule_file" ? TEAM + "/form-source/" + row.form_key :
      row.kind === "authorized_file" ? row.publisher_url : undefined,
  }));
}

export async function teamDemo(request, env, current, now, path, json, problem) {
  const method = request.method;
  if (method === "GET" && path.startsWith(FORM)) {
    const key = path.slice(FORM.length);
    if (!/^[a-z0-9_]{1,64}$/.test(key)) return problem(404, "연결된 원본을 찾지 못했어요.");
    const row = await env.DB.prepare("SELECT url FROM team_form_links WHERE form_key=?").bind(key).first();
    if (!row || new URL(row.url).protocol !== "https:") return problem(404, "연결된 원본을 찾지 못했어요.");
    return new Response(null, { status: 307, headers: { Location: row.url, "Cache-Control": "no-store" } });
  }
  if (method === "GET" && path === TEAM + "/forms") {
    return json({ items: await publicFormItems(env) });
  }
  if (method === "GET" && path.startsWith(TEAM + "/form-source/")) {
    const key = path.slice((TEAM + "/form-source/").length);
    if (!/^[a-z0-9_]{1,64}$/.test(key)) return problem(404, "연결된 게시처를 찾지 못했어요.");
    const row = await env.DB.prepare("SELECT url FROM team_form_pages WHERE form_key=?").bind(key).first();
    if (!row || new URL(row.url).protocol !== "https:") return problem(404, "연결된 게시처를 찾지 못했어요.");
    return new Response(null, { status: 307, headers: { Location: row.url, "Cache-Control": "no-store" } });
  }
  if (method === "POST" && path === TEAM + "/work-allowance") {
    const result = allowance(await readInput(request));
    return result ? json(result) : problem(422, "통상시급, 근무 구분, 실근무·인정 연장·야간 시간을 확인해 주세요.");
  }
  if (method === "POST" && path === TEAM + "/leave-balance") {
    const input = await readInput(request);
    try {
      return json(leaveBalance(input));
    } catch (error) {
      if (error instanceof RangeError) return problem(422, error.message);
      throw error;
    }
  }
  if (method === "GET" && path === TEAM + "/onboarding") {
    if (current.role !== "hr_staff") return problem(403, "입사 안내에는 인사담당자 권한이 필요합니다.");
    const { results } = await env.DB.prepare("SELECT * FROM team_onboarding_previews ORDER BY starts_on,hire_number").all();
    return json({ mode: "preview", delivery_connected: false, sent: 0, items: results });
  }
  if (path === TEAM + "/welfare" && method === "GET") {
    const staff = current.role === "hr_staff";
    const statement = staff ?
      env.DB.prepare("SELECT id,program,reason,status FROM team_welfare_requests ORDER BY created_at DESC LIMIT 50") :
      env.DB.prepare("SELECT id,program,reason,status FROM team_welfare_requests WHERE owner=? ORDER BY created_at DESC LIMIT 50")
        .bind(current.username);
    return json({ items: (await statement.all()).results, synthetic: true });
  }
  if (path === TEAM + "/welfare" && method === "POST") {
    const input = await readInput(request);
    const program = boundedText(input?.program, 80);
    const reason = boundedText(input?.reason, 300);
    if (!program || !reason || input.confirmed !== true) return problem(422, "시연 복지 요청의 제도명, 사유와 제출 확인이 필요합니다.");
    const id = crypto.randomUUID();
    await env.DB.prepare("INSERT INTO team_welfare_requests VALUES (?,?,?,?,'submitted',?,NULL)")
      .bind(id, current.username, program, reason, now).run();
    return json({ id, status: "submitted", synthetic: true }, 201);
  }
  if (method === "POST" && path.startsWith(TEAM + "/welfare/")) {
    if (current.role !== "hr_staff") return problem(403, "인사담당자 권한이 필요합니다.");
    const id = path.slice((TEAM + "/welfare/").length);
    if (!/^[a-f0-9-]{36}$/.test(id) || (await readInput(request))?.confirmed !== true) {
      return problem(422, "시연 승인 요청을 확인해 주세요.");
    }
    const changed = await env.DB.prepare(
      "UPDATE team_welfare_requests SET status='approved',approved_at=? WHERE id=? AND status='submitted' AND owner!=?",
    ).bind(now, id, current.username).run();
    return changed.meta.changes ? json({ id, status: "approved" }) : problem(409, "승인할 수 있는 접수 건을 확인해 주세요.");
  }
  return null;
}
