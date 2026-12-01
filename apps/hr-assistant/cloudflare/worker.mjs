import { teamDemo } from "./team_demo.mjs";
import { portalApi } from "./portal_api.mjs";
import { mailPortal } from "./mail_portal.mjs";
import { publicRecruitment, recruitmentStaff } from "./recruitment.mjs";
import { intakeConfig, pollRecruitmentInbox, recruitmentInbox } from "./recruitment_inbox.mjs";

const SESSION = "/api/benefits/session";
const HR = "/api/benefits/hr";
const COOKIE = "klink_workers_demo";
const LOCAL_HOSTS = new Set(["127.0.0.1", "localhost", "[::1]"]);
const SESSION_SECONDS = 8 * 60 * 60;
const PRIVATE_FILE = /^\/__private\/(?:forms|sources)\/[a-f0-9]{64}\.(?:pdf|hwp|hwpx|xlsx)$/;
const SOURCE_ID = /^[a-zA-Z0-9_-]{1,80}$/;
const SHA256 = /^[a-f0-9]{64}$/;
const encoder = new TextEncoder();

function json(data, status = 200, headers = {}) {
  return Response.json(data, {
    status,
    headers: {
      "Cache-Control": "no-store",
      "X-Content-Type-Options": "nosniff",
      "X-Robots-Tag": "noindex, nofollow",
      ...headers,
    },
  });
}

function problem(status, detail) {
  return json({ detail }, status);
}

function hex(buffer) {
  return Array.from(new Uint8Array(buffer), (byte) => byte.toString(16).padStart(2, "0")).join("");
}

async function secret(value) {
  return crypto.subtle.importKey("raw", encoder.encode(value),
    { name: "HMAC", hash: "SHA-256" }, false, ["sign", "verify"]);
}

async function digest(key, value) {
  return hex(await crypto.subtle.sign("HMAC", key, encoder.encode(value)));
}

async function passwordMatches(key, username, password, stored) {
  const signature = Uint8Array.from(stored.match(/../g), (pair) => Number.parseInt(pair, 16));
  return crypto.subtle.verify("HMAC", key, signature, encoder.encode(`password:${username}:${password}`));
}

function cookie(value, expires) {
  return `${COOKIE}=${value}; HttpOnly; Secure; SameSite=Strict; Path=/; Max-Age=${expires}`;
}

function token(request) {
  const raw = request.headers.get("Cookie") ?? "";
  const pair = raw.split(";").map((part) => part.trim()).find((part) => part.startsWith(COOKIE + "="));
  const value = pair?.slice(COOKIE.length + 1);
  return value && SHA256.test(value) ? value : null;
}

async function account(request, env, now) {
  const value = token(request);
  if (!value) return null;
  const hash = hex(await crypto.subtle.digest("SHA-256", encoder.encode(value)));
  const row = await env.DB.prepare(
    "SELECT a.username, a.display_name, a.role, s.expiry FROM demo_sessions s " +
    "JOIN demo_accounts a ON a.username=s.username WHERE s.token_digest=? AND s.expiry>?",
  ).bind(hash, now).first();
  return row ? { ...row, sessionDigest: hash } : null;
}

function sessionView(row) {
  if (!row) return { mode: "reference", name: "로그인 필요", portal_role: "reference", data_scope: "NONE",
    production_eligibility_verified: false };
  return {
    mode: "demo", name: row.display_name, identity_provider: "LOCAL_PERSONAL_DEMO",
    account_id: row.username, portal_role: row.role, data_scope: "SELF", company_welfare: false,
    chat_history_key: row.sessionDigest, chat_history_expires_at: row.expiry,
    production_eligibility_verified: false,
  };
}

async function readLogin(request) {
  if (request.headers.get("Content-Type")?.split(";")[0] !== "application/json" || !request.body) return null;
  const reader = request.body.getReader();
  const decoder = new TextDecoder();
  let text = "";
  let size = 0;
  try {
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      size += value.length;
      if (size > 2048) {
        await reader.cancel();
        return null;
      }
      text += decoder.decode(value, { stream: true });
    }
    const value = JSON.parse(text + decoder.decode());
    if (!value || typeof value.username !== "string" || typeof value.password !== "string" ||
        !/^hr\.(?:a|b|mail|qa-[0-9a-f]{12})$/.test(value.username) || !/^[a-zA-Z0-9_-]{24,64}$/.test(value.password)) return null;
    return value;
  } catch {
    return null;
  } finally {
    reader.releaseLock();
  }
}

