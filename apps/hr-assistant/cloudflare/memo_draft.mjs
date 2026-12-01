const DATE = /\b((?:19|20)\d{2})\s*(?:년|[-./])\s*(\d{1,2})\s*(?:월|[-./])\s*(\d{1,2})\s*일?/u;
const HEADER = {
  subject: /^(?:회의\s*(?:명|제목|주제)|안건|제목|주제)\s*(?:[은는]\s*|[:：]\s*|\s+)(.+)$/u,
  participants: /^(?:참석자?|참가자?|회의\s*참석)\s*(?:[은는]\s*|[:：]\s*|\s+)(.+)$/u,
  place: /^(?:회의\s*장소|장소)\s*(?:[은는]\s*|[:：]\s*|\s+)(.+)$/u,
  time: /^(?:회의\s*시간|시간)\s*(?:[은는]\s*|[:：]\s*|\s+)(.+)$/u,
  period: /^(?:업무\s*주간|대상\s*기간|보고\s*주차)\s*(?:[은는]\s*|[:：]\s*|\s+)(.+)$/u,
  reported_on: /^(?:작성일|보고일)\s*(?:[은는]\s*|[:：]\s*|\s+)(.+)$/u,
  company: /^(?:회사명|기관명)\s*(?:[은는]\s*|[:：]\s*|\s+)(.+)$/u,
};
const UNRESOLVED = /미\s*(?:정|확정|결정)|(?:결정|확정|합의).{0,8}(?:보류|아님|안\s*됨)|보류|검토\s*(?:중|예정|필요)|논의만/u;
const AGREED = /확정|결정|합의|하기로|승인(?:함|했다|됨)/u;
const RESERVED = new Set(["", "-", "미정", "미입력", "미확인", "미기재", "확인 필요"]);
const DATE_LABEL = /^(?:회의\s*(?:일자|일시|일)|일자|일시|날짜)\s*[:：]?\s*/u;

export function validDate(value) {
  if (typeof value !== "string" || !/^\d{4}-\d{2}-\d{2}$/.test(value)) return false;
  const parsed = new Date(value + "T00:00:00Z");
  return Number.isFinite(parsed.valueOf()) && parsed.toISOString().startsWith(value);
}

function readDate(match) {
  return [match[1], match[2].padStart(2, "0"), match[3].padStart(2, "0")].join("-");
}

export function reportChoice(memo) {
  if (/회의\s*결과\s*보고서/u.test(memo)) return "memo_result";
  if (/주간\s*(?:회의|업무)\s*보고서/u.test(memo)) return "weekly_meeting";
  if (/회의록/u.test(memo)) return "memo_minutes";
  if (/보고서.{0,16}(?:작성|만들)/u.test(memo) && memo.trim().length < 35) return null;
  if (/금주|차주|이번\s*주|다음\s*주|주간\s*(?:회의|업무)/u.test(memo)) return "weekly_meeting";
  if (/회의\s*목적|목적[은는:\s]/u.test(memo) && /결과|성과|완료|단축|감소|증가/u.test(memo)) return "memo_result";
  const lines = memo.split(/\r?\n/);
  if ((lines.length >= 2 || memo.length >= 85) &&
      /회의|참석|안건|의견|회의실|논의|결정/u.test(memo)) return "memo_minutes";
  return null;
}

function targetSection(line, available) {
  if (available.has("plan") && /다음\s*주|차주/u.test(line)) return "plan";
  if (UNRESOLVED.test(line)) return available.has("risks") ? "risks" : "discussion";
  if (AGREED.test(line)) return "decisions";
  if (/후속|담당자|기한|\d{1,2}\s*일까지/u.test(line)) return "actions";
  if (available.has("purpose") && /^(?:회의\s*)?목적/u.test(line)) return "purpose";
  if (available.has("materials") && /^(?:회의\s*)?자료/u.test(line)) return "materials";
  if (available.has("opinions") && /의견|제안|건의/u.test(line)) return "opinions";
  if (available.has("directions") && /지시|건의|요청/u.test(line)) return "directions";
  if (available.has("outcomes") && /결과|성과|완료|단축|감소|증가/u.test(line) && !/계획|예정|목표/u.test(line)) {
    return "outcomes";
  }
  return ["performance", "discussion", "activities"].find((key) => available.has(key));
}

