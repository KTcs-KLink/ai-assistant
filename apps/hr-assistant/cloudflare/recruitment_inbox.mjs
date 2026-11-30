import PostalMime from "postal-mime";
import { quoteImap, withGmailInbox } from "./gmail_imap.mjs";
import { JOB_ID_PART, localDay, recordApplication } from "./recruitment.mjs";
import { readInput } from "./team_demo.mjs";

const PATH = "/api/team-demo/recruitment/inbox";
const FOLDERS = ["KLINK-Recruitment", "INBOX"];
const SUBJECT = new RegExp("^KLINK-APPLY (" + JOB_ID_PART + ")$", "i");
const RAW_LIMIT = 3 * 1024 * 1024;
const HEADER_LIMIT = 24 * 1024;
const UID_LIMIT = 4294967295;

export function intakeConfig(env) {
  if (env.KLINK_RECRUITMENT_MAIL_ENABLED !== "true") return null;
  try {
    const { sender, password } = JSON.parse(env.TEAM_GMAIL_OUTREACH);
    const address = sender.match(/^([a-z0-9][a-z0-9.]{0,62})@((?:gmail|googlemail)\.com)$/i);
    if (!address || !/^[A-Za-z0-9]{16}$/.test(password)) return null;
    return {
      username: sender, password,
      address: (address[1] + "+klink-recruitment@" + address[2]).toLowerCase(),
    };
  } catch {
    return null;
  }
}

function intakeTarget(message, target) {
  if (!message.to?.some((entry) => entry.address?.toLowerCase() === target)) return null;
  return message.subject?.trim().match(SUBJECT)?.[1].toLowerCase() ?? null;
}

async function parseMessage(raw) {
  return new PostalMime({
    maxHeadersSize: HEADER_LIMIT, maxNestingDepth: 6, maxPartCount: 18, maxRfc822NestingDepth: 0,
    attachmentEncoding: "arraybuffer",
  }).parse(raw);
}

function applicant(message) {
  const body = message.text ?? "";
  const name = body.match(/^(?:시연\s*)?(?:지원자\s*)?이름[ \t]*[:：][ \t]*([^\r\n]+)$/mu)?.[1];
  const email = body.match(/^시연\s*(?:이메일|메일)[ \t]*[:：][ \t]*([^\r\n]+)$/mu)?.[1];
  const items = (message.attachments ?? []).filter((file) => file.mimeType === "application/pdf");
  const files = items.map((file) => new File([file.content], file.filename ?? "지원서.pdf", { type: "application/pdf" }));
  return { name, email, files };
}

async function remember(env, folder, validity, uid) {
  await env.DB.prepare(
    "INSERT INTO team_recruitment_inbox_state VALUES (?,?,?) ON CONFLICT(folder) DO UPDATE SET " +
    "uid_validity=excluded.uid_validity,last_uid=excluded.last_uid",
  ).bind(folder, validity, uid).run();
}

async function reviewUid(command, env, folder, validity, uid, config, active, now, result) {
  const headers = await command("UID FETCH " + uid + " (RFC822.SIZE BODY.PEEK[HEADER.FIELDS (TO SUBJECT)]<0." + HEADER_LIMIT + ">)", HEADER_LIMIT);
  if (!headers.ok) throw new Error("Gmail header fetch failed");
  const rawSize = Number(headers.lines.join(" ").match(/\bRFC822\.SIZE (\d+)/i)?.[1]);
  let job;
  if (headers.literal && rawSize >= 1 && rawSize < RAW_LIMIT && headers.literal.length < HEADER_LIMIT) {
    try {
      job = intakeTarget(await parseMessage(headers.literal), config.address);
    } catch {
      job = null;
    }
  }
  if (!job || !active.has(job)) {
    result.skipped++;
    return;
  }
  const source = await command("UID FETCH " + uid + " (BODY.PEEK[])", RAW_LIMIT);
  if (!source.ok) throw new Error("Gmail message fetch failed");
  let message;
  try {
    if (source.literal?.length === rawSize) message = await parseMessage(source.literal);
  } catch {
    message = null;
  }
  if (!message || intakeTarget(message, config.address) !== job) {
    result.skipped++;
    return;
  }
  const submitted = await recordApplication(env, job, now, applicant(message), { folder, validity, uid });
  if (submitted.status === 201) result.received++;
  else if (submitted.status === 409) result.duplicate++;
  else result.skipped++;
}

