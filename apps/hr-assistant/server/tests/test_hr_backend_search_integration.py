"""Existing answer/source HTTP flow with canonical evidence and a fake provider.

No actual LLM, encoder, database, dotenv read or service startup is permitted.
This tests the search-to-prompt boundary; live retrieval has a separate audit.
"""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import socket
import subprocess
import threading
from types import SimpleNamespace
import urllib.request

from fastapi import FastAPI
from fastapi.testclient import TestClient
import httpx
import openai
import pytest

from server import hr_api, hr_answer, hr_conversation, hr_evidence, hr_intent
from server.benefit_rules import BenefitProfile


QUESTION = "근무 중에 개인 볼일로 잠깐 나갔다 와도 돼?"
SOURCE_ID = "HF-e66540e5550020a2029c92e93976"
PREFIX = "/api/benefits/hr"


def forbidden(*args, **kwargs):
    pytest.fail("Backend integration fixture attempted real network/model/worker/environment processing")


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    original_connect, original_pair = socket.socket.connect, socket.socketpair
    state = threading.local()

    def pair(*args, **kwargs):
        # Windows asyncio uses loopback only to construct its private self-pipe.
        state.constructing_pair = True
        try:
            return original_pair(*args, **kwargs)
        finally:
            state.constructing_pair = False

    def connect(sock, address):
        if getattr(state, "constructing_pair", False):
            return original_connect(sock, address)
        return forbidden()

    monkeypatch.setattr(socket, "socketpair", pair)
    monkeypatch.setattr(socket.socket, "connect", connect)
    monkeypatch.setattr(socket.socket, "connect_ex", forbidden)
    monkeypatch.setattr(socket, "create_connection", forbidden)
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", forbidden)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", forbidden)
    monkeypatch.setattr(urllib.request, "urlopen", forbidden)
    monkeypatch.setattr(subprocess, "Popen", forbidden)
    monkeypatch.setattr(subprocess, "run", forbidden)
    monkeypatch.setattr(openai, "OpenAI", forbidden)
    monkeypatch.setattr(openai, "AsyncOpenAI", forbidden)
    monkeypatch.setattr(hr_answer.benefit_explanation, "dotenv_values", forbidden)


@pytest.fixture
def answer_api(monkeypatch):
    root = Path(__file__).resolve().parents[3]
    monkeypatch.setenv("KLINK_HR_LIVE_561", "1")
    monkeypatch.setenv("KLINK_HR_INTEGRATED", "1")
    monkeypatch.setenv("KLINK_HR_INTENT_MODE", "llm")
    monkeypatch.setenv("KLINK_SUPABASE_HOLD", "1")
    monkeypatch.setenv("KLINK_LOCAL_REVIEWED_UNITS", str(root / "outputs/kepco_hr_full_20261102/data/reviewed_units.jsonl"))
    # Load the real pinned allowlist once, then detach mutable fixture state.
    real_data = hr_evidence.corpus()
    rows = deepcopy(real_data[0])
    source = next(row for row in rows if row["id"] == SOURCE_ID)
    assert hashlib.sha256(source["text"].encode()).hexdigest() == source["sha256"]
    assert source["source_mapping_verified"] is True
    original = deepcopy(source)
    monkeypatch.setattr(hr_evidence, "corpus", lambda: (rows, *real_data[1:]))
    searches, requests, counts = [], [], []
    behavior = dict(tamper_search=False, change_after_create=None)

    def understand(question, **kwargs):
        return hr_intent.accept(hr_intent.Proposal(status="ready", intents=["general_hr"],
            employment=hr_intent.explicit_employment(question), condition_quotes=[], clarifying_question=""),
            question, "fixture-configured-model", dict(phase="question_understanding",
                provider_model="fixture-configured-model", provider_status="completed",
                response_id="fixture-intent-no-real-request", request_attempted=False,
                external_llm_api_calls=0))

    def search(question, limit=5, semantic_plan=None):
        searches.append(dict(question=question, limit=limit, semantic_plan=semantic_plan))
        result = deepcopy(original)
        result["score"] = 0.75
        if behavior["tamper_search"]:
            result["text"] += "\n검증용으로 변조된 검색 본문입니다."
            result["sha256"] = hashlib.sha256(result["text"].encode()).hexdigest()
        return [result]

    class FakeProvider:
        def __init__(self, **kwargs):
            assert kwargs["api_key"] == "fixture-key-never-send"
            assert kwargs["max_retries"] == 0
            self.responses = SimpleNamespace(input_tokens=SimpleNamespace(count=self.count), create=self.create)

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def count(self, **payload):
            counts.append(deepcopy(payload))
            return SimpleNamespace(input_tokens=500)

        def create(self, **payload):
            requests.append(deepcopy(payload))
            assert payload["model"] == "fixture-configured-model" and payload["store"] is False
            assert payload["truncation"] == "disabled"
            assert "fixture-key-never-send" not in json.dumps(payload)
            user = json.loads(payload["input"])
            assert user["question"] == QUESTION
            assert [row["id"] for row in user["sources"]] == [SOURCE_ID]
            assert "".join(span["text"] for span in user["sources"][0]["source_spans"]) == original["text"]
            assert user["sources"][0]["version"] == original["version"]
            citations = [dict(source_id=SOURCE_ID, span_ids=[span["id"] for span in hr_answer.source_spans(original)])]
            if payload["text"]["format"]["name"] == "hr_grounded_source_review":
                assert user["candidate"]["paragraphs"][0]["citations"]
                source_spans = {span["id"]: span["text"] for span in user["sources"][0]["source_spans"]}
                for citation in user["candidate"]["paragraphs"][0]["citations"]:
                    assert citation["source_id"] == SOURCE_ID
                    quote = source_spans[citation["span_id"]] if "span_id" in citation else citation["quote"]
                    assert quote in original["text"]
                response = dict(verdict="supported")
            else:
                response = dict(status="answered", paragraphs=[dict(
                    text="근무 장소를 벗어나는 일은 규정이 허용하는 목적에 해당해야 합니다.", citations=citations)],
                                missing_information=[])
            if behavior["change_after_create"] == len(requests):
                source["text"] += "\n검증 도중 새 원문 버전으로 바뀌었습니다."
                source["sha256"] = hashlib.sha256(source["text"].encode()).hexdigest()
            return SimpleNamespace(status="completed", output_text=json.dumps(response), usage=None,
                                   model="fixture-configured-model", id="fixture-response-" + str(len(requests)))

    monkeypatch.setattr(hr_evidence, "search", search)
    monkeypatch.setattr(hr_intent, "understand", understand)
    monkeypatch.setattr(hr_answer.benefit_explanation, "settings", lambda: ("fixture-key-never-send", "fixture-configured-model"))
    monkeypatch.setattr(openai, "OpenAI", FakeProvider)
    monkeypatch.setattr(hr_api, "cached_answer", lambda *a, **kw: None)
    monkeypatch.setattr(hr_api, "cache_observe", lambda *a, **kw: None)
    monkeypatch.setattr(hr_api.hr_answer_cache, "CACHE", SimpleNamespace(remember=lambda *a, **kw: False))
    monkeypatch.setattr(hr_conversation, "STORE", hr_conversation.ConversationStore())
    monkeypatch.setattr(hr_api.hr_runtime, "limit", lambda *a: None)
    session = dict(mode="demo", profile=BenefitProfile())
    app = FastAPI()
    app.include_router(hr_api.router)
    app.dependency_overrides[hr_api.current] = lambda: session
    with TestClient(app) as client:
        yield SimpleNamespace(client=client, source=source, original=original, searches=searches,
                              requests=requests, counts=counts, behavior=behavior)


