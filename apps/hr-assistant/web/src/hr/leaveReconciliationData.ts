export type Role = 'approvals' | 'attendance';
export type Cell = string | number | boolean | Date | null;
export type Sheet = { name: string; rows: Cell[][] };
export type Period = { from: string; to: string };

type Column = 'employee' | 'day' | 'end' | 'status' | 'kind' | 'part' | 'request' | 'cancelStatus' | 'appliedStatus';
type ColumnInfo = { key: Column; label: string; required?: true; aliases: string[] };
export type Columns = Partial<Record<Column, number>>;
export type Selection = { sheet: number; header: number; columns: Columns };

const employee: ColumnInfo = { key: 'employee', label: '사번', required: true,
  aliases: ['사번', '사원번호', '직원번호', '사원코드', '인사번호', '개인번호', '직원ID', '사원ID', 'employee id', 'employee no', 'emp no', 'emp id', 'personnel number'] };
const part: ColumnInfo = { key: 'part', label: '오전·오후 구분',
  aliases: ['반차구분', '반차시간대', '오전오후', '오전오후구분', '사용구분', '휴가단위', '휴가시간대', '시간대', 'half day', 'period', 'session'] };
const request: ColumnInfo = { key: 'request', label: '휴가 신청번호',
  aliases: ['원신청번호', '원본신청번호', '휴가신청번호', '휴가신청ID', '신청번호', '원문서번호', 'leave request id', 'request id'] };

export const fields: Record<Role, ColumnInfo[]> = {
  approvals: [employee,
    { key: 'day', label: '휴가 시작일 또는 사용일', required: true,
      aliases: ['휴가시작일', '휴가시작일자', '시작일자', '시작일', '휴가사용일', '사용일자', '사용일', '휴가일자', '휴가일', '날짜', '일자', 'start date', 'leave date', 'date'] },
    { key: 'end', label: '휴가 종료일', aliases: ['휴가종료일', '종료일자', '종료일', '휴가종료일자', '만료일', 'end date'] },
    { key: 'status', label: '결재 상태', required: true,
      aliases: ['최종결재상태', '결재상태', '승인상태', '휴가상태', '신청상태', '결재결과', '처리상태', '문서상태', '상태', 'approval status', 'request status', 'status'] },
    { key: 'kind', label: '휴가 종류', required: true,
      aliases: ['휴가종류', '휴가유형', '휴가구분', '휴가명', '휴가유형명', '휴가코드명', '근태항목명', '근태구분', '휴가항목', 'leave type', 'absence type', 'type'] },
    part, request,
    { key: 'cancelStatus', label: '취소 결재 상태', aliases: ['취소결재상태', '취소승인상태', '취소신청상태', '취소상태', 'cancellation status'] }],
  attendance: [employee,
    { key: 'day', label: '근태 날짜', required: true,
      aliases: ['근태일자', '근태일', '근무일자', '근무일', '출근일자', '출근일', '기준일자', '기준일', '적용일자', '날짜', '일자', 'attendance date', 'work date', 'date'] },
    { key: 'kind', label: '실제 근태 종류', required: true,
      aliases: ['실적근태구분', '근태실적', '근태명', '근태코드명', '근태항목명', '근태항목', '근태구분', '근태종류', '근태유형', '근무구분', '휴가종류', '휴가유형', '휴가구분', '근태상태', 'attendance type', 'attendance status', 'leave type', 'status', 'type'] },
    part, request,
    { key: 'appliedStatus', label: '근태 반영 상태', aliases: ['근태반영상태', '반영상태', '적용상태', '반영여부', 'applied status'] }],
};

function text(value: Cell | undefined): string {
  if (value instanceof Date) return Number.isFinite(value.getTime()) ? value.toISOString().slice(0, 10) : '';
  return value == null ? '' : String(value).normalize('NFKC').trim();
}

function token(value: string): string {
  return value.toLowerCase().replace(/[^\p{L}\p{N}]/gu, '');
}

