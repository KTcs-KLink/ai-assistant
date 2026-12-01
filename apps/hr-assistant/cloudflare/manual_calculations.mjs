const LEAVE_DAY_HOURS = 8;

function durationMinutes(text, label) {
  const pattern = new RegExp(`(?:${label})\\s*[:：=]?\\s*(?:(\\d{1,4}(?:\\.\\d{1,2})?)\\s*(시간|분)(?:\\s*(\\d{1,2})\\s*분)?|(없음|없어요|없고))`, "u");
  const match = text.match(pattern);
  if (!match) return null;
  if (match[4]) return 0;
  if (match[2] === "분" && match[3]) return null;
  const minutes = Number(match[1]) * (match[2] === "시간" ? 60 : 1) + Number(match[3] ?? 0);
  return Number.isInteger(minutes) ? minutes : null;
}

export function allowanceInputs(text) {
  const wage = text.match(/(?:통상\s*)?시급\s*[:：=]?\s*(\d{1,3}(?:,\d{3})+|\d{1,9})(?:\.(\d{1,2}))?(?=\s*원|\s|$)/u);
  const holiday = /휴일|공휴일/u.test(text);
  const workday = /평일|소정\s*근무일/u.test(text);
  const kind = holiday === workday ? "" : holiday ? "holiday" : "workday";
  return {
    kind: "manual_allowance",
    values: {
      wage: wage ? wage[1].replaceAll(",", "") + (wage[2] ? "." + wage[2] : "") : "",
      kind,
      actual: durationMinutes(text, "(?:(?:실제|실|총|평일|휴일)\\s*근무(?:\\s*시간)?|(?<!연장\\s*|야간\\s*)근무\\s*시간)"),
      overtime: durationMinutes(text, "(?:인정\\s*)?연장(?:\\s*(?:근무|시간))*"),
      night: durationMinutes(text, "야간(?:\\s*(?:근무|시간))*"),
    },
  };
}

export function leaveInputs(text) {
  const grant = text.match(/(?:연차\s*)?부여(?:\s*일수)?\s*[:：=]?\s*(\d{1,2}(?:\.\d{1,4})?)\s*일/u);
  const usedDays = text.match(/사용(?:\s*일수)?\s*[:：=]?\s*(\d{1,2}(?:\.\d{1,4})?)\s*일(?![가-힣])/u);
  const hours = usedDays ? durationMinutes(text.slice(usedDays.index + usedDays[0].length), "^") :
    durationMinutes(text, "사용(?:\\s*시간)?");
  const request = /연차\s*(?:잔여(?:\s*일수)?|잔액)?\s*(?:직접\s*)?(?:계산|산정)|(?:잔여|남은)\s*연차.{0,10}(?:계산|산정)/u;
  if (!/연차/u.test(text) || (!request.test(text) && !(grant && (usedDays || hours !== null)))) return null;
  return {
    kind: "manual_leave",
    values: {
      granted_days: grant?.[1] ?? "",
      used_hours: usedDays || hours !== null ? String(Number(usedDays?.[1] ?? 0) * LEAVE_DAY_HOURS + (hours ?? 0) / 60) : "",
    },
  };
}

export function leaveBalance(input) {
  if (!input || typeof input.granted_days !== "string" || typeof input.used_hours !== "string" ||
      !/^\d{1,2}(?:\.\d{1,4})?$/.test(input.granted_days) || !/^\d{1,3}(?:\.\d)?$/.test(input.used_hours)) {
    throw new RangeError("부여일수와 사용시간을 숫자로 입력해 주세요.");
  }
  if (input.standard_work !== true) throw new RangeError("1일 8시간 기준인지 확인해 주세요.");
  const granted = Number(input.granted_days);
  const used = Number(input.used_hours);
  if (granted > 60 || used > 480) throw new RangeError("부여일수는 최대 60일, 사용시간은 최대 480시간입니다.");
  const grantedHours = granted * LEAVE_DAY_HOURS;
  if (!Number.isInteger(grantedHours * 2) || !Number.isInteger(used * 2)) {
    throw new RangeError("부여·사용시간은 30분 단위로 입력해 주세요.");
  }
  const remaining = grantedHours - used;
  if (remaining < 0) throw new RangeError("사용시간이 부여시간보다 많습니다. 이월·선사용과 입력값을 확인해 주세요.");
  return {
    granted_days: granted,
    used_hours: used,
    remaining_hours: remaining,
    remaining_days: remaining / LEAVE_DAY_HOURS,
    status: "REFERENCE_ESTIMATE",
  };
}
