"""HR rules, membership, source provenance, workflow staleness and reminder boundaries."""
from copy import deepcopy
from datetime import date
import hashlib
import importlib
import json

from fastapi.testclient import TestClient
import pytest

from server import benefits_api, hr_api, hr_policy, hr_evidence, hr_answer, hr_forms, hr_runtime, supabase_bridge
from server.benefit_rules import BenefitProfile
from server.tests.test_hr_welfare import originals

DAY = date(2026, 11, 7)
# Generic approval-validator fixture, confined to tests. Never served by the welfare catalog.
TEST_PROFILE = BenefitProfile(employment_consent=True,family_consent=True,hire_date=date(2023,1,1),employment_type="regular",children_ages=[5],household_size=2)


@pytest.fixture
def hr(tmp_path, monkeypatch, originals):
    monkeypatch.setenv("KLINK_DATA_DIR", str(tmp_path/"app"))
    monkeypatch.setenv("KLINK_BENEFITS_DEMO", "true")
    for name in ["KLINK_ENV_FILE", "KLINK_LOCAL_REVIEWED_UNITS", "KLINK_HR_POLICIES_FILE", "KLINK_HR_APPROVALS_FILE", "KLINK_HR_FORMS_FILE", "KLINK_HR_FORMS_DIR"]:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(supabase_bridge, "settings", lambda: ("", ""))
    monkeypatch.setattr(hr_policy, "today", lambda: DAY)
    benefits_api.SESSIONS.clear()
    hr_runtime.WINDOWS.clear()
    hr_runtime.COUNTS.clear()
    app = importlib.reload(importlib.import_module("server.app")).app
    with TestClient(app) as client:
        assert client.post("/api/benefits/session/demo").status_code == 200
        assert client.post("/api/benefits/profile/example").status_code == 410
        yield client, app
    benefits_api.SESSIONS.clear()


def company_policy():
    quote='Unit test condition only; not a company regulation.'
    return hr_policy.Policy(id='unit-policy',company='KTCS',version='test-only-1',title='Unit test',category='test',value='test',
        effective_from=date(2026,1,1),conditions_complete=True,checklist=['test'],
        conditions=[hr_policy.Condition(id='employment',label='test',kind='employment',employment_types=['regular'])],
        source=hr_policy.Source(id='TEST-POLICY-1',company='KTCS',version='test-only-1',title='Unit test',section='test',quote=quote,sha256=hashlib.sha256(quote.encode()).hexdigest()))


def approval(policy):
    return hr_policy.Approval(policy_id=policy.id, company="KTCS", version=policy.version,
        policy_sha256=policy.digest(), source_sha256=policy.source.sha256, approval_ref="TEST-APPROVAL-NOT-REAL", approved_on=DAY)


def test_independent_approval_and_exact_version_are_required():
    policy = company_policy()
    result = hr_policy.evaluate(policy, TEST_PROFILE, [], company="KTCS", as_of=DAY)
    assert result["status"] == "needs_review" and not result["production_verified"]
    approved = approval(policy)
    assert hr_policy.evaluate(policy, TEST_PROFILE, [approved], company="KTCS", as_of=DAY)["production_verified"]
    changed = policy.model_copy(update={"value": "변경된 금액"})
    assert hr_policy.evaluate(changed, TEST_PROFILE, [approved], company="KTCS", as_of=DAY)["status"] == "needs_review"


@pytest.mark.parametrize("change", [dict(company="DEMO"), dict(version="wrong"), dict(policy_sha256="0"*64), dict(source_sha256="0"*64), dict(approved_on=date(2026, 12, 1)), dict(expires_on=date(2026, 11, 6))])
def test_wrong_company_version_hash_future_or_expired_approval_cannot_grant(change):
    policy = company_policy()
    original = approval(policy).model_dump()
    # The intentionally wrong company is an object with no authority, not a valid approval artifact.
    if "company" in change:
        assert hr_policy.evaluate(policy, TEST_PROFILE, [], company="DEMO", as_of=DAY)["status"] == "needs_review"
    else:
        bad = hr_policy.Approval(**(original|change))
        assert not hr_policy.evaluate(policy, TEST_PROFILE, [bad], company="KTCS", as_of=DAY)["production_verified"]


def test_regulation_expiry_and_incomplete_dependencies_override_true_conditions():
    policy = company_policy()
    for patch in [dict(effective_to=date(2026, 11, 6)), dict(conditions_complete=False), dict(unresolved=["필수 예외 조문 미확인"])]:
        changed = policy.model_copy(update=patch)
        result = hr_policy.evaluate(changed, TEST_PROFILE, [approval(changed)], company="KTCS", as_of=DAY)
        assert result["status"] == "needs_review"




@pytest.mark.parametrize("types,status", [(["regular"], "ineligible"), (["part_time"], "eligible")])
def test_structured_exclusions_are_evaluated_instead_of_only_displayed(types, status):
    policy = company_policy().model_copy(update={"exceptions": ["가상 테스트 제외 대상"],
        "exclusions": [[hr_policy.Condition(id="excluded", label="지원 제외 고용형태", kind="employment", employment_types=types)]]})
    assert hr_policy.evaluate(policy, TEST_PROFILE, [approval(policy)], company="KTCS", as_of=DAY)["status"] == status
    unmapped = policy.model_copy(update={"exclusions": []})
    assert hr_policy.evaluate(unmapped, TEST_PROFILE, [approval(unmapped)], company="KTCS", as_of=DAY)["status"] == "needs_review"


