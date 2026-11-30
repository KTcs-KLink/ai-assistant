"""Offline low-batch wire and durable-receipt checks; no model is constructed."""
from copy import deepcopy
import hashlib
import json
from types import SimpleNamespace
import urllib.error

import pytest

from server import hr_ollama_low_memory as low


def client(tmp_path):
    value=object.__new__(low.LowMemoryOllamaClient)
    value.tokenizer=SimpleNamespace(encode=lambda prompt,**kwargs:SimpleNamespace(ids=range(123)))
    value.receipts=tmp_path
    value.context=16384
    value.last_receipt=None
    value.model=low.frozen.MODEL
    value.model_digest=low.frozen.DIGEST
    return value


def test_only_batch_changes_and_actual_wire_is_durable_before_native_http(tmp_path,monkeypatch):
    value=client(tmp_path)
    schema=dict(type='object',additionalProperties=False,required=['answer'],properties=dict(answer=dict(type='string')))
    user=dict(question='휴가 신청 절차는?',sources=[dict(text='휴가는 사전에 승인을 받아야 한다.')])
    originals=deepcopy((user,schema))
    expected_prompt=('<|im_start|>system\n지정 원문만 답한다.<|im_end|>\n<|im_start|>user\n'+
        json.dumps(user,ensure_ascii=False,separators=(',',':'))+
        '<|im_end|>\n<|im_start|>assistant\n<think>\n\n</think>\n\n')
    calls=[]

    def native(path,data=None):
        calls.append((path,deepcopy(data)))
        assert path=='/api/generate'
        started=json.loads((tmp_path/(value.last_receipt['id']+'.json')).read_text(encoding='utf-8'))
        assert started['status']=='request_started' and started['request_attempted'] is True
        assert started['token_usage_unknown'] is True and started['token_usage_known'] is False
        assert started['serving_profile']==low.PROFILE and started['num_batch']==32
        assert started['endpoint']==low.frozen.BASE+'/api/generate' and started['model_digest']==low.frozen.DIGEST
        assert started['request_sha256']==hashlib.sha256(expected_prompt.encode()).hexdigest()
        assert started['preflight_input_tokens']==123 and started['context_tokens']==16384
        assert started['wire_request']==data
        assert started['wire_request_sha256']==hashlib.sha256(json.dumps(data,ensure_ascii=False).encode()).hexdigest()
        assert started['request_options_sha256']==hashlib.sha256(json.dumps(data['options'],ensure_ascii=False,
            sort_keys=True,separators=(',',':')).encode()).hexdigest()
        assert data==dict(model=low.frozen.MODEL,prompt=expected_prompt,raw=True,stream=False,think=False,
            format=schema,keep_alive='30m',options=dict(num_ctx=16384,num_predict=8192,num_gpu=0,num_thread=4,
                temperature=0,seed=42,presence_penalty=0,num_batch=32))
        return dict(done=True,done_reason='stop',prompt_eval_count=123,eval_count=5,response='{"answer":"원문 답변"}')

    monkeypatch.setattr(low.frozen.OllamaClient,'request',staticmethod(native))
    result,receipt=value.complete('지정 원문만 답한다.',user,schema,phase='answer',max_tokens=8192)
    assert result==dict(answer='원문 답변') and len(calls)==1
    assert (user,schema)==originals
    assert receipt['status']=='completed' and receipt['tokenizer_count_verified'] is True
    assert receipt['serving_profile']==low.PROFILE and receipt['num_batch']==32
    assert receipt['host_prompt_cache_mib']==0 and receipt['max_output_tokens']==8192
    saved=json.loads((tmp_path/(receipt['id']+'.json')).read_text(encoding='utf-8'))
    assert saved['wire_request']==calls[0][1] and saved['status']=='completed'


def test_error_receipt_keeps_low_batch_wire_and_no_new_endpoints_or_fallback(tmp_path,monkeypatch):
    value=client(tmp_path)
    calls=[]

    def native(path,data=None):
        calls.append(path)
        if path!='/api/generate':return dict(models=[])
        started=json.loads((tmp_path/(value.last_receipt['id']+'.json')).read_text(encoding='utf-8'))
        assert started['wire_request']==data and started['num_batch']==32
        assert started['serving_profile']==low.PROFILE
        raise urllib.error.URLError('offline transport fixture')

    monkeypatch.setattr(low.frozen.OllamaClient,'request',staticmethod(native))
    with pytest.raises(urllib.error.URLError) as failure:
        value.complete('원문만 답한다.',dict(question='휴가'),dict(type='object'),phase='answer',max_tokens=1400)
    receipt=failure.value.receipt
    saved=json.loads((tmp_path/(receipt['id']+'.json')).read_text(encoding='utf-8'))
    assert receipt['status']=='error' and receipt['safe_error_type']=='URLError'
    assert receipt['token_usage_unknown'] is True and receipt['token_usage_known'] is False
    for row in (receipt,saved,value.last_receipt):
        assert row['serving_profile']==low.PROFILE and row['num_batch']==32
        assert row['model_digest']==low.frozen.DIGEST and row['endpoint']==low.frozen.BASE+'/api/generate'
        assert row['wire_request']['options']['num_predict']==1400
        assert row['wire_request']['options']['num_ctx']==16384 and row['input_truncated'] is False
    with pytest.raises(low.frozen.LocalModelError,match='LOCAL_ENDPOINT_NOT_ALLOWED'):
        value.request('/api/chat',{})
    assert calls==['/api/generate']
    assert value.request('/api/tags')==dict(models=[])
    # A no-request input hold must also identify the new serving profile.
    with pytest.raises(low.frozen.LocalModelError,match='LOCAL_CONTEXT_LIMIT_FULL_INPUT_PRESERVED') as held:
        value.complete('원문만 답한다.',dict(question='휴가'),dict(type='object'),phase='answer',max_tokens=16384)
    assert held.value.receipt['serving_profile']==low.PROFILE
    assert held.value.receipt['request_attempted'] is False and 'wire_request' not in held.value.receipt
    assert calls==['/api/generate','/api/tags']
