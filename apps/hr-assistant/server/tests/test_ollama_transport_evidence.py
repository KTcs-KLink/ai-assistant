"""Local transport failures retain bounded evidence and unknown token usage."""
import hashlib
import io
import json
from types import SimpleNamespace
import urllib.error

import pytest

from server.ollama_local import LocalModelError, OllamaClient


def client(tmp_path):
    value=object.__new__(OllamaClient)
    value.tokenizer=SimpleNamespace(encode=lambda *args,**kwargs:SimpleNamespace(ids=[1]*10))
    value.receipts=tmp_path
    value.context=1000
    value.last_receipt=None
    return value


def test_local_http_error_keeps_status_and_bounded_body_without_zero_usage(tmp_path):
    value=client(tmp_path)
    body=b'local runner failure '+b'x'*9000
    def fail(*args):
        raise urllib.error.HTTPError('http://127.0.0.1:11536/api/generate',500,'local',{},io.BytesIO(body))
    value.request=fail
    with pytest.raises(urllib.error.HTTPError) as caught:
        value.complete('system',{'question':'q'},{'type':'object'},phase='answer',max_tokens=100)
    saved=json.loads(next(tmp_path.glob('*.json')).read_text(encoding='utf-8'))
    assert saved['request_attempted'] is True and saved['http_status']==500
    assert saved['token_usage_unknown'] is True and saved['token_usage_known'] is False
    assert saved.get('eval_count') is None
    assert saved['http_error_body_truncated'] is True
    assert saved['http_error_body_capture_bytes']==8192
    assert saved['http_error_body_capture_sha256']==hashlib.sha256(body[:8192]).hexdigest()
    assert caught.value.receipt['http_status']==500


def test_incomplete_model_response_is_not_unknown_transport_usage(tmp_path):
    value=client(tmp_path)
    value.request=lambda *args:dict(done=True,done_reason='length',prompt_eval_count=10,eval_count=100,response='{')
    with pytest.raises(LocalModelError,match='LOCAL_OUTPUT_INCOMPLETE'):
        value.complete('system',{}, {'type':'object'},phase='answer',max_tokens=100)
    saved=json.loads(next(tmp_path.glob('*.json')).read_text(encoding='utf-8'))
    assert saved['safe_error_type']=='LocalModelError'
    assert saved['token_usage_known'] is True and saved['token_usage_unknown'] is False
    assert saved['eval_count']==100 and 'http_status' not in saved


def test_request_intent_is_durable_before_local_http_is_called(tmp_path):
    value=client(tmp_path)
    observed=[]
    def inspect_then_fail(*args):
        saved=json.loads(next(tmp_path.glob('*.json')).read_text(encoding='utf-8'))
        observed.append(saved)
        raise TimeoutError('local timeout fixture')
    value.request=inspect_then_fail
    with pytest.raises(TimeoutError):
        value.complete('system',{}, {'type':'object'},phase='answer',max_tokens=100)
    assert len(observed)==1
    assert observed[0]['status']=='request_started'
    assert observed[0]['request_attempted'] is True
    assert observed[0]['token_usage_unknown'] is True
    assert observed[0]['token_usage_known'] is False
    final=json.loads(next(tmp_path.glob('*.json')).read_text(encoding='utf-8'))
    assert final['id']==observed[0]['id'] and final['status']=='error'
