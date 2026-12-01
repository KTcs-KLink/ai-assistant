"""Explicit low-batch continuation of the immutable local Ollama transport.

The pinned model, tokenizer, full input, context and output budget are retained.
Only the prompt-processing batch size changes, under a separate serving profile.
"""
from __future__ import annotations

from copy import deepcopy
import hashlib
import json

from . import ollama_local as frozen


PROFILE = 'cpu-only-cache-zero-batch32-20261113'
NUM_BATCH = 32


def _profile(record):
    record.update(serving_profile=PROFILE,base_serving_profile=frozen.SERVING_PROFILE,num_batch=NUM_BATCH)


class LowMemoryOllamaClient(frozen.OllamaClient):
    """Keep inherited identity/token accounting and change one runner option."""

    def request(self, path, data=None):
        if path not in {'/api/tags','/api/generate','/api/ps','/api/version'}:
            raise frozen.LocalModelError('LOCAL_ENDPOINT_NOT_ALLOWED')
        if path != '/api/generate':
            return frozen.OllamaClient.request(path,data)
        if not isinstance(data,dict) or not isinstance(data.get('options'),dict):
            raise frozen.LocalModelError('LOW_MEMORY_NATIVE_OPTIONS_REQUIRED')
        record=self.last_receipt
        if not isinstance(record,dict) or record.get('status')!='request_started':
            raise frozen.LocalModelError('LOW_MEMORY_DURABLE_COMPLETION_RECEIPT_REQUIRED')
        options=data['options']
        if (data.get('model')!=frozen.MODEL or record.get('model_digest')!=frozen.DIGEST or
            self.context!=16384 or options.get('num_ctx')!=16384 or options.get('num_gpu')!=0 or
            options.get('num_thread')!=4 or record.get('host_prompt_cache_mib')!=0 or
            data.get('raw') is not True or data.get('stream') is not False or data.get('think') is not False):
            raise frozen.LocalModelError('LOW_MEMORY_FROZEN_NATIVE_PROFILE_REQUIRED')
        wire=deepcopy(data)
        wire['options']['num_batch']=NUM_BATCH
        _profile(record)
        record.update(wire_request=wire,
            # Match the exact UTF-8 JSON serialization used by frozen.request().
            wire_request_sha256=hashlib.sha256(json.dumps(wire,ensure_ascii=False).encode('utf-8')).hexdigest(),
            request_options_sha256=hashlib.sha256(json.dumps(wire['options'],ensure_ascii=False,
                sort_keys=True,separators=(',',':')).encode('utf-8')).hexdigest())
        # Persist the actual options before HTTP; a hard exit retains this intent.
        frozen.write_json(self.receipts/(record['id']+'.json'),record)
        return frozen.OllamaClient.request(path,wire)

    def complete(self, system, user, schema, *, phase, max_tokens=1200):
        previous=self.last_receipt
        try:
            return super().complete(system,user,schema,phase=phase,max_tokens=max_tokens)
        except Exception as error:
            record=self.last_receipt
            if isinstance(record,dict) and record is not previous:
                # Input-limit and pre-HTTP guards also carry the explicit profile.
                _profile(record)
                frozen.write_json(self.receipts/(record['id']+'.json'),record)
                error.receipt={key:value for key,value in record.items() if key!='response_text'}
            raise