export function mapColumns(row: Cell[], role: Role): Columns {
  const headings = row.map(cell => token(text(cell)));
  const columns: Columns = {};
  const used = new Set<number>();
  for (const field of fields[role]) {
    for (const alias of field.aliases) {
      const heading = token(alias);
      const index = headings.indexOf(heading);
      if (index < 0 || headings.lastIndexOf(heading) !== index || used.has(index)) continue;
      columns[field.key] = index;
      used.add(index);
      break;
    }
  }
  return columns;
}

export function missingColumns(role: Role, columns: Columns) {
  return fields[role].filter(field => field.required && columns[field.key] === undefined);
}

export function suggestedSelection(sheets: Sheet[], role: Role, sheet?: number): Selection {
  let best: Selection = { sheet: sheet ?? 0, header: 0, columns: {} };
  let bestScore = -1;
  for (const [index, candidate] of sheets.entries()) {
    if (sheet !== undefined && index !== sheet) continue;
    for (const [header, row] of candidate.rows.slice(0, 16).entries()) {
      if (!row.some(cell => text(cell))) continue;
      const columns = mapColumns(row, role);
      const required = fields[role].filter(field => field.required).length - missingColumns(role, columns).length;
      const score = Object.keys(columns).length + 20 * required;
      if (score > bestScore) {
        best = { sheet: index, header, columns };
        bestScore = score;
      }
    }
  }
  return best;
}

export function headerText(cell: Cell, index: number) {
  const value = text(cell);
  return value ? value.slice(0, 100) + ' (' + (index + 1) + '열)' : (index + 1) + '열';
}