def test_negated_condition_preserves_unknown_when_consent_is_missing():
    condition = hr_policy.Condition(id="not-regular", label="정규직 이외", kind="employment", employment_types=["regular"], negate=True)
    assert hr_policy.condition_check(condition, TEST_PROFILE, DAY)["state"] == "fail"
    assert hr_policy.condition_check(condition, BenefitProfile(), DAY)["state"] == "unknown"


def test_rule_file_rejects_tampering_self_approval_and_duplicate_ids(tmp_path, monkeypatch):
    policy = company_policy().model_dump(mode="json")
    path = tmp_path/"policies.json"
    monkeypatch.setenv("KLINK_HR_POLICIES_FILE", str(path))
    for data in [[policy|{"human_approved": True}], [policy, policy], [policy|{"source": policy["source"]|{"quote": "변경된 원문으로 바꾼 테스트"}}]]:
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        with pytest.raises(ValueError):
            hr_policy.registry()


def test_rule_condition_ranges_and_unknown_fields_are_rejected():
    for payload in [dict(id="x", label="x", kind="children", minimum=8, maximum=7), dict(id="x", label="x", kind="employment"), dict(id="x", label="x", kind="tenure", minimum=True), dict(id="x", label="x", kind="household", minimum=0)]:
        with pytest.raises(ValueError):
            hr_policy.Condition(**payload)


def prepare(client):
    data = client.get("/api/benefits/hr/catalog").json()
    card = next(c for c in data["cards"] if c["id"] == "kepco-university")
    payload = dict(conditions_revision=data["conditions_revision"], policy_sha256=card["policy_sha256"])
    result = client.post("/api/benefits/hr/preparations/kepco-university", json=payload)
    assert result.status_code == 200
    return result.json(), payload






def test_preparation_ids_are_session_owned(hr):
    client, app = hr
    plan, _ = prepare(client)
    with TestClient(app) as other:
        other.post("/api/benefits/session/demo")
        assert other.get("/api/benefits/hr/preparations").json()["plans"] == []
        assert other.delete("/api/benefits/hr/preparations/"+plan["id"]).status_code == 404
        assert other.patch("/api/benefits/hr/preparations/"+plan["id"], json={"index": 0, "checked": True}).status_code == 404


def test_reminders_require_consent_detect_changes_and_are_cleared_on_revocation(hr):
    client, _ = hr
    assert not client.get("/api/benefits/hr/updates").json()["enabled"]
    assert client.put("/api/benefits/hr/reminders", json={"enabled": True}).json()["external_notifications_sent"] is False
    first = client.get("/api/benefits/hr/updates").json()
    assert not any(u["kind"] == "deadline" for u in first["updates"])
    client.put("/api/benefits/profile", json=TEST_PROFILE.model_dump(mode="json")|{"family_consent": False})
    changed = client.get("/api/benefits/hr/updates").json()
    assert not changed["updates"]  # Legacy profile fields do not invent current welfare entitlements.
    client.delete("/api/benefits/profile")
    assert not client.get("/api/benefits/hr/updates").json()["enabled"]
    assert client.get("/api/benefits/hr/preparations").json()["plans"] == []


def test_unapproved_company_rules_are_not_silently_replaced_with_demo(hr, monkeypatch):
    client, _ = hr
    session = next(iter(benefits_api.SESSIONS.values()))
    session.update(mode="supabase", uid="00000000-0000-0000-0000-000000000001", access_token="test-jwt")
    monkeypatch.setattr(supabase_bridge, "identity", lambda token: session["uid"])
    monkeypatch.setattr(supabase_bridge, "employee_authorized", lambda token, uid: True)
    result = client.get("/api/benefits/hr/catalog").json()
    assert result["cards"] == [] and result["configuration_required"] and not result["production_eligibility_verified"]
    assert client.get("/api/benefits/hr/evidence").status_code == 403
    assert client.post("/api/benefits/hr/answer", json={"question": "병가는 언제 쓰나요?"}).status_code == 409


def test_non_employee_and_membership_revocation_are_rejected(hr, monkeypatch):
    client, _ = hr
    monkeypatch.setattr(supabase_bridge, "login", lambda *a: {"access_token": "test-only"})
    monkeypatch.setattr(supabase_bridge, "identity", lambda *a: "00000000-0000-0000-0000-000000000001")
    monkeypatch.setattr(supabase_bridge, "employee_authorized", lambda *a: False)
    assert client.post("/api/benefits/session/login", json={"email": "synthetic@example.invalid", "password": "test-only"}).status_code == 503
    session = next(iter(benefits_api.SESSIONS.values()))
    session.update(mode="supabase", uid="00000000-0000-0000-0000-000000000001", access_token="test-only")
    assert client.get("/api/benefits/hr/catalog").status_code == 401
    assert not benefits_api.SESSIONS


