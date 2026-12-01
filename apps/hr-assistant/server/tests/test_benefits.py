"""Eligibility boundaries, consent, isolation, source integrity, and safe integration failures."""
import hashlib
import importlib
import json
from datetime import date

import pytest
from fastapi.testclient import TestClient

from server.benefit_rules import BenefitProfile, CATALOG, DEMO_PROFILE
from server.tests.test_hr_welfare import originals
from server import local_evidence, supabase_bridge
from server import benefit_explanation

TODAY = date(2026, 11, 7)








@pytest.mark.parametrize("age", [True, -1, 31, "5", 5.5])
def test_invalid_child_age_is_rejected(age):
    with pytest.raises(ValueError):
        BenefitProfile(children_ages=[age])








@pytest.fixture()
def benefits(tmp_path, monkeypatch, originals):
    monkeypatch.setenv("KLINK_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("KLINK_BENEFITS_DEMO", "true")
    monkeypatch.delenv("KLINK_ENV_FILE", raising=False)
    monkeypatch.setattr(supabase_bridge, "settings", lambda: ("", ""))
    from server import hr_runtime
    hr_runtime.WINDOWS.clear()
    monkeypatch.setattr(supabase_bridge, "employee_authorized", lambda token, uid: True)
    app = importlib.reload(importlib.import_module("server.app")).app
    with TestClient(app) as client:
        yield client, app


def start(client):
    r = client.post("/api/benefits/session/demo")
    assert r.status_code == 200
    assert "httponly" in r.headers["set-cookie"].lower()
    assert "samesite=strict" in r.headers["set-cookie"].lower()
    assert client.post("/api/benefits/profile/example").status_code == 410




def test_sessions_are_isolated_and_do_not_unlock_legacy_admin(benefits):
    first, app = benefits
    start(first)
    first.put("/api/benefits/kepco-university/bookmark", json={"saved": True})
    with TestClient(app) as second:
        assert second.get("/api/benefits/profile").status_code == 401
        second.post("/api/benefits/session/demo")
        assert second.get("/api/benefits/profile").json()["family_consent"] is False
        assert not second.get("/api/benefits/recommendations").json()["cards"][0]["saved"]
        assert second.get("/api/admin/documents").status_code == 401
        assert second.get("/api/conversations").status_code == 401
    first.delete("/api/benefits/session")
    assert first.get("/api/benefits/profile").status_code == 401


def test_errors_do_not_echo_personal_values_and_csrf_is_rejected(benefits):
    c, _ = benefits
    start(c)
    marker = "DO_NOT_ECHO_PRIVATE_VALUE"
    r = c.put("/api/benefits/profile", json={"children_ages": [marker]})
    assert r.status_code == 422 and marker not in r.text
    assert c.put("/api/benefits/profile", json={"name": marker}).status_code == 422
    assert c.post("/api/benefits/session/demo", headers={"Origin": "https://untrusted.invalid"}).status_code == 403
    assert c.get("/api/benefits/config").json()["supabase"]["status"] == "not_configured"


def test_local_evidence_rejects_changed_excerpt_and_unapproved_source(tmp_path, monkeypatch):
    path = tmp_path / "reviewed.jsonl"
    text = "가족 복지 안내"
    good = dict(id="source-1", document_title="참고자료", heading_path="제1조", text=text,
                searchable=True, answer_eligible=True, text_sha256=hashlib.sha256(text.encode()).hexdigest())
    changed = good | dict(id="source-2", text="변조된 금액")
    unapproved = good | dict(id="source-3", answer_eligible=False)
    path.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in [good, changed, unapproved]), encoding="utf-8")
    monkeypatch.setenv("KLINK_LOCAL_REVIEWED_UNITS", str(path))
    result = local_evidence.search("복지")
    assert [r["id"] for r in result["results"]] == ["source-1"]
    assert not result["ktcs_applicable"]
    assert local_evidence.source("source-2") is None


