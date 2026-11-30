"""Explicit, source-bound evaluation calls to the configured OpenAI model.

Importing or constructing this client never contacts a service. Only complete()
sends a request. Credentials remain in server memory; receipts contain the full
request and response, but never request headers or exception messages. An
unresolved request is evidence of unknown usage, never permission to retry it.
"""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import io
import json
import os
from pathlib import Path
import re
import socket
import time
import urllib.error
import urllib.request
import uuid

from .hr_paths import WORKSPACE
OUTPUT = WORKSPACE / "outputs/klink_hr_api_20261113"
ENDPOINT = "https://api.openai.com/v1/responses"
APPROVED_MODEL = "gpt-6-luna"
TIMEOUT_SECONDS = 120
CONFIG_KEYS = frozenset({"OPENAI_API_KEY", "KLINK_LLM_MODEL", "OPENAI_MODEL"})
REQUEST_FORMAT = "openai-responses-hr-json-schema-v1"


class APIError(RuntimeError):
    """Only a fixed, non-secret error code and safe receipt leave this module."""

    def __init__(self, code, receipt=None):
        super().__init__(code)
        self.code = code
        self.receipt = receipt


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"), allow_nan=False)


def digest(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def value_sha(value):
    return digest(canonical(value))


def validate_receipts_path(path):
    """Resolve symlinks/junctions before enforcing the new-output boundary."""
    resolved = Path(path).resolve()
    if not resolved.is_relative_to(OUTPUT.resolve()):
        raise APIError("OPENAI_RECEIPTS_OUTSIDE_TASK_OUTPUT")
    return resolved


def _configuration():
    # Filter assignment names before dotenv parsing, and disable interpolation:
    # unrelated configuration and variable references must not become inputs.
    assignments = []
    try:
        with (WORKSPACE / ".env").open(encoding="utf-8-sig") as stream:
            for line in stream:
                match = re.match(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z_0-9]*)\s*=", line)
                if match and match.group(1) in CONFIG_KEYS:
                    assignments.append(line)
    except FileNotFoundError:
        pass
    except OSError:
        raise APIError("OPENAI_SERVER_CONFIG_UNREADABLE") from None
    from dotenv import dotenv_values
    values = dotenv_values(stream=io.StringIO("".join(assignments)), interpolate=False)
    # Environment names are equally allowlisted; no environment dump or export.
    return {key: os.environ.get(key) or values.get(key) for key in CONFIG_KEYS}


def build_request(system, payload, schema, model, max_tokens=4096):
    """Public, deterministic request builder for independent receipt replay."""
    if model != APPROVED_MODEL:
        raise APIError("OPENAI_MODEL_NOT_APPROVED")
    if not isinstance(system, str) or not system.strip():
        raise APIError("OPENAI_SYSTEM_REQUIRED")
    if not isinstance(schema, dict) or schema.get("type") != "object":
        raise APIError("OPENAI_OBJECT_SCHEMA_REQUIRED")
    if type(max_tokens) is not int or not 1 <= max_tokens <= 32768:
        raise APIError("OPENAI_OUTPUT_LIMIT_INVALID")
    user = payload if isinstance(payload, str) else canonical(payload)
    request = dict(model=model, instructions=system,
        input=[dict(role="user", content=[dict(type="input_text", text=user)])],
        text=dict(format=dict(type="json_schema", name="hr_evaluation",
                              strict=True, schema=schema)),
        max_output_tokens=max_tokens, reasoning=dict(effort="low"),
        service_tier="default", store=False, truncation="disabled")
    # Detach nested caller-owned dictionaries before hashing or transmission.
    return json.loads(canonical(request))


def request_evidence(request):
    """Hashes are recomputable from the exact recorded request object."""
    return dict(request_sha256=value_sha(request),
        system_sha256=digest(request["instructions"]),
        input_sha256=value_sha(request["input"]),
        payload_sha256=digest(request["input"][0]["content"][0]["text"]),
        schema_sha256=value_sha(request["text"]["format"]["schema"]))


def _atomic_json(path, value, *, immutable=False):
    validate_receipts_path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
    try:
        with temporary.open("x", encoding="utf-8", newline="\n") as stream:
            stream.write(json.dumps(value, ensure_ascii=False, indent=2,
                                    allow_nan=False) + "\n")
            stream.flush()
            os.fsync(stream.fileno())
        if immutable:
            # A hard link atomically publishes complete bytes without replacing
            # an existing intent; its unique ID must never silently overwrite.
            os.link(temporary, path)
            temporary.unlink()
        else:
            os.replace(temporary, path)
    finally:
        if temporary.exists():
            temporary.unlink()