def test_rate_limit_csrf_request_size_and_no_input_echo(hr, monkeypatch):
    client, _ = hr
    monkeypatch.setattr(supabase_bridge, "login", lambda *a: (_ for _ in ()).throw(supabase_bridge.IntegrationUnavailable()))
    for _ in range(6):
        assert client.post("/api/benefits/session/login", json={"email": "synthetic@example.invalid", "password": "test-only"}).status_code == 503
    assert client.post("/api/benefits/session/login", json={"email": "synthetic@example.invalid", "password": "test-only"}).status_code == 429
    assert client.put("/api/benefits/hr/reminders", json={"enabled": True}, headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403
    assert client.post("/api/benefits/hr/answer", content="x"*17000).status_code == 413
    marker = "private@example.invalid"
    response = client.post("/api/benefits/hr/answer", json={"question": "병가 문의 "+marker})
    assert response.status_code == 200 and response.json()['local_response']['rule_id'] == 'BLOCK_PRIVATE_DATA'
    assert marker not in response.text and response.json()['provider_calls'] == []


def test_expired_sessions_are_removed_and_operational_readiness_is_honest(hr):
    client, _ = hr
    ready = client.get("/api/benefits/hr/readiness").json()
    assert not ready["production_ready"] and ready["approved_policy_count"] == 0
    assert len(ready["gates"]) == 6 and not ready["profile_question_or_key_logged"]
    next(iter(benefits_api.SESSIONS.values()))["expires"] = 0
    assert client.get("/api/benefits/hr/catalog").status_code == 401
    assert not benefits_api.SESSIONS


def test_official_form_registry_fails_closed(hr, tmp_path, monkeypatch):
    client, _ = hr
    forms = client.get("/api/benefits/hr/forms").json()["forms"]
    assert len(forms) == 6 and not any(f["official_available"] for f in forms)
    assert client.get("/api/benefits/hr/forms/leave/download").status_code == 403
    path = tmp_path/"forms.json"
    monkeypatch.setenv("KLINK_HR_FORMS_FILE", str(path))
    monkeypatch.setenv("KLINK_HR_FORMS_DIR", str(tmp_path/"blank"))
    form = dict(id="leave", company="KTCS", version="test", source_url="https://example.invalid/form", approval_ref="TEST-ONLY",
        blank_template_verified=True, filename="../private.pdf", sha256="0"*64)
    path.write_text(json.dumps([form]), encoding="utf-8")
    with pytest.raises(ValueError):
        hr_forms.verified()


def source_row(text="병가는 질병으로 근무할 수 없을 때 확인하는 가상 테스트 문구입니다.", **patch):
    return dict(id="TEST-HR-1", document_title="취업규칙", heading_path="가상 테스트 제1조", text=text,
        text_sha256=hashlib.sha256(text.encode()).hexdigest(), searchable=True, answer_eligible=True, source_scope_reviewed=True,
        human_approved=False, employee_scope="가상 테스트 직원", file_version_key="test-only") | patch


def test_hr_reader_filters_other_domains_unreviewed_and_changed_text(tmp_path, monkeypatch):
    good = source_row()
    rows = [good, good|dict(id="OTHER", document_title="회계규정"), good|dict(id="UNREVIEWED", source_scope_reviewed=False), good|dict(id="CHANGED", text="본문 변경"), source_row("개인 연락처 private@example.invalid", id="PRIVATE")]
    path = tmp_path/"units.jsonl"
    path.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows), encoding="utf-8")
    monkeypatch.setenv("KLINK_LOCAL_REVIEWED_UNITS", str(path))
    assert hr_evidence.summary()["source_count"] == 1
    assert [r["id"] for r in hr_evidence.search("병가")] == ["TEST-HR-1"]
    assert not hr_evidence.source("CHANGED")
    assert not hr_evidence.search("오늘 날씨")


def test_answers_require_verbatim_allowed_id_and_numbers_in_the_cited_quote():
    row = source_row("가상 테스트에서 병가 확인 기간은 3일이며 실제 회사 규정은 아닙니다.")
    draft = dict(status="answered", paragraphs=[dict(text="가상 테스트의 확인 기간은 3일입니다.", citations=[dict(source_id=row["id"], quote=row["text"])])], missing_information=[])
    assert hr_answer.validate(hr_answer.Draft(**draft), [row])
    for text, source_id, quote in [("10일입니다.", row["id"], row["text"]), ("기간 안내", "UNKNOWN", row["text"]), ("기간 안내", row["id"], "없는 문장을 만든 테스트 인용")]:
        changed = deepcopy(draft)
        changed["paragraphs"] = [dict(text=text, citations=[dict(source_id=source_id, quote=quote)])]
        with pytest.raises(hr_answer.AnswerUnavailable):
            hr_answer.validate(hr_answer.Draft(**changed), [row])


def test_article_numbers_use_exact_source_context_while_factual_numbers_still_need_quotes():
    text = "가상 예시에서 자녀 1인에 대하여 3년 이내로 정한 문구입니다."
    source = dict(id="TEST", section="가상 규정 제52조 휴직기간", text=text)
    def draft(summary):
        return hr_answer.Draft(status="answered", paragraphs=[hr_answer.Paragraph(text=summary,
            citations=[hr_answer.Citation(source_id="TEST", quote=text)])], missing_information=[])
    assert hr_answer.validate(draft("제52조에서 자녀 1인에 대하여 3년 이내로 정해요."), [source])
    for summary in ["제999조에서 3년 이내로 정해요.", "제52조에서 10년 이내로 정해요."]:
        with pytest.raises(hr_answer.AnswerUnavailable):
            hr_answer.validate(draft(summary), [source])
    with pytest.raises(hr_answer.AnswerUnavailable):
        hr_answer.validate(draft("제52조에서 3년 이내로 정해요."), [source|dict(section="가상 규정 제52조의2")])


