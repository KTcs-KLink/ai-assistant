"""Versioned answer presentation settings for the grounded HR prompt."""
from __future__ import annotations

import hashlib
import sqlite3
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from server import hr_prompts
from . import store


BASE = "PROMPT-base"
TONES = {
    "default": ("기본", ""),
    "concise": ("간결함", "확인된 결론을 첫 문장에 간결하게 제시하라."),
    "formal": ("공식적인 문체", "간결한 한국어 존댓말과 공식적인 업무 문체를 사용하라."),
}
FORMATS = {
    "default": ("기본", ""),
    "criteria_first": ("조건과 예외 강조", "적용 대상, 기준, 예외가 있으면 각각 구분해 보이게 작성하라."),
    "steps_first": ("절차 강조", "원문에 명시된 절차가 있으면 실행 순서가 드러나게 정리하라."),
}


def init():
    with store.connect() as conn:
        conn.executescript("""
        CREATE TABLE IF NOT EXISTS ai_prompt_versions(
          id TEXT PRIMARY KEY, name TEXT NOT NULL, tone TEXT NOT NULL, format TEXT NOT NULL,
          base_version TEXT NOT NULL, created_at TEXT NOT NULL, author TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS ai_prompt_release(id INTEGER PRIMARY KEY CHECK(id=1),
          version_id TEXT NOT NULL, revision INTEGER NOT NULL, updated_at TEXT);
        INSERT OR IGNORE INTO ai_prompt_release VALUES(1,'PROMPT-base',1,NULL);
        """)


def baseline():
    return dict(id=BASE,name="기본 근거 답변",tone="default",format="default",
                base_version=hr_prompts.VERSION,created_at=None,author=None)


def variant(version_id):
    if version_id == BASE:
        return baseline()
    rows = store.rows("SELECT * FROM ai_prompt_versions WHERE id=?", (version_id,))
    if not rows or rows[0]["base_version"] != hr_prompts.VERSION:
        raise HTTPException(409,"현재 기본 프롬프트에 연결된 버전을 선택해 주세요.")
    return rows[0]


def active():
    if not store.DB.is_file():
        return baseline()
    try:
        version_id = store.rows("SELECT version_id FROM ai_prompt_release WHERE id=1")[0]["version_id"]
        return variant(version_id)
    except (sqlite3.Error, HTTPException, IndexError):
        return baseline()


def instructions(row):
    values = [TONES[row["tone"]][1], FORMATS[row["format"]][1]]
    return "\n".join(value for value in values if value)


def public(row):
    addition = instructions(row)
    digest = hashlib.sha256((hr_prompts.read("grounded_answer")+"\n"+addition).encode()).hexdigest()
    return dict(**row,addition=addition,sha256=digest,compatible=row["base_version"]==hr_prompts.VERSION)


class NewVersion(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=2,max_length=70)
    tone: Literal["default","concise","formal"]
    format: Literal["default","criteria_first","steps_first"]


class Release(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version_id: str = Field(pattern=r"^PROMPT-(?:base|[a-f0-9]{12})$")
    revision: int = Field(ge=1)
    confirmed: Literal[True]


def router(permission, safe_text):
    api = APIRouter(prefix="/api/control/admin/ai/prompts")

    @api.get("")
    def prompts(_=Depends(permission("settings"))):
        release = store.rows("SELECT * FROM ai_prompt_release WHERE id=1")[0]
        recent = store.rows("""SELECT * FROM ai_prompt_versions
            ORDER BY CASE WHEN id=? THEN 0 ELSE 1 END,created_at DESC LIMIT 100""", (release["version_id"],))
        return dict(base=hr_prompts.read("grounded_answer"),base_version=hr_prompts.VERSION,
          active_id=active()["id"],release=release,versions=[public(row) for row in [baseline(),*recent]],
          tones={key:value[0] for key,value in TONES.items()},formats={key:value[0] for key,value in FORMATS.items()})

    @api.post("", status_code=201)
    def create(payload: NewVersion, s=Depends(permission("settings"))):
        name = safe_text(payload.name)
        if len(name)<2:
            raise HTTPException(422,"버전 이름을 입력해 주세요.")
        version_id = store.uid("PROMPT")
        with store.connect() as conn:
            conn.execute("INSERT INTO ai_prompt_versions VALUES(?,?,?,?,?,?,?)",
                         (version_id,name,payload.tone,payload.format,hr_prompts.VERSION,store.now(),s["actor"]))
            store.audit(conn,s["actor"],"ai_prompt_version_created",version_id,{"base_version":hr_prompts.VERSION})
        return public(variant(version_id))

    @api.post("/release")
    def release(payload: Release, s=Depends(permission("settings"))):
        variant(payload.version_id)
        with store.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            current = conn.execute("SELECT version_id,revision FROM ai_prompt_release WHERE id=1").fetchone()
            if current["revision"]!=payload.revision:
                raise HTTPException(409,"운영 버전이 바뀌었어요. 새로고침해 주세요.")
            conn.execute("UPDATE ai_prompt_release SET version_id=?,revision=revision+1,updated_at=? WHERE id=1",
                         (payload.version_id,store.now()))
            store.audit(conn,s["actor"],"ai_prompt_release_changed",payload.version_id,{"previous":current["version_id"]})
        return dict(active_id=payload.version_id,revision=payload.revision+1)

    return api