def _safe_receipt(record):
    # Detailed raw output belongs only in the server-side receipt file.
    return {key: value for key, value in record.items()
            if key not in {"response_text", "raw_response"}}


def _safe_identifier(value, secret):
    return value if (isinstance(value, str) and value != secret and
        not (secret and secret in value) and
        re.fullmatch(r"[A-Za-z0-9_.:/-]{1,200}", value)) else None


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, response, code, message, headers, newurl):
        return None


def _usage(record, raw):
    usage = raw.get("usage")
    record["usage"] = usage if isinstance(usage, dict) else None
    usage = usage if isinstance(usage, dict) else {}
    for name in ("input_tokens", "output_tokens", "total_tokens"):
        value = usage.get(name)
        record[name] = value if type(value) is int and value >= 0 else None
    for name, group, field in (("cached_input_tokens", "input_tokens_details", "cached_tokens"),
                                ("reasoning_tokens", "output_tokens_details", "reasoning_tokens")):
        details = usage.get(group) or {}
        value = details.get(field) if isinstance(details, dict) else None
        record[name] = value if type(value) is int and value >= 0 else None
    record["token_usage_known"] = all(record[key] is not None for key in ("input_tokens", "output_tokens"))
    record["token_usage_unknown"] = not record["token_usage_known"]


def _output_text(raw):
    chunks = []
    output = raw.get("output")
    if not isinstance(output, list):
        raise APIError("OPENAI_OUTPUT_INVALID")
    for item in output:
        if not isinstance(item, dict):
            raise APIError("OPENAI_OUTPUT_INVALID")
        if item.get("type") != "message":
            continue
        contents = item.get("content")
        if not isinstance(contents, list):
            raise APIError("OPENAI_OUTPUT_INVALID")
        for content in contents:
            if not isinstance(content, dict):
                raise APIError("OPENAI_OUTPUT_INVALID")
            if content.get("type") == "refusal":
                raise APIError("OPENAI_OUTPUT_REFUSED")
            if content.get("type") == "output_text":
                if not isinstance(content.get("text"), str):
                    raise APIError("OPENAI_OUTPUT_INVALID")
                chunks.append(content["text"])
    if not chunks:
        raise APIError("OPENAI_OUTPUT_MISSING")
    return "".join(chunks)


