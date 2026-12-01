"""Offline transport tests: no account, project corpus, key, or network access."""
import io
import json
from types import SimpleNamespace
import urllib.error
import urllib.request

import pytest

from server import hr_openai_evaluation as api

SCHEMA = {"type": "object", "additionalProperties": False,
          "required": ["answer"], "properties": {"answer": {"type": "string"}}}
FAKE_KEY = "fixture-private-credential"


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setattr(api, "OUTPUT", tmp_path / "new-output")
    monkeypatch.setattr(api, "_configuration", lambda: dict(
        OPENAI_API_KEY=FAKE_KEY, KLINK_LLM_MODEL="gpt-6-luna", OPENAI_MODEL=None))
    return api.OpenAIClient(api.OUTPUT / "run/receipts")


def raw_response(**changes):
    return dict(id="resp_fixture", model="gpt-6-luna-2026-11-01", status="completed",
        output=[dict(type="message", content=[dict(type="output_text", text='{"answer":"확인"}')])],
        usage=dict(input_tokens=101, output_tokens=41, total_tokens=142,
                   input_tokens_details=dict(cached_tokens=9),
                   output_tokens_details=dict(reasoning_tokens=17)), **changes)


class Response(io.BytesIO):
    status = 200
    headers = {"x-request-id": "req_fixture"}

    def __init__(self, value):
        super().__init__(json.dumps(value, ensure_ascii=False).encode())


def install_response(monkeypatch, callback):
    calls = []

    def build(*handlers):
        calls.append(handlers)
        return SimpleNamespace(open=callback)

    monkeypatch.setattr(urllib.request, "build_opener", build)
    return calls


def saved(client):
    paths = list(client.receipts.glob("*.json"))
    assert len(paths) == 1
    return json.loads(paths[0].read_text(encoding="utf-8"))


def test_full_strict_request_and_started_receipt_precede_actual_send(client, monkeypatch):
    long_source = "조건과 예외를 유지한다." * 3000
    payload = dict(sources=[dict(text=long_source)], question="필수 조건은?")
    started = []

    def open_request(request, timeout):
        row = saved(client)
        started.append(row)
        assert row["status"] == "request_started"
        assert row["token_usage_unknown"] and not row["token_usage_known"]
        immutable = client.receipts / "started" / (row["id"] + ".json")
        assert json.loads(immutable.read_text(encoding="utf-8")) == row
        assert request.full_url == api.ENDPOINT
        assert timeout == 120
        assert request.get_header("Authorization") == "Bearer " + FAKE_KEY
        body = json.loads(request.data)
        assert body == row["request"]
        assert api.canonical(payload) == body["input"][0]["content"][0]["text"]
        assert long_source in body["input"][0]["content"][0]["text"]
        assert body["text"]["format"] == dict(type="json_schema", name="hr_evaluation", strict=True, schema=SCHEMA)
        assert body["store"] is False and body["truncation"] == "disabled"
        assert body["reasoning"] == {"effort": "low"}
        assert body["service_tier"] == "default" and "temperature" not in body
        assert row["request_sha256"] == api.value_sha(body)
        return Response(raw_response())

    handlers = install_response(monkeypatch, open_request)
    value, receipt = client.complete("server instructions", payload, SCHEMA,
        phase="answer", max_tokens=8192, case_id="Q001")
    row = saved(client)
    assert value == {"answer": "확인"}
    assert row["status"] == "completed" and row["case_id"] == "Q001"
    assert row["raw_response"] == raw_response()
    assert row["response_text"] == '{"answer":"확인"}'
    assert row["input_tokens"] == 101 and row["output_tokens"] == 41
    assert row["cached_input_tokens"] == 9 and row["reasoning_tokens"] == 17
    assert row["usage"] == raw_response()["usage"]
    assert row["request_id"] == "req_fixture" and row["response_id"] == "resp_fixture"
    assert row["model_reported"] == "gpt-6-luna-2026-11-01"
    assert row["token_usage_known"] and not row["token_usage_unknown"]
    assert row["input_complete"] and not row["input_truncated"]
    assert all(row[name] == expected for name, expected in api.request_evidence(row["request"]).items())
    assert "response_text" not in receipt and "raw_response" not in receipt
    assert receipt == client.last_receipt
    assert json.loads((client.receipts / "started" / (row["id"] + ".json")).read_text(encoding="utf-8")) == started[0]
    assert len(handlers) == 1
    assert isinstance(handlers[0][0], urllib.request.ProxyHandler) and handlers[0][0].proxies == {}
    assert isinstance(handlers[0][1], api._NoRedirect)
    assert FAKE_KEY not in json.dumps(row)


@pytest.mark.parametrize("kind, expected", [
    ("refusal", "OPENAI_OUTPUT_REFUSED"),
    ("incomplete", "OPENAI_OUTPUT_INCOMPLETE"),
    ("invalid_schema", "OPENAI_OUTPUT_SCHEMA_INVALID"),
    ("wrong_model", "OPENAI_REPORTED_MODEL_MISMATCH"),
])
def test_rejected_outputs_preserve_actual_response_and_usage(client, monkeypatch, kind, expected):
    raw = raw_response()
    if kind == "refusal":
        raw["output"][0]["content"] = [dict(type="refusal", refusal="declined")]
    elif kind == "incomplete":
        raw["status"] = "incomplete"
        raw["incomplete_details"] = {"reason": "max_output_tokens"}
    elif kind == "invalid_schema":
        raw["output"][0]["content"][0]["text"] = '{"unexpected":1}'
    else:
        raw["model"] = "different-model"
    install_response(monkeypatch, lambda *args, **kwargs: Response(raw))
    with pytest.raises(api.APIError, match=expected) as caught:
        client.complete("instructions", {}, SCHEMA, phase="answer_judgment")
    row = saved(client)
    assert row["status"] == "error" and row["raw_response"] == raw
    assert row["token_usage_known"] and row["output_tokens"] == 41
    assert caught.value.receipt["safe_error_code"] == expected
    assert "raw_response" not in caught.value.receipt


