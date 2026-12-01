"""Regression checks for narrow answers derived from the reviewed local corpus."""
import pytest

from server import hr_answer, hr_evidence, hr_intent, hr_review_expansion, hr_rule_facts, hr_source_scope, hr_tools


@pytest.fixture(scope="module")
def reviewed_rows():
    if not (hr_review_expansion.DATA / "manifest.json").is_file():
        pytest.skip("The reviewed local HR corpus is needed for these checks.")
    with pytest.MonkeyPatch.context() as env:
        for key in ("KLINK_HR_REVIEW_EXPANSION", "KLINK_HR_DOMAIN_CONNECTION", "KLINK_SUPABASE_HOLD"):
            env.setenv(key, "1")
        return hr_review_expansion.corpus()[0]


@pytest.mark.parametrize("question, expected", [
    ("근로 기간이 1년 미만이라도 유급휴가가 발생하나요?", ("1개월 개근", "1일의 유급휴가")),
    ("오래 일하면 유급 연차 일수를 어떻게 더해 주나요? 더한 뒤 최대 일수도 궁금해요.",
     ("3년 이상", "최초 1년", "2년마다", "1일", "최대 25일", "80퍼센트", "15일")),
    ("근속 기간에 따라 가산되는 유급휴가와 총 상한이 궁금합니다.",
     ("3년 이상", "최초 1년", "2년마다", "1일", "최대 25일")),
    ("직원 연차휴가의 계산기간 시작일과 마지막 날은 입사일 기준으로 어떻게 정하나요?",
     ("전년도 입사일부터", "해당 연도 입사일의 전날까지")),
    ("연차를 1년 단위로 볼 때 입사 기념일을 기준으로 한 기간은 언제부터 언제까지예요?",
     ("전년도 입사일부터", "해당 연도 입사일의 전날까지")),
    ("교대제 직원은 연차를 어떤 단위로 쪼개서 쓰나요?", ("반일 단위", "30분 단위")),
    ("토요일에 회사가 출근하라고 하는 건 어떤 경우인가요?", ("업무상 필요", "출근을 명할 수")),
    ("직원 보수를 산정할 때 한 달치 계산기간은 며칠부터 며칠까지인가요?", ("전월 16일", "당월 15일")),
    ("한전 직원 월 보수에 반영되는 기간의 시작일과 마지막 날을 알려주세요.", ("전월 16일", "당월 15일")),
    ("직원 성과연봉을 언제 지급하고 지급률을 얼마로 할지 결정하는 사람은 누구인가요?",
     ("지급 시기", "지급률", "급여담당부서장")),
    ("성과연봉 지급 시점과 비율을 정하는 권한은 어느 부서의 책임자에게 있나요?",
     ("지급 시기", "지급률", "급여담당부서장")),
    ("기준급 항목과 산정 기간이 궁금해요.", ("기본연봉과 직무연봉", "6월 16일", "12월 15일")),
    ("기준급 조정 날짜와 승진 시 기준 날짜가 궁금해요.", ("6월 16일", "12월 16일", "발령일자")),
    ("퇴사 시 보수 전액 지급 예외를 설명해 주세요.", ("발령일까지", "5년 이상", "15일 이상 근무한 후", "업무상 질병·부상")),
    ("명퇴 근속연수에서 직위 해제와 정직도 제외하나요?", ("20년 이상", "직위해제 기간과 정직 기간은 모두 제외")),
    ("명예퇴직을 신청할 때 어느 책임자를 거쳐 누구에게 접수해야 하나요?",
     ("소속 처(실)장 또는 1차사업소장", "본사 인사담당부서장")),
    ("명퇴 신청서를 본사에 올리려면 거치는 사람과 최종 제출처가 어디예요?",
     ("소속 처(실)장 또는 1차사업소장", "본사 인사담당부서장")),
    ("60세 생일이 지난 직원이 원하는 조기퇴직은 처리 가능한가요?", ("만 60세 생일", "본인이", "처리할 수")),
    ("신규 채용 면접위원을 내부 인력으로만 구성할 수 있나요?", ("절반 이상을 외부위원", "외부전문가")),
    ("1직급을 뽑을 때와 2직급부터 4직급을 뽑을 때, 마지막 합격 결정권이 누구에게 있나요?",
     ("상임인사위원회", "1직급은 사장", "2·3·4직급은 인사담당상임이사")),
    ("공채에서 최종합격자 결정은 직급별로 누가 맡나요?",
     ("상임인사위원회", "1직급은 사장", "2·3·4직급은 인사담당상임이사")),
    ("보직을 배정할 때 직원 희망과 자격 요건은 둘 다 고려하나요?",
     ("자격 요건에 가장 적합", "기회를 균등하게", "희망은 가능한 한")),
])
def test_verified_rule_uses_current_source_without_model(monkeypatch, reviewed_rows, question, expected):
    monkeypatch.setenv("KLINK_HR_INTEGRATED", "1")
    monkeypatch.setenv("KLINK_HR_INTENT_MODE", "llm")
    monkeypatch.setattr(hr_evidence, "corpus", lambda: (reviewed_rows,))
    monkeypatch.setattr(hr_evidence, "summary", lambda: {})
    monkeypatch.setattr(hr_source_scope, "held_named_documents", lambda *_: [])
    monkeypatch.setattr(hr_intent, "understand", lambda *_a, **_kw: pytest.fail("Model path used for a verified rule"))
    assert hr_tools.fast_tool(question) == "search_hr_rules"
    result = hr_answer.generate(question)
    assert result["status"] == "answered", result.get("validation")
    assert result["answer_method"] == "SOURCE_EXTRACTED_FACTS" and result["provider_calls"] == []
    assert len(result["sources"]) == 1 and result["source_conditions"]
    assert all(term in " ".join(p["text"] for p in result["paragraphs"]) for term in expected)
    original = result["sources"][0]["text"]
    assert all(c["quote"] in original for p in result["paragraphs"] for c in p["citations"])


