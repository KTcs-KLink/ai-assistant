"""Temporary HR memory API boundaries; all model/source calls are fixtures."""
import copy
from types import SimpleNamespace

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
import pytest

from server import hr_api, hr_conversation, hr_runtime
from server.benefit_rules import BenefitProfile


def session():
    return dict(mode="demo", profile=BenefitProfile())


def safe_result():
    return dict(company="KEPCO", human_approved=False, ktcs_applicable=False,
        employee_data_sent=False, status="needs_review", paragraphs=[], sources=[],
        missing_information=["원문 범위를 확인해 주세요."], provider_calls=[], notice="한전 참고자료",
        validation="QUESTION_CLARIFICATION_REQUIRED")


@pytest.fixture
def memory_api(monkeypatch):
    monkeypatch.setenv("KLINK_HR_LIVE_561", "1")
    clock = [0.0]
    store = hr_conversation.ConversationStore(clock=lambda: clock[0])
    monkeypatch.setattr(hr_conversation, "STORE", store)
    calls, limits = [], []
    selected = [session()]

    def generate(question, *, conversation_context=None):
        calls.append(dict(question=question, context=copy.deepcopy(conversation_context)))
        return safe_result()

    monkeypatch.setattr(hr_api.hr_answer, "generate", generate)
    monkeypatch.setattr(hr_api.hr_answer, "prompt_metadata", lambda: dict(version="test", prompts={}), raising=False)
    monkeypatch.setattr(hr_runtime, "limit", lambda *args: limits.append(args))
    app = FastAPI()
    app.include_router(hr_api.router)
    app.dependency_overrides[hr_api.current] = lambda: selected[0]
    with TestClient(app) as client:
        yield SimpleNamespace(client=client, store=store, selected=selected, clock=clock, calls=calls, limits=limits)


def test_same_session_followup_uses_question_only_history_and_owned_delete(memory_api):
    f = memory_api
    first = f.client.post("/api/benefits/hr/answer", json=dict(question="정규직 연차는 언제 생기나요?"))
    assert first.status_code == 200
    data = first.json()
    cid = data["conversation_id"]
    assert data["conversation_memory"]["stored_turns"] == 1
    assert data["conversation_memory"]["assistant_answers_stored"] is False
    second = f.client.post("/api/benefits/hr/answer", json=dict(question="그럼 입사 첫해는요?", conversation_id=cid))
    assert second.status_code == 200 and second.json()["conversation_id"] == cid
    assert f.calls[1]["context"]["history"] == [dict(question="정규직 연차는 언제 생기나요?")]
    assert "원문 범위를" not in str(f.calls[1]["context"])
    assert all(args[0] == "answer" and args[2:] == (3, 60) for args in f.limits)
    assert f.client.delete("/api/benefits/hr/conversations/" + cid).status_code == 204
    assert f.client.post("/api/benefits/hr/answer", json=dict(question="이어서 알려주세요", conversation_id=cid)).status_code == 404
    assert len(f.calls) == 2


def test_cross_session_expired_and_malformed_ids_never_start_a_model(memory_api):
    f = memory_api
    owner_session = f.selected[0]
    cid = f.client.post("/api/benefits/hr/answer", json=dict(question="병가 증빙이 필요한가요?")).json()["conversation_id"]
    f.selected[0] = session()
    cross = f.client.post("/api/benefits/hr/answer", json=dict(question="그 조건은요?", conversation_id=cid))
    assert cross.status_code == 404
    assert f.client.delete("/api/benefits/hr/conversations/" + cid).status_code == 404
    malformed = f.client.post("/api/benefits/hr/answer", json=dict(question="그 조건은요?", conversation_id="not-a-uuid"))
    assert malformed.status_code == 404 and malformed.json()["detail"] == cross.json()["detail"]
    f.selected[0] = owner_session
    f.clock[0] += hr_conversation.TTL_SECONDS + 1
    expired = f.client.post("/api/benefits/hr/answer", json=dict(question="그 조건은요?", conversation_id=cid))
    assert expired.status_code == 404 and len(f.calls) == 1


def test_memory_overflow_preserves_prior_questions_and_calls_no_model(memory_api):
    f = memory_api
    owner = hr_api.conversation_owner(f.selected[0])
    cid, _ = f.store.context(owner, None)
    for i in range(hr_conversation.MAX_TURNS):
        f.store.append(owner, cid, f"질문 번호 {i}", {})
    before = f.store.context(owner, cid)[1]["history"]
    response = f.client.post("/api/benefits/hr/answer", json=dict(question="추가 질문이에요", conversation_id=cid))
    assert response.status_code == 200
    assert response.json()["validation"] == "CONVERSATION_RESET_REQUIRED"
    assert response.json()["conversation_memory"]["overflow_requires_reset"] is True
    assert response.json()["provider_calls"] == [] and not f.calls
    assert f.store.context(owner, cid)[1]["history"] == before
    cid2, _ = f.store.context(owner, None)
    for i in range(5):f.store.append(owner, cid2, str(i) + "가" * 469, {})
    overflow_question='연차를 신청할 때 필요한 서류와 승인 절차 및 사용 기간을 확인하려면 어떤 규정을 찾아야 하는지 알려주세요.'
    assert len(overflow_question)>f.store.context(owner,cid2)[1]['remaining_chars']
    response = f.client.post("/api/benefits/hr/answer", json=dict(question=overflow_question, conversation_id=cid2))
    assert response.json()["validation"] == "CONVERSATION_RESET_REQUIRED" and not f.calls


