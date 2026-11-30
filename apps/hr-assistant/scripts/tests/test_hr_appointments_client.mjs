import test from 'node:test';
import assert from 'node:assert/strict';
import { isAppointmentPolicyQuestion, isProfileChangeInput, isProfileChangeRequest } from '../../web/src/hr/appointments.ts';

test('D01-03 field continuation requires an open profile form', () => {
  for (const text of ['새 주소: 시연로 1', '연락처는 010-0000-0000', '사유는 이사', '신청 사유: 등록 정보 정정']) {
    assert.equal(isProfileChangeInput(text, 'employee:profile_change'), true);
    assert.equal(isProfileChangeInput(text, 'employee:leave_request'), false);
    assert.equal(isProfileChangeInput(text), false);
  }
  for (const text of ['내 인사정보 조회해줘', '주소는 언제 변경하나요?', '발령일자 규정 알려줘']) {
    assert.equal(isProfileChangeInput(text, 'employee:profile_change'), false);
  }
});

test('policy questions and negated requests do not open profile applications', () => {
  for (const text of ['내 주소를 변경하고 싶어', '인사정보 변경 신청서 작성해줘', '내 연락처 바꿔줘']) {
    assert.equal(isProfileChangeRequest(text), true);
    assert.equal(isAppointmentPolicyQuestion(text), false);
  }
  for (const text of ['인사정보 변경 신청서 작성 방법을 알려줘', '인사발령안 작성 기준을 알려줘', '주소 변경 규정 알려줘']) {
    assert.equal(isProfileChangeRequest(text), false);
    assert.equal(isAppointmentPolicyQuestion(text), true);
  }
  assert.equal(isProfileChangeRequest('인사정보 변경 신청서 작성하지 마'), false);
  assert.equal(isProfileChangeRequest('신청 사유: 주소 변경 요청'), false);
});
