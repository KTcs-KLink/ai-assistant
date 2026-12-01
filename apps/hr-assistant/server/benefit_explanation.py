"""Server-only shared model settings. Synthetic welfare generation is retired."""
from __future__ import annotations

import os
from pathlib import Path

from dotenv import dotenv_values
from pydantic import BaseModel, ConfigDict


class ExplanationUnavailable(Exception):
    pass


class Draft(BaseModel):
    model_config = ConfigDict(extra="forbid")
    summary: str
    source_id: str
    quote: str


def settings():
    path = os.getenv("KLINK_ENV_FILE")
    values = dotenv_values(Path(path)) if path and Path(path).is_file() else {}
    return (os.getenv("OPENAI_API_KEY") or values.get("OPENAI_API_KEY") or "",
            os.getenv("KLINK_LLM_MODEL") or values.get("KLINK_LLM_MODEL") or values.get("OPENAI_MODEL") or os.getenv("OPENAI_MODEL") or "")



def generate(policy: dict) -> dict:
    raise ExplanationUnavailable('가상 복지 규정 설명은 제거했습니다. 복지 원문 조회 경로를 사용해 주세요.')