def test_invalidated_session_and_generation_failure_do_not_append(memory_api, monkeypatch):
    f = memory_api
    f.selected[0]["_invalidated"] = True
    assert f.client.post("/api/benefits/hr/answer", json=dict(question="휴가 조건은요?")).status_code == 401
    assert not f.calls and "hr_conversation_owner" not in f.selected[0]
    f.selected[0] = session()
    cid = f.client.post("/api/benefits/hr/answer", json=dict(question="휴가 조건은요?")).json()["conversation_id"]
    owner = hr_api.conversation_owner(f.selected[0])
    before = f.store.context(owner, cid)[1]["history"]

    def unavailable(*args, **kwargs):raise hr_api.hr_answer.AnswerUnavailable("연결을 확인해 주세요.")

    monkeypatch.setattr(hr_api.hr_answer, "generate", unavailable)
    assert f.client.post("/api/benefits/hr/answer", json=dict(question="그다음은요?", conversation_id=cid)).status_code == 503
    assert f.store.context(owner, cid)[1]["history"] == before
    monkeypatch.setattr(hr_api.hr_answer, "generate", lambda *a, **kw: dict(status="answered", paragraphs=[]))
    assert f.client.post("/api/benefits/hr/answer", json=dict(question="그다음은요?", conversation_id=cid)).status_code == 503
    assert f.store.context(owner, cid)[1]["history"] == before


def test_rate_concurrency_and_legacy_single_question_contract(memory_api, monkeypatch):
    f = memory_api

    def limited(*args):raise HTTPException(429, "요청 제한")

    monkeypatch.setattr(hr_runtime, "limit", limited)
    assert f.client.post("/api/benefits/hr/answer", json=dict(question="급여일은 언제인가요?")).status_code == 429
    assert not f.calls
    monkeypatch.setattr(hr_runtime, "limit", lambda *a: None)
    hr_runtime.state(f.selected[0])["answering"] = True
    assert f.client.post("/api/benefits/hr/answer", json=dict(question="급여일은 언제인가요?")).status_code == 429
    hr_runtime.state(f.selected[0])["answering"] = False
    monkeypatch.delenv("KLINK_HR_LIVE_561")
    seen = []
    monkeypatch.setattr(hr_api.hr_answer, "generate", lambda q: seen.append(q) or safe_result())
    response = f.client.post("/api/benefits/hr/answer", json=dict(question="급여일은 언제인가요?"))
    assert response.status_code == 200 and "conversation_id" not in response.json()
    assert seen == ["급여일은 언제인가요?"]
    f.selected[0]["mode"] = "supabase"
    assert f.client.delete("/api/benefits/hr/conversations/not-an-id").status_code == 409


def test_live_capabilities_publish_safe_profile_and_memory_policy(memory_api):
    response = memory_api.client.get("/api/benefits/hr/capabilities")
    assert response.status_code == 200
    value = response.json()
    assert value["quality_version"] == value["live_profile"] == "hr-live-561-20261115"
    assert value["conversation_memory"]["questions_only"] is True
    assert value["conversation_memory"]["persistent"] is False
    assert value["production_ready"] is False
    assert "hr_conversation_owner" not in str(value) and "history" not in value["conversation_memory"]


def test_private_invalid_input_and_source_failure_never_enter_memory(memory_api, monkeypatch):
    f = memory_api
    for question in ("x", "가" * 501):
        assert f.client.post("/api/benefits/hr/answer", json=dict(question=question)).status_code == 422
    private = f.client.post("/api/benefits/hr/answer", json=dict(question="연락처는 user@example.test 입니다"))
    assert private.status_code == 200 and private.json()['local_response']['rule_id'] == 'BLOCK_PRIVATE_DATA'
    assert 'user@example.test' not in private.text
    assert not f.calls and "hr_conversation_owner" not in f.selected[0]
    failed = safe_result() | dict(validation="KEPCO_RETRIEVAL_UNAVAILABLE_NO_GENERATION")
    monkeypatch.setattr(hr_api.hr_answer, "generate", lambda *a, **kw: failed)
    response = f.client.post("/api/benefits/hr/answer", json=dict(question="휴직 요건은요?"))
    assert response.status_code == 200
    value = response.json()
    assert value["conversation_memory"]["stored_turns"] == 0
    assert value["conversation_memory"]["current_question_stored"] is False


def test_logout_during_generation_cannot_recreate_or_append_memory(memory_api, monkeypatch):
    f = memory_api
    first = f.client.post("/api/benefits/hr/answer", json=dict(question="병가 증빙은요?")).json()
    cid = first["conversation_id"]
    owner = f.selected[0]["hr_conversation_owner"]

    def logout_while_generating(*args, **kwargs):
        with hr_api.hr_sessions.LOCK:
            f.selected[0]["_invalidated"] = True
            f.selected[0].pop("hr_conversation_owner")
        f.store.delete_owner(owner)
        return safe_result()

    monkeypatch.setattr(hr_api.hr_answer, "generate", logout_while_generating)
    response = f.client.post("/api/benefits/hr/answer", json=dict(question="그럼 같은 사유는요?", conversation_id=cid))
    assert response.status_code == 401
    assert "hr_conversation_owner" not in f.selected[0]
    with pytest.raises(hr_conversation.ConversationUnavailable):f.store.context(owner, cid)
