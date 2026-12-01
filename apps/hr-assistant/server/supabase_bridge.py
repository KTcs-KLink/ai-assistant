"""Server-only Supabase REST bridge. Never use the secret/service role for employee reads."""
from __future__ import annotations

import base64
from datetime import date
import json
import os
from pathlib import Path
import re
from uuid import UUID

import httpx
from dotenv import dotenv_values


class IntegrationUnavailable(Exception):
    pass


def settings() -> tuple[str, str]:
    path = os.getenv("KLINK_ENV_FILE")
    values = dotenv_values(Path(path)) if path and Path(path).is_file() else {}
    url = (os.getenv("SUPABASE_URL") or values.get("SUPABASE_URL") or "").rstrip("/")
    key = os.getenv("SUPABASE_PUBLISHABLE_KEY") or values.get("SUPABASE_PUBLISHABLE_KEY") or ""
    if not url.startswith("https://") or not url.endswith(".supabase.co"):
        return "", ""
    if key.startswith("eyJ"):
        try:
            encoded = key.split(".")[1]
            claims = json.loads(base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4)))
            if not isinstance(claims, dict) or claims.get("role") != "anon":
                return "", ""
        except (IndexError, ValueError):
            return "", ""
    elif not key.startswith("sb_publishable_"):
        return "", ""
    return url, key


def call(method: str, path: str, *, token: str | None = None, payload=None, prefer=None, welfare_read=False):
    if welfare_read and (not welfare_request_allowed(method, path) or (method == "GET" and not token)):
        raise IntegrationUnavailable("회사 복지의 읽기 전용 연결을 확인해 주세요.")
    if os.getenv('KLINK_SUPABASE_HOLD') == '1' and not welfare_read:
        raise IntegrationUnavailable('Supabase 적재와 외부 DB 연결은 보류 중이에요.')
    url, key = settings()
    if not url or not key:
        raise IntegrationUnavailable("Supabase 서버 설정이 필요해요.")
    headers = {"apikey": key}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if prefer:
        headers["Prefer"] = prefer
    try:
        with httpx.Client(timeout=12, follow_redirects=False) as client:
            result = client.request(method, url + path, headers=headers, json=payload)
        if result.status_code >= 300:
            # Provider bodies and exceptions may contain personal information. Never return them.
            raise IntegrationUnavailable("Supabase 인증·데이터 연결을 확인해 주세요.")
        return result.json() if result.content else None
    except (httpx.HTTPError, ValueError):
        raise IntegrationUnavailable("Supabase에 연결하지 못했어요.") from None


def connection_status() -> dict:
    if os.getenv('KLINK_SUPABASE_HOLD') == '1':
        return dict(status='held', auth_reachable=False, database_reachable=False,
                    message='규정 적재와 외부 DB 쓰기는 보류 중입니다. 회사 복지의 본인 조회는 별도 연결 상태에서 확인할 수 있어요.'
                    if welfare_read_enabled() else 'HOLD · 규정 적재와 외부 DB 연결은 보류 중입니다.')
    if not all(settings()):
        return dict(status="not_configured", message="Supabase 서버 설정이 필요해요.")
    try:
        call("GET", "/auth/v1/settings")
    except IntegrationUnavailable:
        return dict(status="unavailable", message="Supabase 키 또는 프로젝트 접근을 확인해 주세요.")
    # REST's root OpenAPI route may return 401 even for a valid publishable key.
    # Probe only zero rows; never read an employee directory or a real profile here.
    url, key = settings()
    try:
        headers = {"apikey": key}
        if key.startswith("eyJ"):
            headers["Authorization"] = f"Bearer {key}"
        with httpx.Client(timeout=8, follow_redirects=False) as client:
            result = client.get(url + "/rest/v1/klink_benefit_profiles?select=user_id&limit=0", headers=headers)
        try:
            body = result.json()
            code = body.get("code") if isinstance(body, dict) else None
        except ValueError:
            code = None
        if result.status_code == 503:
            return dict(status="database_unavailable", auth_reachable=True, database_reachable=False,
                        error_code=code if code in {"PGRST000", "PGRST001", "PGRST002", "PGRST003"} else None,
                        message="공개 키 인증은 확인됐지만 DB 연결이 원활하지 않아요. 프로젝트 관리 설정을 확인해 주세요.")
        if code == "PGRST205":
            return dict(status="schema_required", auth_reachable=True, database_reachable=True,
                        message="인증 연결 확인 · 개인 조건 테이블 준비가 필요해요.")
        return dict(status="reachable", auth_reachable=True, database_reachable=result.status_code < 500,
                    message="인증 연결 확인 · 직원 로그인과 본인 데이터 권한 검증은 별도 필요")
    except httpx.HTTPError:
        return dict(status="database_unavailable", auth_reachable=True, database_reachable=False,
                    message="인증 연결 확인 · 데이터 저장소에 연결하지 못했어요.")