async function scanFolder(command, env, folder, config, active, now, result) {
  const examined = await command("EXAMINE " + quoteImap(folder));
  if (!examined.ok && folder !== "INBOX") return;
  const validity = Number(examined.lines.join(" ").match(/\bUIDVALIDITY (\d+)\]/i)?.[1]);
  if (!examined.ok || !Number.isSafeInteger(validity) || validity < 1) throw new Error("Gmail folder metadata unavailable");
  const state = await env.DB.prepare("SELECT * FROM team_recruitment_inbox_state WHERE folder=?").bind(folder).first();
  const first = state?.uid_validity === validity ? state.last_uid + 1 : 1;
  if (first > UID_LIMIT) return;
  const found = await command("UID SEARCH UID " + first + ":" + UID_LIMIT +
    " HEADER TO " + quoteImap(config.address) + ' HEADER SUBJECT "KLINK-APPLY" SMALLER ' + RAW_LIMIT);
  if (!found.ok) throw new Error("Gmail matching search failed");
  const hits = found.lines.find((line) => /^\* SEARCH(?: |$)/i.test(line));
  if (!hits) throw new Error("Gmail matching search returned no result");
  const candidates = hits.slice(8).trim().split(/ +/).map(Number)
    .filter((uid) => Number.isSafeInteger(uid) && uid >= first && uid <= UID_LIMIT)
    .sort((a, b) => a - b);
  if (candidates.length) {
    const uid = candidates[0];
    result.matched++;
    await reviewUid(command, env, folder, validity, uid, config, active, now, result);
    await remember(env, folder, validity, uid);
  }
}

export async function pollRecruitmentInbox(env, scheduled = false) {
  const config = intakeConfig(env);
  if (!config) return { configured: false };
  const now = Math.floor(Date.now() / 1000);
  const lease = crypto.randomUUID();
  const acquired = await env.DB.prepare(
    "INSERT INTO team_recruitment_inbox_run(id,lease,lease_until,last_started) VALUES (1,?,?,?) " +
    "ON CONFLICT(id) DO UPDATE SET lease=excluded.lease,lease_until=excluded.lease_until,last_started=excluded.last_started " +
    "WHERE team_recruitment_inbox_run.lease_until<=excluded.last_started RETURNING lease",
  ).bind(lease, now + 90, now).first();
  if (!acquired) return { configured: true, busy: true };
  const result = { configured: true, authenticated: false, outcome: "running", matched: 0, received: 0, duplicate: 0, skipped: 0 };
  try {
    const date = localDay(now);
    const { results } = await env.DB.prepare(
      "SELECT id FROM team_open_jobs WHERE active=1 AND opens_on<=? AND closes_on>=?",
    ).bind(date, date).all();
    const active = new Set(results.map((row) => row.id));
    await withGmailInbox(config, async (command) => {
      result.authenticated = true;
      if (!active.size) return;
      for (const folder of FOLDERS) {
        await scanFolder(command, env, folder, config, active, now, result);
      }
    });
    result.outcome = active.size ? "checked" : "no_open_jobs";
  } catch {
    result.outcome = result.authenticated ? "retry" : "connection_failed";
  } finally {
    const finished = Math.floor(Date.now() / 1000);
    await env.DB.prepare(
      "UPDATE team_recruitment_inbox_run SET lease_until=0,last_finished=?, " +
      "last_scheduled_finished=CASE WHEN ?=1 THEN ? ELSE last_scheduled_finished END, " +
      "authenticated=?,outcome=?,matched=?,received=?,duplicate=?,skipped=? WHERE id=1 AND lease=?",
    ).bind(finished, Number(scheduled), finished, Number(result.authenticated), result.outcome,
      result.matched, result.received, result.duplicate, result.skipped, lease).run();
  }
  return result;
}

export async function recruitmentInbox(request, env, current, path, json, problem) {
  if (path !== PATH && path !== PATH + "/poll") return null;
  if (current.role !== "hr_staff") return problem(403, "인사담당자 권한이 필요합니다.");
  const config = intakeConfig(env);
  if (!config) return json({ configured: false });
  if (path === PATH && request.method === "GET") {
    const run = await env.DB.prepare(
      "SELECT last_started,last_finished,last_scheduled_finished,authenticated,outcome,matched,received,duplicate,skipped " +
      "FROM team_recruitment_inbox_run WHERE id=1",
    ).first();
    return json({ configured: true, address: config.address, can_poll: current.username === "hr.mail", run });
  }
  if (path === PATH + "/poll" && request.method === "POST") {
    if (current.username !== "hr.mail") return problem(403, "메일 전용 승인자 권한이 필요합니다.");
    if ((await readInput(request))?.confirmed !== true) return problem(422, "채용 이메일 접수 확인을 선택해 주세요.");
    return json(await pollRecruitmentInbox(env));
  }
  return problem(405, "채용 이메일의 요청 방식을 확인해 주세요.");
}