def test_seniority_rule_uses_source_limits_and_preserves_unknown_exceptions(reviewed_rows):
    source = next(row for row in reviewed_rows if row["title"] == "취업규칙"
                  and hr_evidence.article_key(hr_evidence.section_heading(row["section"])) == (29, 0))
    changed = source["text"].replace("총 휴가일수는 25일", "총 휴가일수는 23일")
    assert "최대 23일" in hr_rule_facts.annual_leave_seniority(changed)[0][0]
    with_exception = changed.replace("23일을 한도로 한다.", "23일을 한도로 한다. 다만 별도 기준을 적용한다.")
    assert not hr_rule_facts.annual_leave_seniority(with_exception)


def test_overtime_answer_uses_both_verified_articles_and_preserves_the_exception(monkeypatch, reviewed_rows):
    monkeypatch.setenv("KLINK_HR_INTEGRATED", "1")
    monkeypatch.setenv("KLINK_HR_INTENT_MODE", "llm")
    monkeypatch.setattr(hr_evidence, "corpus", lambda: (reviewed_rows,))
    monkeypatch.setattr(hr_evidence, "summary", lambda: {})
    monkeypatch.setattr(hr_source_scope, "held_named_documents", lambda *_: [])
    monkeypatch.setattr(hr_intent, "understand", lambda *_a, **_kw: pytest.fail("Verified articles called the model"))
    result = hr_answer.generate(hr_rule_facts.OVERTIME_POLICY_QUESTION)
    assert result["status"] == "answered", result.get("validation")
    assert result["answer_method"] == "SOURCE_EXTRACTED_FACTS" and not result["provider_calls"]
    assert "출장비" in result["paragraphs"][0]["text"] and "적용하지 않습니다" in result["paragraphs"][0]["text"]
    assert "근무명령서" in result["paragraphs"][1]["text"]
    sources = {source["id"]: source for source in result["sources"]}
    assert len(sources) == 2
    for paragraph in result["paragraphs"]:
        for citation in paragraph["citations"]:
            assert citation["quote"] in sources[citation["source_id"]]["text"]


def test_scheduled_return_followup_uses_the_verified_clause_and_previous_question(monkeypatch, reviewed_rows):
    monkeypatch.setenv("KLINK_HR_INTEGRATED", "1")
    monkeypatch.setenv("KLINK_HR_INTENT_MODE", "llm")
    monkeypatch.setattr(hr_evidence, "corpus", lambda: (reviewed_rows,))
    monkeypatch.setattr(hr_evidence, "summary", lambda: {})
    monkeypatch.setattr(hr_source_scope, "held_named_documents", lambda *_: [])
    monkeypatch.setattr(hr_intent, "understand", lambda *_a, **_kw: pytest.fail("Model path used for a verified rule"))
    previous = "휴직을 예정대로 끝내고 회사에 돌아오면 복직일은 언제인가요?"
    question = "그날 복직원도 꼭 내야 하나요?"
    result = hr_answer.generate(question, conversation_context={"history": [{"question": previous}]})
    assert result["answer_method"] == "SOURCE_EXTRACTED_FACTS" and result["provider_calls"] == []
    assert result["conversation_context"]["used_turns"] == [1]
    assert not result["conversation_context"]["history_as_evidence"]
    assert result["paragraphs"][0]["text"] == (
        "예정대로 복직하는 경우에는 복직원 제출 없이 복직발령을 시행할 수 있습니다.")
    source = result["sources"][0]
    assert source["section"].endswith("제55조 복직")
    assert result["paragraphs"][0]["citations"][0]["quote"] in source["text"]
    assert not hr_rule_facts.scheduled_return_application(
        source["text"].replace("시행할 수 있다", "시행하여야 한다", 1))


@pytest.mark.parametrize("prior, question", [
    ("질병휴직을 예정대로 끝내고 돌아오면 복직일은?", "그날 복직원도 꼭 내야 하나요?"),
    ("휴직을 예정대로 끝내고 돌아오면 복직일은?", "그날 복직원 제출처는 어디인가요?"),
    ("휴직을 예정대로 끝내지 못하면 복직일은?", "그날 복직원도 꼭 내야 하나요?"),
])
def test_scheduled_return_facts_do_not_apply_to_a_different_scenario(prior, question):
    context = hr_intent.prepare_context(question, {"history": [{"question": prior}]})
    assert context.history and hr_rule_facts.match_return_followup(question, context.history[-1]) is None


