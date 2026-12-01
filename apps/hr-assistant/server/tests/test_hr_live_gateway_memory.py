"""Real gateway answer route contract, without its lifespan/DB/network workers."""
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient
import httpx
import pytest

from operations import service


@pytest.fixture
def gateway(monkeypatch):
    monkeypatch.setenv("KLINK_HR_LIVE_561", "1")
    calls = []
    state = dict(auth=200, answer_status=200, answer_headers={})

    class Upstream:
        def __init__(self, **kwargs):pass
        async def __aenter__(self):return self
        async def __aexit__(self, *args):return None
        async def get(self, url, **kwargs):
            calls.append(("auth", url, kwargs))
            valid = "fixture_core_session=valid" in kwargs["headers"]["cookie"]
            return httpx.Response(state["auth"] if valid else 401, json=dict(mode="demo"))
        async def post(self, url, **kwargs):
            if url.endswith('/answer-cache/lookup'):
                return httpx.Response(200,json=dict(hit=False,answer=None))
            calls.append(("answer", url, kwargs))
            body = dict(status="needs_review", conversation_id=kwargs["json"].get("conversation_id"))
            if state["answer_status"] != 200:body = dict(detail="대화를 확인할 수 없습니다. 새 대화를 시작해 주세요.")
            return httpx.Response(state["answer_status"], json=body, headers=state["answer_headers"])

    monkeypatch.setattr(service, "httpx", SimpleNamespace(AsyncClient=Upstream, HTTPError=httpx.HTTPError))
    monkeypatch.setattr(service, "session_for", lambda *a, **kw: dict(id="fixture-owner"))
    monkeypatch.setattr(service.meter, "start_request", lambda owner: ("fixture-meter", None))
    monkeypatch.setattr(service.meter, "finish", lambda *a, **kw: None)
    monkeypatch.setattr(service.automation, "refresh_safely", lambda: None)
    # Mount only this actual endpoint: no operations lifespan/scheduler or DB.
    app = FastAPI()
    app.add_api_route("/api/benefits/hr/answer", service.metered_answer, methods=["POST"])
    client = TestClient(app)
    return SimpleNamespace(client=client, calls=calls, state=state)


def test_gateway_forwards_conversation_id_and_core_cookie_without_operations_tokens(gateway):
    f = gateway
    cid = "12345678-1234-4234-8234-123456789abc"
    cookies = "fixture_core_session=valid; klink_hr561_ops_employee=hidden; klink_hr561_ops_admin=hidden-admin; klink_ops_employee=old"
    response = f.client.post("/api/benefits/hr/answer", json=dict(question="그럼 같은 사유는요?", conversation_id=cid), headers=dict(cookie=cookies))
    assert response.status_code == 200 and response.json()["conversation_id"] == cid
    assert response.headers["X-Klink-Meter-Id"] == "fixture-meter"
    assert [kind for kind, _, _ in f.calls] == ["auth", "answer"]
    forwarded = f.calls[-1][2]
    assert forwarded["json"] == dict(question="그럼 같은 사유는요?", conversation_id=cid)
    assert forwarded["headers"]["cookie"] == "fixture_core_session=valid"
    assert forwarded["headers"]["origin"] == service.UPSTREAM


def test_gateway_rejects_wrong_core_session_before_any_answer_call(gateway):
    f = gateway
    response = f.client.post("/api/benefits/hr/answer", json=dict(question="휴가 조건은요?"), headers=dict(cookie="fixture_core_session=wrong"))
    assert response.status_code == 401
    assert [kind for kind, _, _ in f.calls] == ["auth"]


def test_gateway_preserves_expired_id_status_and_legacy_question_payload(gateway):
    f = gateway
    f.state.update(answer_status=404, answer_headers={"X-Klink-Conversation-Error": "CONVERSATION_UNAVAILABLE"})
    response = f.client.post("/api/benefits/hr/answer", json=dict(question="휴가 조건은요?"), headers=dict(cookie="fixture_core_session=valid"))
    assert response.status_code == 404
    assert response.headers["X-Klink-Conversation-Error"] == "CONVERSATION_UNAVAILABLE"
    assert f.calls[-1][2]["json"] == dict(question="휴가 조건은요?")