@pytest.mark.parametrize("kind,status", [("http", "error"), ("timeout", "unknown"), ("redirect", "error")])
def test_transport_failures_never_log_exception_or_headers_or_retry(client, monkeypatch, kind, status, capsys):
    attempts = []

    def fail(request, timeout):
        attempts.append(request.full_url)
        if kind == "timeout":
            raise TimeoutError("Authorization: Bearer " + FAKE_KEY)
        code = 302 if kind == "redirect" else 500
        raise urllib.error.HTTPError(api.ENDPOINT, code, FAKE_KEY,
            {"Authorization": FAKE_KEY, "x-request-id": "req_error"},
            io.BytesIO(("upstream body " + FAKE_KEY).encode()))

    install_response(monkeypatch, fail)
    with pytest.raises(api.APIError) as caught:
        client.complete("instructions", {}, SCHEMA, phase="answer")
    row = saved(client)
    assert row["status"] == status and row["token_usage_unknown"]
    assert row["input_tokens"] is None and row["output_tokens"] is None
    assert attempts == [api.ENDPOINT]
    assert FAKE_KEY not in str(caught.value)
    assert FAKE_KEY not in json.dumps(caught.value.receipt)
    assert FAKE_KEY not in "".join(p.read_text(encoding="utf-8") for p in client.receipts.rglob("*.json"))
    assert "Authorization" not in json.dumps(row)
    assert capsys.readouterr() == ("", "")


def test_credentials_cannot_be_sent_or_saved_as_input(client, monkeypatch):
    install_response(monkeypatch, lambda *args, **kwargs: pytest.fail("network was attempted"))
    with pytest.raises(api.APIError, match="CREDENTIAL_IN_INPUT"):
        client.complete("instructions", {"question": FAKE_KEY}, SCHEMA, phase="answer")
    assert not client.receipts.exists()
    with pytest.raises(api.APIError, match="CREDENTIAL_IN_INPUT"):
        client.complete("instructions", {}, SCHEMA, phase="answer", case_id=FAKE_KEY)
    assert not client.receipts.exists()


def test_no_calls_in_constructor_and_model_output_boundaries(client, monkeypatch, tmp_path):
    monkeypatch.setattr(urllib.request, "build_opener", lambda *args: pytest.fail("constructor contacted API"))
    assert api.OpenAIClient(api.OUTPUT / "another/receipts").model == "gpt-6-luna"
    assert client.model_digest is None and client.provider == "openai"
    with pytest.raises(api.APIError, match="MODEL_OVERRIDE"):
        api.OpenAIClient(api.OUTPUT / "receipts", model="different-model")
    with pytest.raises(api.APIError, match="OUTSIDE_TASK_OUTPUT"):
        api.OpenAIClient(tmp_path / "outside/receipts")
    with pytest.raises(api.APIError, match="OUTSIDE_TASK_OUTPUT"):
        api.validate_receipts_path(api.OUTPUT / "../escape")
    assert api.ENDPOINT == "https://api.openai.com/v1/responses"
    assert api._NoRedirect().redirect_request(None, None, 302, "", {}, "https://other.invalid") is None


def test_root_dotenv_reads_only_allowlisted_assignments_without_interpolation(monkeypatch, tmp_path):
    monkeypatch.setattr(api, "WORKSPACE", tmp_path)
    for key in api.CONFIG_KEYS:
        monkeypatch.delenv(key, raising=False)
    (tmp_path / ".env").write_text(
        'UNRELATED_PRIVATE=do-not-load\nOPENAI_API_KEY="fixture-key"\n'
        'KLINK_LLM_MODEL=gpt-6-luna\nOPENAI_MODEL=${UNRELATED_PRIVATE}\n', encoding="utf-8")
    config = api._configuration()
    assert set(config) == api.CONFIG_KEYS
    assert config["OPENAI_MODEL"] == "${UNRELATED_PRIVATE}"
    assert config["KLINK_LLM_MODEL"] == "gpt-6-luna"
    assert "UNRELATED_PRIVATE" not in __import__("os").environ
    monkeypatch.setenv("OPENAI_BASE_URL", "https://other.invalid")
    monkeypatch.setenv("HTTP_PROXY", "https://other.invalid")
    assert api.ENDPOINT == "https://api.openai.com/v1/responses"


def test_credential_echo_is_withheld_from_artifacts(client, monkeypatch):
    raw = raw_response()
    raw["output"][0]["content"][0]["text"] = json.dumps({"answer": FAKE_KEY})
    install_response(monkeypatch, lambda *args, **kwargs: Response(raw))
    with pytest.raises(api.APIError, match="CREDENTIAL_ECHO"):
        client.complete("instructions", {}, SCHEMA, phase="answer")
    row = saved(client)
    assert row["response_capture_withheld"] == "CREDENTIAL_ECHO"
    assert row["raw_response"] is None and row["response_text"] == ""
    assert FAKE_KEY not in json.dumps(row)
