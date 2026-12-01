import { validDate } from "./memo_draft.mjs";

const MINUTE = 60_000;
const DAY = 1440 * MINUTE;
const ALLOWANCE_KINDS = ["연장", "야간", "휴일"];
const LAW = "https://www.law.go.kr/LSW/lsLinkCommonInfo.do?chrClsCd=010202&lsJoLnkSeq=1025590459";
const DATE_FROM_CHAT = /((?:19|20)\d{2})\s*(?:년|[-./])\s*(\d{1,2})\s*(?:월|[-./])\s*(\d{1,2})(?:\s*일)?/u;

export class LedgerCheck extends Error {}

export function ledgerTemplate(key) {
  return key === "attendance_fix" || key === "allowance_request";
}

export function ledgerDate(text) {
  const match = text.match(DATE_FROM_CHAT);
  if (!match) return null;
  const day = [match[1], match[2].padStart(2, "0"), match[3].padStart(2, "0")].join("-");
  return validDate(day) ? day : null;
}

function shiftedDate(timestamp) {
  return new Date(timestamp + 9 * 60 * MINUTE).toISOString().slice(0, 10);
}

function localTime(day, time) {
  return day + "T" + time + ":00+09:00";
}

function overlap(start, end, from, to) {
  return Math.max(0, Math.min(end, to) - Math.max(start, from)) / MINUTE;
}

function nightWindowMinutes(start, end, day) {
  const anchor = Date.parse(localTime(day, "00:00"));
  let minutes = 0;
  for (const shift of [-1, 0, 1]) {
    const night = anchor + shift * DAY + 22 * 60 * MINUTE;
    minutes += overlap(start, end, night, night + 480 * MINUTE);
  }
  return minutes;
}

function correction(row, fields) {
  if (!fields.check_in && !fields.check_out && !fields.end_day && fields.break_minutes === undefined) {
    throw new LedgerCheck("정정할 출근·퇴근 시각이나 휴게시간을 입력해 주세요.");
  }
  const from = fields.check_in ? localTime(row.day, fields.check_in) : row.check_in_at;
  const endDay = fields.end_day ?? (row.check_out_at ? shiftedDate(Date.parse(row.check_out_at)) : row.day);
  const endClock = fields.check_out ?? row.check_out_at?.slice(11, 16);
  const to = endClock ? localTime(endDay, endClock) : null;
  const pause = fields.break_minutes === undefined ? row.break_minutes : Number(fields.break_minutes);
  const start = Date.parse(from);
  const end = Date.parse(to);
  const length = (end - start) / MINUTE;
  if (!Number.isInteger(length) || length < 1 || length > 1440 || !Number.isInteger(pause) || pause < 0 || pause >= length) {
    throw new LedgerCheck("퇴근일, 출퇴근 시각과 휴게시간을 확인해 주세요. 자정을 넘긴 퇴근은 퇴근일을 입력하세요.");
  }
  if (start === Date.parse(row.check_in_at) && end === Date.parse(row.check_out_at) && pause === row.break_minutes) {
    throw new LedgerCheck("기존 기록과 달라지는 항목을 입력해 주세요.");
  }
  const actual = length - pause;
  const night = nightWindowMinutes(start, end, row.day);
  return {
    check_in_at: from, check_out_at: to, break_minutes: pause, actual_minutes: actual,
    overtime_minutes: row.day_type === "holiday" ? 0 : Math.max(0, actual - row.standard_minutes),
    // Recorded break duration alone cannot locate a break within a night shift.
    night_minutes: night === 0 || pause === 0 ? night : null,
  };
}

function attendanceData(row) {
  const { day, day_type, check_in_at, check_out_at, break_minutes, actual_minutes, overtime_minutes, night_minutes } = row;
  return { day, day_type, check_in_at, check_out_at, break_minutes, actual_minutes, overtime_minutes, night_minutes };
}

function referencePay(basis, weightedHalfMinutes) {
  const numerator = BigInt(basis.ordinary_monthly_krw) * BigInt(weightedHalfMinutes);
  const divisor = BigInt(2 * basis.standard_month_minutes);
  return Number((numerator + divisor / 2n) / divisor);
}

function allowanceMinutes(row, kind) {
  if (kind === "연장") return row.day_type === "workday" ? row.overtime_minutes : 0;
  if (kind === "야간") return row.night_minutes;
  return row.day_type === "holiday" ? row.actual_minutes : 0;
}

