import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { stripTypeScriptTypes } from 'node:module';

const source = readFileSync(new URL('../../web/src/hr/employeeWork.ts', import.meta.url), 'utf8')
  .replace("import { HR, request } from './api';", "const HR='/api/benefits/hr'; const request=()=>{throw new Error('unexpected network request')};");
const code = stripTypeScriptTypes(source, {mode:'transform'});
const {workDraftCommand, checkedWorkReply} = await import('data:text/javascript;base64,'+Buffer.from(code).toString('base64'));

test('attendance input and confirmation continue the current draft', () => {
  for (const text of ['퇴근 18:00', '출근은 오전 9시', '대상일 2026-11-16', '휴게 0분',
    '퇴근일 2026-11-17', '다음날 퇴근 06:00', '신청 사유는 모바일 기록 누락']) {
    assert.equal(workDraftCommand(text), 'input', text);
  }
  assert.equal(workDraftCommand('작성 내용 확인해줘'), 'review');
  assert.equal(workDraftCommand('이대로 제출해줘'), 'submit');
});

test('new policy, record and calculation requests do not alter attendance fields', () => {
  for (const text of ['퇴근 시간 규정을 알려줘', '출근 기록 조회해줘', '근태 이상 탐지 기준은?',
    '이번 달 근무시간 계산해줘', '출근 09:00 퇴근 18:00 휴게 1시간 근무시간 계산해줘',
    '퇴근 시각 알려줘', '2026-11-16 근태 정정 신청서 작성해줘']) {
    assert.equal(workDraftCommand(text), null, text);
  }
});

test('attendance tables preserve the existing self-only reply contract', () => {
  const reply={kind:'employee_work', title:'근태 분석', text:'시간 미확인 1일', synthetic:true, access_scope:'SELF',
    tables:[{title:'근태 확인표', columns:['날짜','시간'], rows:[['2026-11-16','미확인']]}], sources:[]};
  assert.equal(checkedWorkReply(reply).tables[0].rows[0][1], '미확인');
  assert.throws(()=>checkedWorkReply({...reply, access_scope:'ALL'}));
});

test('calculations from user inputs are read-only reference results', () => {
  const reply = {kind:'employee_work', title:'입력한 근무시간 계산', text:'8시간 00분',
    synthetic:false, access_scope:'REFERENCE', data_source:'USER_INPUT', tables:[], sources:[]};
  assert.equal(checkedWorkReply(reply), reply);
  assert.throws(() => checkedWorkReply({...reply, access_scope:'SELF'}));
  assert.throws(() => checkedWorkReply({...reply, workspace_action:'inbox'}));
  assert.throws(() => checkedWorkReply({...reply, followups:['근태 정정 열어줘']}));
});