def test_supabase_failure_does_not_return_provider_body_or_create_session(benefits, monkeypatch):
    client, _ = benefits
    def unavailable(*a):
        raise supabase_bridge.IntegrationUnavailable("PRIVATE_PROVIDER_DIAGNOSTIC")
    monkeypatch.setattr(supabase_bridge, "login", unavailable)
    r = client.post("/api/benefits/session/login", json={"email": "synthetic@example.invalid", "password": "test-only"})
    assert r.status_code == 503 and "PRIVATE_PROVIDER_DIAGNOSTIC" not in r.text
    assert "set-cookie" not in r.headers


def test_live_identity_uses_own_jwt_and_cannot_confirm_synthetic_rules(benefits, monkeypatch):
    client, _ = benefits
    uid = "00000000-0000-0000-0000-000000000001"
    monkeypatch.setattr(supabase_bridge, "login", lambda *a: {"access_token": "test-jwt"})
    monkeypatch.setattr(supabase_bridge, "identity", lambda t: uid if t == "test-jwt" else None)
    monkeypatch.setattr(supabase_bridge, "get_profile", lambda t, u: DEMO_PROFILE.model_dump(mode="json") if (t, u) == ("test-jwt", uid) else None)
    r = client.post("/api/benefits/session/login", json={"email": "synthetic@example.invalid", "password": "test-only"})
    assert r.status_code == 200 and "test-jwt" not in r.text
    assert client.get("/api/benefits/recommendations").json()["cards"] == []
    assert client.post("/api/benefits/profile/example").status_code == 410
    assert client.post("/api/benefits/childcare/prepare").status_code == 404
    assert client.get("/api/benefits/evidence/search?q=복지").status_code == 403


def test_auth_success_is_distinct_from_database_schema_failure(monkeypatch):
    import httpx
    monkeypatch.setattr(supabase_bridge, "settings", lambda: ("https://synthetic.supabase.co", "sb_publishable_test_only"))
    monkeypatch.setattr(supabase_bridge, "call", lambda *a: {})
    class FakeClient:
        def __init__(self, *a, **kw): pass
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def get(self, url, headers):
            assert "limit=0" in url and "SUPABASE_SECRET_KEY" not in headers
            return httpx.Response(503, json={"code": "PGRST002"})
    monkeypatch.setattr(supabase_bridge.httpx, "Client", FakeClient)
    result = supabase_bridge.connection_status()
    assert result["status"] == "database_unavailable"
    assert result["auth_reachable"] and not result["database_reachable"]
    assert result["error_code"] == "PGRST002"


def test_no_catalog_fixture_or_automatic_employee_values():
    assert CATALOG == []
    assert DEMO_PROFILE == BenefitProfile()
    assert BenefitProfile(family_consent=False, children_ages=[5]).consented().children_ages is None


def test_real_catalog_bookmark_and_unconnected_preparation(benefits):
    client, _ = benefits
    assert client.get('/api/benefits/recommendations').status_code == 401
    start(client)
    response=client.get('/api/benefits/recommendations')
    assert response.headers['cache-control'] == 'no-store'
    assert len(response.json()['cards']) == 10 and response.json()['counts']['eligible'] == 0
    assert client.put('/api/benefits/kepco-university/bookmark',json={'saved':True}).json()['saved']
    assert client.post('/api/benefits/kepco-university/prepare').status_code == 409
    assert client.post('/api/benefits/childcare/prepare').status_code == 404
    assert client.delete('/api/benefits/profile').status_code == 204
    assert client.get('/api/benefits/profile').json()['hire_date'] is None


def test_explanation_returns_exact_originals_without_model(benefits,monkeypatch):
    client,_=benefits
    start(client)
    monkeypatch.setattr(benefit_explanation,'generate',lambda *a:(_ for _ in ()).throw(AssertionError('unneeded generation')))
    response=client.post('/api/benefits/kepco-university/explanation')
    assert response.status_code == 200
    result=response.json()
    assert result['explanation'] == '\n\n'.join(s['quote'] for s in result['sources'])
    assert result['synthetic'] is False and result['llm_calls'] == 0