def test_whitespace_only_quote_recovery_returns_the_original_contiguous_span():
    original="정원이 증가하거\n나 결원이 발생한 때에 한하여 채용할 수 있다."
    assert hr_answer.original_quote(original.replace("\n", ""), original)==original
    for changed in [original.replace("한하여", "무조건"), original.replace("결원", "정원")]:
        with pytest.raises(hr_answer.AnswerUnavailable):
            hr_answer.original_quote(changed,original)
    ambiguous="가상 조건은\n동일합니다. 다른 가상 조건은 \n동일합니다."
    with pytest.raises(hr_answer.AnswerUnavailable):
        hr_answer.original_quote("가상 조건은동일합니다.",ambiguous)
    amended="첫 번째 가상 조건이다. <신설 2023.2.28>\n두 번째 가상 조건이다."
    assert hr_answer.original_quote("첫 번째 가상 조건이다. 두 번째 가상 조건이다.",amended)==amended
    for quote in [amended.replace("2023.2.28","2024.2.28"),"첫 번째 실제 조건이다. 두 번째 가상 조건이다."]:
        with pytest.raises(hr_answer.AnswerUnavailable):hr_answer.original_quote(quote,amended)
    substantive="첫 번째 가상 조건이다. <단, 허가를 받아야 한다> 두 번째 가상 조건이다."
    with pytest.raises(hr_answer.AnswerUnavailable):
        hr_answer.original_quote("첫 번째 가상 조건이다. 두 번째 가상 조건이다.",substantive)


def test_quantity_formats_and_implicit_single_units_do_not_create_new_limits():
    source=dict(id="TEST",section="가상 테스트 제1조",text="가상 한도는 1,000,000원이다. 연 미만은 월할, 월 미만은 절상한다.")
    def draft(text):
        return hr_answer.Draft(status="answered",paragraphs=[hr_answer.Paragraph(text=text,
            citations=[hr_answer.Citation(source_id="TEST",quote=source["text"])])],missing_information=[])
    assert hr_answer.validate(draft("가상 한도는 1000000원입니다. 1년 미만은 월할, 1개월 미만은 절상합니다."),[source])
    for text in ["가상 한도는 2000000원입니다.","2년 미만은 월할합니다.","한도는 2.5원입니다."]:
        with pytest.raises(hr_answer.AnswerUnavailable):hr_answer.validate(draft(text),[source])


def test_user_scenario_numbers_require_an_explicit_verbatim_question_quote():
    source=dict(id="TEST",section="가상 테스트",text="가상 재계약 기준은 계약 만료 후 6개월 이내인 경우이다.")
    question="계약 종료 4개월 후 같은 근로자를 재고용할 수 있나요?"
    def draft(text):
        return hr_answer.Draft(status="answered",paragraphs=[hr_answer.Paragraph(text=text,
            citations=[hr_answer.Citation(source_id="TEST",quote=source["text"])])],missing_information=[])
    assert hr_answer.validate(draft('질문의 “4개월” 공백은 가상 기준의 6개월 이내입니다.'),[source],question)
    for text in ['질문의 “9개월” 공백은 기준 이내입니다.',"4개월까지 재계약할 수 있습니다."]:
        with pytest.raises(hr_answer.AnswerUnavailable):hr_answer.validate(draft(text),[source],question)


def test_source_heading_scope_is_recovered_but_unrelated_numeric_facts_still_fail():
    source=dict(id="TEST",title="가상 규정",section="제24조의2 4직급 직원",text="제24조의2(4직급 직원) 동일 사업소에서 10년 이상 근무한 자는 이동이 원칙이다.")
    def draft(text):
        return hr_answer.Draft(status="answered",paragraphs=[hr_answer.Paragraph(text=text,
            citations=[hr_answer.Citation(source_id="TEST",quote="동일 사업소에서 10년 이상 근무한 자는 이동이 원칙이다.")])],missing_information=[])
    result=hr_answer.validate(draft("4직급 직원은 10년 이상 근무 시 이동이 원칙입니다."),[source])
    assert result.paragraphs[0].citations[0].quote==source["text"]
    with pytest.raises(hr_answer.AnswerUnavailable):hr_answer.validate(draft("4년의 휴가를 줍니다."),[source])


def test_logical_and_is_not_silently_weakened_to_or():
    source=dict(id="TEST",text="가상 기준으로 출석 및 성적이 미달된 자는 낙제로 한다.",section="제1조")
    draft=hr_answer.Draft(status="answered",paragraphs=[hr_answer.Paragraph(text="출석 또는 성적이 미달되면 낙제입니다.",
        citations=[hr_answer.Citation(source_id="TEST",quote=source["text"])])],missing_information=[])
    with pytest.raises(hr_answer.AnswerUnavailable):hr_answer.validate(draft,[source])
    # The conjunction in a list of eligible school types is not a joint
    # eligibility predicate requiring attendance at both schools.
    source["text"]="고등학교 및 대학교에 재학 중인 자녀가 대상이다."
    draft.paragraphs[0].text="고등학교 또는 대학교에 재학 중인 자녀가 대상입니다."
    draft.paragraphs[0].citations[0].quote=source["text"]
    assert hr_answer.validate(draft,[source])


