"""Pinned, loopback-only Ollama transport. No credential or cloud fallback.

The downloaded tokenizer is public model metadata, never project data. Raw
Qwen chat framing makes preflight counts reproducible; Ollama's actual count
must agree before a response is accepted. Complete inputs are never clipped.
"""
from __future__ import annotations

import hashlib
import importlib.abc
import json
import os
from pathlib import Path
import socket
import time
import urllib.error
import urllib.request
import uuid

MODEL = 'qwen3.5:2b-q4_K_M'
DIGEST = '124a03c347777e8e4e5955c33610ae01d9d90d8c2a718bfba069c498d5c7f3c9'
TOKENIZER_SHA256 = '5f9e4d4901a92b997e463c1f46055088b6cca5ca61a6522d1b9f64c4bb81cb42'
from .hr_paths import WORKSPACE
OUTPUT = WORKSPACE / 'outputs/klink_hr_ollama_20261111'
BASE = 'http://127.0.0.1:11536'
SERVING_PROFILE = 'cpu-only-host-cache-zero-20261112'


def digest(value):
    return hashlib.sha256(value.encode('utf-8')).hexdigest()


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + '.tmp')
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
    temporary.replace(path)


class LocalOnlyGuard(importlib.abc.MetaPathFinder):
    """Apply only in the dedicated evaluation process, never other services."""
    def find_spec(self, fullname, path=None, target=None):
        if fullname.split('.')[0] in {'openai', 'supabase'}:
            raise RuntimeError('EXTERNAL_PROVIDER_IMPORT_BLOCKED')
        return None


def enforce_local_only():
    import sys
    if getattr(socket.socket, '_klink_local_guard', False):
        return
    original = socket.socket.connect
    def connect(sock, address):
        if not (isinstance(address, tuple) and len(address)>=2 and
                address[0] == '127.0.0.1' and address[1] in {11536, 8841}):
            raise RuntimeError('NON_ALLOWLIST_NETWORK_BLOCKED')
        return original(sock, address)
    socket.socket.connect = connect
    socket.socket._klink_local_guard = True
    sys.meta_path.insert(0, LocalOnlyGuard())
    for name in ('OPENAI_API_KEY', 'OPENAI_MODEL', 'KLINK_LLM_MODEL', 'KLINK_ENV_FILE',
                 'HTTP_PROXY', 'HTTPS_PROXY', 'ALL_PROXY', 'http_proxy', 'https_proxy', 'all_proxy'):
        os.environ.pop(name, None)
    os.environ.update(KLINK_SUPABASE_HOLD='1', OLLAMA_NO_CLOUD='1', HF_HUB_OFFLINE='1')


class LocalModelError(ValueError):
    pass


