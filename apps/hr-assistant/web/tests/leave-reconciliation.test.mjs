import assert from 'node:assert/strict';
import test from 'node:test';
import { missingColumns, readApprovals, readAttendance, reconcile, suggestedSelection } from '../src/hr/leaveReconciliationData.ts';

const approvalHeader = ['사원번호', '휴가시작일', '휴가종료일', '결재상태', '휴가종류', '반차구분', '신청번호', '취소결재상태'];
const attendanceHeader = ['사번', '근태일자', '근태구분', '시간대', '원신청번호', '근태반영상태'];
const day = '2026-11-30';
const approval = (employee, status, part = '', id = '', end = day, cancel = '') =>
  [employee, day, end, status, '연차', part, id, cancel];
const attendance = (employee, kind, part = '', id = '', applied = '', date = day) =>
  [employee, date, kind, part, id, applied];

function compare(approved, recorded, period = { from: day, to: day }) {
  const a = { name: '승인', rows: [['ERP 내보내기'], approvalHeader, ...approved] };
  const b = { name: '근태', rows: [attendanceHeader, ...recorded] };
  return reconcile(
    readApprovals(a, suggestedSelection([a], 'approvals')).rows,
    readAttendance(b, suggestedSelection([b], 'attendance')).rows,
    period,
  );
}

test('reports the requested three differences and leaves normal and pending records out', () => {
  const result = compare([
    approval('001', '결재완료', '오전', 'R1'),
    approval('002', '취소완료', '오후', 'R2'),
    approval('003', '최종 승인', '오전', 'R3'),
    approval('004', '승인', '', 'R4'),
    approval('005', '취소', '오후', 'R5'),
    approval('006', '취소대기', '오후', 'R6'),
    approval('007', '반려', '오후', 'R7'),
    approval('008', '승인'),
  ], [
    attendance('001', '정상근무'),
    attendance('002', '연차(오후반차)', '', 'R2'),
    attendance('003', '연차', '오후', 'R3'),
    attendance('004', '연차', '', 'R4'),
    attendance('005', '오후 반차', '', 'R5', '취소'),
    attendance('006', '오후 반차', '', 'R6'),
  ]);
  assert.deepEqual(result.findings.map(row => [row.employee, row.kind, row.approvalRow, row.attendanceRow]),
    [['001', 'missing', 3, 2], ['002', 'canceled', 4, 3], ['003', 'half', 5, 4], ['008', 'missing', 10, undefined]]);
  assert.match(result.findings[3].recorded, /근태 내역 없음/);
});

test('keeps morning and afternoon approvals separate on the same date', () => {
  const result = compare([
    approval('same', '승인', '오후'), approval('same', '승인', '오전'),
  ], [attendance('same', '오전 반차')]);
  assert.deepEqual(result.findings.map(row => [row.kind, row.expected]), [['missing', '연차 · 오후 반차']]);
});

test('uses ERP-linked final cancellation and suppresses duplicate preview rows', () => {
  const original = approval('same', '승인', '오전', 'R1');
  const result = compare([original, approval('same', '결재완료', '오전', 'R1', day, '승인'), original],
    [attendance('same', '오전 반차', '', 'R1'), attendance('same', '오전 반차', '', 'R1')]);
  assert.equal(result.compared, 1);
  assert.deepEqual(result.findings.map(row => row.kind), ['canceled']);
});

test('keeps a replacement approval from looking like unreflected cancellation', () => {
  const result = compare(
    [approval('temp', '취소완료', '오전'), approval('temp', '승인', '오전', 'R2'),
      approval('different', '승인', '오전'), approval('different', '취소완료', '오후')],
    [attendance('temp', '오전 반차'), attendance('different', '오전 반차'), attendance('different', '오후 반차')],
  );
  assert.deepEqual(result.findings.map(row => [row.employee, row.kind]), [['different', 'canceled']]);
});

test('uses actual dated attendance and skips off days in a multi-day approval', () => {
  const result = compare([approval('shift', '승인', '종일', '', '2026-12-03')], [
    attendance('shift', '연차', '종일'),
    attendance('shift', '휴무', '', '', '', '2026-12-01'),
    attendance('shift', '정상', '', '', '', '2026-12-02'),
  ], { from: day, to: '2026-12-03' });
  assert.deepEqual(result.findings.map(row => [row.kind, row.day]), [['missing', '2026-12-02']]);
});

test('does not infer a half-day segment or attendance meaning from an unknown code', () => {
  const result = compare([approval('A', '승인', '오전'), approval('B', '승인', '오후')],
    [attendance('A', '반차'), attendance('B', 'X07')]);
  assert.deepEqual(result.findings, []);
  assert.equal(result.unverified, 2);
});

test('finds the sheet and header row and normalizes supported date forms', () => {
  const exportSheet = { name: '승인', rows: [['ERP 휴가 내역'], approvalHeader, ['00021', '2026. 11. 30.', new Date(day), '승인', '연차', '오전']] };
  const selection = suggestedSelection([{ name: '안내', rows: [['사용 방법']] }, exportSheet], 'approvals');
  assert.equal(selection.sheet, 1);
  assert.equal(selection.header, 1);
  const { rows, skipped } = readApprovals(exportSheet, selection);
  assert.equal(skipped, 0);
  assert.equal(rows[0].day, day);
  assert.equal(rows[0].employee, '00021');
  assert.deepEqual(missingColumns('approvals', { employee: 0, day: 1, kind: 2 }).map(field => field.key), ['status']);
});