def test_internal_paragraph_dependency_and_circled_reference_preserve_numeric_evidence():
    text="제1조(가상)\n① 교육기간의 3배로 한다.\n② 제1항에 의한 기간의 최소는 2년이다."
    source=dict(id="TEST",text=text,section="제1조")
    draft=hr_answer.Draft(status="answered",paragraphs=[hr_answer.Paragraph(text="제2항의 최소는 2년이며 교육기간의 3배 기준입니다.",
        citations=[hr_answer.Citation(source_id="TEST",quote="② 제1항에 의한 기간의 최소는 2년이다.")])],missing_information=[])
    result=hr_answer.validate(draft,[source])
    assert "①" in result.paragraphs[0].citations[0].quote and "3배" in result.paragraphs[0].citations[0].quote


def test_partial_unverified_paragraph_is_removed_and_output_requires_review():
    source=dict(id="TEST",text="가상 기간은 3일이며 사전 승인이 원칙이다.",section="제1조")
    draft=hr_answer.Draft(status="answered",paragraphs=[hr_answer.Paragraph(text="가상 기간은 3일입니다.",
        citations=[hr_answer.Citation(source_id="TEST",quote=source["text"])]),hr_answer.Paragraph(text="출처가 없는 안내입니다.",citations=[])],missing_information=[])
    result,extra=hr_answer.finalize(draft,[source])
    assert result.status=="needs_review" and len(result.paragraphs)==1
    assert extra["partial_verified_text"] and extra["source_conditions"][0]["quote"]==source["text"]


def test_missing_source_does_not_generate_a_policy_answer(monkeypatch):
    monkeypatch.setenv("KLINK_HR_INTEGRATED","1")
    monkeypatch.delenv("KLINK_HR_INTENT_MODE",raising=False)
    monkeypatch.setattr(hr_evidence,"summary",lambda:{"source_count":1})
    monkeypatch.setattr(hr_evidence,"search",lambda *a,**kw:[])
    monkeypatch.setattr("openai.OpenAI",lambda **kw:pytest.fail("No source means no answer generation"))
    answer=hr_answer.generate("내년 신입채용 접수 인원은 몇 명인가요?")
    assert answer["status"]=="needs_review"
    assert answer["paragraphs"]==answer["sources"]==answer["provider_calls"]==[]
    assert answer["missing_information"]==[hr_answer.NO_APPROVED_EVIDENCE]


@pytest.mark.parametrize("case",["grounded","unresolved","fabricated","unknown_span","review_rejected","raw_copy",
                                  "code_repaired","review_repaired","clear_topic_after_clarification"])