def test_retirement_workdays_use_original_threshold_and_period(reviewed_rows):
    question = "퇴직월 보수는 어떤 예외에 전액 지급하나요?"
    rule = hr_rule_facts.match(question)
    source = next(row for row in reviewed_rows if row["title"] == "연봉 및 복리후생관리규정"
                  and row["section"].endswith(" > 제18조 지급기준"))
    changed = source["text"].replace("5년 이상 근속", "6년 이상 근속").replace("직원이 15", "직원이 17")
    assert "6년 이상 근속" in rule.render(changed)[1][0]
    assert "17일 이상 근무한 후" in rule.render(changed)[1][0]
    text = "퇴직하는 달에 15일 이상 근무하고 퇴직하면 최종 보수월액 전액을 지급합니다."
    draft = hr_answer.Draft(status="answered", missing_information=[], paragraphs=[
        hr_answer.Paragraph(text=text, citations=[hr_answer.Citation(source_id=source["id"], quote=source["text"])])
    ])
    with pytest.raises(hr_answer.AnswerUnavailable) as error:
        hr_answer.finalize_grounded_summary(draft, [source], question)
    assert error.value.code == "UNSUPPORTED_WORKDAY_PERIOD"


@pytest.mark.parametrize("question", [
    "승진 면접위원을 전부 내부위원으로 구성해도 되나요?",
    "기준급 조정일과 기준급 구성 항목을 알려주세요.",
    "단시간근로자의 교대 근무와 연차 사용 단위는 어떻게 되나요?",
    "인사관리규정 제47조 기준으로 폐직된 직원의 조기퇴직이 의무인가요?",
    "장기근속 가산 연차를 인사 포털에서 취소할 수 있는 시각은 언제인가요?",
    "입사일 기준 연차 계산기간이 끝나기 전에 승인된 휴가의 포털 취소 마감은 언제인가요?",
    "채용 최종 합격자는 누가 정하고 결과 문자는 몇 시에 보내나요?",
    "6직급 공채 최종 합격자 결정권은 누구에게 있나요?",
    "월별 급여명세서가 사내 포털에 공개되는 시각이 규정으로 몇 시로 정해져 있나요?",
    "성과연봉과 경영평가 성과급의 지급률은 어느 부서가 각각 정하나요?",
    "명예퇴직 신청서 제출처와 포털 접수 마감 시각을 알려주세요.",
    "특수직위의 보직 기간과 보직 부여 원칙을 알려주세요.",
    "직원 자격과 희망이 다르면 누가 보직을 결정하나요?",
    "보직을 변경할 때도 자격과 개인의 희망을 반영하나요?",
])
def test_other_scopes_do_not_use_a_narrow_answer(question):
    assert hr_rule_facts.match(question) is None


@pytest.mark.parametrize("question, context", [
    ("공개경쟁 채용의 전형을 설계할 때 규정상 활용할 수 있는 선발 방법과 외부전문가 참여 요건은 무엇인가요? "
     "면접위원 구성에 관한 기준도 함께 알려주세요.", None),
    (hr_rule_facts.OVERTIME_POLICY_QUESTION, None),
    ("그날 복직원도 꼭 내야 하나요?",
     {"history": [{"question": "휴직을 예정대로 끝내고 회사에 돌아오면 복직일은 언제인가요?"}]}),
    ("명예퇴직 시기도 정년퇴직처럼 3월 31일과 9월 30일로 고정인가요?", None),
])
def test_direct_rule_switch_off_reaches_normal_question_understanding(monkeypatch, question, context):
    monkeypatch.setenv("KLINK_HR_INTEGRATED", "1")
    monkeypatch.setenv("KLINK_HR_INTENT_MODE", "llm")
    monkeypatch.setenv("KLINK_HR_DIRECT_RULE_ANSWERS", "0")
    monkeypatch.setattr(hr_evidence, "summary", lambda: {})
    monkeypatch.setattr(hr_source_scope, "held_named_documents", lambda *_: [])

    def unexpected_shortcut(*args, **kwargs):
        pytest.fail("A direct rule answer ran with the switch off")

    monkeypatch.setattr(hr_rule_facts, "match", unexpected_shortcut)
    monkeypatch.setattr(hr_rule_facts, "match_return_followup", unexpected_shortcut)
    monkeypatch.setattr(hr_rule_facts, "overtime_references", unexpected_shortcut)
    monkeypatch.setattr(hr_evidence, "search", unexpected_shortcut)

    class NormalQuestionPathReached(Exception):
        pass

    def understand(received, *args, **kwargs):
        assert received == question
        raise NormalQuestionPathReached

    monkeypatch.setattr(hr_intent, "understand", understand)
    with pytest.raises(NormalQuestionPathReached):
        hr_answer.generate(question, conversation_context=context)