function allowancePay(row, basis, kind, minutes) {
  if (kind === "야간") return referencePay(basis, minutes);
  const overEight = kind === "휴일" ? Math.max(0, minutes - 480) : 0;
  return referencePay(basis, 3 * (minutes - overEight) + 4 * overEight);
}

async function loadAttendance(env, owner, day) {
  return env.DB.prepare("SELECT * FROM team_attendance_current WHERE owner=? AND day=?").bind(owner, day).first();
}

async function loadBasis(env, owner, day) {
  return env.DB.prepare("SELECT * FROM team_payroll_basis WHERE owner=? AND period=?")
    .bind(owner, day.slice(0, 7)).first();
}

export function evidenceFor(day) {
  return "ATT-" + day;
}

function payslipTable(records) {
  return records.map((event) => {
    const posted = JSON.parse(event.posted_value);
    return [event.day.slice(0, 7), event.day, posted.work_kind + " 수당 조정", posted.amount_krw];
  });
}

export async function ledgerView(env, owner, kind, original) {
  if (kind === "출퇴근 기록") {
    const { results } = await env.DB.prepare(
      "SELECT * FROM team_attendance_current WHERE owner=? ORDER BY day DESC LIMIT 90",
    ).bind(owner).all();
    return {
      ...original, columns: [...original.columns, "기록 버전"],
      rows: results.map((row) => [row.day, row.check_in_at, row.check_out_at, row.break_minutes, row.actual_minutes,
        row.overtime_minutes, row.night_minutes, row.revision === 1 ? "기존" : "승인 반영"]),
    };
  }
  if (["급여명세서", "수당 지급내역", "승인 수당 원장"].includes(kind)) {
    const { results } = await env.DB.prepare(
      "SELECT day,posted_value FROM team_ledger_events WHERE owner=? AND category='allowance' ORDER BY day DESC LIMIT 90",
    ).bind(owner).all();
    const rows = payslipTable(results);
    if (kind === "승인 수당 원장") {
      return { title: "승인된 시연 수당 원장", synthetic: true, columns: ["기준월", "근무일", "조정 항목", "금액(원)"], rows };
    }
    if (kind === "급여명세서") {
      return { ...original, rows: [...original.rows, ...rows.map(([month, day, label, amount]) => [month, day + " " + label, amount, false])] };
    }
    return {
      ...original, title: "내 수당 지급 시연 기록과 승인 조정",
      rows: [...original.rows, ...rows.map(([month, day, label, amount]) => [month, day, label + " · 승인 반영", amount])],
    };
  }
  return original;
}

export async function ledgerQuote(env, owner, day) {
  const [row, basis] = await Promise.all([loadAttendance(env, owner, day), loadBasis(env, owner, day)]);
  if (!row) throw new LedgerCheck("해당 날짜의 시연 근태 기록이 없습니다.");
  if (!basis) throw new LedgerCheck("해당 월의 통상임금 확인 기록이 필요합니다.");
  const evidence = evidenceFor(day);
  return {
    kind: "allowance_quote", day, evidence, source_url: LAW,
    hourly_krw: referencePay(basis, 120),
    amounts: ALLOWANCE_KINDS.map((kind) => {
      const minutes = allowanceMinutes(row, kind);
      return { kind, minutes, amount_krw: minutes === null ? null : allowancePay(row, basis, kind, minutes) };
    }),
  };
}