def test_integrated_chat_publishes_only_a_checked_summary(monkeypatch,case):
    from types import SimpleNamespace
    from server import hr_intent, hr_source_verification
    row=source_row("제1조(신청기간) 병가를 신청하려는 직원은 치료 시작일부터 3일 이내에 신청서를 제출해야 한다.")|dict(
        company="KEPCO",title="취업규칙",section="가상 규정 제1조",review_only=False)
    monkeypatch.setenv("KLINK_HR_INTEGRATED","1")
    monkeypatch.delenv("KLINK_HR_INTENT_MODE",raising=False)
    monkeypatch.setattr(hr_source_verification,"verify",lambda q,rows:rows)
    monkeypatch.setattr(hr_evidence,"search",lambda q,**kw:[row])
    monkeypatch.setattr(hr_evidence,"summary",lambda:{"source_count":1})
    monkeypatch.setattr(hr_answer.benefit_explanation,"settings",lambda:("test-key","test-model"))
    if case == "clear_topic_after_clarification":
        row["section"] = "취업규칙 > 제1조 병가 신청기간"
        monkeypatch.setenv("KLINK_HR_INTENT_MODE", "llm")
        monkeypatch.setattr(hr_evidence, "lexical_search", lambda *a, **kw: [row])
        proposal = hr_intent.Proposal(status="needs_clarification", intents=[], employment="unspecified",
                                      condition_quotes=[], clarifying_question="적용하는 업무를 알려주세요.")
        monkeypatch.setattr(hr_intent, "understand", lambda question: hr_intent.accept(
            proposal, question, "test-model", {"phase": "question_understanding"}))

    class Fake:
        def __init__(self,**kw):
            self.responses=SimpleNamespace(input_tokens=SimpleNamespace(count=lambda **kw:SimpleNamespace(input_tokens=100)),
                create=self.create)
        def __enter__(self):return self
        def __exit__(self,*args):pass
        def create(self,**payload):
            name=payload["text"]["format"]["name"]
            body=json.loads(payload["input"])
            if name=="hr_grounded_source_review":
                candidate=body["candidate"]
                assert candidate["paragraphs"][0]["citations"][0]==dict(source_id=row["id"],span_id="S0")
                assert body["sources"][0]["source_spans"][0]["text"]==row["text"]
                wrong_team="재무팀" in candidate["paragraphs"][0]["text"]
                result=dict(verdict="unsupported" if wrong_team else "supported")
            else:
                assert name=="hr_source_span_answer"
                repair="verification_issue" in body
                if repair:
                    assert "candidate" not in body
                    assert body["sources"][0]["source_spans"][0]["text"]==row["text"]
                text="병가는 치료를 시작한 날부터 3일 이내에 신청서를 내야 합니다."
                if case=="fabricated" or (case=="code_repaired" and not repair):
                    text="병가는 99일 이내에 신청해야 합니다."
                if case=="review_rejected" or (case=="review_repaired" and not repair):
                    text="병가 신청서를 재무팀으로 제출해야 합니다."
                if case=="raw_copy":text=row["text"]
                citations=[dict(source_id=row["id"],span_ids=["S99" if case=="unknown_span" else "S0"])]
                result=dict(status="answered",paragraphs=[dict(text=text,citations=citations)],missing_information=[])
                if case=="unresolved":result=dict(status="needs_review",paragraphs=[],missing_information=["원문 확인 필요"])
            return SimpleNamespace(status="completed",output_text=json.dumps(result),usage=None)

    monkeypatch.setattr("openai.OpenAI",Fake)
    answer=hr_answer.generate("병가 신청기간은 며칠인가요?")
    phases={
        "grounded":["draft","source_comparison"],
        "clear_topic_after_clarification":["question_understanding","draft","source_comparison"],
        "unknown_span":["draft"],
        "code_repaired":["draft","draft_recheck","source_comparison"],
        "review_repaired":["draft","source_comparison","draft_recheck","source_comparison"],
        "review_rejected":["draft","source_comparison","draft_recheck","source_comparison"],
    }.get(case,["draft","draft_recheck"])
    assert [call["phase"] for call in answer["provider_calls"]]==phases
    if case in {"grounded","code_repaired","review_repaired","clear_topic_after_clarification"}:
        assert answer["status"]=="answered" and not answer["missing_information"]
        assert answer["answer_method"]==hr_answer.GROUNDED_SUMMARY_METHOD
        assert answer["paragraphs"][0]["text"]=="병가는 치료를 시작한 날부터 3일 이내에 신청서를 내야 합니다."
        assert [c["quote"] for c in answer["source_conditions"]]==[row["text"]]
    else:
        assert answer["status"]=="needs_review" and answer["paragraphs"]==answer["sources"]==[]
        assert answer["missing_information"]
        assert not answer.get("source_conditions") and "99일" not in json.dumps(answer, ensure_ascii=False)
        assert answer["generated_text_withheld"]


def test_retirement_timing_does_not_inherit_requirements_of_separate_workforce_reduction_scheme(monkeypatch):
    monkeypatch.setenv("KLINK_HR_INTEGRATED","1")
    monkeypatch.delenv("KLINK_HR_LIVE_561",raising=False)
    timing=dict(title="취업규칙",section="제61조 시기",text="만 60세 생일이 지난 후 처리할 수 있다.")
    reduction=dict(title="인사관리규정_260910",section="제47조 조기퇴직",text="폐직 또는 과원이 되었을 때 조기퇴직할 수 있다.")
    question="만 60세 생일이 지난 뒤 본인이 조기퇴직을 희망하면 반드시 처리해야 하나요?"
    assert hr_evidence.query_source_allowed(question,timing)
    assert not hr_evidence.query_source_allowed(question,reduction)
    assert hr_evidence.query_source_allowed("폐직 또는 과원인 직원의 조기퇴직 요건은?",reduction)
    assert hr_evidence.query_source_allowed(question+" 인사관리규정 제47조와도 비교해 주세요.",reduction)


def test_retirement_dates_are_extracted_only_from_the_referenced_same_version():
    timing = dict(id="timing", title="취업규칙", section="제61조 시기", version="fixture",
        text="① 제60조의 규정에 따른 퇴직시기는 4월 1일 및 10월 1일자로 한다.\n"
             "③ 제60조의3의 규정에 의한 명예퇴직시기는 회장이 따로 정한다.")
    regular = dict(id="regular", title="취업규칙", section="제60조 정년퇴직", version="fixture",
                   text="제60조(정년퇴직) 직원의 정년을 정한다.")
    result = hr_answer.source_retirement_date_comparison([timing, regular])
    assert [p.text for p in result.paragraphs] == [
        "명예퇴직 시기는 회장이 따로 정합니다.",
        "정년퇴직 시기는 4월 1일 및 10월 1일입니다.",
    ]
    assert hr_answer.source_retirement_date_comparison([timing, dict(regular, version="other")]) is None
    assert hr_answer.source_retirement_date_comparison([timing]) is None


