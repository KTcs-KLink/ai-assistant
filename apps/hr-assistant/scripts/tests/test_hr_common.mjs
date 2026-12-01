import test from 'node:test';
import assert from 'node:assert/strict';
import { isCommonDraftTarget, isCommonFieldInput, isCommonPolicyQuestion } from '../../web/src/hr/commonWork.ts';

test('COMMON followups stay on their active form and policy questions leave it', () => {
  assert.equal(isCommonDraftTarget('employee:career_cert'), true);
  assert.equal(isCommonDraftTarget('approval:career_cert'), false);
  assert.equal(isCommonFieldInput('제출처는 시연은행이야', 'employee:employment_cert'), true);
  assert.equal(isCommonFieldInput('회의일은 11월 23일이야', 'employee:minutes'), true);
  assert.equal(isCommonFieldInput('회의 내용: 안내 문구를 검토했다.', 'employee:minutes'), true);
  assert.equal(isCommonFieldInput('전사문: 회의록 작성 기준을 논의했다.', 'employee:minutes'), true);
  assert.equal(isCommonFieldInput('용도는 무엇인가요?', 'employee:employment_cert'), false);
  assert.equal(isCommonFieldInput('제출처는 시연은행', 'employee:leave_request'), false);
  assert.equal(isCommonPolicyQuestion('회의록 작성 기준을 정리해줘'), true);
  assert.equal(isCommonPolicyQuestion('결과보고서 작성해줘\n내용: 기존 규정을 논의했다.'), false);
});
