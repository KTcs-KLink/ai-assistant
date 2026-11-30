import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { stripTypeScriptTypes } from 'node:module';

// Load the production predicates; request helpers are not invoked by these checks.
const source = readFileSync(new URL('../../web/src/hr/formDraft.ts', import.meta.url), 'utf8');
const code = stripTypeScriptTypes(source, { mode: 'transform' }).replace(/^import .* from .*;\r?\n/gm, '');
const { isFormDraftRequest, isFormFieldInput } = await import('data:text/javascript;base64,' + Buffer.from(code).toString('base64'));

test('education and self-evaluation aliases open the existing editable form flow', () => {
  for (const question of ['교육훈련 신청서 작성해줘', '교육 참가 신청서 만들어줘',
    '자기평가서 작성해줘', '자기실적평가서 작성해줘']) assert.equal(isFormDraftRequest(question), true, question);
});

test('policy and personal record questions remain information requests', () => {
  for (const question of ['교육 신청서 작성 방법을 알려줘', '근무성적평정 기준과 절차를 알려줘',
    '인사평가 자기기술서는 어떻게 작성하나요?', '내 교육 이수 현황 보여줘',
    '교육훈련 규정 알려주고 교육 신청서 작성해줘', '근무성적평정 기준 설명하고 자기평가서 작성해줘'])
    assert.equal(isFormDraftRequest(question), false, question);
});

test('labelled education and evaluation values can continue the open form', () => {
  for (const text of ['교육 과정: 업무 자동화 입문\n교육일: 12월 3일\n사유: 반복 업무 개선',
    '평가 기간: 2026년 하반기\n목표: 문서 개선', '주요 실적: 안내서 3건 정리\n개선 계획: 월 1회 점검'])
    assert.equal(isFormFieldInput(text), true);
  assert.equal(isFormFieldInput('평가 기준은 무엇인가요?'), false);
});