def test_summary_does_not_infer_an_exclusive_permission_from_reporting_duty():
    clause = "사업소 별도 채용이 불가피한 경우에는 채용 계획과 결과를 본사에 보고하여야 한다."
    source = dict(id="rule", title="인사관리규정", section="제8조 채용원칙", version="fixture", text=clause)
    paragraph = hr_answer.Paragraph(text="별도 채용이 불가피하면 채용 계획과 결과를 본사에 보고해야 합니다.",
        citations=[hr_answer.Citation(source_id="rule", quote=clause)])
    valid = hr_answer.Draft(status="answered", paragraphs=[paragraph], missing_information=[])
    checked, _ = hr_answer.finalize_grounded_summary(valid, [source], "별도 채용 시 보고해야 하나요?")
    assert checked.status == "answered"
    paragraph.text = "별도 채용은 불가피한 경우에만 가능하며 채용 계획과 결과를 본사에 보고해야 합니다."
    with pytest.raises(hr_answer.AnswerUnavailable) as error:
        hr_answer.finalize_grounded_summary(valid, [source], "별도 채용 시 보고해야 하나요?")
    assert error.value.code == "CONDITIONAL_DUTY_IS_NOT_PERMISSION"


def test_summary_heading_does_not_disguise_verbatim_clause():
    clause = "직원은 업무가 시작되기 전에 출근하여 담당 업무에 필요한 자료와 근무 환경을 확인하고 업무를 정상적으로 수행할 수 있도록 준비하여야 한다."
    source = dict(id="attendance", title="취업규칙", section="출근", text=clause)
    draft = hr_answer.Draft(status="answered", missing_information=[], paragraphs=[
        hr_answer.Paragraph(text="**출근 준비**\n" + clause,
                            citations=[hr_answer.Citation(source_id=source["id"], quote=clause)])
    ])
    with pytest.raises(hr_answer.AnswerUnavailable) as error:
        hr_answer.finalize_grounded_summary(draft, [source], "출근 기준은 무엇인가요?")
    assert error.value.code == "ORIGINAL_TEXT_IN_SUMMARY_WITHHELD"


@pytest.mark.parametrize("question,heading",[("희망 보직 결정 기준은 무엇인가요?","제19조 보직의 원칙"),
    ("계약 종료 뒤 재고용 기준은 무엇인가요?","제11조 재고용계약"),
    ("점심 휴게시간을 바꿀 수 있나요?","제20조 휴게시간"),
    ("갑자기 아파 결근하면 어떻게 하나요?","제23조 결근"),
    ("건강검진 주기는 무엇인가요?","제37조 건강진단")])
def test_legitimate_hr_topics_are_not_rejected_by_the_domain_gate(tmp_path,monkeypatch,question,heading):
    row=source_row("가상 테스트 원문으로 실제 회사 규정이 아닙니다. "+heading,heading_path=heading)
    path=tmp_path/"source.jsonl"
    path.write_text(json.dumps(row,ensure_ascii=False)+"\n",encoding="utf-8")
    monkeypatch.setenv("KLINK_LOCAL_REVIEWED_UNITS",str(path))
    assert hr_evidence.search(question)[0]["id"]==row["id"]


def test_oversized_complete_evidence_is_not_truncated_or_sent_for_generation(monkeypatch):
    from openai import OpenAI
    from types import SimpleNamespace
    monkeypatch.setattr(hr_evidence, "search", lambda q, **kw: [source_row()|dict(company="KEPCO", title="취업규칙", section="가상 테스트")])
    monkeypatch.setattr(hr_evidence, "summary", lambda: {"source_count": 1})
    monkeypatch.setattr(hr_answer.benefit_explanation, "settings", lambda: ("test-key", "test-model"))
    class Fake:
        def __init__(self, **kw):
            self.responses = SimpleNamespace(input_tokens=SimpleNamespace(count=self.count))
        def count(self, **payload):
            assert "source_id" in str(payload) or "TEST-HR-1" in str(payload)
            assert "hire_date" not in str(payload) and payload["truncation"] == "disabled"
            assert all(k in json.loads(payload["input"])["sources"][0] for k in ("version", "effective_status", "human_approved", "company"))
            return SimpleNamespace(input_tokens=8193)
        def __enter__(self): return self
        def __exit__(self, *a): pass
    monkeypatch.setattr("openai.OpenAI", Fake)
    result = hr_answer.generate("병가는 언제 쓰나요?")
    assert result["status"] == "needs_review" and result["token_count"] == 8193


def test_invalid_generated_text_is_withheld_but_verified_sources_remain_available(monkeypatch):
    from types import SimpleNamespace
    row = source_row("가상 테스트에서 확인 기간은 3일입니다.")|dict(company="KEPCO", title="가상 테스트", section="제1조")
    monkeypatch.setattr(hr_evidence, "search", lambda q, **kw: [row])
    monkeypatch.setattr(hr_evidence, "summary", lambda: {"source_count": 1})
    monkeypatch.setattr(hr_answer.benefit_explanation, "settings", lambda: ("test-key", "test-model"))
    class Fake:
        def __init__(self, **kw):
            self.responses=SimpleNamespace(input_tokens=SimpleNamespace(count=lambda **kw: SimpleNamespace(input_tokens=100)), create=self.create)
        def create(self, **payload):
            assert payload["store"] is False
            invalid=dict(status="answered", paragraphs=[dict(text="가상 테스트의 기간은 999일입니다.", citations=[dict(source_id=row["id"], span_ids=["S0"])])],missing_information=[])
            return SimpleNamespace(status="completed", output_text=json.dumps(invalid), usage=None)
        def __enter__(self): return self
        def __exit__(self,*a): pass
    monkeypatch.setattr("openai.OpenAI", Fake)
    result=hr_answer.generate("병가는 언제 쓰나요?")
    assert result["status"] == "needs_review" and result["paragraphs"] == []
    assert result["generated_text_withheld"] and "999" not in json.dumps(result)
    assert result["sources"][0]["text"] == row["text"]


