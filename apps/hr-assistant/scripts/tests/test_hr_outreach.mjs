import test from 'node:test';
import assert from 'node:assert/strict';
import { isOutreachRequest } from '../../web/src/hr/outreachCommands.ts';

test('mail and Teams delivery requests create outreach drafts', () => {
  for (const text of ['인사 담당자에게 이메일 보내줘', '이 내용 Teams로 보내줘', '급여 정정에 관해 팀즈로 전달해줘', '담당자 문의 메일 초안 작성해줘']) {
    assert.equal(isOutreachRequest(text), true, text);
  }
});
test('policy questions and cancelled sends do not start outreach', () => {
  for (const text of ['Teams 전송 방법 알려줘', '이메일 보내지 마', 'Teams로 어떻게 보내나요?', '회의록 작성해줘']) {
    assert.equal(isOutreachRequest(text), false, text);
  }
});