class OllamaClient:
    def __init__(self, receipts=None, context=16384):
        from tokenizers import Tokenizer
        tokenizer_path=OUTPUT/'runtime/tokenizer/tokenizer.json'
        if hashlib.sha256(tokenizer_path.read_bytes()).hexdigest()!=TOKENIZER_SHA256:
            raise LocalModelError('LOCAL_TOKENIZER_FILE_CHANGED')
        self.tokenizer = Tokenizer.from_file(str(tokenizer_path))
        self.receipts = Path(receipts or OUTPUT/'runtime/receipts')
        self.context = context
        self.last_receipt = None
        self.identity = self.request('/api/tags')
        local = [m for m in self.identity.get('models', []) if m.get('name') == MODEL]
        if len(local)!=1 or local[0].get('digest')!=DIGEST:
            raise LocalModelError('LOCAL_MODEL_DIGEST_MISMATCH')
        self.model = MODEL
        self.model_digest = DIGEST

    @staticmethod
    def request(path, data=None):
        if path not in {'/api/tags','/api/generate','/api/ps','/api/version'}:
            raise LocalModelError('LOCAL_ENDPOINT_NOT_ALLOWED')
        request = urllib.request.Request(BASE+path,
            None if data is None else json.dumps(data, ensure_ascii=False).encode('utf-8'),
            {} if data is None else {'Content-Type':'application/json'})
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(request, timeout=600) as response:
            return json.load(response)

    @staticmethod
    def prompt(system, user):
        return ('<|im_start|>system\n'+system+'<|im_end|>\n'
                '<|im_start|>user\n'+user+'<|im_end|>\n'
                '<|im_start|>assistant\n<think>\n\n</think>\n\n')

    def complete(self, system, user, schema, *, phase, max_tokens=1200):
        user_text = user if isinstance(user,str) else json.dumps(user,ensure_ascii=False,separators=(',',':'))
        prompt = self.prompt(system, user_text)
        count = len(self.tokenizer.encode(prompt,add_special_tokens=False).ids)
        record = dict(id=uuid.uuid4().hex, provider='ollama', endpoint=BASE+'/api/generate',
            model=MODEL, model_digest=DIGEST, phase=phase, request_sha256=digest(prompt),
            schema_sha256=digest(json.dumps(schema,sort_keys=True)), preflight_input_tokens=count,
            context_tokens=self.context, max_output_tokens=max_tokens, temperature=0, seed=42,
            thinking=False, cloud_fallback=False, openai_api_calls=0,
            input_truncated=False, input_complete=True, human_approved=False,
            serving_profile=SERVING_PROFILE,num_gpu=0,host_prompt_cache_mib=0,
            request_attempted=False,token_usage_known=False,token_usage_unknown=False)
        record['request_timeout_seconds']=600
        path = self.receipts/(record['id']+'.json')
        self.last_receipt=record
        if count+max_tokens+32>self.context:
            record.update(status='input_limit', request_attempted=False)
            write_json(path,record)
            raise LocalModelError('LOCAL_CONTEXT_LIMIT_FULL_INPUT_PRESERVED')
        body = dict(model=MODEL,prompt=prompt,raw=True,stream=False,think=False,
            format=schema,keep_alive='30m',options=dict(num_ctx=self.context,
                num_predict=max_tokens,num_gpu=0,num_thread=4,temperature=0,seed=42,presence_penalty=0))
        started=time.monotonic()
        # A forced process/host exit may skip finally. Keep the request intent
        # durable, with usage explicitly unknown until a response is recorded.
        record.update(request_attempted=True,token_usage_unknown=True,status='request_started')
        write_json(path,record)
        try:
            raw=self.request('/api/generate',body)
            record.update(request_attempted=True,done=raw.get('done'),done_reason=raw.get('done_reason'),
                prompt_eval_count=raw.get('prompt_eval_count'),prompt_eval_cached_count=raw.get('prompt_eval_cached_count'),
                eval_count=raw.get('eval_count'),total_duration=raw.get('total_duration'),
                prompt_eval_duration=raw.get('prompt_eval_duration'),eval_duration=raw.get('eval_duration'),
                response_text=raw.get('response',''),status='received')
            record['token_usage_known']=raw.get('prompt_eval_count') is not None and raw.get('eval_count') is not None
            record['token_usage_unknown']=not record['token_usage_known']
            if raw.get('done') is not True or raw.get('done_reason')!='stop':
                raise LocalModelError('LOCAL_OUTPUT_INCOMPLETE')
            if raw.get('prompt_eval_count') not in {count,count+1}:
                raise LocalModelError('LOCAL_TOKENIZER_OR_TRUNCATION_MISMATCH')
            value=json.loads(raw['response'])
            from jsonschema import Draft202012Validator
            Draft202012Validator(schema).validate(value)
            record.update(status='completed',tokenizer_count_verified=True)
            return value, {k:v for k,v in record.items() if k!='response_text'}
        except Exception as error:
            record.update(status='error',safe_error_type=type(error).__name__,safe_error_code=str(error) if isinstance(error,LocalModelError) else 'LOCAL_TRANSPORT_OR_SCHEMA_ERROR')
            record['token_usage_unknown']=record['request_attempted'] and not record['token_usage_known']
            if isinstance(error,urllib.error.HTTPError):
                record['http_status']=error.code
                # This is a bounded response from the pinned local server only.
                # Preserve evidence without assuming an HTTP failure used zero tokens.
                try:
                    captured=error.read(8193)
                    record.update(http_error_body_truncated=len(captured)>8192,
                        http_error_body_capture_bytes=min(len(captured),8192),
                        http_error_body_capture_sha256=hashlib.sha256(captured[:8192]).hexdigest(),
                        http_error_body_utf8=captured[:8192].decode('utf-8',errors='replace'))
                except Exception as capture_error:
                    record['http_error_body_capture_error_type']=type(capture_error).__name__
            record['seconds']=round(time.monotonic()-started,3)
            error.receipt={k:v for k,v in record.items() if k!='response_text'}
            raise
        finally:
            record['seconds']=round(time.monotonic()-started,3)
            write_json(path,record)