async function login(request, env, now) {
  if (typeof env.AUTH_PEPPER !== "string" || !SHA256.test(env.AUTH_PEPPER)) {
    return problem(503, "시연 로그인 설정을 확인해 주세요.");
  }
  const key = await secret(env.AUTH_PEPPER);
  const client = request.headers.get("CF-Connecting-IP") ?? "loopback";
  const window = Math.floor(now / 60);
  const rateKey = await digest(key, `login:${client}:${window}`);
  const [, attempt] = await env.DB.batch([
    env.DB.prepare("DELETE FROM demo_login_attempts WHERE expiry<=?").bind(now),
    env.DB.prepare(
      "INSERT INTO demo_login_attempts VALUES (?,1,?) ON CONFLICT(rate_key) DO UPDATE " +
      "SET attempts=attempts+1 RETURNING attempts",
    ).bind(rateKey, (window + 1) * 60),
  ]);
  if (attempt.results[0].attempts > 8) return json({ detail: "잠시 후 로그인해 주세요." },
    429, { "Retry-After": String(60 - now % 60) });
  const input = await readLogin(request);
  if (!input) return problem(401, "시연 계정을 확인해 주세요.");
  const row = await env.DB.prepare("SELECT * FROM demo_accounts WHERE username=?").bind(input.username).first();
  const stored = row?.password_digest ?? "0".repeat(64);
  if (!SHA256.test(stored) || !await passwordMatches(key, input.username, input.password, stored) || !row) {
    return problem(401, "시연 계정을 확인해 주세요.");
  }
  const sessionToken = hex(crypto.getRandomValues(new Uint8Array(32)));
  const sessionDigest = hex(await crypto.subtle.digest("SHA-256", encoder.encode(sessionToken)));
  const expiry = now + SESSION_SECONDS;
  await env.DB.batch([
    env.DB.prepare("DELETE FROM demo_sessions WHERE expiry<=?").bind(now),
    env.DB.prepare("INSERT INTO demo_sessions VALUES (?,?,?)").bind(sessionDigest, row.username, expiry),
  ]);
  return json(sessionView({ ...row, sessionDigest, expiry }), 200, { "Set-Cookie": cookie(sessionToken, SESSION_SECONDS) });
}

async function download(request, env, row) {
  if (!row || !PRIVATE_FILE.test(row.asset_path) || !SHA256.test(row.sha256)) return problem(404, "연결된 원본을 찾지 못했어요.");
  const target = new URL(row.asset_path, request.url);
  const response = await env.ASSETS.fetch(new Request(target));
  if (!response.ok) return problem(503, "원본 파일을 확인하지 못했어요.");
  const suffix = row.asset_path.slice(row.asset_path.lastIndexOf("."));
  const filename = /^[a-z0-9_.-]+$/i.test(row.filename ?? "") ? row.filename : row.sha256 + suffix;
  return new Response(response.body, {
    headers: {
      "Cache-Control": "private, no-store",
      "Content-Type": row.media_type,
      "Content-Length": String(row.bytes),
      "Content-Disposition": `attachment; filename="${filename}"`,
      "X-Content-Type-Options": "nosniff",
      "X-Robots-Tag": "noindex, nofollow",
    },
  });
}

async function checkedSource(row) {
  if (!row || !SOURCE_ID.test(row.id) || !SHA256.test(row.sha256) || !SHA256.test(row.source_file_sha256)) return null;
  if (hex(await crypto.subtle.digest("SHA-256", encoder.encode(row.body))) !== row.sha256) return null;
  return {
    id: row.id, title: row.title, section: row.section, version: row.version, text: row.body,
    sha256: row.sha256, source_file_sha256: row.source_file_sha256, company: "KEPCO",
    ktcs_applicable: false, human_approved: false, answer_eligible: true, review_only: false,
    original_text_layer_verified: row.original_text_verified === 1,
    original_url: `${HR}/sources/${row.id}/original`,
  };
}

async function search(env, query, teamOnly = false) {
  const heading = query?.normalize("NFKC").match(/[0-9a-z가-힣]{2,}/gi) ?? [];
  const general = new Set(["한전", "한국전력", "한국전력공사", "규정", "근거", "알려줘", "있나요", "kepco"]);
  const words = [...new Set(heading.flatMap((word) => {
    const stem = word.replace(/(?:인가요|인가|에서는|에서|에게|으로|만큼|은|는|이|가|을|를|에)$/u, "");
    return stem.length >= 2 ? [stem, word] : [word];
  }))].filter((word) => !teamOnly || !general.has(word.toLowerCase())).slice(0, 10);
  if (!words.length) return [];
  const authorization = teamOnly
    ? " AND EXISTS (SELECT 1 FROM team_authorized_sources a WHERE a.sha256=s.source_file_sha256)"
    : "";
  const indexed = words.filter((word) => word.length >= 3);
  let candidates = [];
  if (indexed.length) {
    const expression = indexed.map((word) => '"' + word + '"').join(" OR ");
    ({ results: candidates } = await env.DB.prepare(
    "SELECT s.*, bm25(hr_source_search,0, 6, 1) AS score FROM hr_source_search " +
    "JOIN hr_sources s ON s.id=hr_source_search.id WHERE hr_source_search MATCH ?" + authorization + " ORDER BY score,s.id LIMIT 5",
    ).bind(expression).all());
  }
  if (!candidates.length) {
    const [first] = words;
    const wildcard = "%" + first + "%";
    ({ results: candidates } = await env.DB.prepare(
      "SELECT s.* FROM hr_sources s WHERE (title LIKE ? OR section LIKE ? OR body LIKE ?)" + authorization + " " +
      "ORDER BY CASE WHEN title LIKE ? OR section LIKE ? THEN 0 ELSE 1 END, id LIMIT 5",
    ).bind(wildcard, wildcard, wildcard, wildcard, wildcard).all());
  }
  return (await Promise.all(candidates.map(checkedSource))).filter(Boolean);
}