def test_source_comparison_rechecks_the_draft_without_changing_model_or_claiming_human_approval(monkeypatch):
    from types import SimpleNamespace
    row=source_row("가상 요건이 충족되면 허가하여야 하며 실제 회사 규정이 아닙니다.")|dict(company="KEPCO",title="가상 테스트",section="제1조")
    monkeypatch.setattr(hr_evidence,"search",lambda q,**kw:[row])
    monkeypatch.setattr(hr_evidence,"summary",lambda:{"source_count":1})
    monkeypatch.setattr(hr_answer.benefit_explanation,"settings",lambda:("test-key","test-model"))
    phases=[]
    class Fake:
        def __init__(self,**kw):
            self.responses=SimpleNamespace(input_tokens=SimpleNamespace(count=lambda **kw:SimpleNamespace(input_tokens=100)),create=self.create)
        def create(self,**payload):
            assert payload["model"]=="test-model" and payload["store"] is False
            assert "test-key" not in str(payload) and "hire_date" not in str(payload)
            user=json.loads(payload["input"])
            phases.append("source_comparison" if "candidate" in user else "draft")
            text="가상 요건 충족 시 허가할 수 있습니다." if len(phases)==1 else "가상 요건 충족 시 허가하여야 합니다."
            data=dict(status="answered",paragraphs=[dict(text=text,citations=[dict(source_id=row["id"],span_ids=["S0"])])],missing_information=[])
            return SimpleNamespace(status="completed",output_text=json.dumps(data),usage=None)
        def __enter__(self):return self
        def __exit__(self,*a):pass
    monkeypatch.setattr("openai.OpenAI",Fake)
    result=hr_answer.generate("병가 허가가 의무인가요?")
    assert phases==["draft","source_comparison"]
    assert result["paragraphs"][0]["text"]=="가상 요건 충족 시 허가하여야 합니다."
    assert not result["semantic_review"]["independent"] and not result["human_approved"]
    assert len(result["provider_calls"])==2


def test_provider_rate_limit_diagnostic_never_exposes_provider_body(monkeypatch):
    import httpx
    import openai
    from types import SimpleNamespace
    row=source_row()|dict(company="KEPCO",title="가상 테스트",section="제1조")
    monkeypatch.setattr(hr_evidence,"search",lambda q, **kw:[row])
    monkeypatch.setattr(hr_evidence,"summary",lambda:{"source_count":1})
    monkeypatch.setattr(hr_answer.benefit_explanation,"settings",lambda:("test-key","test-model"))
    class Fake:
        def __init__(self, **kw): self.responses=SimpleNamespace(input_tokens=SimpleNamespace(count=self.count))
        def count(self, **kw):
            raise openai.RateLimitError("PRIVATE_PROVIDER_VALUE", response=httpx.Response(429, request=httpx.Request("POST","https://example.invalid")), body={"private":"PRIVATE_PROVIDER_VALUE"})
        def __enter__(self): return self
        def __exit__(self,*a): pass
    monkeypatch.setattr("openai.OpenAI",Fake)
    with pytest.raises(hr_answer.AnswerUnavailable) as error:
        hr_answer.generate("병가는 언제 쓰나요?")
    assert error.value.code == "PROVIDER_RATE_LIMITED" and "PRIVATE_PROVIDER_VALUE" not in str(error.value)


def test_unverified_preparation_stays_stale_and_never_submits(hr):
    client,_=hr
    plan,payload=prepare(client)
    assert plan['stale'] and not plan['submitted']
    refreshed=client.post('/api/benefits/hr/preparations/kepco-university',json=payload).json()
    assert refreshed['stale'] and not refreshed['submitted']
    assert client.patch('/api/benefits/hr/preparations/'+refreshed['id'],json={'index':0,'checked':True}).status_code==409
    assert client.post('/api/benefits/hr/preparations/'+refreshed['id']+'/submit').status_code==409
    assert client.post('/api/benefits/hr/preparations/childcare',json=payload).status_code==404


def test_unapproved_company_rules_registry_is_preserved_without_kepco_substitution(monkeypatch):
    policy=company_policy()
    monkeypatch.setattr(hr_policy,'registry',lambda:([policy],[]))
    cards=hr_api.catalog(dict(mode='supabase',profile=BenefitProfile()))
    assert len(cards)==1 and cards[0]['id']==policy.id
    assert cards[0]['source']['company']=='KTCS' and cards[0]['status']=='needs_review'
    assert not cards[0]['production_verified']


def test_unapproved_company_rules_registry_failure_is_not_silently_ignored(monkeypatch):
    from fastapi import HTTPException
    def invalid():raise ValueError('invalid registry')
    monkeypatch.setattr(hr_policy,'registry',invalid)
    with pytest.raises(HTTPException) as error:
        hr_api.catalog(dict(mode='supabase',profile=BenefitProfile()))
    assert error.value.status_code==503