export function reportFields(profile, memo, identity) {
  const input = memo.replace(/\r\n?/g, "\n").trim();
  const lines = input.split(/[\n]+|(?<=[.!?。！？])\s+/u).map((line) => line.replace(/^\s*[-•]\s*/u, "").trim()).filter(Boolean);
  const available = new Set(profile.sections.map((section) => section.key));
  const detail = new Set(profile.details.map((field) => field.key));
  const fields = {};
  const conflicts = new Set();
  const grouped = new Map();
  const defaultSection = ["performance", "discussion", "activities"].find((key) => available.has(key));
  const assign = (key, value) => {
    if (fields[key] && fields[key] !== value) conflicts.add(key);
    if (detail.has(key)) fields[key] = value;
  };
  const append = (key, value) => {
    if (!key || !value || !available.has(key)) return;
    const items = grouped.get(key) ?? [];
    if (!items.includes(value)) items.push(value);
    grouped.set(key, items);
  };
  for (const [index, line] of lines.entries()) {
    if (/^(?:주간\s*회의\s*보고서|회의록|회의\s*결과\s*보고서)(?:\s*작성(?:해\s*줘|해\s*주세요)?)?[.!?]?$/u.test(line)) continue;
    let remaining = line;
    const found = line.match(DATE);
    const taggedDate = DATE_LABEL.test(line);
    if (found && validDate(readDate(found)) && (taggedDate || (index < 2 && found.index === 0))) {
      assign("day", readDate(found));
      const tail = line.slice(found.index + found[0].length).replace(/^\s*[,·]\s*/u, "").trim();
      if (!tail) continue;
      if (!taggedDate && tail.length <= 120 && !/^(?:장소|참석|회의\s*장소)/u.test(tail)) {
        assign("subject", tail);
        continue;
      }
      remaining = tail;
    }
    const header = Object.entries(HEADER).find(([, pattern]) => pattern.test(remaining));
    if (header) {
      const [key, pattern] = header;
      const value = remaining.match(pattern)[1].trim();
      if (key === "participants" && available.has("participants")) {
        for (const name of value.split(/[,·，]/u)) append(key, name.trim());
      } else if (detail.has(key)) {
        assign(key, value);
      } else {
        append(defaultSection, remaining);
      }
      continue;
    }
    if (/^(?:작성자|소속|부서)\s*[:：]/u.test(remaining)) continue;
    if (index === 0 && remaining.length <= 85 && lines.slice(1, 3).some((next) => DATE_LABEL.test(next) && DATE.test(next)) &&
        !/금주|차주|이번\s*주|다음\s*주|[.!?]$/u.test(remaining)) {
      assign("subject", remaining);
      continue;
    }
    const section = targetSection(remaining, available);
    append(available.has(section) ? section : defaultSection, remaining);
  }
  for (const key of conflicts) delete fields[key];
  for (const [key, rows] of grouped) fields[key] = rows.join("\n");
  if (detail.has("department")) fields.department = identity.department;
  if (detail.has("author")) fields.author = identity.author;
  return fields;
}

export function reportMissing(profile, fields) {
  const missing = profile.details
    .filter((field) => field.required && (RESERVED.has(fields[field.key] ?? "") ||
      (field.key === "day" && !validDate(fields[field.key]))))
    .map((field) => field.label);
  if (!profile.sections.some((section) => section.key !== "participants" && !RESERVED.has(fields[section.key] ?? ""))) {
    missing.push("회의 내용");
  }
  return missing;
}
