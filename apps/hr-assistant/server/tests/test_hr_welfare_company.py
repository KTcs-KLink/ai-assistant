"""Company workflow tests use a local HTTP transport, never an employee database."""

from datetime import date
import hashlib
import json
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient
import httpx
import pytest

from server import benefits_api, hr_api, hr_data_policy, hr_policy, hr_tools, hr_work_api, supabase_bridge


DAY = date(2026, 11, 25)
UID_A = "00000000-0000-0000-0000-000000000001"
UID_B = "00000000-0000-0000-0000-000000000002"
VIEW = "test_employee_welfare_view"
ROUTE = "/api/benefits/hr/assistant-route"
QUESTION = "내 인사정보로 받을 수 있는 복지혜택을 정리해줘"
WORK = "/api/benefits/hr/work"


@pytest.fixture
def integration(tmp_path, monkeypatch):
    monkeypatch.setattr(benefits_api, "SESSIONS", {})
    monkeypatch.setattr(benefits_api.hr_runtime, "WINDOWS", {})
    monkeypatch.setattr(hr_policy, "today", lambda: DAY)
    monkeypatch.setenv("KLINK_HR_DATA_MODE", "LOCAL_EMPLOYEE_DEMO")
    monkeypatch.delenv("KLINK_SHARE_ORIGIN", raising=False)
    monkeypatch.setenv("KLINK_SUPABASE_HOLD", "1")
    monkeypatch.setenv("KLINK_SUPABASE_WELFARE_READS", "1")
    monkeypatch.setenv("KLINK_HR_WELFARE_VIEW", VIEW)
    monkeypatch.setattr(supabase_bridge, "settings", lambda: ("https://test.invalid", "sb_publishable_test_key"))

    text = "Test text to verify source integrity and policy version binding."
    source = hr_policy.Source(id="TEST-1", company="KTCS", title="시험 근거", section="시험 조항", version="unit-1",
                              quote=text, sha256=hashlib.sha256(text.encode()).hexdigest())
    policy = hr_policy.Policy(
        id="unit-welfare", title="시험 복지", company="KTCS", category="test", version=source.version,
        value="test", effective_from=date(2026, 1, 1), source=source, conditions_complete=True,
        conditions=[hr_policy.Condition(id="employment", label="고용형태", kind="employment", employment_types=["regular"]),
                    hr_policy.Condition(id="tenure", label="근속기간", kind="tenure", minimum=3)],
        checklist=["신청 전 근거를 확인해 주세요."],
    )
    approval = hr_policy.Approval(policy_id=policy.id, company="KTCS", version=policy.version,
                                  policy_sha256=policy.digest(), source_sha256=source.sha256,
                                  approval_ref="TEST-APPROVAL", approved_on=date(2026, 1, 1))
    policies_path = tmp_path / "policies.json"
    approvals_path = tmp_path / "approvals.json"
    policies_path.write_text(json.dumps([policy.model_dump(mode="json")]), encoding="utf-8")
    approvals_path.write_text(json.dumps([approval.model_dump(mode="json")]), encoding="utf-8")
    monkeypatch.setenv("KLINK_HR_POLICIES_FILE", str(policies_path))
    monkeypatch.setenv("KLINK_HR_APPROVALS_FILE", str(approvals_path))

    calls = []
    records = {
        UID_A: {"hire_date": "2020-03-04", "employment_type": "regular"},
        UID_B: {"hire_date": "2025-03-04", "employment_type": "fixed_term"},
    }
    token_owners = {"Bearer unit-token-a": UID_A, "Bearer unit-token-b": UID_B}
    corrupted = {"mode": None}

    def provider(request):
        route = request.url.path
        calls.append((request.method, route))
        assert request.headers["apikey"] == "sb_publishable_test_key"
        if route == "/auth/v1/token":
            account = json.loads(request.content)["email"][0]
            return httpx.Response(200, json={"access_token": "unit-token-" + account})
        uid = token_owners[request.headers["authorization"]]
        if route == "/auth/v1/user":
            return httpx.Response(200, json={"id": uid, "is_anonymous": False})
        if route == "/rest/v1/klink_employee_memberships":
            assert request.url.params["user_id"] == "eq." + uid
            return httpx.Response(200, json=[{"user_id": uid}])
        if route == "/auth/v1/logout":
            return httpx.Response(204)
        assert route == "/rest/v1/" + VIEW and request.method == "GET"
        assert request.url.params["user_id"] == "eq." + uid
        assert request.url.params["company"] == "eq.KTCS"
        assert request.url.params["as_of"] == "eq." + DAY.isoformat()
        assert request.url.params["limit"] == "2"
        assert set(request.url.params["select"].split(",")) == {"user_id", "company", "as_of", "hire_date", "employment_type"}
        if corrupted["mode"] == "provider_error":
            return httpx.Response(503, json={"hint": "provider-only private value"})
        if uid not in records:
            return httpx.Response(200, json=[])
        row = dict(user_id=uid, company="KTCS", as_of=DAY.isoformat(), **records[uid])
        if corrupted["mode"] == "wrong_owner":
            row["user_id"] = UID_B if uid == UID_A else UID_A
        if corrupted["mode"] == "wrong_day":
            row["as_of"] = "2026-11-24"
        return httpx.Response(200, json=[row, row] if corrupted["mode"] == "duplicate" else [row])

    monkeypatch.setattr(supabase_bridge, "httpx", SimpleNamespace(
        HTTPError=httpx.HTTPError, Client=lambda **kw: httpx.Client(transport=httpx.MockTransport(provider), **kw),
    ))
    app = FastAPI()
    hr_data_policy.install(app)
    for router in (benefits_api.router, hr_api.router, hr_tools.router, hr_work_api.router):
        app.include_router(router)
    return SimpleNamespace(
        app=app, calls=calls, records=records, policy=policy, approvals_path=approvals_path, corrupted=corrupted,
    )