function dateOf(value: Cell | undefined) {
  const match = /^(\d{4})[-./년\s]*(\d{2}|\d)[-./월\s]*(\d{2}|\d)(?:일|[.\sT(]|$)/.exec(text(value));
  if (!match) return '';
  const iso = match[1] + '-' + match[2].padStart(2, '0') + '-' + match[3].padStart(2, '0');
  const parsed = new Date(iso + 'T00:00:00Z');
  return Number.isFinite(parsed.getTime()) && parsed.toISOString().slice(0, 10) === iso ? iso : '';
}

type Part = 'am' | 'pm' | 'half' | 'day' | 'hour' | 'unspecified';
type Leave = { group: string; part: Part; label: string };
type Location = { employee: string; day: string; request: string; row: number };
type Approval = Location & { end: string; leave: Leave; status: 'approved' | 'canceled' };
type Attendance = Location & { state: 'leave' | 'work' | 'off' | 'unknown'; label: string; leave?: Leave };

const partNames: Record<Part, string> = { am: '오전 반차', pm: '오후 반차', half: '반차', day: '종일', hour: '시간 휴가', unspecified: '' };
const workTypes = new Set(['정상', '출근', '정상출근', '정상근무', '일반근무', '주간근무', '야간근무', '근무', '일근', '지각', '조퇴', '외출', '결근', '무단결근', '미출근', '미반영', '휴가없음', '근태미등록', '재택근무', '재택', 'present', 'work', 'working', 'normal', 'absent']);
const offTypes = new Set(['휴무', '비번', '휴일', '공휴일', '법정공휴일', '주휴일', '주휴', '비근무', '비근무일', 'off', 'dayoff', 'holiday']);
const unapplied = new Set(['미반영', '미적용', '취소', '취소완료', '삭제', '반영취소', '제외', '아니오', 'n', 'no', 'false', '0', 'canceled', 'cancelled']);
const approved = new Set(['승인', '승인완료', '승인됨', '결재완료', '결재승인', '최종승인', '최종결재', '최종결재완료', '결재종결', '확정', '완료', 'approved', 'finalapproved', 'confirmed']);
const canceled = new Set(['취소', '취소됨', '취소완료', '취소승인', '취소결재완료', '취소확정', '취소처리완료', '승인취소', '승인취소완료', '철회', '철회완료', 'canceled', 'cancelled', 'cancelapproved', 'withdrawn']);
const pending = /^(?:미결재|미승인|진행중|결재중|승인대기|결재대기|대기|상신|신청|요청|반려|거절|반송|회수|작성중|임시저장|취소요청|취소신청|취소대기|취소결재중|취소반려|pending|submitted|rejected|draft|cancelpending)$/;

function timePart(value: string, separate: boolean): Part {
  const key = token(value);
  if (/오전반차|반차오전|오전반일|반일오전|amhalfday|halfdayam|반차am/.test(key)
    || (separate && /^(오전|am|morning|전반)$/.test(key)) || /(?:연차|휴가)오전$/.test(key)) return 'am';
  if (/오후반차|반차오후|오후반일|반일오후|pmhalfday|halfdaypm|반차pm/.test(key)
    || (separate && /^(오후|pm|afternoon|후반)$/.test(key)) || /(?:연차|휴가)오후$/.test(key)) return 'pm';
  if (/반차|반일|halfday/.test(key)) return 'half';
  if (/시간연차|시간휴가|시간차|hourly/.test(key)) return 'hour';
  return /^(?:종일|전일|하루|일일|fullday|day)$/.test(key) ? 'day' : 'unspecified';
}

function leaveOf(label: string, partLabel: string): Leave | undefined {
  const key = token(label);
  if (!key || offTypes.has(key) || workTypes.has(key) || unapplied.has(key)) return;
  const fromKind = timePart(label, false), separate = timePart(partLabel, true);
  let part = separate === 'unspecified' || (separate === 'half' && (fromKind === 'am' || fromKind === 'pm')) ? fromKind : separate;
  if ((fromKind === 'am' && separate === 'pm') || (fromKind === 'pm' && separate === 'am')) part = 'half';
  let group = '';
  if (/연차|연가|annualleave|paidtimeoff|^pto$/.test(key)) group = 'annual';
  else if (/병가|질병휴가|sickleave/.test(key)) group = 'sick';
  else if (/공가|officialleave/.test(key)) group = 'official';
  else if (/경조|bereavementleave/.test(key)) group = 'bereavement';
  else if (/가족돌봄|familycare/.test(key)) group = 'family';
  else if (/출산|육아|모성|parentalleave|maternityleave/.test(key)) group = 'parental';
  else if (/보상휴가|대체휴가|대휴|compensatoryleave/.test(key)) group = 'compensatory';
  else if (/휴가|휴직|leave|반차|반일|^absence$/.test(key)) group = /^(휴가|휴직|leave|absence|반차|반일|오전반차|오후반차|halfday)$/.test(key) ? 'leave' : key;
  if (group) return { group, part, label: part !== 'unspecified' && part !== fromKind ? label + ' · ' + partNames[part] : label };
}

function rowsOf(sheet: Sheet, selection: Selection) {
  const index = selection.columns;
  const assigned = Object.keys(index) as Column[];
  return sheet.rows.slice(selection.header + 1).flatMap((cells, offset) => {
    const cell = (key: Column) => index[key] === undefined ? undefined : cells[index[key]];
    if (assigned.every(key => !text(cell(key)))) return [];
    const employee = text(cell('employee')), request = text(cell('request'));
    return [{ cell, employee: employee.length <= 100 ? employee : '', day: dateOf(cell('day')),
      request: request.length <= 100 ? request : '', row: selection.header + offset + 2 }];
  });
}

export function readApprovals(sheet: Sheet, selection: Selection) {
  const rows: Approval[] = [];
  let skipped = 0;
  const signatures = new Set<string>();
  const baseKey = (row: Approval) => JSON.stringify([row.employee, row.request, row.day, row.end, row.leave.group, row.leave.part]);
  for (const { cell, employee, day, request, row } of rowsOf(sheet, selection)) {
    const state = token(text(cell('status'))), cancellation = token(text(cell('cancelStatus')));
    const status = canceled.has(state) || canceled.has(cancellation) || approved.has(cancellation) ? 'canceled'
      : approved.has(state) ? 'approved' : undefined;
    if (!status && pending.test(state)) continue;
    const end = text(cell('end')) ? dateOf(cell('end')) : day;
    const leave = leaveOf(text(cell('kind')), text(cell('part')));
    if (!employee || !day || !end || end < day || !status || !leave
      || (day !== end && (leave.part === 'am' || leave.part === 'pm' || leave.part === 'half'))) {
      skipped++;
      continue;
    }
    const record: Approval = { employee, day, end, request, row, status, leave };
    const signature = baseKey(record) + status;
    if (signatures.has(signature)) continue;
    signatures.add(signature);
    rows.push(record);
  }
  // A final cancellation linked by the ERP to the same request takes precedence over its approval history.
  const finalCancellations = new Set(rows.filter(row => row.status === 'canceled' && row.request).map(baseKey));
  return { rows: rows.filter(row => row.status === 'canceled' || !finalCancellations.has(baseKey(row))), skipped };
}

export function readAttendance(sheet: Sheet, selection: Selection) {
  const rows: Attendance[] = [];
  let skipped = 0;
  let from = '', to = '';
  const signatures = new Set<string>();
  for (const { cell, employee, day, request, row } of rowsOf(sheet, selection)) {
    if (!employee || !day) { skipped++; continue; }
    const label = text(cell('kind')), kind = token(label);
    const status = text(cell('appliedStatus'));
    const inactive = unapplied.has(token(status)) || unapplied.has(kind);
    const leave = inactive ? undefined : leaveOf(label, text(cell('part')));
    const state = leave ? 'leave' : offTypes.has(kind) ? 'off' : inactive || workTypes.has(kind) ? 'work' : 'unknown';
    const signature = JSON.stringify([employee, day, request, state, kind, leave?.part]);
    if (signatures.has(signature)) continue;
    signatures.add(signature);
    rows.push({ employee, day, request, row, state, label: inactive && status ? status : label || status || '미기재', leave });
    if (!from || day < from) from = day;
    if (day > to) to = day;
  }
  return { rows, skipped, period: { from, to } };
}

export const findingLabels = { missing: '누락', canceled: '취소 미반영', half: '오전·오후 반차 오류' } as const;
export type FindingKind = keyof typeof findingLabels;
export type Finding = { kind: FindingKind; employee: string; day: string; request: string;
  expected: string; recorded: string; approvalRow: number; attendanceRow?: number };

type Day = { day: string; attendance: Attendance[]; approved: Approval[]; canceled: Approval[] };

function sameGroup(a: Leave, b: Leave) {
  return a.group === b.group || a.group === 'leave' || b.group === 'leave';
}

function opposite(a: Part, b: Part) {
  return (a === 'am' && b === 'pm') || (a === 'pm' && b === 'am');
}

function within(day: string, period: Period) {
  return day >= period.from && day <= period.to;
}

export function reconcile(approvals: Approval[], attendance: Attendance[], period: Period) {
  const byEmployee = new Map<string, Map<string, Day>>();
  const findings: Finding[] = [];
  let unverified = 0;
  let compared = 0;
  const knownDates = new Map<string, Day[]>();
  const getDay = (employee: string, day: string) => {
    if (!byEmployee.has(employee)) byEmployee.set(employee, new Map());
    const days = byEmployee.get(employee)!;
    if (!days.has(day)) days.set(day, { day, attendance: [], approved: [], canceled: [] });
    return days.get(day)!;
  };
  for (const record of attendance) {
    if (!within(record.day, period)) continue;
    getDay(record.employee, record.day).attendance.push(record);
  }
  for (const [employee, dates] of byEmployee) {
    knownDates.set(employee, [...dates.values()].filter(day => day.attendance.some(record => record.state !== 'off')));
  }
  for (const approval of approvals) {
    if (approval.end < period.from || approval.day > period.to) continue;
    const days = approval.day === approval.end ? [getDay(approval.employee, approval.day)]
      : (knownDates.get(approval.employee) ?? []).filter(date => date.day >= approval.day && date.day <= approval.end);
    if (!days.length) unverified++;
    for (const day of days) {
      if (compared >= 60000) throw new Error('대조할 날짜별 내역이 많습니다. 기간을 줄여 주세요.');
      day[approval.status].push(approval);
      compared++;
    }
  }

  for (const dates of byEmployee.values()) for (const day of dates.values()) {
    const { approved, canceled, attendance } = day;
    if (!approved.length && !canceled.length) continue;
    if (approved.length + canceled.length + attendance.length > 250)
      throw new Error('한 사번·날짜의 행이 너무 많습니다. 세부 기록이나 중복이 포함되었는지 확인해 주세요.');
    const recordedLeaves = attendance.filter(record => record.leave);
    const unused = new Set(recordedLeaves);
    const outstanding = new Set(approved);
    const relatedIds = new Set([...approved, ...canceled].map(approval => approval.request).filter(Boolean));
    const compatible = (a: Approval, b: Attendance) => sameGroup(a.leave, b.leave!)
      && (!b.request || (a.request ? a.request === b.request : !relatedIds.has(b.request)));
    const sameId = (a: Approval, b: Attendance) => !!a.request && a.request === b.request;
    const report = (kind: FindingKind, approval: Approval, record?: Attendance) => {
      findings.push({ kind, employee: approval.employee, day: day.day, request: approval.request,
        expected: approval.leave.label, recorded: record?.leave?.label ?? record?.label
          ?? (attendance.length ? '승인 건과 일치하는 근태 기록 없음' : '해당 날짜의 근태 내역 없음'),
        approvalRow: approval.row, attendanceRow: record?.row });
    };

    // Assign matching leave first so a valid morning record is not mistaken for a wrong afternoon entry.
    for (const match of [
      (a: Approval, b: Attendance) => sameId(a, b) && a.leave.part === b.leave!.part,
      (a: Approval, b: Attendance) => sameId(a, b) && opposite(a.leave.part, b.leave!.part),
      (a: Approval, b: Attendance) => a.leave.part === b.leave!.part,
      (a: Approval, b: Attendance) => a.leave.part === 'unspecified' || b.leave!.part === 'unspecified'
        || (a.leave.part === 'half' && (b.leave!.part === 'am' || b.leave!.part === 'pm'))
        || (b.leave!.part === 'half' && (a.leave.part === 'am' || a.leave.part === 'pm')),
    ]) {
      for (const approval of outstanding) {
        const record = [...unused].find(entry => compatible(approval, entry) && match(approval, entry));
        if (!record) continue;
        if (opposite(approval.leave.part, record.leave!.part)) report('half', approval, record);
        else if (approval.leave.part !== record.leave!.part || approval.leave.part === 'half') unverified++;
        unused.delete(record);
        outstanding.delete(approval);
      }
    }

    for (const approval of outstanding) {
      const other = [...unused].filter(record => compatible(approval, record));
      const record = other.length === 1 ? other[0] : undefined;
      if (record && opposite(approval.leave.part, record.leave!.part) && outstanding.size === 1
        && !canceled.some(cancel => compatible(cancel, record) && cancel.leave.part === record.leave!.part)) {
        report('half', approval, record);
        unused.delete(record);
      } else if (other.length || attendance.some(entry => entry.state === 'unknown')
        || (attendance.length > 0 && attendance.every(entry => entry.state === 'off'))
        || recordedLeaves.some(entry => sameId(approval, entry))) {
        unverified++;
      } else {
        report('missing', approval, attendance.find(entry => entry.state === 'work'));
      }
    }

    for (const approval of canceled) {
      const record = [...unused].find(entry => sameId(approval, entry) || (
        compatible(approval, entry) && approval.leave.part === entry.leave!.part
        && ![...outstanding].some(active => compatible(active, entry)
          && (active.leave.part === entry.leave!.part || active.leave.part === 'unspecified'))
      ));
      if (record) {
        report('canceled', approval, record);
        unused.delete(record);
      } else if (attendance.some(entry => entry.state === 'unknown')) {
        unverified++;
      }
    }
  }
  findings.sort((a, b) => a.day.localeCompare(b.day) || a.employee.localeCompare(b.employee) || a.approvalRow - b.approvalRow);
  return { findings, compared, unverified };
}