async function handle(request, env) {
  const url = new URL(request.url);
  const cloudDemo = env.KLINK_RUNTIME_SCOPE === "TEAM_CLOUD_DEMO";
  if (!LOCAL_HOSTS.has(url.hostname) && !(cloudDemo && url.hostname === env.KLINK_TEAM_HOST)) {
    return problem(403, "등록된 시연 주소를 확인해 주세요.");
  }
  const path = decodeURIComponent(url.pathname);
  const method = request.method;
  if (path.startsWith("/__private")) return problem(404, "페이지를 찾지 못했어요.");
  if (!["GET", "HEAD"].includes(method) && request.headers.get("Origin") !== url.origin) {
    return problem(403, "같은 시연 화면에서 다시 요청해 주세요.");
  }
  if (path === "/api/unified/health" && method === "GET") {
    if (cloudDemo) {
      const data = await env.DB.prepare(
        "SELECT (SELECT count(*) FROM team_form_links) AS forms, (SELECT count(*) FROM team_form_pages) AS publisher_pages, " +
        "(SELECT count(*) FROM team_onboarding_previews) AS onboarding, " +
        "(SELECT count(*) FROM hr_original_forms WHERE form_key IN ('domestic_travel_expense','purchase_requisition')) AS verified_rule_files, " +
        "(SELECT count(*) FROM team_authorized_sources) AS kepco_source_documents, " +
        "(SELECT count(*) FROM team_authorized_forms) AS additional_original_files",
      ).first();
      return json({
        runtime: "cloudflare-worker", coverage: "TEAM_CLOUD_DEMO", full_parity_verified: false,
        attendance_ledger: true, recruitment_pdf_intake: true, gmail_configured: Boolean(env.TEAM_GMAIL_OUTREACH),
        recruitment_mail_intake: Boolean(intakeConfig(env)),
        ...data,
      });
    }
    const data = await env.DB.prepare(
      "SELECT (SELECT count(*) FROM hr_sources) AS source_count, (SELECT count(*) FROM hr_original_forms) AS form_count",
    ).first();
    return json({ runtime: "cloudflare-worker", coverage: "LOCAL_ASSET_MIGRATION", full_parity_verified: false, ...data });
  }
  if (path === "/api/runtime/data-policy" && method === "GET") {
    return json({
      mode: cloudDemo ? "TEAM_CLOUD_DEMO" : "LOCAL_EMPLOYEE_DEMO",
      employee_data_provider: cloudDemo ? "D1_SYNTHETIC" : "LOCAL_PERSONAL_SYNTHETIC",
      demo_login_enabled: true, synthetic_data_enabled: true, synthetic_record_writes_enabled: cloudDemo,
      personal_login_accounts: [{ username: "hr.b", role: "employee" }, { username: "hr.a", role: "hr_staff" }],
      employee_records_connected: false, approval_connected: false, public_deployment_ready: false,
    });
  }
  const now = Math.floor(Date.now() / 1000);
  if (cloudDemo) {
    const jobs = await publicRecruitment(request, env, now, path, json, problem);
    if (jobs) return jobs;
  }
  if (path === SESSION + "/personal-login" && method === "POST") return login(request, env, now);
  if (path.startsWith("/api/")) {
    const current = await account(request, env, now);
    if (path === SESSION && method === "GET") return json(sessionView(current));
    if (path === SESSION && method === "DELETE") {
      if (current) await env.DB.prepare("DELETE FROM demo_sessions WHERE token_digest=?").bind(current.sessionDigest).run();
      return new Response(null, { status: 204, headers: { "Set-Cookie": cookie("", 0), "Cache-Control": "no-store" } });
    }
    if (!current) return problem(401, "개인 시연 계정으로 로그인해 주세요.");
    if (path.startsWith("/api/control/") && current.role !== "hr_staff") {
      return problem(403, "인사담당자 권한이 필요합니다.");
    }
    if (cloudDemo) {
      const prefix = HR + "/work/public-forms/";
      if (method === "GET" && path.startsWith(prefix)) {
        const key = path.slice(prefix.length);
        if (!/^[a-z0-9_]{1,64}$/.test(key)) return problem(404, "연결된 원본을 찾지 못했어요.");
        const original = await env.DB.prepare(
          "SELECT f.* FROM hr_original_forms f WHERE f.form_key=? AND " +
          "(f.form_key IN ('domestic_travel_expense','purchase_requisition') OR " +
          "EXISTS (SELECT 1 FROM team_authorized_forms a WHERE a.form_key=f.form_key AND a.sha256=f.sha256))",
        ).bind(key).first();
        if (original) return download(request, env, original);
      }
      const team = await teamDemo(request, env, current, now, path, json, problem) ??
        await mailPortal(request, env, current, now, path, json, problem) ??
        await recruitmentInbox(request, env, current, path, json, problem) ??
        await recruitmentStaff(request, env, current, path, json, problem) ??
        await portalApi(request, env, current, now, path, json, problem, (text) => search(env, text, true));
      if (team) return team;
      if (path !== HR + "/evidence" && !path.startsWith(HR + "/sources/")) {
        return problem(501, "이 업무는 Workers 팀 시연판에 아직 이관되지 않았어요.");
      }
    }
    if (method === "GET" && path.startsWith(HR + "/work/public-forms/")) {
      const form = path.slice((HR + "/work/public-forms/").length);
      if (!/^[a-z0-9_]{1,64}$/.test(form)) return problem(404, "공개 원본을 찾지 못했어요.");
      const row = await env.DB.prepare("SELECT * FROM hr_original_forms WHERE form_key=?").bind(form).first();
      return download(request, env, row);
    }
    if (method === "GET" && path.startsWith(HR + "/sources/")) {
      const [id, operation, extra] = path.slice((HR + "/sources/").length).split("/");
      if (!SOURCE_ID.test(id) || extra !== undefined || (operation !== undefined && operation !== "original")) {
        return problem(404, "연결된 규정 원문을 찾지 못했어요.");
      }
      const filter = cloudDemo
        ? " AND EXISTS (SELECT 1 FROM team_authorized_sources a WHERE a.sha256=s.source_file_sha256)"
        : "";
      const row = await env.DB.prepare("SELECT s.* FROM hr_sources s WHERE id=?" + filter).bind(id).first();
      const source = await checkedSource(row);
      if (!source) return problem(404, "연결된 규정 원문을 찾지 못했어요.");
      if (operation === "original") {
        const file = await env.DB.prepare("SELECT * FROM hr_source_files WHERE sha256=?").bind(source.source_file_sha256).first();
        return download(request, env, file);
      }
      return json(source);
    }
    if (method === "GET" && path === HR + "/evidence") {
      const query = (url.searchParams.get("q") ?? "").trim();
      if (!query || query.length > 250) return problem(422, "검색어를 250자 이내로 입력해 주세요.");
      const mode = cloudDemo ? "AUTHORIZED_KEPCO_EVIDENCE" : "LEXICAL_WORKER_PREVIEW";
      return json({ mode, company: "KEPCO", query, sources: await search(env, query, cloudDemo) });
    }
    return problem(501, "이 업무는 Workers 검증판에 아직 이관되지 않았어요.");
  }
  if (!["GET", "HEAD"].includes(method)) return problem(405, "지원하지 않는 요청입니다.");
  if (cloudDemo && path === "/") return env.ASSETS.fetch(new Request(new URL("/cloud-demo.html", url), request));
  if (cloudDemo && (path === "/hr" || path === "/hr/")) {
    return env.ASSETS.fetch(new Request(new URL("/hr", url), request));
  }
  if (cloudDemo && ["/hr/assistant", "/hr/assistant/", "/hr/login", "/hr/login/"].includes(path)) {
    return env.ASSETS.fetch(new Request(new URL("/assistant-app", url), request));
  }
  if (path === "/") return Response.redirect(new URL("/hr/login?view=personal", url), 303);
  if (path === "/hr" || path.startsWith("/hr/")) return env.ASSETS.fetch(new Request(new URL("/index.html", url), request));
  return env.ASSETS.fetch(request);
}

export default {
  async scheduled(_controller, env) {
    if (env.KLINK_RUNTIME_SCOPE === "TEAM_CLOUD_DEMO") await pollRecruitmentInbox(env, true);
  },
  async fetch(request, env) {
    try {
      return await handle(request, env);
    } catch {
      return problem(503, "시연 자료 또는 연결을 확인해 주세요.");
    }
  },
};