class OpenAIClient:
    provider = "openai"
    model_digest = None

    def __init__(self, receipts=None, model=None):
        self.receipts = validate_receipts_path(receipts or OUTPUT / "receipts")
        config = _configuration()
        configured = config.get("KLINK_LLM_MODEL") or config.get("OPENAI_MODEL")
        if not configured:
            raise APIError("OPENAI_CONFIGURED_MODEL_REQUIRED")
        if configured != APPROVED_MODEL:
            raise APIError("OPENAI_CONFIGURED_MODEL_NOT_APPROVED")
        if model is not None and model != configured:
            raise APIError("OPENAI_MODEL_OVERRIDE_REJECTED")
        self.model = configured
        self._api_key = config.get("OPENAI_API_KEY")
        if not isinstance(self._api_key, str) or not self._api_key.strip():
            raise APIError("OPENAI_SERVER_KEY_REQUIRED")
        if any(character in self._api_key for character in "\r\n"):
            raise APIError("OPENAI_SERVER_KEY_INVALID")
        self.last_receipt = None

    def complete(self, system, payload, schema, *, phase, max_tokens=4096, case_id=None):
        if phase not in {"answer", "answer_judgment"}:
            raise APIError("OPENAI_PHASE_NOT_ALLOWED")
        if case_id is not None and (not isinstance(case_id, str) or
                not re.fullmatch(r"[A-Za-z0-9_.:-]{1,200}", case_id)):
            raise APIError("OPENAI_CASE_ID_INVALID")
        validate_receipts_path(self.receipts)
        request_body = build_request(system, payload, schema, self.model, max_tokens)
        serialized = canonical(request_body)
        if self._api_key in serialized or (case_id is not None and self._api_key in case_id):
            raise APIError("OPENAI_CREDENTIAL_IN_INPUT_REJECTED")
        from jsonschema import Draft202012Validator
        try:
            Draft202012Validator.check_schema(schema)
        except Exception:
            raise APIError("OPENAI_SCHEMA_INVALID") from None
        identity = uuid.uuid4().hex
        path = self.receipts / (identity + ".json")
        record = dict(id=identity, provider=self.provider, endpoint=ENDPOINT,
            model=self.model, model_requested=self.model, model_reported=None,
            phase=phase, case_id=case_id, request_format=REQUEST_FORMAT,
            request=request_body, **request_evidence(request_body),
            max_output_tokens=max_tokens, reasoning_effort="low", service_tier="default",
            request_timeout_seconds=TIMEOUT_SECONDS, request_attempted=True,
            input_complete=True, input_truncated=False, human_approved=False,
            supabase_ingestion="HOLD", automatic_retry=False, store=False,
            token_usage_known=False, token_usage_unknown=True,
            usage=None, input_tokens=None, output_tokens=None, total_tokens=None,
            cached_input_tokens=None, reasoning_tokens=None,
            response_id=None, request_id=None, raw_response=None, response_text="",
            status="request_started", started_at=datetime.now(timezone.utc).isoformat())
        # Preserve an immutable intent in a subdirectory so ordinary receipt
        # enumeration remains one final/unknown record per actual attempt.
        _atomic_json(self.receipts / "started" / (identity + ".json"), record, immutable=True)
        _atomic_json(path, record, immutable=True)
        self.last_receipt = _safe_receipt(record)
        started = time.monotonic()
        try:
            request = urllib.request.Request(ENDPOINT, serialized.encode("utf-8"),
                {"Content-Type": "application/json", "Authorization": "Bearer " + self._api_key},
                method="POST")
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
            with opener.open(request, timeout=TIMEOUT_SECONDS) as response:
                record["http_status"] = response.status
                record["request_id"] = _safe_identifier(response.headers.get("x-request-id"), self._api_key)
                response_bytes = response.read()
            # Credentials must never become output artifacts even if an error
            # fixture or an unexpected upstream response echoes a header value.
            if self._api_key.encode("utf-8") in response_bytes:
                record["response_capture_withheld"] = "CREDENTIAL_ECHO"
                raise APIError("OPENAI_CREDENTIAL_ECHO_REJECTED")
            try:
                raw = json.loads(response_bytes)
            except (ValueError, UnicodeError):
                raise APIError("OPENAI_RESPONSE_JSON_INVALID") from None
            if not isinstance(raw, dict):
                raise APIError("OPENAI_RESPONSE_JSON_INVALID")
            record["raw_response"] = raw
            record["response_id"] = _safe_identifier(raw.get("id"), self._api_key)
            record["model_reported"] = _safe_identifier(raw.get("model"), self._api_key)
            record["response_status"] = raw.get("status")
            record["service_tier_reported"] = raw.get("service_tier")
            _usage(record, raw)
            # Capture available text even for incomplete responses; reject it
            # afterwards so length-limited JSON can never be accepted as a result.
            record["response_text"] = _output_text(raw)
            if raw.get("status") != "completed":
                raise APIError("OPENAI_OUTPUT_INCOMPLETE")
            reported = record["model_reported"]
            if not reported or not (reported == self.model or
                    re.fullmatch(re.escape(self.model) + r"-\d{4}-\d{2}-\d{2}", reported)):
                raise APIError("OPENAI_REPORTED_MODEL_MISMATCH")
            try:
                value = json.loads(record["response_text"])
                Draft202012Validator(schema).validate(value)
            except Exception:
                raise APIError("OPENAI_OUTPUT_SCHEMA_INVALID") from None
            record["status"] = "completed"
        except Exception as error:
            if isinstance(error, APIError):
                code, kind = error.code, "APIError"
            elif isinstance(error, urllib.error.HTTPError):
                record["http_status"] = error.code
                record["request_id"] = _safe_identifier(error.headers.get("x-request-id") if error.headers else None, self._api_key)
                code = "OPENAI_REDIRECT_BLOCKED" if 300 <= error.code < 400 else "OPENAI_HTTP_ERROR"
                kind = "HTTPError"
            elif isinstance(error, (TimeoutError, socket.timeout)):
                code, kind = "OPENAI_TRANSPORT_UNKNOWN", "TimeoutError"
            else:
                code, kind = "OPENAI_TRANSPORT_UNKNOWN", "TransportError"
            record.update(status="error" if kind in {"APIError", "HTTPError"} else "unknown",
                          safe_error_code=code, safe_error_type=kind)
            record["seconds"] = round(time.monotonic() - started, 3)
            _atomic_json(path, record)
            self.last_receipt = _safe_receipt(record)
            raise APIError(code, self.last_receipt) from None
        record["seconds"] = round(time.monotonic() - started, 3)
        _atomic_json(path, record)
        self.last_receipt = _safe_receipt(record)
        return value, self.last_receipt
