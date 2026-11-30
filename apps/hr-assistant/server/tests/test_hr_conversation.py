"""Offline checks for ephemeral dialogue boundaries and lossless limits."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
from uuid import UUID, uuid4

import pytest

from server.hr_conversation import ConversationStore, ConversationUnavailable


class Clock:
    def __init__(self):
        self.now = 0

    def __call__(self):
        return self.now


def test_context_is_question_only_detached_and_never_reads_assistant_result():
    class UnreadableResult:
        def __getattribute__(self, name):
            raise AssertionError("Assistant result must not become memory")
    store = ConversationStore()
    identity, context = store.context("owner", None)
    assert UUID(identity).version == 4 and context["history"] == []
    returned = store.append("owner", identity, "기간제 근로자입니다.", UnreadableResult())
    assert returned["history"] == [{"question": "기간제 근로자입니다."}]
    returned["history"][0]["question"] = "mutated external copy"
    _, actual = store.context("owner", identity)
    assert actual["history"] == [{"question": "기간제 근로자입니다."}]
    assert actual["remaining_chars"] == 2400 - len("기간제 근로자입니다.")


def test_unknown_cross_owner_expired_and_invalid_ids_have_identical_safe_errors():
    clock = Clock()
    store = ConversationStore(clock=clock)
    identity, _ = store.context("owner", None)
    observed = []
    for owner, cid in (("other", identity), ("owner", str(uuid4())), ("owner", "bad-id")):
        with pytest.raises(ConversationUnavailable) as error:
            store.context(owner, cid)
        observed.append((error.value.status_code, error.value.code, str(error.value)))
    clock.now = 3600
    with pytest.raises(ConversationUnavailable) as error:
        store.context("owner", identity)
    observed.append((error.value.status_code, error.value.code, str(error.value)))
    assert len(set(observed)) == 1 and observed[0][0] == 404
    assert identity not in observed[0][2]


def test_valid_activity_extends_inactivity_ttl_but_cross_owner_activity_does_not():
    clock = Clock()
    store = ConversationStore(clock=clock)
    identity, _ = store.context("owner", None)
    clock.now = 3599
    store.append("owner", identity, "계약직입니다.", {})
    clock.now = 7198
    store.context("owner", identity)
    clock.now = 10797
    with pytest.raises(ConversationUnavailable):
        store.context("other", identity)
    clock.now = 10798
    with pytest.raises(ConversationUnavailable) as error:
        store.context("owner", identity)
    assert error.value.status_code == 404


def test_capacity_fails_closed_without_evicting_active_context_and_delete_resets():
    store = ConversationStore(capacity=1)
    identity, _ = store.context("owner", None)
    store.append("owner", identity, "정규직입니다.", {})
    with pytest.raises(ConversationUnavailable) as error:
        store.context("another-owner", None)
    assert error.value.status_code == 409 and error.value.code == "CONVERSATION_CAPACITY"
    assert store.context("owner", identity)[1]["history"] == [{"question": "정규직입니다."}]
    with pytest.raises(ConversationUnavailable):
        store.delete("another-owner", identity)
    store.delete("owner", identity)
    replacement, context = store.context("owner", None)
    assert replacement != identity and context["history"] == []
    with pytest.raises(ConversationUnavailable):
        store.context("owner", identity)


def test_expired_context_frees_capacity_without_reusing_its_id():
    clock = Clock()
    store = ConversationStore(capacity=1, clock=clock)
    old, _ = store.context("owner", None)
    clock.now = 3600
    new, context = store.context("other", None)
    assert new != old and context["history"] == []


def test_turn_limit_keeps_every_condition_and_requires_explicit_reset():
    store = ConversationStore()
    identity, _ = store.context("owner", None)
    questions = [f"근로 조건 {i}입니다." for i in range(6)]
    for question in questions:
        store.append("owner", identity, question, {})
    context = store.context("owner", identity)[1]
    assert context["overflow_requires_reset"] is True and context["remaining_turns"] == 0
    with pytest.raises(ConversationUnavailable) as error:
        store.append("owner", identity, "조건을 하나 추가합니다.", {})
    assert error.value.code == "CONVERSATION_OVERFLOW" and error.value.status_code == 409
    assert store.context("owner", identity)[1]["history"] == [{"question": q} for q in questions]


def test_character_overflow_is_sticky_and_never_silently_discards_earlier_conditions():
    store = ConversationStore(max_chars=10)
    identity, _ = store.context("owner", None)
    store.append("owner", identity, "12345", {})
    with pytest.raises(ConversationUnavailable):
        store.append("owner", identity, "123456", {})
    context = store.context("owner", identity)[1]
    assert context["history"] == [{"question": "12345"}] and context["total_chars"] == 5
    assert context["overflow_requires_reset"] is True
    with pytest.raises(ConversationUnavailable):
        store.append("owner", identity, "12", {})


def test_exact_character_budget_requires_reset_before_another_question():
    store = ConversationStore(max_chars=10)
    identity, _ = store.context("owner", None)
    store.append("owner", identity, "12345", {})
    context = store.append("owner", identity, "67890", {})
    assert context["total_chars"] == 10 and context["remaining_chars"] == 0
    assert context["turn_count"] == 2 and context["overflow_requires_reset"] is True
    assert context["history"] == [{"question": "12345"}, {"question": "67890"}]


def test_cross_owner_append_cannot_insert_conditions_or_change_original_history():
    store = ConversationStore()
    identity, _ = store.context("owner", None)
    store.append("owner", identity, "기간제 근로자입니다.", {})
    with pytest.raises(ConversationUnavailable) as error:
        store.append("another-owner", identity, "정규직 조건으로 바꿔 주세요.", {})
    assert error.value.status_code == 404
    assert store.context("owner", identity)[1]["history"] == [{"question": "기간제 근로자입니다."}]


@pytest.mark.parametrize("question", ["메일 user@example.com", "메일 ｕｓｅｒ＠ｅｘａｍｐｌｅ．ｃｏｍ", "전화 ０１０－１２３４－５６７８", "키 sk-abcdefghijklmnopqrstu"])
def test_private_input_is_rejected_before_storage_and_does_not_refresh_ttl(question):
    clock = Clock()
    store = ConversationStore(clock=clock)
    identity, _ = store.context("owner", None)
    store.append("owner", identity, "연차 조건입니다.", {})
    clock.now = 3599
    with pytest.raises(ConversationUnavailable) as error:
        store.append("owner", identity, question, {"text": question})
    assert error.value.code == "CONVERSATION_PRIVATE_INPUT" and question not in str(error.value)
    assert store._conversations[identity].questions == ["연차 조건입니다."]
    clock.now = 3600
    with pytest.raises(ConversationUnavailable):
        store.context("owner", identity)


@pytest.mark.parametrize("question", [None, {}, "", "가", "  ", "가" * 501])
def test_invalid_question_does_not_change_memory(question):
    store = ConversationStore()
    identity, before = store.context("owner", None)
    with pytest.raises(ConversationUnavailable) as error:
        store.append("owner", identity, question, None)
    assert error.value.code == "CONVERSATION_INPUT_INVALID"
    assert store.context("owner", identity)[1] == before


def test_concurrent_capacity_claims_do_not_evict_or_allocate_beyond_limit():
    store = ConversationStore(capacity=1)
    def claim(owner):
        try:
            return owner, store.context(owner, None)[0]
        except ConversationUnavailable as error:
            return owner, error.code
    with ThreadPoolExecutor(max_workers=2) as workers:
        results = list(workers.map(claim, ("one", "two")))
    accepted = [(owner, cid) for owner, cid in results if cid != "CONVERSATION_CAPACITY"]
    assert len(accepted) == 1 and len(store._conversations) == 1
    assert store.context(*accepted[0])[1]["history"] == []


def test_delete_owner_removes_all_owned_dialogues_and_keeps_other_owner():
    store = ConversationStore()
    first, _ = store.context("owner", None)
    second, _ = store.context("owner", None)
    other, _ = store.context("other", None)
    store.append("owner", first, "기간제 근로자입니다.", {})
    assert store.delete_owner("owner") == 2
    assert store.delete_owner("owner") == 0
    for identity in (first, second):
        with pytest.raises(ConversationUnavailable):
            store.context("owner", identity)
    assert store.context("other", other)[1]["history"] == []


@pytest.fixture
def session_memory(monkeypatch):
    from server import benefits_api, hr_conversation
    from fastapi import Request
    store = ConversationStore()
    monkeypatch.setattr(hr_conversation, "STORE", store)
    monkeypatch.setattr(benefits_api, "SESSIONS", {})
    monkeypatch.setattr(benefits_api.time, "time", lambda: 100)
    monkeypatch.setattr(benefits_api.hr_runtime, "record", lambda *args, **kwargs: None)
    def add(owner, *, expires=200, **attributes):
        token = "cookie-" + owner
        session = dict(mode="demo", expires=expires, hr_conversation_owner=owner, **attributes)
        benefits_api.SESSIONS[hashlib.sha256(token.encode()).hexdigest()] = session
        identity, _ = store.context(owner, None)
        store.append(owner, identity, "연차 조건입니다.", {})
        request = Request(dict(type="http", headers=[(b"cookie", (benefits_api.COOKIE + "=" + token).encode())]))
        return session, identity, request
    return benefits_api, store, add


def test_logout_deletes_owner_memory_before_returning_and_does_not_touch_other_session(session_memory):
    from fastapi import Response
    api, store, add = session_memory
    session, identity, request = add("one")
    _, other, _ = add("two")
    response = Response()
    api.logout(request, response)
    assert "hr_conversation_owner" not in session and session["_invalidated"] is True
    with pytest.raises(ConversationUnavailable):
        store.context("one", identity)
    assert store.context("two", other)[1]["history"]
    assert "Max-Age=0" in response.headers["set-cookie"]


def test_lazy_expired_session_purge_deletes_all_its_owner_memory(session_memory):
    api, store, add = session_memory
    expired, identity, _ = add("expired", expires=100)
    second, _ = store.context("expired", None)
    _, active, _ = add("active", expires=200)
    api.purge_expired_sessions()
    assert len(api.SESSIONS) == 1 and "hr_conversation_owner" not in expired
    for cid in (identity, second):
        with pytest.raises(ConversationUnavailable):
            store.context("expired", cid)
    assert store.context("active", active)[1]["history"]


@pytest.mark.parametrize("reason", ["expired", "expiry_deadline", "authentication"])
def test_rejected_session_access_also_purges_dialogue_memory(session_memory, monkeypatch, reason):
    from fastapi import HTTPException
    api, store, add = session_memory
    session, identity, request = add("rejected", expires=99 if reason == "expired" else 100 if reason == "expiry_deadline" else 200)
    if reason == "authentication":
        session.update(mode="supabase", access_token="fake-test-token", uid="fake-user")
        def reject(_):
            raise api.supabase.IntegrationUnavailable()
        monkeypatch.setattr(api.supabase, "identity", reject)
    with pytest.raises(HTTPException) as error:
        api.current(request)
    assert error.value.status_code == 401 and not api.SESSIONS
    assert "hr_conversation_owner" not in session
    with pytest.raises(ConversationUnavailable):
        store.context("rejected", identity)
