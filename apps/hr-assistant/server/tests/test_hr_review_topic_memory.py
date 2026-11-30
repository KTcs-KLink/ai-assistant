"""Newly connected topics must also work after another question in one chat."""
import pytest
from server import hr_intent

def history(*questions):
    return dict(history=[dict(question=q) for q in questions],overflow_requires_reset=False)

@pytest.mark.parametrize('prior,current',[
 ('사원증을 분실했을 때 재발급은 어디로 신청해야 하나요?','당직근무가 끝나면 언제까지 휴무해야 하나요? 숙직과 일직 차이도 알려줘.'),
 ('당직근무 후 휴무 기준은?','그럼 징계처분 항고는 언제까지 제출해야 하나요?'),
 ('인사기록 변경 서류는?','그럼 사내 봉사활동은 어떻게 처리하나요?'),
 ('포상 절차는?','그럼 고충처리는 언제까지 하나요?'),
])
def test_explicit_new_topic_is_not_forced_into_an_unrelated_followup(prior,current):
    context=hr_intent.prepare_context(current,history(prior))
    assert context.status=='new_topic' and not context.history

@pytest.mark.parametrize('question',[
 '사원증 재교부 절차는?','당직근무 후 휴무 기준은?','징계 항고 방법은?',
 '포상 제출 서류는?','봉사활동 근태 기준은?','인사기록 변경 절차는?',
 '신원보증보험 기간은?','고충처리 기한은?',
])
def test_short_followup_can_reuse_its_actual_new_topic(question):
    context=hr_intent.prepare_context('그럼 서류는 언제까지 내나요?',history(question))
    assert context.history and not context.ambiguous
    assert context.history[0]['question']==question