export async function planLedger(env, owner, key, fields) {
  const row = await loadAttendance(env, owner, fields.day);
  if (!row) throw new LedgerCheck("해당 날짜의 본인 시연 근태 기록을 선택해 주세요.");
  const prior = attendanceData(row);
  if (key === "attendance_fix") {
    const accrued = await env.DB.prepare(
      "SELECT 1 FROM team_ledger_events WHERE owner=? AND day=? AND category='allowance' LIMIT 1",
    ).bind(owner, fields.day).first();
    if (accrued) throw new LedgerCheck("이미 수당 원장에 반영된 날짜입니다. 해당 정산을 먼저 검토해 주세요.");
    return { category: "attendance", day: fields.day, revision: row.revision, prior, posted: correction(row, fields) };
  }
  if (!ALLOWANCE_KINDS.includes(fields.work_kind) || fields.evidence !== evidenceFor(fields.day)) {
    throw new LedgerCheck("연장·야간·휴일 구분과 해당 날짜의 근태 증빙 번호를 확인해 주세요.");
  }
  const basis = await loadBasis(env, owner, fields.day);
  if (!basis) throw new LedgerCheck("해당 월의 통상임금 확인 기록이 필요합니다.");
  const minutes = Number(fields.minutes);
  const approvedMinutes = allowanceMinutes(row, fields.work_kind);
  if (approvedMinutes === null) throw new LedgerCheck("확인된 근무시간이 없습니다. 야간휴게 또는 승인된 야간시간을 확인해 주세요.");
  if (!Number.isSafeInteger(minutes) || minutes < 1 || minutes > approvedMinutes) {
    throw new LedgerCheck("신청 시간은 확인된 근무시간 범위에서 입력해 주세요.");
  }
  return {
    category: "allowance", day: fields.day, revision: row.revision, prior,
    period: basis.period, basis_revision: basis.source_revision,
    posted: { work_kind: fields.work_kind, minutes, amount_krw: allowancePay(row, basis, fields.work_kind, minutes), evidence: fields.evidence },
  };
}

export function effectSummary(effect) {
  if (effect?.category === "attendance") {
    const { day, prior, posted } = effect;
    return [day + " 근태 정정", "실근무 " + prior.actual_minutes + "분 → " + posted.actual_minutes + "분",
      posted.night_minutes === null ? "야간시간 확인 필요" : "야간 " + posted.night_minutes + "분"];
  }
  if (effect?.category === "allowance") {
    return [effect.day + " " + effect.posted.work_kind + " " + effect.posted.minutes + "분",
      "시연 수당 조정 " + effect.posted.amount_krw.toLocaleString("ko-KR") + "원"];
  }
  return [];
}

export async function commitLedgerApproval(env, previous, effect, reviewer, step, note, now) {
  const attempt = crypto.randomUUID();
  const attendance = effect.category === "attendance";
  const gate = attendance ?
    "AND NOT EXISTS (SELECT 1 FROM team_ledger_events e WHERE e.owner=w.owner AND e.day=? AND e.category='allowance')" :
    "AND EXISTS (SELECT 1 FROM team_payroll_basis b WHERE b.owner=w.owner AND b.period=? AND b.source_revision=?)";
  const claim = env.DB.prepare(
    "INSERT OR IGNORE INTO team_ledger_events (work_id,attempt_id,owner,category,day,work_kind,prior_value,posted_value,reviewer,created_at) " +
    "SELECT w.id,?,w.owner,?,?,?,?,?,?,? FROM team_work_items w WHERE w.id=? AND w.owner=? AND w.status='submitted' AND w.revision=? " +
    "AND EXISTS (SELECT 1 FROM team_attendance_current a WHERE a.owner=w.owner AND a.day=? AND a.revision=?) " + gate,
  ).bind(attempt, effect.category, effect.day, effect.posted.work_kind ?? null, JSON.stringify(effect.prior),
    JSON.stringify(effect.posted), reviewer, now, previous.id, previous.owner, previous.revision,
    effect.day, effect.revision, ...(attendance ? [effect.day] : [effect.period, effect.basis_revision]));
  const approval = env.DB.prepare(
    "UPDATE team_work_items SET status='approved',review_step=?,reviewer=?,note=?,updated=?,revision=revision+1 " +
    "WHERE id=? AND revision=? AND status='submitted' AND EXISTS (SELECT 1 FROM team_ledger_events e WHERE e.work_id=? AND e.attempt_id=?) RETURNING *",
  ).bind(step, reviewer, note, now, previous.id, previous.revision, previous.id, attempt);
  const commands = [claim, approval];
  if (attendance) {
    const value = effect.posted;
    commands.push(env.DB.prepare(
      "UPDATE team_attendance_current SET check_in_at=?,check_out_at=?,break_minutes=?,actual_minutes=?,overtime_minutes=?,night_minutes=?,revision=revision+1 " +
      "WHERE owner=? AND day=? AND revision=? AND EXISTS (SELECT 1 FROM team_ledger_events e WHERE e.work_id=? AND e.attempt_id=?)",
    ).bind(value.check_in_at, value.check_out_at, value.break_minutes, value.actual_minutes, value.overtime_minutes,
      value.night_minutes, previous.owner, effect.day, effect.revision, previous.id, attempt));
  }
  const results = await env.DB.batch(commands);
  return results[1].results[0] ?? null;
}
