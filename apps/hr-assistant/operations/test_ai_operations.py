"""Operations UI API contracts. Provider responses are isolated fixtures."""
import json
import time

import httpx
import pytest
from fastapi.testclient import TestClient

from operations import ai_prompts, ai_quality, service, store


PREFIX = "/api/control/admin/ai"


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(store,"DATA",tmp_path)
    monkeypatch.setattr(store,"DB",tmp_path/"operations.sqlite3")
    with TestClient(service.app,headers={"Origin":"http://testserver"}) as client:
        yield client


def login(client, role):
    client.post("/api/control/session/demo",json={"role":role}).raise_for_status()


def test_request_trace_collects_real_receipt_fields_without_content(client, monkeypatch):
    from server.benefits_api import COOKIE

    original = httpx.AsyncClient
    receipt = dict(status="answered",company="KEPCO",model="gpt-6-luna",
        paragraphs=[{"text":"answer to omit","citations":[]}], sources=[{"id":"HF-1234567890","text":"omit source body"}],
        provider_calls=[dict(phase="draft",usage={"input_tokens":100,"output_tokens":25})])
    span = dict(id=1,parent=None,stage="draft",start_ms=8,duration_ms=31,status="ok")

    def upstream(request):
        if request.url.path.endswith("/session"):
            return httpx.Response(200,json={"mode":"demo"})
        if request.url.path.endswith("/lookup"):
            return httpx.Response(200,json={"hit":False})
        return httpx.Response(200,json=receipt,headers={"X-Klink-Core-Spans":json.dumps([span])})

    monkeypatch.setattr(service.httpx,"AsyncClient",lambda **kwargs: original(transport=httpx.MockTransport(upstream),**kwargs))
    client.cookies.set(COOKIE,"example-private-session-cookie")
    result = client.post("/api/benefits/hr/answer",json={"question":"취업규칙에서 병가 증빙 제출 시기를 알려 주세요."})
    assert result.status_code==200
    assert client.get(PREFIX+"/monitor").status_code==401
    login(client,"hr_admin")
    assert client.get(PREFIX+"/monitor").status_code==403
    login(client,"analyst")
    report = client.get(PREFIX+"/monitor?kind=answer").raise_for_status().json()
    assert report["total"]==1 and report["totals"]["model_calls"]==1
    row = report["rows"][0]
    assert row["spans"]==[span]
    assert row["input_tokens"]==100 and row["cost_usd"]=="0.000022500"
    assert row["session_tag"].startswith("S-")
    trace = PREFIX+"/traces/"+row["id"]
    detail = client.get(trace).raise_for_status()
    assert "answer to omit" not in detail.text and "omit source body" not in detail.text
    assert "example-private-session-cookie" not in detail.text
    client.post(trace+"/review",json={}).raise_for_status()
    revision = client.get(trace).json()["review"]["revision"]
    client.patch(trace+"/review",json={"score":4,"note":"시연 검토","revision":revision}).raise_for_status()
    assert client.get(PREFIX+"/reviews").json()["items"][0]["score"]==4


def test_prompt_release_and_restore_use_revision_and_role(client):
    login(client,"owner")
    path = PREFIX+"/prompts"
    saved = client.post(path,json={"name":"조건 강조","tone":"concise","format":"criteria_first"}).raise_for_status().json()
    revision = client.get(path).json()["release"]["revision"]
    release = dict(version_id=saved["id"],revision=revision,confirmed=True)
    client.post(path+"/release",json=release).raise_for_status()
    assert ai_prompts.active()["id"]==saved["id"]
    assert client.post(path+"/release",json=release).status_code==409
    client.post(path+"/release",json=dict(version_id=ai_prompts.BASE,revision=revision+1,confirmed=True)).raise_for_status()
    assert ai_prompts.active()["id"]==ai_prompts.BASE
    login(client,"analyst")
    assert client.post(path,json={"name":"다른 버전","tone":"concise","format":"default"}).status_code==403


def test_evaluation_snapshots_dataset_and_scores_explicit_sources(client, monkeypatch):
    source = dict(id="HF-1234567890",title="취업규칙",section="질병휴가")
    monkeypatch.setattr(ai_quality,"query_sources",lambda _: [source])
    login(client,"data_admin")
    data = client.post(PREFIX+"/datasets",json=dict(name="인사 공개규정",items=[
        dict(question="병가 증빙 제출 시기는?",source_ids=[source["id"]])
    ])).raise_for_status().json()
    body = dict(dataset_id=data["id"],mode="retrieval",name="검색 평가")
    assert client.post(PREFIX+"/runs",json={**body,"mode":"answer"}).status_code==403
    run_id = client.post(PREFIX+"/runs",json=body).raise_for_status().json()["id"]
    for _ in range(50):
        result = client.get(PREFIX+"/runs/"+run_id).raise_for_status().json()
        if result["run"]["state"] not in {"queued","running"}:
            break
        time.sleep(.025)
    assert result["run"]["state"]=="completed"
    assert result["run"]["dataset_version"]==1 and result["run"]["total"]==1
    assert result["summary"]["precision_at_5"]=={"value":.2,"count":1}
    assert result["summary"]["recall_at_5"]=={"value":1,"count":1}
    assert result["items"][0]["usage"]["call_count"]==0

    answer = dict(status="answered",sources=[source],paragraphs=[
        {"text":"7일째부터 증빙자료를 제출합니다.","citations":[{"source_id":source["id"]}]}
    ])
    monkeypatch.setattr(ai_quality,"answer_receipt",lambda *_: (answer,None))
    login(client,"owner")
    answer_id = client.post(PREFIX+"/runs",json={**body,"mode":"answer"}).raise_for_status().json()["id"]
    for _ in range(50):
        measured = client.get(PREFIX+"/runs/"+answer_id).raise_for_status().json()
        if measured["run"]["state"] not in {"queued","running"}:
            break
        time.sleep(.025)
    assert measured["run"]["state"]=="completed"
    assert measured["summary"]["all_citations_present"]=={"value":1,"count":1}
    assert measured["summary"]["precision_at_5"]=={"value":None,"count":0}
    assert "precision_at_5" not in measured["items"][0]["metrics"]