def login(email: str, password: str, *, welfare_read=False) -> dict:
    return call("POST", "/auth/v1/token?grant_type=password", payload=dict(email=email, password=password),
                welfare_read=welfare_read)


def identity(token: str, *, welfare_read=False) -> str:
    user = call("GET", "/auth/v1/user", token=token, welfare_read=welfare_read)
    if not isinstance(user, dict) or not isinstance(user.get("id"), str) or not user["id"] or user.get("is_anonymous"):
        raise IntegrationUnavailable("직원 계정 인증이 필요해요.")
    return user["id"]


def employee_authorized(token: str, uid: str, *, welfare_read=False) -> bool:
    try:
        uid = str(UUID(uid))
    except (ValueError, TypeError):
        return False
    path = f"/rest/v1/klink_employee_memberships?user_id=eq.{uid}&company=eq.KTCS&active=eq.true&select=user_id&limit=1"
    rows = call("GET", path, token=token, welfare_read=welfare_read)
    return bool(isinstance(rows, list) and len(rows) == 1 and isinstance(rows[0], dict) and rows[0].get("user_id") == uid)


WELFARE_FACT_COLUMNS = frozenset({"hire_date", "employment_type", "children_ages", "household_size"})


def welfare_view() -> str | None:
    name = os.getenv("KLINK_HR_WELFARE_VIEW", "")
    if not re.fullmatch(r"[a-z][a-z0-9_]{0,62}", name):
        return None
    if name == "klink_benefit_profiles" or name.startswith("klink_hr_demo_"):
        return None
    return name


def welfare_read_enabled() -> bool:
    return os.getenv("KLINK_SUPABASE_WELFARE_READS") == "1" and welfare_view() is not None


def welfare_request_allowed(method: str, path: str) -> bool:
    if not welfare_read_enabled():
        return False
    route = path.split("?", 1)[0]
    if method == "GET":
        return route in {"/auth/v1/user", "/rest/v1/klink_employee_memberships", f"/rest/v1/{welfare_view()}"}
    return method == "POST" and path in {"/auth/v1/token?grant_type=password", "/auth/v1/logout?scope=local"}


def get_own_welfare_facts(token: str, uid: str, day: date, fields: frozenset[str]) -> dict | None:
    """Read the configured HR view with the employee's JWT and an exact owner filter."""
    name = welfare_view()
    if not token or not name or not fields <= WELFARE_FACT_COLUMNS:
        raise IntegrationUnavailable()
    try:
        owner = str(UUID(uid))
    except (ValueError, TypeError, AttributeError):
        raise IntegrationUnavailable() from None

    identifiers = {"user_id": owner, "company": "KTCS", "as_of": day.isoformat()}
    expected_keys = set(identifiers) | fields
    columns = ",".join(sorted(expected_keys))
    conditions = "&".join(f"{column}=eq.{value}" for column, value in identifiers.items())
    path = f"/rest/v1/{name}?{conditions}&select={columns}&limit=2"
    rows = call("GET", path, token=token, welfare_read=True)
    if rows == []:
        return None
    if not isinstance(rows, list) or len(rows) != 1 or not isinstance(rows[0], dict):
        raise IntegrationUnavailable()
    row = rows[0]
    if set(row) != expected_keys or any(row[column] != value for column, value in identifiers.items()):
        raise IntegrationUnavailable()
    return {column: row[column] for column in fields}


def logout(token: str, *, welfare_read=False):
    call("POST", "/auth/v1/logout?scope=local", token=token, welfare_read=welfare_read)


def get_profile(token: str, uid: str) -> dict | None:
    rows = call("GET", f"/rest/v1/klink_benefit_profiles?user_id=eq.{uid}&select=profile&limit=1", token=token)
    return rows[0]["profile"] if rows else None


def put_profile(token: str, uid: str, profile: dict):
    call("POST", "/rest/v1/klink_benefit_profiles?on_conflict=user_id", token=token,
         payload=dict(user_id=uid, profile=profile, consent_version="2026-11-07"), prefer="resolution=merge-duplicates,return=minimal")


def delete_profile(token: str, uid: str):
    call("DELETE", f"/rest/v1/klink_benefit_profiles?user_id=eq.{uid}", token=token)
