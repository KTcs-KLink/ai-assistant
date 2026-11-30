import pytest

from server.hr_policy_detail import has_relevant_text, requested


@pytest.mark.parametrize(('question', 'relevant_rule'), [
    ('연차 승인 대기 알림이 몇 분 간격으로 와요?', '연차 승인 대기 알림은 한 시간마다 발송한다.'),
    ('퇴직 후 회사 이메일을 얼마나 오래 보관해요?', '퇴직자의 이메일 보관 기간은 서비스별로 정한다.'),
    ('모바일 출퇴근 허용 반경은 어디까지예요?', '모바일 출퇴근 위치 인증은 고정 반경을 적용한다.'),
])
def test_policy_detail_looks_for_evidence_about_the_requested_setting(question, relevant_rule):
    detail = requested(question)
    assert detail
    assert not has_relevant_text(detail, [{'section': '근태 규정', 'text': '근무기록을 관리한다.'}])
    assert has_relevant_text(detail, [{'section': '업무 안내', 'text': relevant_rule}])


@pytest.mark.parametrize('question', [
    '내 모바일 출근 기록 보여줘',
    '퇴사할 때 연차는 어떻게 신청해요?',
    '연차를 신청하고 팀장 결재를 받고 싶어요',
])
def test_personal_and_workflow_requests_keep_their_existing_routes(question):
    assert requested(question) is None