def login(client, user="a"):
    response = client.post("/api/benefits/session/login", json={
        "email": f"{user}@example.invalid", "password": "unit-test", "scope": "welfare",
    })
    assert response.status_code == 200 and response.json()["company_welfare"] is True
    assert "unit-token" not in response.text and "user_id" not in response.json()
    return response.json()["company_session_key"]


def test_company_chat_catalog_and_draft_use_only_current_owned_records(integration):
    with TestClient(integration.app) as first, TestClient(integration.app) as second:
        assert first.post("/api/benefits/session/login", json={
            "email": "a@example.invalid", "password": "unit-test",
        }).status_code == 403
        assert integration.calls == []
        first_key = login(first)
        assert login(second, "b") != first_key
        path = "/api/benefits/hr/catalog"
        first_catalog, second_catalog = first.get(path).json(), second.get(path).json()
        assert first_catalog["profile_source"] == second_catalog["profile_source"] == "HR_RECORDS"
        assert first_catalog["records_as_of"] == DAY.isoformat()
        assert first_catalog["cards"][0]["status"] == "eligible"
        assert second_catalog["cards"][0]["status"] == "ineligible"
        result = first.post(ROUTE, json={"question": QUESTION})
        reply = result.json()["result"]
        assert result.headers["Cache-Control"] == "no-store"
        assert reply["company"] == "KTCS" and reply["llm_calls"] == 0
        assert reply["tables"][0]["rows"][0][1] == "조건 부합"
        cross_check = first.post(ROUTE, json={"question": "내 인사정보와 회사 복지 규정을 대조해줘"}).json()["result"]
        assert cross_check["profile_source"] == "HR_RECORDS"
        assert UID_A not in result.text and "2020-03-04" not in result.text
        assert first.post(ROUTE, json={"question": "다른 직원 복지혜택 추천해줘"}).status_code == 403
        assert first.post(ROUTE, json={"question": QUESTION, "employee_id": UID_B}).status_code == 422
        source = first.get(reply["sources"][0]["path"])
        assert source.status_code == 200 and source.headers["Cache-Control"] == "no-store"
        assert integration.policy.source.quote in source.text
        assert TestClient(integration.app).get(reply["sources"][0]["path"]).status_code == 401

        draft_prompt = reply["followups"][0]
        chat_draft = first.post(ROUTE, json={"question": draft_prompt}).json()["result"]
        form_draft = first.post(WORK + "/form-draft", data={"text": draft_prompt}).json()["result"]
        assert chat_draft["welfare_application"] == form_draft["welfare_application"] == {
            "program": integration.policy.title, "official_form_path": None,
        }
        assert not form_draft["actual_submission_enabled"] and "draft" not in form_draft
        assert first.put("/api/benefits/profile", json={}).status_code == 403
        assert first.delete("/api/benefits/profile").status_code == 403
        assert first.get(WORK + "/dashboard").status_code == 403
        assert first.delete("/api/benefits/session").status_code == 204
        assert first.get(path).status_code == 401
        assert login(first, "b") != first_key
        assert first.get(path).json()["cards"][0]["status"] == "ineligible"
    assert {route for method, route in integration.calls if method != "GET"} == {"/auth/v1/token", "/auth/v1/logout"}


