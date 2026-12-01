import assert from 'node:assert/strict';
import test from 'node:test';
import { continuesRecruitment, RECRUITMENT_ROLE_EXAMPLES, recruitmentDraftCommand, recruitmentDraftContent } from '../../web/src/hr/recruitmentChat.ts';

test('a recruitment command on the first line separates the form data from the request', () => {
  assert.equal(recruitmentDraftContent('채용공고 작성'), '');
  assert.equal(recruitmentDraftContent('채용공고 작성\nAI 엔지니어'), 'AI 엔지니어');
  assert.equal(recruitmentDraftContent('잡코리아 채용공고 작성해 주세요：\r\n직무명: 교육 운영 담당자\r\n급여: 월 320만원'),
    '직무명: 교육 운영 담당자\n급여: 월 320만원');
  assert.equal(recruitmentDraftContent('새 채용공고를 작성해줘\n근무지: 서울'), '근무지: 서울');
});

test('the plain drafting request enters the same single-role flow as the custom command', () => {
  for (const text of ['채용공고 작성해줘','채용 공고 작성해 주세요','채용공고 작성','채용공고 맞춤 작성']) {
    assert.deepEqual(recruitmentDraftCommand(text),{template:'jobkorea_custom',body:''},text);
  }
  assert.deepEqual(recruitmentDraftCommand('채용공고 작성해줘\n직무: AI 엔지니어'), {
    template:'jobkorea_custom',body:'직무: AI 엔지니어',
  });
  assert.equal(recruitmentDraftCommand('잡코리아 채용공고 작성해줘')?.template,'jobkorea');
});

test('the job title can be supplied in the next chat message', () => {
  for (const text of ['AI 엔지니어','서비스 QA','급여 담당자','데이터팀에서 데이터 분석가 2명을 채용할 거야.',
    '직무: AI 엔지니어\n인원: 2명']) {
    assert.deepEqual(recruitmentDraftCommand(text,true),{template:'jobkorea_custom',body:text},text);
    assert.equal(recruitmentDraftCommand(text),null,text);
  }
  for (const text of ['안녕하세요!','연차','연차 몇 개 남았어','내 급여명세서','정기 급여 지급일','채용공고 작성 규정',
    '병가 때 진단서는 언제 제출해야 하나요?','연차 사용 내역 조회해줘','채용공고 목록 보여줘']) {
    assert.equal(recruitmentDraftCommand(text,true),null,text);
  }
});

test('the job cards and a role on its own line use the same draft flow', () => {
  for (const role of RECRUITMENT_ROLE_EXAMPLES) {
    assert.deepEqual(recruitmentDraftCommand(role,true),{template:'jobkorea_custom',body:role},role);
  }
  const brief = 'FDE engineer\n고객 현장에서 요구사항을 파악하고 AI 솔루션을 구축하는 업무입니다.';
  const expected = {template:'jobkorea_custom',body:brief};
  assert.deepEqual(recruitmentDraftCommand('채용공고 작성\n'+brief),expected);
  assert.deepEqual(recruitmentDraftCommand(brief,true),expected);
});

test('job titles, unmarked briefs, and questions do not start a draft', () => {
  for (const message of [
    'AI 엔지니어',
    '직무명: 데이터 분석가\n근무지: 서울',
    '교육 운영 담당자를 채용합니다. 근무지는 서울입니다.',
    '채용공고 작성은 어떻게 하나요?',
    '채용공고 작성 규정 알려줘',
    '공고 확인하는 법을 알려줘\n채용공고 작성\nAI 엔지니어',
    '정기 급여 지급일은 언제인가요?',
  ]) assert.equal(recruitmentDraftContent(message), null, message);
});

test('only clearly scoped follow-ups can edit the immediately preceding draft', () => {
  for (const message of ['근무지: 서울', '급여를 월 350만원으로 바꿔줘', '담당자에게 확인 요청해줘']) {
    assert.ok(continuesRecruitment(message), message);
  }
  for (const message of [
    'AI 엔지니어',
    '연차는 언제부터 쓸 수 있나요?',
    '급여: 언제 지급되나요?',
    '채용공고 작성\n상담사',
    '12월 9일은 휴일인가요?',
    '정기 지급일을 설명해줘\n급여: 320만원',
  ]) assert.equal(continuesRecruitment(message), false, message);
});

test('customized drafting has its own command and only then accepts vacancy details as follow-ups', () => {
  assert.deepEqual(recruitmentDraftCommand('채용공고 맞춤 작성\n대전에서 AI 엔지니어 2명을 채용할 거야.'), {
    template:'jobkorea_custom', body:'대전에서 AI 엔지니어 2명을 채용할 거야.',
  });
  assert.equal(recruitmentDraftCommand('채용공고 맞춤 작성은 어떻게 하나요?'),null);
  assert.equal(continuesRecruitment('기업명은 KTcs이고, 사내 AI 서비스 개발 업무야.',false),false);
  for (const text of ['기업명은 KTcs이고, 사내 AI 서비스 개발 업무야.','직무 2: 서비스 QA','다른 직무도 정규직',
    '공고 내용 수정: 직무: 선임 AI 엔지니어']) {
    assert.equal(continuesRecruitment(text,true),true,text);
  }
  for (const text of ['정규직 연차 기준 알려줘','채용 조건은 어떻게 되나요?','내 급여명세서 보여줘']) {
    assert.equal(continuesRecruitment(text,true),false,text);
  }
});