def test_existing_answer_route_uses_verified_search_prompt_and_source_get(answer_api):
    f = answer_api
    response = f.client.post(PREFIX + "/answer", json=dict(question=QUESTION))
    assert response.status_code == 200
    answer = response.json()
    assert answer["status"] == "answered" and answer["paragraphs"] and answer["sources"]
    assert answer["answer_method"] == hr_answer.GROUNDED_SUMMARY_METHOD
    assert answer["semantic_review"]["verdict"] == "supported"
    assert answer["paragraphs"][0]["text"] == json.loads(f.requests[1]["input"])["candidate"]["paragraphs"][0]["text"]
    assert answer["human_approved"] is False and answer["ktcs_applicable"] is False
    assert answer["conversation_memory"]["current_question_stored"] is True
    assert [call["phase"] for call in answer["provider_calls"]] == ["question_understanding", "draft", "source_comparison"]
    assert len(f.requests) == len(f.counts) == 2
    assert len(f.searches) == 1 and f.searches[0]["question"] == QUESTION
    assert f.searches[0]["semantic_plan"].question_sha256 == hashlib.sha256(QUESTION.encode()).hexdigest()
    assert "candidate" not in json.loads(f.requests[0]["input"])
    for citation in answer["source_conditions"]:
        original = f.client.get(PREFIX + "/sources/" + citation["source_id"])
        assert original.status_code == 200
        source = original.json()
        assert source["id"] == SOURCE_ID
        assert hashlib.sha256(source["text"].encode()).hexdigest() == source["sha256"] == f.original["sha256"]
        assert citation["quote"] == source["text"][citation["start"]:citation["end"]]
    assert "fixture-key-never-send" not in response.text


def test_forged_retrieval_body_is_withheld_before_any_provider_request(answer_api):
    f = answer_api
    f.behavior["tamper_search"] = True
    response = f.client.post(PREFIX + "/answer", json=dict(question=QUESTION))
    assert response.status_code == 200
    answer = response.json()
    assert answer["status"] == "needs_review" and answer["paragraphs"] == answer["sources"] == []
    assert answer["validation"] == "SOURCE_PROVENANCE_CHECK_FAILED_NO_GENERATION"
    assert [call["phase"] for call in answer["provider_calls"]] == ["question_understanding"]
    assert not f.requests and not f.counts


@pytest.mark.parametrize("integrated, change_after", [(True, 1), (True, 2), (False, 1), (False, 2)])
def test_source_change_during_model_call_withholds_answer(answer_api,monkeypatch,integrated,change_after):
    f = answer_api
    if not integrated:
        monkeypatch.delenv("KLINK_HR_INTEGRATED")
    f.behavior["change_after_create"] = change_after
    response = f.client.post(PREFIX + "/answer", json=dict(question=QUESTION))
    assert response.status_code == 200
    answer = response.json()
    assert answer["status"] == "needs_review" and answer["paragraphs"] == answer["sources"] == []
    assert answer["validation"] == "SOURCE_CHANGED_DURING_GENERATION_WITHHELD"
    assert len(f.requests) == len(f.counts) == change_after
    phases = ["draft", "source_comparison"][:change_after]
    assert [call["phase"] for call in answer["provider_calls"]] == ["question_understanding"] + phases