@pytest.mark.parametrize(("mode", "expected"), [
    ("wrong_owner", "unavailable"), ("wrong_day", "unavailable"), ("duplicate", "unavailable"),
    ("provider_error", "unavailable"), ("missing_row", "not_found"), ("missing_facts", "found"),
])
def test_incomplete_or_unconfirmed_hr_records_remain_unverified(integration, mode, expected):
    with TestClient(integration.app) as client:
        login(client)
        if mode == "missing_row":
            integration.records.pop(UID_A)
        elif mode == "missing_facts":
            integration.records[UID_A]["hire_date"] = None
        else:
            integration.corrupted["mode"] = mode
        response = client.get("/api/benefits/hr/catalog")
        data = response.json()
        assert data["personal_data_status"] == expected
        assert data["cards"][0]["status"] == "needs_review"
        assert not data["cards"][0]["production_verified"] and "provider-only private value" not in response.text
        if mode == "missing_facts":
            assert data["cards"][0]["missing_information"] == ["근속기간"]


def test_policy_approval_loss_prevents_profile_read_and_source_access(integration):
    with TestClient(integration.app) as client:
        login(client)
        original = client.post(ROUTE, json={"question": QUESTION}).json()["result"]["sources"][0]["path"]
        integration.approvals_path.write_text("[]", encoding="utf-8")
        integration.calls.clear()
        result = client.post(ROUTE, json={"question": QUESTION}).json()["result"]
        assert result["profile_source"] == "NOT_CONNECTED" and not result["sources"] and not result["followups"]
        assert "승인된 현행" in result["text"]
        assert client.get(original).status_code == 404
        assert all(route != "/rest/v1/" + VIEW for _, route in integration.calls)


def test_unconfigured_welfare_and_database_writes_remain_blocked(integration, monkeypatch):
    with pytest.raises(supabase_bridge.IntegrationUnavailable):
        supabase_bridge.call("POST", "/rest/v1/" + VIEW, token="unit-token-a", welfare_read=True)
    with pytest.raises(supabase_bridge.IntegrationUnavailable):
        supabase_bridge.call("GET", "/rest/v1/" + VIEW, welfare_read=True)
    monkeypatch.delenv("KLINK_SUPABASE_WELFARE_READS")
    with TestClient(integration.app) as client:
        info = client.get("/api/benefits/hr/welfare/connection")
        assert not info.json()["employee_login_enabled"]
        attempted = client.post("/api/benefits/session/login", json={
            "email": "a@example.invalid", "password": "unit-test", "scope": "welfare",
        })
        assert attempted.status_code == 423 and not attempted.cookies
    assert integration.calls == []
